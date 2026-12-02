"""Versioned synthetic vertical replay. Not DeliveryRun or public P3 input.

Primary geometry is bound Task35 evidence; explicitly unchanged successors use
the new protocol's ENU chord model. Distance-component battery accounting is
never a certificate for missing climb/descent energy.
"""
import bisect
import copy
from dataclasses import asdict
from fractions import Fraction
import math
import time

from algorithms import vertical_separation as vertical
from algorithms import preflight_speed as source
from algorithms.trajectory_conflicts import Sample,digest,finite,to_enu,ecef
from algorithms.predeparture_delay import _comparison
from backend import fixed_plan_replay as p0
from backend import fixed_plan_replay_p1 as p1
from backend import fixed_plan_replay_p2 as p2

VERSION='vertical-fixed-plan-replay-v1'
FORMAT='mozi-vertical-fixed-plan-v1'
CANDIDATE_FORMAT='mozi-vertical-fixed-plan-candidate-v1'
VALIDATION_FORMAT='mozi-vertical-fixed-plan-validation-v1'
SEMANTICS={**p0.SEMANTICS,'flight':'TASK35_PRIMARY_AND_EXPLICIT_UNCHANGED_SUCCESSOR_ENU_CHORDS'}
PROFILE={'formats':(VERSION,FORMAT,VALIDATION_FORMAT),'min_drones':2,'max_drones':20,
         'semantics':SEMANTICS,'geometry_source':'VERSIONED_VERTICAL_SOURCE_EVIDENCE'}
RESOURCE_RULES={'takeoff_release':'FIRST_AIRBORNE_MOTION_BEFORE_FLIGHT_CLIMB',
    'landing_acquire':'STATION_ARRIVAL_AFTER_FLIGHT_DESCENT',
    'airborne_vertical_pool':'NO_GROUND_POOL_CLAIM_AIRSPACE_SCREENED_SEPARATELY',
    'turnaround':'WAITING_POOL','charging':'LOCKED_ORIGINAL_WINDOWS'}
SCOPE='SYNTHETIC_VERTICAL_FIXED_PLAN_MODEL_ONLY_NOT_REAL_FEASIBILITY_OR_FLIGHT_SAFETY'
require=p0._require
F=lambda x:Fraction(str(x))


def candidate_fingerprint(c):return digest({k:v for k,v in c.items() if k!='payload_fingerprint'})


def validation_witness(p,r):
    return {'format':VALIDATION_FORMAT,'execution_version':VERSION,'candidate_id':'ORIGINAL_VALIDATION_WITNESS',
        'wait_anchor':'TASK_START_BEFORE_PICKUP_SERVICE','timing_policy':p1.POLICY,
        'wait_seconds_by_task':{t['id']:0 for t in p['tasks']},
        'charge_windows_by_task':{t['id']:copy.deepcopy(t['charge']) for t in p['tasks']},
        'change_reasons_by_task':{t['id']:'UNCHANGED SOURCE VALIDATION' for t in p['tasks']},
        'parent_plan_fingerprint':digest(p),'assignment_fingerprint':p['assignment_fingerprint'],
        'trajectory_fingerprint':p['trajectory_fingerprint'],'resource_model_fingerprint':digest(r)}


def _geo(xyz,cfg):
    """ENU chord -> WGS84, with a checked inverse; raw knots are returned exact."""
    e,n,u=xyz;a,b=math.radians(cfg.origin_lon),math.radians(cfg.origin_lat)
    ox,oy,oz=ecef(cfg.origin_lon,cfg.origin_lat,cfg.origin_height_m)
    x=ox-math.sin(a)*e-math.sin(b)*math.cos(a)*n+math.cos(b)*math.cos(a)*u
    y=oy+math.cos(a)*e-math.sin(b)*math.sin(a)*n+math.cos(b)*math.sin(a)*u
    z=oz+math.cos(b)*n+math.sin(b)*u
    radius=math.hypot(x,y);lat=math.atan2(z,radius*(1-6.6943799901413165e-3))
    require(radius>1,'COORDINATE_MODEL_UNSUPPORTED','No polar inverse in this bounded research model')
    for _ in range(15):
        normal=6378137/math.sqrt(1-6.6943799901413165e-3*math.sin(lat)**2)
        h=radius/math.cos(lat)-normal
        lat=math.atan2(z,radius*(1-6.6943799901413165e-3*normal/(normal+h)))
    pos=(math.degrees(math.atan2(y,x)),math.degrees(lat),radius/math.cos(lat)-6378137/math.sqrt(1-6.6943799901413165e-3*math.sin(lat)**2))
    require(math.dist(to_enu(pos,cfg),xyz)<1e-5,'COORDINATE_ROUNDTRIP','ENU inverse failed 10 micrometer numerical guard')
    return pos


