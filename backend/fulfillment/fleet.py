"""One wave of fleet decisions. One slot per parcel, up to two parcels per trip."""
import json
from collections import defaultdict
from itertools import combinations

from .batch import batch_plan, optimize
from .charging import LOW_POWER, energy_snapshot, enqueue, plan_charges
from .dispatching import PAIR_LOADING_SECONDS, Planner, assign, sync_alerts
from .routing import km
from .store import digest, log
from .workflow import require

EXACT_JOBS=12


def lane(planner,order):
    setting=planner.settings.get(order['id'],{})
    return order['store'],order['station'],setting.get('goal','time'),setting.get('closed','')


def combined(planner,a,b,cache):
    key=lane(planner,a)
    if key!=lane(planner,b):
        return {}
    grams=planner.weights[a['product']]+planner.weights[b['product']]
    if (*key,grams) not in cache:
        choices=planner.compare(a,grams=grams)['devices']
        cache[*key,grams]={d['id']:dict(d,seconds=d['seconds']+PAIR_LOADING_SECONDS)
                           for d in choices if d['score'] is not None}
    return cache[*key,grams]


def optimize_wave(planner,rows,objective):
    """Subset DP. With the same processed devices and covered orders, only the
    cheapest prefix matters. Station usage is a function of the covered subset."""
    by_device=defaultdict(list)
    masks=defaultdict(int)
    cache={}
    def option(jobs,mask,item):
        energy=round(item['energy']['cost_pct']*10)
        seconds=item['seconds']*len(jobs)
        score=-round(item['score']*10)
        cost=(energy,seconds,score) if objective=='economy' else (seconds,energy,score)
        by_device[item['id']].append((jobs,mask,item,cost))
    for i,(job,options) in enumerate(rows):
        masks[job['station']]|=1<<i
        for item in options:
            option((job,),1<<i,item)
    for (i,(a,_)),(j,(b,_)) in combinations(enumerate(rows),2):
        for item in combined(planner,a,b,cache).values():
            option((a,b),(1<<i)|(1<<j),item)
    free={s['id']:s['capacity']-s['load'] for s in planner.stations.values()}
    states={0:((0,0,0),[])}
    for name in sorted(by_device):
        update=states.copy()
        for used,(cost,trips) in states.items():
            for jobs,mask,item,(e,t,s) in by_device[name]:
                if used & mask:
                    continue
                taken=used|mask
                site=jobs[0]['station']
                if (taken & masks[site]).bit_count()>free[site]:
                    continue
                value=(cost[0]+e,cost[1]+t,cost[2]+s)
                if taken not in update or value<update[taken][0]:
                    update[taken]=(value,trips+[(jobs,item)])
        states=update
    def rank(mask):
        return (-mask.bit_count(),sum(i for i in range(len(rows)) if mask & (1<<i)),states[mask][0])
    return states[min(states,key=rank)][1]


def augment(planner,rows,pairs,objective):
    """For large queues keep the covered orders, fill spare payload, then reuse
    devices freed by beneficial merges. This bounded pass is a heuristic."""
    trips=[((job,),item) for job,item in pairs]
    picked={job['id'] for job,_ in pairs}
    free={s['id']:s['capacity']-s['load'] for s in planner.stations.values()}
    for job,_ in pairs:
        free[job['station']]-=1
    cache={}
    for job,_ in rows:
        if job['id'] in picked or free[job['station']]<=0:
            continue
        for i,(jobs,item) in enumerate(trips):
            if len(jobs)==1 and (choice:=combined(planner,jobs[0],job,cache).get(item['id'])):
                trips[i]=(jobs+(job,),choice)
                picked.add(job['id'])
                free[job['station']]-=1
                break
    def cost(item,n):
        return (item['energy']['cost_pct'] if objective=='economy' else n*item['seconds'])
    kept=[]
    singles=defaultdict(list)
    for jobs,item in trips:
        if len(jobs)>1:
            kept.append((jobs,item))
            continue
        job=jobs[0]
        bucket=singles[lane(planner,job)]
        for i,(other,prior) in enumerate(bucket):
            options=combined(planner,other,job,cache)
            candidates=[options[k] for k in (prior['id'],item['id']) if k in options]
            if candidates:
                choice=min(candidates,key=lambda d:cost(d,2))
                if cost(choice,2)<cost(prior,1)+cost(item,1):
                    kept.append(((other,job),choice))
                    bucket.pop(i)
                    break
        else:
            bucket.append((job,item))
    kept.extend(((job,),item) for bucket in singles.values() for job,item in bucket)
    used={item['id'] for _,item in kept}
    remaining=[(job,[d for d in opts if d['id'] not in used]) for job,opts in rows
               if job['id'] not in picked and free[job['station']]>0]
    kept.extend(((job,),item) for job,item in optimize(remaining,free))
    return kept


def summary(trips):
    served=sum(len(jobs) for jobs,_ in trips)
    duration=sum(len(jobs)*item['seconds'] for jobs,item in trips)
    return dict(served=served,runs=len(trips),seconds=round(duration/served) if served else None,
                energy=round(sum(item['energy']['cost_pct'] for _,item in trips),1))


def nearby_station(planner,device):
    # A nearby fix is evidence of proximity, not a registered home base.
    if not device['online'] or not device['telemetry_fresh']:
        return None
    distance,name=min(((km(device,p),name) for (kind,name),p in planner.points.items()
                       if kind=='station'),default=(float('inf'),None))
    return name if distance<=1 else None


