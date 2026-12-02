"""Continuous synthetic vertical-layer counterfactuals, NOT P3 execution.

Source protocol is the existing read-only speed-study trajectory evidence.
Only candidate altitude changes. Longitude/latitude path nodes remain exact;
explicit vertical motion is inserted at authorized original nodes.
"""
import copy
from dataclasses import asdict
from fractions import Fraction
import math
import time

from algorithms import preflight_speed as source
from algorithms.trajectory_conflicts import (Sample, detect, digest, finite, to_enu,
    _validate_config, _prepare, _track, _at, _evidence)
from algorithms.predeparture_delay import _comparison

VERSION='vertical-layer-offline-v1'
FORMAT='mozi-vertical-layer-candidate-v1'
MAX_POINTS=10000
PHASE='SYNTHETIC_VERTICAL_CONTINUOUS'
Error=source.EvidenceError
require=source.require
F=lambda value:Fraction(str(value))


def candidate_fingerprint(candidate):return digest({k:v for k,v in candidate.items() if k!='payload_fingerprint'})


def _validate_candidate(c,p,config):
    require(set(c)=={'format','version','candidate_id','parent_plan_fingerprint','assignment_fingerprint',
        'trajectory_fingerprint','plans_by_task','vertical_model','energy_evidence','payload_fingerprint'} and
        c['format']==FORMAT and c['version']==VERSION,'CANDIDATE_PROTOCOL','Versioned vertical research candidate required')
    require(c['payload_fingerprint']==candidate_fingerprint(c) and c['parent_plan_fingerprint']==digest(p) and
        c['assignment_fingerprint']==p['assignment_fingerprint'] and c['trajectory_fingerprint']==p['trajectory_fingerprint'],
        'CANDIDATE_BINDING','Original plan/assignment/nodes or candidate fingerprint differs')
    require(isinstance(c['candidate_id'],str) and c['candidate_id'],'CANDIDATE_ID','Named candidate required')
    model=c['vertical_model']
    require(isinstance(model,dict) and set(model)=={'source_kind','reference','climb_mps','descent_mps','max_vertical_mps',
        'min_height_m','max_height_m','sample_seconds'} and model['source_kind']=='SYNTHETIC_MODEL_ASSUMPTION' and
        isinstance(model['reference'],str) and model['reference'],'VERTICAL_MODEL_MISSING','Explicit synthetic model provenance required')
    require(all(finite(model[k]) and model[k]>0 for k in ('climb_mps','descent_mps','max_vertical_mps','sample_seconds')),
        'VERTICAL_PARAMETERS_MISSING','No default vertical speed or sampling parameter')
    require(max(model['climb_mps'],model['descent_mps'])<=model['max_vertical_mps']<=config.max_speed_mps and
        model['sample_seconds']<=config.max_gap_s/2,'VERTICAL_SPEED_MODEL','Explicit speeds/cadence must respect declared model and detector')
    require(finite(model['min_height_m']) and finite(model['max_height_m']) and
        0<=model['min_height_m']<model['max_height_m']<=2000,'HEIGHT_MODEL_MISSING','Bounded ellipsoid-height limits required')
    missions={m['task_id']:m for m in p['missions']}
    require(isinstance(c['plans_by_task'],dict) and set(c['plans_by_task'])==set(missions),
        'INCOMPLETE_MANIFEST','All fixed task assignments require explicit vertical plan or empty section list')
    for tid,m in missions.items():
        value=c['plans_by_task'][tid]
        require(set(value)=={'drone_id','flight_sections'} and value['drone_id']==m['drone_id'],
            'ASSIGNMENT_MISMATCH','No reassignment in vertical research')
        sections=value['flight_sections'];require(isinstance(sections,list) and len(sections)<=2,'SECTION_MODEL','At most two original flight legs')
        require(len({v['segment_index'] for v in sections})==len(sections),'DUPLICATE_SECTION','No duplicate altitude transform')
        by={n['id']:i for i,n in enumerate(m['nodes'])}
        for section in sections:
            require(set(section)=={'segment_index','climb_anchor_id','cruise_height_m'} and type(section['segment_index']) is int and
                section['segment_index'] in (3,5),'SECTION_MODEL','Only original outbound/return continuous flight sections')
            leg=m['segments'][section['segment_index']];a,b=by[leg['from']],by[leg['to']]
            require(section['climb_anchor_id'] in by and a<=by[section['climb_anchor_id']]<b,
                'ANCHOR_UNVERIFIED','Climb anchor must be an explicitly authorized original node inside the flight leg')
            level=section['cruise_height_m']
            require(finite(level),'HEIGHT_MISSING','A target ellipsoid height is required')
            require(model['min_height_m']<=level<=model['max_height_m'],'HEIGHT_OUT_OF_RANGE','Target outside declared synthetic bounds','TRAJECTORY_REJECTED')
            require(level>max(n['position'][2] for n in m['nodes'][a:b+1]),
                'LAYER_MODEL_UNSUPPORTED','P0 vertical prototype supports climb-above-source then restore, not arbitrary lowering')
    return model


