"""Read-only incident diagnosis and human-reviewed dispatch actions."""
import json

from .batch import batch_plan
from .dispatching import Planner, assign, attach_forecasts, selection, sync_alerts
from .store import digest, log
from .views import SEVERITY, describe_issue, incident_select
from .workflow import STAGES, SUPPORT_KINDS, require

PAGE=6
# Show the observed blocker, but keep the highest urgency among all related timers.
PRIORITY=('offline','equipment','reserve','position','capacity','fleet','queue_time','load',
          'eta_delay','accept','handover','pickup')
RECHECK_MINUTES={'紧急':2,'重要':5,'一般':10,'提示':10}


def groups(db,stamp):
    grouped={}
    support=0
    for row in db.execute(incident_select()+' FROM incidents WHERE closed IS NULL ORDER BY id'):
        if row['kind'] in SUPPORT_KINDS:
            support+=1
            continue
        item=describe_issue(row)
        key=('order',item['order_id']) if item['order_id'] else ('device',item['device'])
        grouped.setdefault(key,[]).append(item)
    followups=dict(db.execute("""SELECT r.subject,r.at FROM advisor_reviews r
        JOIN incidents i ON i.id=r.subject WHERE i.closed IS NULL AND r.action='follow'
        AND r.decision='approve' AND r.id=(SELECT max(id) FROM advisor_reviews WHERE subject=r.subject)"""))
    cases=[]
    for issues in grouped.values():
        primary=min(issues,key=lambda i:(i['status']=='等待分配',PRIORITY.index(i['kind'])))
        severity=min((i['severity'] for i in issues),key=SEVERITY.index)
        last=followups.get(issues[0]['id'])
        check=last+RECHECK_MINUTES[severity]*60 if last is not None else None
        title=primary['label'] if primary['status']!='等待分配' else '资源恢复，等待分配'
        cases.append(dict(id=issues[0]['id'],order_id=primary['order_id'],device=next(
            (i['device'] for i in issues if i['device']),None),opened=min(i['opened'] for i in issues),
            title=title,severity=severity,count=len(issues),issues=issues,primary=primary,
            check_at=check,overdue=check is not None and stamp>=check))
    cases.sort(key=lambda c:(SEVERITY.index(c['severity']),not c['overdue'],c['opened'],c['id']))
    return cases,support


def summarize(case):
    return {k:v for k,v in case.items() if k not in ('issues','primary')}