def _validate_candidate(c,p,r,bundle,tasks):
    keys={'format','execution_version','candidate_id','parent_plan_fingerprint','assignment_fingerprint',
          'trajectory_fingerprint','resource_model_fingerprint','source_input_fingerprint','source_result_fingerprint',
          'task_sources','resource_semantics','payload_fingerprint'}
    require(isinstance(c,dict) and set(c)==keys and c['format']==CANDIDATE_FORMAT and c['execution_version']==VERSION,
            'MODEL_UNSUPPORTED','Explicit vertical execution candidate protocol required')
    require(set(bundle)=={'input','result','provenance'} and c['payload_fingerprint']==candidate_fingerprint(c) and
        c['parent_plan_fingerprint']==digest(p) and c['assignment_fingerprint']==p['assignment_fingerprint'] and
        c['trajectory_fingerprint']==p['trajectory_fingerprint'] and c['resource_model_fingerprint']==digest(r) and
        c['source_input_fingerprint']==digest(bundle['input']) and c['source_result_fingerprint']==digest(bundle['result']),
        'VERTICAL_BINDING_MISMATCH','Plan, fixed assignment, motion, resources or Task35 input/output differs')
    policy=c['resource_semantics']
    require(isinstance(policy,dict) and set(policy)=={'source_kind','reference','rules'} and
        policy['source_kind']=='SYNTHETIC_MODEL_ASSUMPTION' and isinstance(policy['reference'],str) and policy['reference'] and
        policy['rules']==RESOURCE_RULES,'RESOURCE_SEMANTICS_UNVERIFIED','Explicit ground/airborne vertical resource boundary required')
    require(isinstance(c['task_sources'],dict) and set(c['task_sources'])==set(tasks),
            'INCOMPLETE_TASK_CHAIN','Every task must name its source; no hidden successor omission')
    for tid,spec in c['task_sources'].items():
        require(isinstance(spec,dict) and set(spec)=={'kind','drone_id'} and spec['drone_id']==tasks[tid]['drone_id'] and
            spec['kind'] in ('TASK35_PRIMARY','UNCHANGED_FIXED_SUCCESSOR'),
            'TASK_OWNERSHIP','Only bound primary source or explicitly unchanged successor')


