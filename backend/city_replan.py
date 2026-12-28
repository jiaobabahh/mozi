"""Atomic airway restrictions and in-flight route splicing on the simulator clock."""
from copy import deepcopy

from backend import trip_coordination as trips
from backend.city_routes import extend, summarize

HOLD_DRAIN_PER_SECOND = .01


def _prefix(run, job, closed):
    """Keep completed segments and finish any ongoing service or unaffected edge.

    If the current edge closes, fly back only over the portion already traversed.
    The reversal is explicitly marked and priced, never a teleport to a junction.
    """
    path = job['timeline']
    if run.elapsed <= job['start']:
        return path[:1]
    index = next(i for i,p in enumerate(path) if p['time']>run.elapsed)
    prefix = path[:index]
    a,b = prefix[-1],path[index]
    if b.get('service') or b.get('hold') or b.get('escape_from'):
        return path[:index+1]
    if a['time']==run.elapsed:
        return prefix
    if b.get('edge_id') not in closed:
        return path[:index+1]
    position,_ = run._flight(job,run.elapsed)
    battery = trips.battery(job,run.elapsed)
    prefix.append(dict(position,time=run.elapsed,battery=battery,edge_id=b['edge_id'],
                       next_leg=a['next_leg'],turn=True))
    prefix.append(dict(time=2*run.elapsed-a['time'],battery=2*battery-a['battery'],
                       node=a['node'],next_leg=a['next_leg'],escape_from=b['edge_id'],
                       **{k:a[k] for k in ('lon','lat','alt')}))
    return prefix


def _replacement(run, old, drone, closed, reserved):
    prefix = _prefix(run,old,closed)
    for wait in range(0,trips.MAX_HOLD+1,5):
        plan = deepcopy(old)
        path = plan['timeline'] = list(prefix)
        if wait and run.elapsed>=old['start']:
            # Hover at the next available junction; never retime flown legs.
            anchor = path[-1]
            path.append(dict(time=anchor['time']+wait,battery=anchor['battery']-wait*HOLD_DRAIN_PER_SECOND,
                             hold=True,**{k:anchor[k] for k in ('lon','lat','alt','node','next_leg')}))
        extend(run,drone,plan['city_legs'],path,closed)
        summarize(run,plan)
        if wait and run.elapsed<old['start']:
            plan['timeline'][0] = dict(plan['timeline'][0])
            trips.shift(plan,wait)
            plan['separation_seconds'] = plan.get('separation_seconds',0)+wait
            plan['separation_reason'] = '航段调整后错峰'
        own = trips._geometry(run,plan)
        if any(trips._conflict(own,other,0) for other in reserved):
            continue
        plan['reroutes'] = old.get('reroutes',0)+1
        plan['last_reroute_at'] = run.elapsed
        if 'saved_m' in old:
            plan['saved_m'] = max(0.,old['saved_m']+old['distance_m']-plan['distance_m'])
        return plan
    raise ValueError('改线后与其他设备的航段或交接时隙冲突')


def _changes(run, edge_id, close, closed):
    fleet = {d['id']:d for d in run.scene['drones']}
    current = [j for j in trips.active(run) if j['return_at']+trips.PAD_GAP>run.elapsed]
    affected = [job for job in current if job['return_at']>run.elapsed and (
        not close or any(p.get('edge_id')==edge_id and p['time']>run.elapsed for p in job['timeline']))]
    # On reopening retain each old route until its improvement is proven. On
    # closure all affected routes must be replaced together or none are changed.
    reserved = {j['attempt_id']:trips._geometry(run,j) for j in current if not close or j not in affected}
    changes = []
    for old in sorted(affected,key=lambda j:(j['start'],j['drone_id'])):
        alias = old['drone_id']
        key = old['attempt_id']
        others = [g for k,g in reserved.items() if k!=key]
        try:
            plan = _replacement(run,old,fleet[alias],closed,others)
        except ValueError as exc:
            if not close:
                continue
            raise ValueError(f'{alias} 无可行绕行方案，未封闭航段。{exc}') from exc
        if not close and not (plan['return_at']<old['return_at']-1e-6
                              and plan['battery_after']>=old['battery_after']-1e-6):
            continue
        reserved[key] = trips._geometry(run,plan)
        changes.append((old,plan))
    return changes


def change(run, edge_id, closed, revision, request_id):
    if not run.city_network:
        raise ValueError('仅城市航网推演支持调整航段')
    state = run.rolling['airways']
    command = dict(edge_id=edge_id,closed=closed,revision=revision)
    if request_id in state['commands']:
        if state['commands'][request_id]!=command:
            raise ValueError('请求编号已用于其他航段调整')
        return
    run.sync()
    if run.state=='STOPPED':
        raise ValueError('已结束的推演不能调整航段')
    if revision!=state['revision']:
        raise ValueError('航网已变化，请刷新后重试')
    if edge_id not in run.airways.edges:
        raise ValueError('当前航网没有该航段')
    if len(state['commands'])>=400:
        raise ValueError('航段变更次数已达本次演练上限')
    if (edge_id in state['closed'])==closed:
        raise ValueError('该航段已处于所选状态')
    blocked = sorted(set(state['closed']) ^ {edge_id})
    changes = _changes(run,edge_id,closed,blocked)
    details = []
    orders = {o['id']:o for o in run.orders}
    for old,plan in changes:
        delta = dict(drone_id=plan['drone_id'],delta_m=round(plan['distance_m']-old['distance_m'],1),
                     delta_seconds=round(plan['return_at']-old['return_at'],1))
        details.append(delta)
        old.update(plan)
        run._event('REROUTED',f"{plan['drone_id']} 已重算剩余航程，预计返站变化 {delta['delta_seconds']:+.1f} 秒",
                   plan['id'],edge_id=edge_id,**delta)
        for stop in trips.parcels(plan):
            if stop['delivered_at']<=run.elapsed:
                continue
            order = orders[stop['id']]
            message = f"{plan['drone_id']} 航网改线，预计 {stop['delivered_at']/60:.1f} 分送达"
            if stop['delivered_at']>stop['deadline_at']:
                message += '，预计超时'
                run._event('DEADLINE_RISK',message,stop['id'])
            order.update(explanation=message,dispatch_explanation=message)
            for offer in order['candidates']:
                if offer['drone_id']==plan['drone_id']:
                    offer.update(distance_m=plan['distance_m'],delivered_at=stop['delivered_at'])
    state['commands'][request_id] = command
    state['closed'] = blocked
    state['revision'] += 1
    state['reroutes'] += len(changes)
    state['last_change'] = dict(edge_id=edge_id,closed=closed,at=run.elapsed,changes=details)
    run.revision += 1
    action = '封闭' if closed else '恢复'
    run._event('AIRWAY_CHANGED',f"{action} {edge_id}，重规划 {len(changes)} 趟",
               airway_change=deepcopy(state['last_change']))
    run.rolling['dirty'] = True
    run.recording.capture(run)