def analysis(db,case,planner):
    """Only propose a binding for an eligible, unheld order before pickup."""
    oid=case['order_id']
    order=db.execute('SELECT * FROM orders WHERE id=?',(oid,)).fetchone() if oid else None
    stage=order['stage'] if order else None
    device=order['device'] if order else case['device']
    original=planner.fleet.get(device)
    kinds={i['kind'] for i in case['issues']}
    primary=case['primary']
    evidence=[]
    if order:
        station=planner.stations[order['station']]
        evidence.append(['订单阶段',STAGES[stage]+(' · 人工接管' if order['manual_hold'] else '')])
        evidence.append([order['station'],f"取餐位已占 {station['load']} / {station['capacity']}"])
    if original:
        if 'combined_g' in original:
            evidence.append(['同趟合送','、'.join(original['order_ids'])+' · '+
                             (f"共 {original['combined_g']} 克" if original['combined_g'] else '总重待核对')])
        state='在线' if original['online'] else ('主动下线' if original['manually_offline'] else
              '心跳已过期' if original['heartbeat'] else '尚未上报心跳')
        if original['blocked']:
            state+=' · '+original['blocked']
        evidence.append([device,state])
        if original['telemetry_fresh']:
            evidence.append(['上报电量',str(original['battery'])+'%'])
        if original.get('charge_station'):
            evidence.append(['充电预约',original['charge_station']+' · 保留预约'])
    due=estimate=None
    if stage in ('assigned','transit') and kinds.intersection(('reserve','eta_delay')):
        trip=dict(order)
        attach_forecasts(db,[trip],'dispatch',planner.stamp,planner)
        if 'eta_delay' in kinds:
            due=planner.settings.get(oid,{}).get('due')
            estimate=trip['eta']['at']
            if not estimate:
                evidence.append(['当前预计到站','位置或设备状态待更新'])
        if 'reserve' in kinds:
            budget=trip.get('flight',{}).get('energy')
            margin=f"{budget['arrival_pct']}% · 预留 {budget['reserve']}%" if budget else '数据待更新，保留原预警'
            evidence.append(['原设备预计到站余电',margin])
    cause=case['title']
    if primary['kind']=='offline':
        cause=f"{device} 离线"+('，无法按原计划接货' if stage=='assigned' else '')
    elif primary['kind']=='capacity' and primary['status']!='等待分配':
        cause=order['station']+'没有空余取餐位'
    elif primary['kind']=='equipment':
        cause=original['blocked'] or '原设备载荷不足'
    action='follow'
    advice=primary['advice']
    rationale='受理后将持续跟踪原异常，触发条件解除后自动关闭。'
    if original and original.get('charge_station'):
        advice='联系配送方核实充电进度并恢复状态上报。保留现有充电预约。'
    choices=[]
    proposal=None
    if stage in ('transit','arrived','ready'):
        if stage=='transit':
            advice='已接货，保持原设备绑定。联系配送方核实位置、电量和到站进度。'
            rationale='接货后不能直接交给其他设备，需由原配送方确认实际情况。'
        elif stage=='arrived':
            advice='已到站，联系站点和配送方核对交接记录，保持原设备绑定。'
    elif stage in ('assigned','queued'):
        plan=planner.compare(order)
        weight=plan['weight_g']
        if weight:
            evidence.append(['餐品重量',str(weight)+' 克'])
        options=plan['devices']
        if order['manual_hold']:
            advice='订单已人工接管。请由接管人核对情况，助手不会修改绑定。'
        elif planner.policy['mode']!='recommend':
            advice=('手动模式下请在任务调度中核实并选择设备。' if planner.policy['mode']=='manual'
                    else '全自动模式下由原派单流程处理设备分配。请核实剩余限制条件。')
        elif stage=='assigned' and not kinds.intersection(('offline','equipment','reserve')):
            advice='联系配送方核实接货和预计到站时间。仅凭超时不改派。'
        else:
            target=plan['recommended']
            if stage=='queued' and target:
                # Respect other orders' priorities and scarce payloads in this round.
                _,pairs=batch_plan(db,planner,planner.stamp)
                target=next((d['id'] for job,d in pairs if job['id']==oid),None)
                if not target:
                    advice='本轮可用运力或取餐位优先分给其他订单，请在协同调度中核对队列。'
            if target:
                proposal=next(d for d in options if d['id']==target)
                action='reassign' if device else 'assign'
                advice=('接货前改派至 ' if device else '按协同匹配结果分配至 ')+target
                if original and 'combined_g' in original:
                    advice+='，另一单保留原设备，需单独复核'
                rationale=(f"载荷上限 {proposal['max_payload_g']} 克，可承接 {weight} 克餐品。"+
                           ('在合格替补中综合评分最高，沿用原取餐位。' if device else
                            '综合全队列载荷和站位优先保证可派单量，本次仅分配这笔订单。'))
            elif not plan['recommended']:
                reasons=list(dict.fromkeys(d['reason'] for d in options if d['id']!=device))
                advice='暂无可用候选。'+('、'.join(reasons[:2]) or '请核对机队状态。')
                if stage=='queued' and station['load']>=station['capacity']:
                    advice='联系站点核实待取餐品，取餐核验释放站位后再匹配。'
                    rationale='当前取餐位已全部占用，增加设备也无法解除站位限制。'
        if proposal:
            options=[proposal]+[d for d in options if d['id']!=proposal['id']]
        choices=[dict(id=d['id'],score=d['score'],battery=d['battery'],reason=d['reason'],
                      fresh=planner.fleet[d['id']]['telemetry_fresh']) for d in options[:3]]
    return dict(summarize(case),issues=case['issues'],device=device,stage=stage,
                version=order['version'] if order else None,hold=bool(order and order['manual_hold']),
                store=order['store'] if order else None,station=order['station'] if order else None,
                cause=cause,evidence=evidence,action=action,advice=advice,choices=choices,rationale=rationale,
                interval=RECHECK_MINUTES[case['severity']],since=order['changed'] if order else None,
                heartbeat=original['heartbeat'] if original else None,due=due,estimate=estimate,
                target=proposal['id'] if proposal else None,seconds=proposal['seconds'] if proposal else None,
                arrival=proposal['energy']['arrival_pct'] if proposal else None)