def _source_check(p,c,bundle,config,tasks,deadline,measurements):
    inp=bundle['input'];require(set(inp)=={'plan','candidate','detector_config','wall_seconds'} and inp['wall_seconds']==30,
        'SOURCE_PROTOCOL','Exact Task35 trajectory input required')
    require(inp['detector_config']==p['detector_config'],'DETECTOR_CONFIG_MISMATCH','Same fixed detection configuration required')
    sp=source.canonical(inp['plan']);start,end,issues=source._validate(sp,config)
    require(not issues,'SOURCE_CONTINUITY_UNVERIFIED','No execution across source gaps, faults or breaks')
    model=vertical._validate_candidate(inp['candidate'],sp,config)
    require(sp['seed']==p['seed'] and end<=p['window']['end'],'SOURCE_SCENARIO_MISMATCH','Seed/window mismatch')
    ms={m['task_id']:m for m in sp['missions']}
    require({tid for tid,v in c['task_sources'].items() if v['kind']=='TASK35_PRIMARY'}==set(ms),
            'SOURCE_TASK_MANIFEST','Complete Task35 primary manifest must match execution sources')
    by_order={o['id']:o for o in p['orders']}
    for tid,t in tasks.items():
        if tid not in ms:
            require(t['predecessor_id'] is not None,'SOURCE_TASK_MANIFEST','Unbound primary tasks cannot be executed')
            continue
        m=ms[tid];nodes={n['id']:n for n in m['nodes']};marks={k:nodes[v]['time'] for k,v in m['milestones'].items()}
        home=nodes[m['milestones']['start']]['position'];drop=nodes[m['milestones']['dropoff_arrival']]['position']
        require(t['predecessor_id'] is None and t['drone_id']==m['drone_id'] and t['order_id']==m['order_id'] and
            t['attempt_id']==m['attempt_id'] and t['home_position']==home and t['dropoff_position']==drop and
            by_order[t['order_id']]['release_at']==m['release_at'] and by_order[t['order_id']]['deadline_at']==m['deadline_at'],
            'SOURCE_TASK_BINDING','Raw coordinates, fixed ownership, release or deadline differs')
        air=marks['airborne'];expected=[0,marks['dropoff_arrival']-air,marks['delivered_at']-air,marks['station_arrival']-air]
        require(t['task_start']==marks['pickup_start'] and t['takeoff_seconds']==air-marks['pickup_complete'] and
            t['landing_seconds']==marks['landing_complete']-marks['station_arrival'] and
            t['turnaround_seconds']==marks['ready_at']-marks['landing_complete'] and
            all(p0._near(k['offset_seconds'],e) for k,e in zip(t['motion_knots'],expected)),
            'SOURCE_TIME_BINDING','Original action/motion durations must agree before any vertical transform')
        for dep in m['dependent_tasks']:
            require(dep['task_id'] in tasks and dep['task_id'] in t['successors'] and
                dep['fixed_start_at'] is not None and dep['fixed_start_at']==tasks[dep['task_id']]['task_start'],
                'SOURCE_DEPENDENCY_UNVERIFIED','Known source successor must match full fixed chain')
    require(time.perf_counter()<deadline,'WALL_BUDGET','Source validation exceeded original budget','ABORTED')
    began=time.perf_counter();recomputed=vertical.study(sp,config,inp['candidate'],measurements=measurements)
    require(digest(recomputed)==digest(bundle['result']),'SOURCE_RESULT_MISMATCH','Task35 analysis does not reproduce from frozen input')
    require(time.perf_counter()<deadline,'WALL_BUDGET','Source reproduction exceeded original budget','ABORTED')
    require(recomputed['candidate'] is not None,'SOURCE_CONTINUITY_UNVERIFIED','No complete bound candidate geometry')
    return sp,ms,model,recomputed,time.perf_counter()-began