def manifest(planner,jobs,item):
    store,station,goal,closed=lane(planner,jobs[0])
    return dict(device=item['id'],source=nearby_station(planner,planner.fleet[item['id']]),
                orders=[o['id'] for o in jobs],versions=[o['version'] for o in jobs],
                store=store,station=station,goal=goal,closed=closed,priority=max(o['priority'] for o in jobs),
                grams=sum(planner.weights[o['product']] for o in jobs),capacity=item['max_payload_g'],
                battery=item['battery'],arrival=item['energy']['arrival_pct'],seconds=item['seconds'],
                pickup_km=item['pickup_km'],energy=item['energy']['cost_pct'],
                pickup_seconds=item['seconds']-planner.planned(jobs[0])['seconds'])


def idle_reason(device):
    if device['order_id']:
        return '执行中'
    if device.get('charge_station'):
        return device['charge_station']+' · '+device['blocked']
    if not device['online']:
        return '离线'
    if not device['telemetry_fresh']:
        return '等待状态上报'
    if not device['charging'] and device['battery']<LOW_POWER:
        return '无合适充电站，请核实'
    return device['blocked'] or '待命'


def site_load(planner,energy,batch,data):
    sites=[]
    charging={s['id']:s for s in energy['sites']}
    for name,site in planner.stations.items():
        trips=[t for t in data['trips'] if t['station']==name]
        proposed=sum(len(t['orders']) for t in trips)
        pending=batch['waiting'][name]-proposed
        charge=charging.get(name,{})
        sites.append(dict(site,proposed=proposed,pending=pending,
                          inbound=sum(1 for t in trips if t['source'] and t['source']!=name),
                          outbound=sum(1 for t in data['trips'] if t['source']==name and t['station']!=name),
                          slots=charge.get('slots',0),used=charge.get('used',0),waiting=charge.get('waiting',0),
                          charging=sum(c['station']==name for c in data['charges'])))
    return sorted(sites,key=lambda s:(-s['pending'],s['id']))


def fleet_plan(db,actor,stamp,objective,*,example=False):
    return prepare_wave(db,actor,stamp,objective,example)[0]


def prepare_wave(db,actor,stamp,objective,example):
    planner=Planner(db,stamp,example=example)
    rows=[]
    batch,pairs=batch_plan(db,planner,stamp,candidates=rows)
    exact=len(rows)<=EXACT_JOBS
    trips=optimize_wave(planner,rows,objective) if exact else augment(planner,rows,pairs,objective)
    baseline=summary([((job,),item) for job,item in pairs])
    data=dict(summary(trips),scenario='peak' if example else 'live',baseline=baseline,objective=objective,
              exact=exact,total=batch['total'],held=batch['held'],trips=[manifest(planner,*t) for t in trips])
    data['transfers']=sum(1 for t in data['trips'] if t['source'] and t['source']!=t['station'])
    energy=energy_snapshot(db,stamp)
    data['charges']=plan_charges(energy,planner,{item['id'] for _,item in trips})
    used={t['device'] for t in data['trips']+data['charges']}
    data['idle']=[dict(device=d['id'],reason=idle_reason(d)) for d in planner.devices if d['id'] not in used]
    data['sites']=site_load(planner,energy,batch,data)
    data['demo']=planner.demo
    writable=not example and actor['role']=='dispatch' and planner.policy['mode']=='recommend'
    # Durations count down on every poll. Bind to the queue revision and actual
    # assignments rather than expiring a proposal merely because a second passed.
    choices=[(c['device'],c['station'],c['battery'],c['travel']) for c in data['charges']]
    snapshot=[actor['name'],planner.policy,planner.stations,energy['version'],dict(data,charges=choices)]
    data['token']=digest(json.dumps(snapshot,sort_keys=True)) if writable and (trips or choices) else None
    return data,trips


def apply_wave(db,actor,body,stamp):
    """The caller holds the same write transaction across validation and every binding."""
    name=actor['name']
    prior=db.execute('SELECT * FROM fleet_receipts WHERE token=?',(body.token,)).fetchone()
    if prior:
        require((prior['actor'],prior['objective'])==(name,body.objective),'请核实原方案的操作人与目标')
        return {key:prior[key] for key in ('id','served','runs','charges')}
    plan,trips=prepare_wave(db,actor,stamp,body.objective,False)
    require(plan['token'] and plan['token']==body.token,'全局方案已变化，请重新核对设备、订单与站位')
    label='节能优先' if body.objective=='economy' else '时效优先'
    charges=len(plan['charges'])
    key=log(db,name,'全局调度',f"{label} · {plan['served']} 单 · {plan['runs']} 趟 · 预约充电 {charges} 台")
    for (jobs,item),trip in zip(trips,plan['trips']):
        support=(f"{trip['source']}附近跨站支援 · " if trip['source'] and trip['source']!=trip['station'] else '')
        for order in jobs:
            assign(db,order,item,name,f"全局方案 #{key} · {support}"+('两单合送' if len(jobs)==2 else '单送'),stamp)
    for c in plan['charges']:
        enqueue(db,name,c['device'],c['station'],stamp)
    sync_alerts(db,name)
    db.execute('INSERT INTO fleet_receipts VALUES(?,?,?,?,?,?,?)',
               (key,body.token,name,body.objective,plan['served'],plan['runs'],charges))
    return dict(id=key,served=plan['served'],runs=plan['runs'],charges=charges)