def _build(m,spec,model,config,end):
    raw=m['nodes'];by={n['id']:i for i,n in enumerate(raw)};points=[];phases=[];mapping=[];clock=F(raw[0]['time']);serial=0
    first={'id':'source:'+raw[0]['id'],'time':float(clock),'position':list(raw[0]['position']),'source_node_id':raw[0]['id']}
    points.append(first)
    def record(original,node):
        mapping.append({'node_id':original['id'],'original_time':original['time'],'candidate_time':node['time'],
            'original_position':list(original['position']),'candidate_position':list(node['position'])})
    record(raw[0],first)
    def append(position,duration,kind,original=None,transition_id=None):
        nonlocal clock,serial
        duration=duration if isinstance(duration,Fraction) else F(duration)
        require(float(duration)>config.time_tolerance_s,'SUB_TOLERANCE_STEP','No zero/ambiguous generated time step')
        clock+=duration;require(float(clock)<=end,'WINDOW_EXCEEDED','Do not clip a delayed task to the analysis window','TRAJECTORY_REJECTED')
        require(len(points)<MAX_POINTS,'POINT_BUDGET','Generated point budget exceeded')
        serial+=1
        node={'id':'source:'+original['id'] if original else f'derived:{m["task_id"]}:{serial}',
              'time':float(clock),'position':list(position),'source_node_id':original['id'] if original else None}
        previous=points[-1]
        require(node['time']>previous['time'],'TIME_ORDER','Generated times must increase strictly')
        phases.append({'kind':kind,'start':previous['time'],'end':node['time'],
            'from_id':previous['id'],'to_id':node['id'],'start_position':list(previous['position']),
            'end_position':list(position),'transition_id':transition_id})
        points.append(node)
        if original:record(original,node)
    def vertical(target_height,kind,identity,final_source=None):
        origin=points[-1]['position'];dz=F(target_height)-F(origin[2]);rate=model['climb_mps'] if kind=='CLIMB' else model['descent_mps']
        duration=abs(dz)/F(rate)
        require(float(duration)>config.time_tolerance_s,'VERTICAL_DURATION','No instantaneous or sub-tolerance height jump')
        count=math.ceil(duration/F(model['sample_seconds']))
        require(count+len(points)<=MAX_POINTS,'POINT_BUDGET','Vertical samples exceed explicit budget')
        require(float(clock+duration)<=end,'WINDOW_EXCEEDED','Vertical transition exceeds horizon','TRAJECTORY_REJECTED')
        prior=F(0)
        for i in range(1,count+1):
            at=min(duration,F(model['sample_seconds'])*i)
            height=target_height if i==count else float(F(origin[2])+dz*at/duration)
            pos=[origin[0],origin[1],height]
            append(pos,at-prior,kind,final_source if i==count else None,identity);prior=at
    for index,segment in enumerate(m['segments']):
        a,b=by[segment['from']],by[segment['to']]
        selected=next((v for v in spec['flight_sections'] if v['segment_index']==index),None)
        if selected is None:
            for i in range(a+1,b+1):
                append(raw[i]['position'],F(raw[i]['time'])-F(raw[i-1]['time']),
                       'HORIZONTAL' if segment['kind']=='FLIGHT' else segment['kind'],raw[i])
            continue
        anchor=by[selected['climb_anchor_id']];level=selected['cruise_height_m']
        for i in range(a+1,anchor+1):
            append(raw[i]['position'],F(raw[i]['time'])-F(raw[i-1]['time']),'HORIZONTAL',raw[i])
        vertical(level,'CLIMB',f'{m["task_id"]}:{index}:up')
        for i in range(anchor+1,b+1):
            append([*raw[i]['position'][:2],level],F(raw[i]['time'])-F(raw[i-1]['time']),
                   'LAYER_CRUISE',None if i==b else raw[i])
        vertical(raw[b]['position'][2],'DESCENT',f'{m["task_id"]}:{index}:down',raw[b])
    require([v['node_id'] for v in mapping]==[v['id'] for v in raw],
        'SOURCE_NODE_LOST','Every original horizontal node must have one ordered mapping')
    require(all(v['original_position'][:2]==v['candidate_position'][:2] for v in mapping),
        'HORIZONTAL_ROUTE_CHANGED','Vertical transform cannot alter longitude/latitude route')
    marks={name:{'node_id':nid,'original_time':raw[by[nid]]['time'],
        'candidate_time':next(x['candidate_time'] for x in mapping if x['node_id']==nid)} for name,nid in m['milestones'].items()}
    for value in marks.values():value['delta_seconds']=value['candidate_time']-value['original_time']
    terminal=min([end,*[d['fixed_start_at'] for d in m['dependent_tasks'] if d['fixed_start_at'] is not None]])
    if any(d['fixed_start_at'] is None for d in m['dependent_tasks']):terminal=float(clock)
    while float(clock)<terminal:
        append(points[-1]['position'],min(F(terminal)-clock,F(config.max_gap_s)/2),'MODELED_TERMINAL_HOLD')
    return {'points':points,'phase_segments':phases,'node_mapping':mapping,'milestones':marks,
            'terminal_hold_evidence':copy.deepcopy(m['terminal_hold'])}