class VerticalMotion:
    """Clock and nodes from validated evidence; battery returns known component."""
    def __init__(self,p,tasks,drones,sp,missions,model,config,vertical_result,apply):
        self.tasks=tasks;self.config=config;self.lines={};self.evidence={};self.ms={};self.rows={};self.progress={};self.times={}
        self.unknown_energy=set();self.drones=drones;model_points=0
        for tid,t in sorted(tasks.items()):
            if tid in missions:
                m=missions[tid]
                line=copy.deepcopy(vertical_result['candidate']['timelines'][m['drone_id']]) if apply else vertical._build(m,{'flight_sections':[]},model,config,sp['window']['end'])
                original_ready=line['milestones']['ready_at']['candidate_time']
                rows=[v for v in line['points'] if v['time']<=original_ready]
                require(model_points+len(rows)<=p0.LIMITS['max_output_points'],'POINT_LIMIT','Full motion construction exceeds unchanged10000-point budget','ABORTED')
                edges=[v for v in line['phase_segments'] if v['end']<=original_ready]
                mk={k:v['candidate_time'] for k,v in line['milestones'].items()}
                ms={'task_start':mk['pickup_start'],'pickup_complete':mk['pickup_complete'],'takeoff_start':mk['pickup_complete'],
                    'first_airborne_motion':mk['airborne'],'dropoff_arrival':mk['dropoff_arrival'],'delivered_at':mk['delivered_at'],
                    'station_arrival':mk['station_arrival'],'landing_complete':mk['landing_complete'],
                    'turnaround_complete':mk['ready_at'],'ready_at':mk['ready_at']}
                if any(e['kind'] in ('CLIMB','DESCENT') for e in edges):self.unknown_energy.add(t['drone_id'])
            else:
                air=F(t['task_start'])+F(p1.SERVICE_SECONDS)+F(t['takeoff_seconds'])
                knots=t['motion_knots'];counts=[math.ceil((b['offset_seconds']-a['offset_seconds'])/(config.max_gap_s/2)) for a,b in zip(knots,knots[1:])]
                require(model_points+1+sum(counts)<=p0.LIMITS['max_output_points'],'POINT_LIMIT','Reject excessive derived nodes before allocating a large model','ABORTED')
                rows=[{'id':f'{tid}:K0','time':float(air),'position':copy.deepcopy(knots[0]['position']),'source_node_id':f'{tid}:K0'}]
                for index,(a,b,count) in enumerate(zip(knots,knots[1:],counts),1):
                    dt=F(b['offset_seconds'])-F(a['offset_seconds'])
                    for j in range(1,count+1):
                        at=air+F(a['offset_seconds'])+dt*j/count;last=j==count
                        pos=copy.deepcopy(b['position']) if last or a['position']==b['position'] else list(_geo(tuple(x+(y-x)*j/count for x,y in zip(to_enu(a['position'],config),to_enu(b['position'],config))),config))
                        rows.append({'id':f'{tid}:K{index}' if last else f'{tid}:derived:{index}:{j}',
                            'time':float(at),'position':pos,'source_node_id':f'{tid}:K{index}' if last else None})
                edges=[{'kind':'DELIVERY_SERVICE' if a['position']==b['position'] else 'HORIZONTAL',
                    'start':a['time'],'end':b['time'],'start_position':a['position'],'end_position':b['position'],
                    'from_id':a['id'],'to_id':b['id'],'transition_id':None} for a,b in zip(rows,rows[1:])]
                drop=air+F(t['motion_knots'][1]['offset_seconds']);ret=air+F(t['motion_knots'][-1]['offset_seconds'])
                landed=ret+F(t['landing_seconds']);ready=landed+F(t['turnaround_seconds'])
                ms={'task_start':t['task_start'],'pickup_complete':float(air-F(t['takeoff_seconds'])),
                    'takeoff_start':float(air-F(t['takeoff_seconds'])),'first_airborne_motion':float(air),
                    'dropoff_arrival':float(drop),'delivered_at':float(drop+F(p1.SERVICE_SECONDS)),
                    'station_arrival':float(ret),'landing_complete':float(landed),'turnaround_complete':float(ready),'ready_at':float(ready)}
                line={'points':rows,'phase_segments':edges,'node_mapping':[{'node_id':x['id'],
                    'original_time':x['time'],'candidate_time':x['time'],'original_position':x['position'],'candidate_position':x['position']} for x in rows if x['source_node_id']]}
            model_points+=len(rows)
            self.lines[tid]=line;self.ms[tid]=ms;self.rows[tid]=rows;self.times[tid]=[x['time'] for x in rows]
            progress=[0.0]
            for e in edges:progress.append(progress[-1]+((e['end']-e['start'])*drones[t['drone_id']]['speed_mps'] if e['kind'] in ('HORIZONTAL','LAYER_CRUISE') else 0))
            self.progress[tid]=progress
            self.evidence[tid]={'source_kind':'TASK35_PRIMARY' if tid in missions else 'UNCHANGED_FIXED_SUCCESSOR',
                'drone_id':t['drone_id'],'nodes':rows,'phase_segments':edges,'node_mapping':line['node_mapping'],
                'height_certificate':vertical._height_certificate(line,model,config),
                'energy_rule':'KNOWN_DISTANCE_COMPONENT_ONLY; VERTICAL_ADDITIONAL_ENERGY_NULL'}

    def compile(self,p,tasks,waits,charges):
        require(all(v==0 for v in waits.values()),'WAIT_FORBIDDEN','This adapter has no start-delay authority')
        ms=copy.deepcopy(self.ms);actions=[];end=p['window']['end']
        for did,chain in sorted(p['task_order'].items()):
            for i,tid in enumerate(chain):
                m=ms[tid];charge=charges[tid];prior=ms[chain[i-1]] if i else None
                physical_ready=prior['turnaround_complete'] if prior else 0
                require(m['turnaround_complete']<=end,'TIME_LIMIT','Full landing/turnaround beyond window','ABORTED')
                require(m['task_start']>=physical_ready,'DEPENDENCY_NOT_READY',f'{tid} fixed start precedes actual turnaround {physical_ready}','FAILED')
                if charge:
                    require(charge['start']>=physical_ready and charge['start']+charge['seconds']<=m['task_start'],
                        'CHARGING_DEPENDENCY_NOT_READY','Original charge no longer fits; no automatic rebooking','FAILED')
                if prior:prior['ready_at']=charge['start']+charge['seconds'] if charge else physical_ready
        def add(tid,suffix,kind,a,b):
            require(a<=b,'DEPENDENCY_NOT_READY','Negative declared occupation','FAILED')
            if a==b:return
            t=tasks[tid];actions.append({'id':tid+':'+suffix,'task_id':tid,'drone_id':t['drone_id'],
                'station_id':t['station_id'],'action':kind,'start':a,'end':b})
        for did,chain in sorted(p['task_order'].items()):
            for i,tid in enumerate(chain):
                m=ms[tid];charge=charges[tid];cursor=0
                if i==0:
                    if charge:add(tid,'initial-wait','waiting',0,charge['start']);cursor=charge['start']+charge['seconds']
                    add(tid,'preflight-wait','waiting',cursor,m['takeoff_start'])
                elif charge:add(tid,'preflight-wait','waiting',charge['start']+charge['seconds'],m['takeoff_start'])
                if charge:add(tid,'charge','charging',charge['start'],charge['start']+charge['seconds'])
                add(tid,'takeoff','takeoff',m['takeoff_start'],m['first_airborne_motion'])
                add(tid,'landing','landing',m['station_arrival'],m['landing_complete'])
                nxt=chain[i+1] if i+1<len(chain) else None
                until=(charges[nxt]['start'] if charges[nxt] else ms[nxt]['takeoff_start']) if nxt else end
                add(tid,'postflight-wait','waiting',m['landing_complete'],until)
        return actions,ms

    def motion(self,t,m,at,drone):
        tid=t['id'];rows=self.rows[tid];i=bisect.bisect_right(self.times[tid],at)-1
        if i<0:return tuple(t['home_position']),None,0.0
        if i==len(rows)-1 or at==rows[i]['time']:return tuple(rows[i]['position']),None,self.progress[tid][i]
        a,b=rows[i:i+2];f=(at-a['time'])/(b['time']-a['time'])
        xyz=tuple(x+(y-x)*f for x,y in zip(to_enu(a['position'],self.config),to_enu(b['position'],self.config)))
        return _geo(xyz,self.config),None,self.progress[tid][i]+(self.progress[tid][i+1]-self.progress[tid][i])*f

    def flight_distance(self,tid):return self.progress[tid][-1]

    def checkpoints(self):
        for tid in sorted(self.rows):
            edges=self.lines[tid]['phase_segments'];ends={e['end']:e for e in edges}
            for n in self.rows[tid]:
                edge=ends.get(n['time'])
                yield n['time'],tid,{'node_id':n['id'],'source_node_id':n['source_node_id'],
                    'ending_phase':edge['kind'] if edge else 'ORIGINAL_TASK_OR_MOTION_START',
                    'expected_position':n['position'],'transition_id':edge['transition_id'] if edge else None}

    def trace_fields(self,did,at):
        ids=[tid for tid in self.tasks if self.tasks[tid]['drone_id']==did]
        tid=max((tid for tid in ids if self.ms[tid]['task_start']<=at),key=lambda t:self.ms[t]['task_start'],default=min(ids,key=lambda t:self.ms[t]['task_start']))
        edge=next((e for e in self.lines[tid]['phase_segments'] if e['start']<=at<e['end']),None)
        return {'task_id':tid,'phase':edge['kind'] if edge else 'STATIONARY_OUTSIDE_MOTION_NODES',
                'vertical_additional_energy':'EXPLICIT_SYNTHETIC_MODEL_ONLY' if hasattr(self,'energy_model') else None if did in self.unknown_energy else 'NOT_APPLIED'}

    def sample_energy(self,did,known_component):
        if hasattr(self,'energy_model'):return {}
        return {'battery_percent':None,'distance_component_battery_percent':known_component} if did in self.unknown_energy else {}


