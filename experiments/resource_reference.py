"""Research-only, deliberately simple interval reference. Never imported by runtime.

Truth fixtures are handwritten separately. PASS means declared synthetic resource
constraints only; it is not a flight or delivery feasibility result.
"""
import itertools
from algorithms.trajectory_conflicts import digest,finite

ACTIONS=('takeoff','landing','waiting','charging')
FORMAT='mozi-resource-research-v1'


def check_resources(document):
    issues=[];violations=[]
    def unknown(reason,**details):issues.append({'reason':reason,**details})
    try:fingerprint=digest(document)
    except (ValueError,TypeError):fingerprint=None;unknown('non_json_or_nonfinite_input')
    def finish():
        return {'format':'mozi-resource-reference-result-v1','status':'FAIL' if violations else 'UNVERIFIED' if issues else 'PASS',
            'scope':'DECLARED_SYNTHETIC_RESOURCE_CONSTRAINTS_ONLY','input_fingerprint':fingerprint,
            'issues':issues,'violations':violations,'release_rule':'Half-open [start,end); release before acquire at equal time',
            'claim':'Not integrated into station model, feasibility evaluator, dispatcher or replay engine.'}
    if not isinstance(document,dict):unknown('object_required');return finish()
    if document.get('format')!=FORMAT:unknown('unsupported_format');return finish()
    source=document.get('source',{})
    if not isinstance(source,dict) or source.get('kind')!='SYNTHETIC_MODEL_ASSUMPTION' or source.get('trust')!='DECLARED_FOR_TEST_ONLY' or not source.get('reference'):
        unknown('no_verified_synthetic_provenance_real_history_stays_unverified');return finish()
    window=document.get('window',{})
    if not isinstance(window,dict):unknown('missing_analysis_window');return finish()
    start=window.get('start');end=window.get('end')
    if not finite(start) or not finite(end) or not 0<=start<end:unknown('invalid_analysis_window');return finish()
    for key in ('inventory_complete','reservations_complete'):
        if document.get(key) is not True:unknown('completeness_not_asserted',field=key)
    if document.get('cross_station_rule')!='explicitly_independent':unknown('missing_cross_station_resource_relationship')
    if document.get('same_drone_rule')!='exclusive_all_occupations':unknown('missing_drone_state_mutex_rule')
    stations=document.get('stations');bookings=document.get('reservations');requirements=document.get('required_activities')
    if not isinstance(stations,list) or not 1<=len(stations)<=8 or not isinstance(bookings,list) or len(bookings)>2000 or not isinstance(requirements,list) or len(requirements)>2000:
        unknown('missing_arrays_or_research_budget_exceeded');return finish()
    pools={};claims={};station_ids=set()
    for station in stations:
        if not isinstance(station,dict) or not isinstance(station.get('id'),str) or not station['id'] or station['id'] in station_ids:
            unknown('ambiguous_station_identity');continue
        sid=station['id'];station_ids.add(sid);declared=station.get('pools')
        if not isinstance(declared,dict) or not 1<=len(declared)<=16:unknown('missing_resource_inventory',station_id=sid);continue
        for key,capacity in declared.items():
            if not isinstance(key,str) or not key or type(capacity) is not int or not 0<=capacity<=100:
                unknown('missing_or_invalid_capacity',station_id=sid,pool_id=key);continue
            pools[(sid,key)]=capacity
        declared_claims=station.get('action_claims',{})
        for action in ACTIONS:
            entries=declared_claims.get(action) if isinstance(declared_claims,dict) else None
            if not isinstance(entries,list) or not entries or len(entries)>16:
                unknown('missing_action_resource_claim',station_id=sid,action=action);continue
            parsed={}
            for entry in entries:
                if not isinstance(entry,dict) or not isinstance(entry.get('pool_id'),str) or (sid,entry.get('pool_id')) not in pools or type(entry.get('units')) is not int or entry['units']<=0 or entry['pool_id'] in parsed:
                    unknown('unknown_or_ambiguous_resource_claim',station_id=sid,action=action);continue
                parsed[entry['pool_id']]=entry['units']
            if len(parsed)==len(entries):claims[(sid,action)]=parsed
        relations=station.get('action_relationships');seen=set()
        if not isinstance(relations,list):relations=[];unknown('missing_action_relationships',station_id=sid)
        for relation in relations:
            if not isinstance(relation,dict) or relation.get('a') not in ACTIONS or relation.get('b') not in ACTIONS or relation['a']==relation['b']:
                unknown('invalid_action_relationship',station_id=sid);continue
            pair=tuple(sorted((relation['a'],relation['b'])))
            if pair in seen:unknown('duplicate_action_relationship',station_id=sid,pair=pair)
            seen.add(pair)
            shared=set(claims.get((sid,pair[0]),{})) & set(claims.get((sid,pair[1]),{}))
            ids=relation.get('shared_pool_ids')
            if not isinstance(ids,list) or any(not isinstance(v,str) for v in ids) or len(set(ids))!=len(ids):
                unknown('missing_shared_resource_identity',station_id=sid,pair=pair);continue
            mode=relation.get('mode')
            if mode not in ('independent','shared') or set(ids)!=shared or (mode=='independent' and shared) or (mode=='shared' and not shared):
                unknown('resource_relationship_disagrees_with_claims',station_id=sid,pair=pair)
        if seen!={tuple(sorted(p)) for p in itertools.combinations(ACTIONS,2)}:unknown('incomplete_relationship_matrix',station_id=sid)
    def entries(values,label):
        result={}
        for value in values:
            if not isinstance(value,dict) or any(not isinstance(value.get(k),str) or not value[k] for k in ('id','task_id','drone_id','station_id','action')):
                unknown('missing_identity',array=label);continue
            if value['id'] in result:unknown('duplicate_reservation_identity',array=label,id=value['id']);continue
            result[value['id']]=value
            if value['station_id'] not in station_ids or value['action'] not in ACTIONS:unknown('unknown_station_or_action',array=label,id=value['id'])
            if not finite(value.get('start')) or not finite(value.get('end')) or not start<=value['start']<value['end']<=end:
                unknown('missing_or_invalid_occupation_window',array=label,id=value['id'])
        return result
    expected=entries(requirements,'required_activities');actual=entries(bookings,'reservations')
    if set(expected)!=set(actual):unknown('required_activity_coverage_mismatch')
    for key in sorted(expected.keys() & actual.keys()):
        if any(expected[key].get(field)!=actual[key].get(field) for field in ('task_id','drone_id','station_id','action','start','end')):
            unknown('reservation_not_bound_to_manifest',id=key)
    # Do not turn malformed or incomplete data into apparent physical violations.
    if issues:return finish()
    ordered=[actual[k] for k in sorted(actual)]
    cuts=sorted({start,end,*[v for r in ordered for v in (r['start'],r['end'])]})
    if len(cuts)*max(1,len(ordered))*max(1,len(pools))>2_000_000:unknown('reference_work_budget_exceeded');return finish()
    for (sid,pid),capacity in sorted(pools.items()):
        for left,right in zip(cuts,cuts[1:]):
            at=left  # State after releases/acquisitions is constant on [left,right).
            active=[r for r in ordered if r['station_id']==sid and r['start']<=at<r['end'] and pid in claims[(sid,r['action'])]]
            occupied=sum(claims[(sid,r['action'])][pid] for r in active)
            if occupied>capacity:
                violations.append({'kind':'capacity','station_id':sid,'pool_id':pid,'start':left,'end':right,'occupied_units':occupied,
                    'capacity_units':capacity,'reservation_ids':[r['id'] for r in active]})
    for a,b in itertools.combinations(ordered,2):
        left,right=max(a['start'],b['start']),min(a['end'],b['end'])
        if a['drone_id']==b['drone_id'] and left<right:
            violations.append({'kind':'same_drone_mutex','drone_id':a['drone_id'],'start':left,'end':right,'reservation_ids':[a['id'],b['id']]})
    return finish()