def _height_certificate(timeline,model,config):
    lower,upper=model['min_height_m'],model['max_height_m'];uncertain=[];bounds=[]
    for node in timeline['points']:
        require(lower<=node['position'][2]<=upper,'HEIGHT_OUT_OF_RANGE','Recorded candidate height outside declared bounds','TRAJECTORY_REJECTED')
    for edge in timeline['phase_segments']:
        a,b=edge['start_position'],edge['end_position'];distance=math.dist(to_enu(a,config),to_enu(b,config))
        if a[:2]==b[:2]:lo,hi=min(a[2],b[2]),max(a[2],b[2])
        else:lo,hi=min(a[2],b[2])-distance/2,max(a[2],b[2])+distance/2
        # Conservative 1-Lipschitz signed-distance (geodetic height outside a
        # convex ellipsoid) bound along an ECEF/ENU chord. Never only check knots.
        if lo<lower or hi>upper:uncertain.append({'from_id':edge['from_id'],'to_id':edge['to_id'],'lower_bound_m':lo,'upper_bound_m':hi})
        if edge['kind'] in ('CLIMB','DESCENT'):
            rate=abs(b[2]-a[2])/(edge['end']-edge['start'])
            require(rate<=model['max_vertical_mps']+1e-7,'VERTICAL_RATE','Vertical rate exceeds declared cap','TRAJECTORY_REJECTED')
        bounds.append((lo,hi))
    return {'status':'UNVERIFIED' if uncertain else 'PASS','height_reference':'WGS84 ellipsoid meters, not AGL',
            'minimum_certified_m':min(v[0] for v in bounds),'maximum_certified_m':max(v[1] for v in bounds),
            'uncertified_edges':uncertain,'method':'Exact height interval at fixed lon/lat; conservative endpoint height +/- half chord length elsewhere'}


def _samples(m,timeline):
    return [Sample(n['time'],i+1,tuple(n['position']),PHASE,'SYNTHETIC_PLAN',order_id=m['order_id'],attempt_id=m['attempt_id'])
            for i,n in enumerate(timeline['points'])]