def _label_energy(value,model,tasks):
    """Expose the known component without mislabelling it as complete battery."""
    affected=model.unknown_energy
    for did,b in value.get('energy_balance',{}).items():
        b['distance_component_m']=b.pop('distance_m')
        b['accounting_scope']='DISTANCE_COMPONENT_ONLY' if did in affected else 'ORIGINAL_DISTANCE_ONLY_MODEL'
        if did in affected:
            for key in ('final_percent','flight_drain_percentage_points','charged_percentage_points','conservation_error_percentage_points'):
                b['distance_component_'+key]=b[key];b[key]=None
        b['vertical_additional_drain_percentage_points']=None if did in affected else 'NOT_APPLIED'
    for did,s in value.get('final_drone_states',{}).items():
        s['distance_component_m']=s.pop('distance');s['task_distance_component_m']=s.pop('task_distance')
        if did in affected:
            for key in ('battery','drain','gain'):s['distance_component_'+key]=s[key];s[key]=None
    for did,rows in value.get('trajectories',{}).items():
        for row in rows:
            row['distance_component_m']=row.pop('distance_m')
            if did in affected:
                if 'distance_component_battery_percent' not in row:row['distance_component_battery_percent']=row['battery_percent']
                row['battery_percent']=None
    for row in value.get('energy_checks',[]):
        if 'distance_m' in row:row['distance_component_m']=row.pop('distance_m')
        if tasks[row['task_id']]['drone_id'] in affected:
            if row['checkpoint']=='TAKEOFF' and tasks[row['task_id']]['predecessor_id'] is None:
                row['known_before_first_vertical_battery_percent']=row['battery_percent']
            row['complete_energy_status']='UNVERIFIED'
            for key in ('battery_percent','predicted_return_percent','flight_drain_percentage_points','required_full_charge_seconds'):
                if key in row:row['distance_component_'+key]=row[key];row[key]=None
    for row in value.get('dependency_checks',[]):
        if tasks[row['task_id']]['drone_id'] in affected:row['distance_component_battery_percent']=row['battery_percent'];row['battery_percent']=None
    summary=value.get('constraint_summary',{})
    if affected:
        summary['distance_component_reserve']=summary.get('energy_reserve','UNVERIFIED')
        summary['energy_reserve']='UNVERIFIED'
    value['complete_energy_status']='UNVERIFIED' if affected else summary.get('energy_reserve','UNVERIFIED')
    value['vertical_additional_energy_percentage_points']=None
    value['vertical_additional_energy_wh']=None
    value['distance_accounting_is_not_complete_vertical_energy']=True
    value['declared_model_constraints_satisfied']=False if affected else value.get('declared_model_constraints_satisfied',False)