def fingerprint(data):
    return digest(json.dumps(data,sort_keys=True,ensure_ascii=False))


def advisor(db,actor,stamp,page=1,focus=0,*,example=False):
    cases,support=groups(db,stamp)
    count=len(cases)
    page=min(page,max(1,(count+PAGE-1)//PAGE))
    index=(next((n for n,c in enumerate(cases) if any(i['id']==focus for i in c['issues'])),None)
           if focus else (page-1)*PAGE)
    selected=None
    if count and index is not None:
        page=index//PAGE+1
        planner=Planner(db,stamp,example=example)
        selected=analysis(db,cases[index],planner)
        if example:
            selected.update(last=None,token=None)
        else:
            prepare_review(db,actor,planner,selected)
    return dict(scenario='peak' if example else 'live',total=count,signals=sum(c['count'] for c in cases),support=support,
                overdue=sum(c['overdue'] for c in cases),selected=selected,focus_missing=index is None,
                page=page,page_size=PAGE,
                cases=[summarize(c) for c in cases[(page-1)*PAGE:page*PAGE]])


def prepare_review(db,actor,planner,case):
    last=db.execute("""SELECT id,actor,at,decision,reason,snapshot FROM advisor_reviews
        WHERE subject=? ORDER BY id DESC LIMIT 1""",(case['id'],)).fetchone()
    case['last']=None
    if last:
        case['last']={k:last[k] for k in ('actor','at','decision','reason')}
    # Include note changes, even if the same owner edits a case without changing its status.
    revision=[db.execute('SELECT max(id) FROM events WHERE issue=?',(s['id'],)).fetchone()[0]
              for s in case['issues']]
    case['token']=(fingerprint([actor['name'],planner.policy,case,revision])
                   if actor['role']=='dispatch' else None)
    if last and last['decision']=='approve' and case['action']=='follow' and not case['overdue']:
        prior=json.loads(last['snapshot'])
        if ([s['id'] for s in prior['issues']]==[s['id'] for s in case['issues']]
                and prior['severity']==case['severity'] and prior['cause']==case['cause']
                and prior['action']==case['action']):
            case['token']=None


def receipt(row):
    return {k:row[k] for k in ('id','decision','action','target')}


def review(db,actor,body,stamp):
    reason=body.reason.strip()
    require(reason,'请填写核实情况或驳回原因',422)
    saved=db.execute('SELECT * FROM advisor_reviews WHERE token=?',(body.token,)).fetchone()
    if saved:
        require((saved['subject'],saved['actor'],saved['decision'],saved['reason'])==
                (body.issue,actor['name'],body.decision,reason),'该方案已有不同的审批记录，请查看处置复盘')
        return receipt(saved)
    # Caller holds BEGIN IMMEDIATE. Recheck the entire case in the same transaction.
    sync_alerts(db)
    case=advisor(db,actor,stamp,focus=body.issue)['selected']
    require(case and case['id']==body.issue and case['token']==body.token,
            '异常或建议已变化，请返回决策助手重新核对')
    return apply_review(db,actor['name'],case,body.decision,reason,stamp,Planner(db,stamp))


def apply_review(db,name,case,decision,reason,stamp,planner):
    oid=case['order_id']
    approved=decision=='approve'
    token=case['token']
    snapshot={k:v for k,v in case.items() if k not in ('token','last')}
    # A review is one order event. Each related incident links to the same audit record.
    key=log(db,name,'批准处置' if approved else '驳回建议',case['advice']+' · '+reason,oid,case['id'])
    db.execute("""INSERT INTO advisor_reviews(id,token,actor,at,subject,order_id,decision,reason,cause,
        action,source,target,seconds,snapshot) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (key,token,name,stamp,case['id'],oid,decision,reason,case['cause'],case['action'],case['device'],
         case['target'],case['seconds'],json.dumps(snapshot,ensure_ascii=False)))
    for signal in case['issues']:
        db.execute('INSERT INTO advisor_signals VALUES(?,?)',(key,signal['id']))
        if approved:
            db.execute("""UPDATE incidents SET owner=?,status=CASE WHEN status='待处理'
                THEN '处理中' ELSE status END WHERE id=? AND closed IS NULL""",(name,signal['id']))
    if approved and case['target']:
        order=db.execute('SELECT * FROM orders WHERE id=?',(oid,)).fetchone()
        require(planner.policy['mode']=='recommend' and order['stage'] in ('queued','assigned')
                and not order['manual_hold'] and order['version']==case['version'],'订单或模式已变更')
        item=selection(planner.compare(order),case['target'])
        require(item['score'] is not None,'设备不再符合推荐条件')
        event=assign(db,order,item,name,'决策助手审批',stamp)
        db.execute('UPDATE advisor_reviews SET binding_event=? WHERE id=?',(event,key))
        sync_alerts(db,name)
    return receipt(db.execute('SELECT * FROM advisor_reviews WHERE id=?',(key,)).fetchone())


def review_report(db,stamp,page):
    """Track only the original incidents and the original assignment, even after A → B → A."""
    period=(stamp-7*86400,stamp)
    outcomes="""WITH cases AS (
        SELECT r.id,r.decision,r.action,r.at,r.seconds,count(*) signals,
          CASE WHEN count(i.closed)=count(*) THEN max(i.closed) END resolved_at,
          EXISTS(SELECT 1 FROM events e WHERE e.order_id=r.order_id
            AND e.id>r.binding_event AND e.action='重新分配') diverted,
          (SELECT min(e.at) FROM events e INDEXED BY events_order WHERE e.order_id=r.order_id
            AND e.id>r.binding_event AND e.action='配送到站') arrival_at
        FROM advisor_reviews r JOIN advisor_signals s ON s.review=r.id
        JOIN incidents i ON i.id=s.issue WHERE r.at BETWEEN ? AND ? GROUP BY r.id),
        result AS (SELECT *,CASE WHEN diverted=0 AND arrival_at>=at THEN arrival_at-at END actual FROM cases) """
    summary=dict(db.execute(outcomes+"""SELECT count(*) total,
        count(*) FILTER (WHERE decision='approve') approved,
        count(resolved_at) FILTER (WHERE decision='approve') resolved,
        count(*) FILTER (WHERE decision='approve' AND action!='follow') assigned,
        count(actual) arrived, count(*) FILTER (WHERE actual<=seconds+60) on_time
        FROM result""",period).fetchone())
    page=min(page,max(1,(summary['total']+PAGE-1)//PAGE))
    rows=db.execute(outcomes+"""SELECT result.*,r.source,r.target,r.actor,r.order_id,r.cause,r.reason,r.snapshot
        FROM result JOIN advisor_reviews r ON r.id=result.id ORDER BY result.id DESC LIMIT ? OFFSET ?""",
        (*period,PAGE,(page-1)*PAGE))
    records=[]
    for row in rows:
        entry=dict(row)
        original=json.loads(entry.pop('snapshot'))
        entry.update(advice=original['advice'],evidence=original['evidence'],
                     labels=[i['label'] for i in original['issues']])
        records.append(entry)
    return dict(summary,page=page,page_size=PAGE,rows=records)