def _horizontal_witness(tracks,config,minima):
    value=minima.get('horizontal_m')
    if value is None:return None
    prepared=_prepare(tracks,config,());states=[]
    for did in value['pair']:
        state,reason=_at(_track(prepared[did],did,(),config),value['time'])
        if reason:return None
        states.append(state)
    a,b=states;delta=tuple(x-y for x,y in zip(a['xyz'],b['xyz']))
    return {'pair':value['pair'],'time':value['time'],'horizontal_m':math.hypot(*delta[:2]),'vertical_m':abs(delta[2]),
            'distance_3d_m':math.sqrt(sum(x*x for x in delta)),'a':_evidence(a),'b':_evidence(b)}


def study(plan,config,candidate,*,wall_seconds=30,measurements=None):
    _validate_config(config)
    if not finite(wall_seconds) or not 0<wall_seconds<=30:raise ValueError('Bounded30s offline budget required')
    began=time.perf_counter();deadline=began+wall_seconds
    out={'schema_version':1,'study_version':VERSION,'trajectory_status':'UNVERIFIED','assessment_status':'UNVERIFIED',
         'execution_status':'UNVERIFIED','full_fixed_plan_execution':False,'baseline':None,'candidate':None,'comparison':None,'reasons':[],
         'unverified_execution_constraints':['climb/descent energy and battery reserve','station and pad capacity','charging','full successor chain','flight dynamics']}
    def analyze(tracks,label):
        require(time.perf_counter()<=deadline,'WALL_BUDGET','Do not start analysis after deadline')
        at=time.perf_counter();analysis=detect(tracks,config,start=start,end=end,prefilter=False)
        if measurements is not None:measurements[label+'_detection_seconds']=time.perf_counter()-at
        require(time.perf_counter()<=deadline,'WALL_BUDGET','Detector returned after research budget')
        at=time.perf_counter();mins=source.known_minima(tracks,config,start,end,deadline)
        if measurements is not None:measurements[label+'_minima_seconds']=time.perf_counter()-at
        return {'analysis':analysis,'known_minima':mins,'horizontal_minimum_witness':_horizontal_witness(tracks,config,mins),
                'tracks':{k:[asdict(s) for s in ps] for k,ps in sorted(tracks.items())}}
    try:
        p=source.canonical(plan);start,end,issues=source._validate(p,config);c=copy.deepcopy(candidate)
        out.update(input_fingerprint=digest(p),candidate_fingerprint=candidate_fingerprint(c),config_fingerprint=digest(asdict(config)),
            study_id=digest({'version':VERSION,'plan':p,'candidate':c,'config':asdict(config),'wall_seconds':wall_seconds}),
            source_protocol=p['format'],source_kind=p['source_kind'])
        baseline_lines={}
        for m in p['missions']:
            mapping,edges,marks=source._retime(m,1);baseline_lines[m['drone_id']]={'node_mapping':mapping}
        tracks=source._tracks(p['missions'],baseline_lines,config,end)
        out['baseline']=analyze(tracks,'baseline');out['intervention_required']=bool(out['baseline']['analysis']['events'])
        out['source_eligibility_issues']=issues
        model=_validate_candidate(c,p,config)
        require(not issues,'CONTINUITY_UNVERIFIED','Source gap/fault/break; no vertical interpolation performed')
        built={};height_checks={};at=time.perf_counter()
        for m in p['missions']:
            built[m['drone_id']]=_build(m,c['plans_by_task'][m['task_id']],model,config,end)
            require(sum(len(v['points']) for v in built.values())<=MAX_POINTS,'POINT_BUDGET','Whole-fleet generated point budget')
            height_checks[m['drone_id']]=_height_certificate(built[m['drone_id']],model,config)
        if measurements is not None:measurements['candidate_build_seconds']=time.perf_counter()-at
        tracks={m['drone_id']:_samples(m,built[m['drone_id']]) for m in p['missions']}
        analyzed=analyze(tracks,'candidate');analyzed['timelines']=built;analyzed['height_certificates']=height_checks
        out['candidate']=analyzed;out['comparison']=_comparison(out['baseline']['analysis'],analyzed['analysis'])
        costs=[];known_failures=[]
        for m in p['missions']:
            line=built[m['drone_id']];marks=line['milestones'];vertical=[e for e in line['phase_segments'] if e['kind'] in ('CLIMB','DESCENT')]
            dep=[{'task_id':d['task_id'],'fixed_start_at':d['fixed_start_at'],'projected_ready_at':marks['ready_at']['candidate_time'],
                  'status':'FAIL' if d['fixed_start_at'] is not None and marks['ready_at']['candidate_time']>d['fixed_start_at'] else 'UNVERIFIED'} for d in m['dependent_tasks']]
            late=marks['delivered_at']['candidate_time']>m['deadline_at']
            if late:known_failures.append({'code':'DEADLINE_MISSED','task_id':m['task_id']})
            if any(d['status']=='FAIL' for d in dep):known_failures.append({'code':'SUCCESSOR_NOT_READY','task_id':m['task_id']})
            costs.append({'drone_id':m['drone_id'],'task_id':m['task_id'],'order_id':m['order_id'],
                'projected_delivered_at':marks['delivered_at']['candidate_time'],'delivery_delta_seconds':marks['delivered_at']['delta_seconds'],
                'projected_return_at':marks['station_arrival']['candidate_time'],'return_delta_seconds':marks['station_arrival']['delta_seconds'],
                'baseline_flight_seconds':sum(e['original_seconds'] for e in source._retime(m,1)[1] if e['kind']=='FLIGHT'),
                'vertical_flight_seconds':sum(e['end']-e['start'] for e in vertical),
                'height_conversion_count':len({e['transition_id'] for e in vertical}),
                'vertical_distance_m':sum(abs(e['end_position'][2]-e['start_position'][2]) for e in vertical),
                'deadline_at':m['deadline_at'],'deadline_status':'FAIL' if late else 'PASS','dependent_tasks':dep,
                'energy_change_percentage_points':None,'wh':None,'energy_status':'UNVERIFIED',
                'energy_reason':'Distance-only horizontal battery model has no validated climb/descent or idle power model',
                'projected_resource_windows':[{'kind':kind,'original':[marks[a]['original_time'],marks[b]['original_time']],
                    'candidate':[marks[a]['candidate_time'],marks[b]['candidate_time']],'capacity_status':'UNVERIFIED'}
                    for kind,a,b in [('takeoff','pickup_complete','airborne'),('landing','station_arrival','landing_complete'),('turnaround','landing_complete','ready_at')]]})
            costs[-1]['flight_time_delta_seconds']=costs[-1]['vertical_flight_seconds']
            costs[-1]['candidate_flight_seconds']=costs[-1]['baseline_flight_seconds']+costs[-1]['vertical_flight_seconds']
        out['costs']=costs;out['known_execution_failures']=known_failures
        if analyzed['analysis']['events']:out['trajectory_status']='TRAJECTORY_REJECTED';out['reasons'].append({'code':'PROXIMITY','message':'Includes all climb, cruise, descent and fleet pairs'})
        elif analyzed['analysis']['unknown'] or out['baseline']['analysis']['unknown'] or any(v['status']!='PASS' for v in height_checks.values()):
            out['trajectory_status']='UNVERIFIED';out['reasons'].append({'code':'UNKNOWN_OR_HEIGHT_BOUNDS','message':'Unknown coverage/continuous-height proof is not safe evidence'})
        else:out['trajectory_status']='TRAJECTORY_ACCEPTABLE'
        out['assessment_status']='REJECTED' if out['trajectory_status']=='TRAJECTORY_REJECTED' or known_failures else 'UNVERIFIED'
        require(time.perf_counter()<=deadline,'WALL_BUDGET','Study returned after cooperative budget')
    except Error as e:
        out['trajectory_status']=e.status;out['assessment_status']='REJECTED' if e.status=='TRAJECTORY_REJECTED' else 'UNVERIFIED'
        out['reasons'].append({'code':e.code,'message':str(e)})
    except (KeyError,TypeError,ValueError,IndexError,AttributeError,OverflowError) as e:
        out['trajectory_status']='UNVERIFIED';out['reasons'].append({'code':'INPUT_SCHEMA','message':str(e)})
    if measurements is not None:measurements['total_seconds']=time.perf_counter()-began
    return out