def evaluate_vertical_plan(plan,candidate,resources,source_bundle,limits=None,*,measurements=None,_research_energy=None):
    began=time.perf_counter();out={'schema_version':1,'execution_version':VERSION,'scope':SCOPE,
        'execution_status':'UNVERIFIED','feasibility':'UNVERIFIED','baseline':None,'candidate':None,'comparison':None,
        'reasons':[],'full_delivery_runtime_resimulation':False,'energy_limitation':'Climb/descent energy absent; all additional energy null, full reserve UNVERIFIED'}
    try:
        limit=copy.deepcopy(p0.LIMITS) if limits is None else dict(limits)
        require(set(limit)==set(p0.LIMITS) and all(finite(v) and 0<v<=p0.LIMITS[k] for k,v in limit.items()) and
            all(type(limit[k]) is int for k in ('max_events','max_output_points')),'INVALID_LIMITS','Original finite replay budgets required')
        deadline=began+limit['wall_seconds'];p,c,r=p2.canonical_inputs(plan,candidate,resources)
        tasks={t['id']:t for t in p['tasks']};_validate_candidate(c,p,r,source_bundle,tasks)
        config,drones,orders,tasks,ph,_,rh=p1._validate(p,validation_witness(p,r),r,limit,profile=PROFILE)
        if _research_energy is not None:
            from backend.vertical_energy import EnergyContext
            require(type(_research_energy) is EnergyContext,'ENERGY_CONTEXT_UNVERIFIED','Versioned research energy context required')
            _research_energy.check_parent(p,c,r,source_bundle,limit)
        stage={};sp,missions,model,prior,source_seconds=_source_check(p,c,source_bundle,config,tasks,deadline,stage)
        out.update(plan_fingerprint=ph,resource_fingerprint=rh,candidate_fingerprint=candidate_fingerprint(c),
            source_input_fingerprint=c['source_input_fingerprint'],source_result_fingerprint=c['source_result_fingerprint'],
            trial_id=digest({'version':VERSION,'plan':ph,'candidate':c,'resources':rh,'limits':limit}),limits=limit)
        out['initial_battery_percent']={did:d['battery_percent'] for did,d in sorted(drones.items())}
        if measurements is not None:measurements['source_reproduction']=stage;measurements['source_seconds']=source_seconds
        for side,apply in (('baseline',False),('candidate',True)):
            timing={};at=time.perf_counter();motion=VerticalMotion(p,tasks,drones,sp,missions,model,config,prior,apply)
            if _research_energy is not None:motion.energy_model=_research_energy.bind_motion(motion)
            timing['motion_build_seconds']=time.perf_counter()-at;at=time.perf_counter()
            try:value=p1._execute(p,drones,orders,tasks,r,{tid:0 for tid in tasks},{tid:copy.deepcopy(t['charge']) for tid,t in tasks.items()},
                config,limit,deadline,scope=SCOPE,measurements=timing,research_motion=motion)
            except p0.Rejection as e:value={'execution_status':e.status,'reasons':[{'code':e.code,'message':str(e)}],
                'events':[],'trajectories':{},'order_results':[],'conflict_analysis':None,'constraint_summary':{}}
            timing['execution_seconds']=time.perf_counter()-at
            full=value['conflict_analysis'] is not None
            value['engine_status']=value['execution_status']
            value['execution_status']='EXECUTION_COMPLETE' if full else value['engine_status']
            value['coverage_status']='FULL' if full else 'PARTIAL' if value['events'] else 'NOT_EXECUTED'
            value['motion_evidence']=motion.evidence
            if _research_energy is None:_label_energy(value,motion,tasks)
            else:_research_energy.label(value,motion,tasks)
            value['height_constraints']='PASS' if all(e['height_certificate']['status']=='PASS' for e in motion.evidence.values()) else 'UNVERIFIED'
            value['known_minima']=None;value['transition_events']=[]
            if full:
                tracks={did:[Sample(x['time'],i+1,tuple(x['position']),'P0_KINEMATIC_CONTINUOUS','SYNTHETIC_REPLAY',
                    battery_percent=x['battery_percent']) for i,x in enumerate(rows)] for did,rows in value['trajectories'].items()}
                at=time.perf_counter()
                try:value['known_minima']=source.known_minima(tracks,config,0,p['window']['end'],deadline)
                except source.EvidenceError as e:
                    value['engine_status']='ABORTED';value['execution_status']='ABORTED';value['reasons'].append({'code':e.code,'message':str(e)})
                timing['supplementary_minima_seconds']=time.perf_counter()-at
                for event in value['conflict_analysis']['events']:
                    overlaps=[{'task_id':tid,'phase':e['kind'],'start':max(e['start'],event['start']),'end':min(e['end'],event['end'])}
                        for tid,evidence in motion.evidence.items() if evidence['drone_id'] in event['pair']
                        for e in evidence['phase_segments'] if e['kind'] in ('CLIMB','DESCENT') and e['start']<=event['end'] and e['end']>=event['start']]
                    if overlaps:value['transition_events'].append({'event_id':event['id'],'pair':event['pair'],'overlaps':overlaps})
            checkpoint_errors=[]
            for event in value['events']:
                if event['kind']=='RESEARCH_MOTION' and math.dist(to_enu(event['observed_position'],config),to_enu(event['motion_evidence']['expected_position'],config))>1e-5:
                    checkpoint_errors.append(event['id'])
            value['motion_node_checks']={'status':'FAIL' if checkpoint_errors else 'PASS' if full else 'UNVERIFIED',
                'errors':checkpoint_errors,'checkpoints_observed':sum(e['kind']=='RESEARCH_MOTION' for e in value['events']),
                'expected':sum(len(v['nodes']) for v in motion.evidence.values())}
            if time.perf_counter()>deadline:value['execution_status']='ABORTED';value['engine_status']='ABORTED';value['reasons'].append({'code':'WALL_BUDGET','message':'Original replay budget exceeded'})
            failures=[e['code'] for e in value['reasons'] if value['engine_status']=='FAILED' and not
                (_research_energy is None and e['code']=='CHARGING_MODEL_BREACH' and tasks.get(e.get('task_id'),{}).get('drone_id') in motion.unknown_energy)]
            if full and value['conflict_analysis']['events']:failures.append('PROXIMITY')
            if checkpoint_errors:failures.append('MOTION_NODE_MISMATCH')
            value['feasibility']='ABORTED' if value['execution_status']=='ABORTED' else 'INFEASIBLE' if failures else 'FEASIBLE' if full and value['height_constraints']=='PASS' and value['complete_energy_status']=='PASS' and value.get('declared_model_constraints_satisfied') else 'UNVERIFIED'
            value['constraint_failures']=failures
            value['assessment_reasons']=copy.deepcopy(value['reasons'])
            if full and value['conflict_analysis']['events']:
                value['assessment_reasons'].append({'code':'PROXIMITY','event_ids':[e['id'] for e in value['conflict_analysis']['events']],
                    'message':'All completed tasks and all drone pairs screened; remaining/new proximity rejects the plan'})
            if _research_energy is None and motion.unknown_energy:value['assessment_reasons'].append({'code':'VERTICAL_ENERGY_UNVERIFIED','drones':sorted(motion.unknown_energy),
                'message':'Only known distance-component battery is executed; climb/descent and full charging/reserve are not verified'})
            if value['height_constraints']!='PASS':value['assessment_reasons'].append({'code':'CONTINUOUS_HEIGHT_UNVERIFIED','message':'Endpoint heights alone do not prove the whole ENU chord'})
            out[side]=value
            if measurements is not None:measurements[side]=timing
        a,b=out['baseline'],out['candidate'];out['execution_status']=b['execution_status'];out['feasibility']=b['feasibility'];out['reasons']=copy.deepcopy(b['assessment_reasons'])
        if a['conflict_analysis'] is not None and b['conflict_analysis'] is not None:
            out['comparison']=_comparison(a['conflict_analysis'],b['conflict_analysis'])
            out['comparison']['on_time_before']=sum(o['state']=='DELIVERED' and not o['late_delivered'] for o in a['order_results'])
            out['comparison']['on_time_after']=sum(o['state']=='DELIVERED' and not o['late_delivered'] for o in b['order_results'])
            out['comparison']['order_denominator']=len(orders)
        out['task_costs']=[]
        for tid,t in sorted(tasks.items()):
            am=a.get('milestones',{}).get(tid);bm=b.get('milestones',{}).get(tid)
            changes={key:bm[key]-am[key] for key in am} if am and bm else None
            phases=b['motion_evidence'][tid]['phase_segments'];vertical_edges=[e for e in phases if e['kind'] in ('CLIMB','DESCENT')]
            out['task_costs'].append({'task_id':tid,'drone_id':t['drone_id'],'fixed_start':t['task_start'],
                'milestone_delta_seconds':changes,'locked_charge':copy.deepcopy(t['charge']),
                'height_conversions':len({e['transition_id'] for e in vertical_edges}),
                'vertical_distance_m':sum(abs(e['end_position'][2]-e['start_position'][2]) for e in vertical_edges),
                'vertical_additional_energy_percentage_points':None,'complete_energy_delta':None,
                'baseline_flight_seconds':sum(e['end']-e['start'] for e in a['motion_evidence'][tid]['phase_segments'] if e['kind'] in ('HORIZONTAL','LAYER_CRUISE','CLIMB','DESCENT')),
                'candidate_flight_seconds':sum(e['end']-e['start'] for e in phases if e['kind'] in ('HORIZONTAL','LAYER_CRUISE','CLIMB','DESCENT'))})
        # No inferred PASS from source geometry or merely reaching model end.
        if out['feasibility']=='FEASIBLE' and (out['comparison'] is None or out['comparison']['new_event_count'] or
            out['comparison']['unknown_pair_seconds_change']>0 or a['coverage_status']!='FULL'):
            out['feasibility']='UNVERIFIED'
    except (p0.Rejection,source.EvidenceError) as e:
        out['execution_status']='ABORTED' if e.status=='ABORTED' or e.code in ('WALL_BUDGET','POINT_BUDGET') else 'UNVERIFIED'
        out['feasibility']='ABORTED' if out['execution_status']=='ABORTED' else 'INFEASIBLE' if e.status=='TRAJECTORY_REJECTED' and e.code=='HEIGHT_OUT_OF_RANGE' else 'UNVERIFIED'
        out['reasons'].append({'code':e.code,'message':str(e)})
    except (ValueError,TypeError,KeyError,IndexError,AttributeError,OverflowError) as e:out['reasons'].append({'code':'INPUT_SCHEMA','message':str(e)})
    if measurements is not None:measurements['total_seconds']=time.perf_counter()-began
    return out
