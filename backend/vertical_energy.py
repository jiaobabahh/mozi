"""Opt-in synthetic battery-percentage-point evidence, never hardware energy.

Horizontal accounting retains the frozen distance model. Only explicit CLIMB
and DESCENT edges add vertical cost. No Wh conversion or regeneration.
"""
import bisect
import copy
from dataclasses import dataclass
import math
import time

from algorithms.trajectory_conflicts import digest,finite,to_enu
from backend import fixed_plan_replay as p0
from backend import fixed_plan_replay_p2 as p2

MODEL_VERSION='synthetic_vertical_energy_v1'
VERSION='vertical-energy-feasibility-v1'
FORMAT='mozi-vertical-energy-request-v1'
SCOPE='DECLARED_SYNTHETIC_ENERGY_FIXED_PLAN_ONLY_NOT_REAL_UAV_ENERGY_OR_FLIGHT_SAFETY'
require=p0._require
FIELDS={'version','source_kind','reference','battery_state_unit','drain_unit','height_reference',
    'horizontal_pp_per_km','climb_pp_per_m','descent_pp_per_m','charge_pp_per_second','reserve_percent',
    'stationary_pp_per_second','service_pp_per_second','speed_dependence','payload_dependence',
    'auxiliary_loads','descent_regeneration','height_drift_policy','horizontal_geometry_scope','charging_policy'}
KINDS={'HORIZONTAL','LAYER_CRUISE','CLIMB','DESCENT','WAIT','PICKUP_SERVICE','TAKEOFF',
    'DELIVERY_SERVICE','LANDING','TURNAROUND','MODELED_TERMINAL_HOLD'}


def validate_model(model):
    require(isinstance(model,dict) and set(model)==FIELDS,'ENERGY_PARAMETERS_MISSING','Exact explicit synthetic energy parameters required')
    require(model['version']==MODEL_VERSION and model['source_kind']=='SYNTHETIC_MODEL_ASSUMPTION' and
        isinstance(model['reference'],str) and model['reference'],'ENERGY_MODEL_UNSUPPORTED','Synthetic version and provenance required')
    fixed={'battery_state_unit':'percent_0_100','drain_unit':'percentage_points','height_reference':'WGS84_ELLIPSOID_METERS',
        'horizontal_pp_per_km':p0.PARAMETERS['drain_percent_per_km'],
        'charge_pp_per_second':p0.PARAMETERS['charge_percent_per_second'],'reserve_percent':p0.PARAMETERS['reserve_percent'],
        'stationary_pp_per_second':0,'service_pp_per_second':0,'speed_dependence':'NONE_SYNTHETIC',
        'payload_dependence':'NONE_SYNTHETIC','auxiliary_loads':'EXCLUDED_SYNTHETIC','descent_regeneration':'NONE',
        'height_drift_policy':'ONLY_EXPLICIT_VERTICAL_PHASES','charging_policy':'LOCKED_FULL_CHARGE_NO_REBOOKING'}
    fixed['horizontal_geometry_scope']='UNCHANGED_ENU_LEVEL_OR_CONSTANT_ELLIPSOID_LAYER'
    require(all(model[k]==v for k,v in fixed.items()),'ENERGY_MODEL_SCOPE_MISMATCH','Cannot alter original distance/charge/reserve or hide idle/auxiliary assumptions')
    require(all(finite(model[k]) and 0<model[k]<=1 for k in ('climb_pp_per_m','descent_pp_per_m')),
        'ENERGY_PARAMETERS_INVALID','Explicit finite positive vertical coefficients <=1pp/m required; no defaults')
    require(all(finite(model[k]) for k in ('horizontal_pp_per_km','charge_pp_per_second','reserve_percent','stationary_pp_per_second','service_pp_per_second')),
        'ENERGY_PARAMETERS_INVALID','No booleans/nonfinite numeric parameters')
    return copy.deepcopy(model)


def canonical_original(original):
    require(isinstance(original,dict) and set(original)=={'plan','candidate','resources','source_bundle','limits'},
        'ENERGY_INPUT_SCHEMA','Complete unchanged fixed-plan input required')
    p,c,r=p2.canonical_inputs(original['plan'],original['candidate'],original['resources'])
    return {**copy.deepcopy(original),'plan':p,'candidate':c,'resources':r}


def request_fingerprint(request):return digest({k:v for k,v in request.items() if k!='payload_fingerprint'})


@dataclass(frozen=True)
class Curve:
    times:tuple
    cumulative:tuple
    evidence:tuple

    def at(self,at):
        i=bisect.bisect_right(self.times,at)-1
        if i<0:return {k:0.0 for k in self.cumulative[0]}
        if i==len(self.times)-1 or at==self.times[i]:return dict(self.cumulative[i])
        fraction=(at-self.times[i])/(self.times[i+1]-self.times[i])
        return {k:self.cumulative[i][k]+(self.cumulative[i+1][k]-self.cumulative[i][k])*fraction for k in self.cumulative[i]}


def build_curve(nodes,phases,horizontal_progress,parameters):
    """Pure additive meter; horizontal_progress is certified legacy proxy meters."""
    model=validate_model(parameters)
    require(isinstance(nodes,list) and len(nodes)>=2 and len(phases)==len(nodes)-1 and len(horizontal_progress)==len(nodes),
        'ENERGY_MOTION_EVIDENCE_MISSING','Every node/edge and original horizontal progress required')
    require(all(finite(n['time']) and n['time']>=0 and len(n['position'])==3 and all(finite(x) for x in n['position']) and
        -180<=n['position'][0]<=180 and -90<=n['position'][1]<=90 for n in nodes) and
        all(finite(x) and x>=0 for x in horizontal_progress) and horizontal_progress[0]==0,
        'ENERGY_MOTION_EVIDENCE_INVALID','Finite WGS84 heights/times and nonnegative nominal distance required')
    values=[dict(horizontal_m=0.,climb_m=0.,descent_m=0.,horizontal_pp=0.,climb_pp=0.,descent_pp=0.,total_pp=0.)];evidence=[]
    for i,(a,b,edge) in enumerate(zip(nodes,nodes[1:],phases)):
        kind=edge['kind'];dh=horizontal_progress[i+1]-horizontal_progress[i];dz=b['position'][2]-a['position'][2]
        require(b['time']>a['time'] and edge['start']==a['time'] and edge['end']==b['time'] and kind in KINDS and dh>=0,
            'ENERGY_MOTION_EVIDENCE_INVALID','Unproven edge, reversed time or decreasing nominal distance')
        up=down=0.
        if kind in ('CLIMB','DESCENT'):
            require(a['position'][:2]==b['position'][:2] and dh==0 and (dz>0 if kind=='CLIMB' else dz<0),
                'ENERGY_PHASE_SCOPE_MISMATCH','Vertical meter requires fixed lon/lat, correct direction and no horizontal double count')
            up=dz if kind=='CLIMB' else 0.;down=-dz if kind=='DESCENT' else 0.
        elif kind not in ('HORIZONTAL','LAYER_CRUISE'):
            require(dh==0 and a['position']==b['position'],'ENERGY_PHASE_SCOPE_MISMATCH','Stationary phases cannot hide flight')
        hpp=dh/1000*model['horizontal_pp_per_km'];upp=up*model['climb_pp_per_m'];dpp=down*model['descent_pp_per_m']
        increments={'horizontal_m':dh,'climb_m':up,'descent_m':down,'horizontal_pp':hpp,'climb_pp':upp,'descent_pp':dpp,'total_pp':math.fsum((hpp,upp,dpp))}
        values.append({k:values[-1][k]+v for k,v in increments.items()})
        evidence.append({'start':a['time'],'end':b['time'],'phase':kind,'start_position':a['position'],
            'end_position':b['position'],'increments':increments})
    return Curve(tuple(n['time'] for n in nodes),tuple(values),tuple(evidence))


class FleetEnergy:
    def __init__(self,motion,model):
        self.motion=motion;self.model=model
        for evidence in motion.evidence.values():
            for e in evidence['phase_segments']:
                if e['kind']=='HORIZONTAL':
                    a,b=(to_enu(e[k],motion.config) for k in ('start_position','end_position'))
                    require(abs(a[2]-b[2])<=1e-5,'ENERGY_MOTION_SCOPE_UNVERIFIED',
                        'Unclassified sloping flight is not free vertical energy; require explicit vertical phases')
                elif e['kind']=='LAYER_CRUISE':
                    require(e['start_position'][2]==e['end_position'][2],'ENERGY_MOTION_SCOPE_UNVERIFIED','Layer cruise must match declared constant ellipsoid-height nodes')
        self.curves={tid:build_curve(rows,motion.evidence[tid]['phase_segments'],motion.progress[tid],model)
                     for tid,rows in sorted(motion.rows.items())}

    def at(self,tid,at):return self.curves[tid].at(at)
    def total(self,tid):return dict(self.curves[tid].cumulative[-1])


@dataclass(frozen=True)
class EnergyContext:
    parent_fingerprint:str
    parameters:dict
    request_hash:str

    def check_parent(self,p,c,r,bundle,limits):
        current=canonical_original({'plan':p,'candidate':c,'resources':r,'source_bundle':bundle,'limits':limits})
        require(digest(current)==self.parent_fingerprint,'ENERGY_BINDING_MISMATCH','Energy evidence belongs to another frozen plan/resources/source/budget')
        validate_model(self.parameters)

    def bind_motion(self,motion):return FleetEnergy(motion,self.parameters)

    def label(self,value,motion,tasks):
        full=value.get('conflict_analysis') is not None;clock=value.get('simulation_time');accounting={};mismatch=[]
        for did,b in value.get('energy_balance',{}).items():
            parts={k:0. for k in ('horizontal_m','climb_m','descent_m','horizontal_pp','climb_pp','descent_pp','total_pp')}
            for tid,t in tasks.items():
                if t['drone_id']==did:
                    for k,v in motion.energy_model.at(tid,clock).items():parts[k]+=v
            expected=b['initial_percent']+b['charged_percentage_points']-parts['total_pp']
            error=expected-b['final_percent']
            if abs(error)>1e-7 or abs(parts['total_pp']-b['flight_drain_percentage_points'])>1e-7:mismatch.append(did)
            accounting[did]={**parts,'initial_percent':b['initial_percent'],'charged_pp':b['charged_percentage_points'],
                'final_percent':b['final_percent'],'conservation_error_pp':error,'scope':'EXPLICIT_SYNTHETIC_MODEL_ONLY'}
            b['horizontal_distance_component_m']=b.pop('distance_m')
            b['accounting_scope']='SYNTHETIC_HORIZONTAL_PLUS_EXPLICIT_VERTICAL_PP'
        for row in value.get('energy_checks',[]):
            if 'distance_m' in row:row['horizontal_distance_component_m']=row.pop('distance_m')
            row['energy_model_version']=MODEL_VERSION
        for did,rows in value.get('trajectories',{}).items():
            for row in rows:
                row['horizontal_distance_component_m']=row.pop('distance_m')
                row['energy_model_version']=MODEL_VERSION
                row['synthetic_energy_components']={k:sum(motion.energy_model.at(tid,row['time'])[k]
                    for tid,t in tasks.items() if t['drone_id']==did) for k in ('horizontal_pp','climb_pp','descent_pp','total_pp')}
        summary=value.get('constraint_summary',{})
        if mismatch:
            if summary.get('energy_reserve')!='FAIL':summary['energy_reserve']='UNVERIFIED'
            value['reasons'].append({'code':'ENERGY_ACCOUNTING_UNVERIFIED','drones':mismatch,'message':'Synthetic component/engine energy disagreement'})
        value['complete_energy_status']=summary.get('energy_reserve','UNVERIFIED')
        value['declared_model_constraints_satisfied']=value.get('declared_model_constraints_satisfied',False) and value['complete_energy_status']=='PASS'
        value['synthetic_energy_accounting']=accounting
        value['energy_model_parameters']=copy.deepcopy(self.parameters)
        value['planned_task_energy']={tid:motion.energy_model.total(tid) for tid in sorted(tasks)}
        value['energy_edge_evidence']={tid:list(curve.evidence) for tid,curve in motion.energy_model.curves.items()}
        value['vertical_additional_energy_percentage_points']=sum(x['climb_pp']+x['descent_pp'] for x in accounting.values()) if clock is not None else None
        value['vertical_additional_energy_wh']=None
        value['energy_model_scope']='ALL_DECLARED_ASSUMPTIONS_ONLY_NOT_REAL_UAV_OR_WH'


def evaluate_energy_plan(original,request,previous_result,*,measurements=None):
    started=time.perf_counter();executed=False
    out={'schema_version':1,'execution_version':VERSION,'scope':SCOPE,'execution_status':'UNVERIFIED',
        'feasibility':'UNVERIFIED','baseline':None,'candidate':None,'comparison':None,'reasons':[],
        'previous_feasibility':previous_result.get('feasibility') if isinstance(previous_result,dict) else None}
    try:
        inp=canonical_original(original)
        require(isinstance(request,dict) and set(request)=={'format','execution_version','parent_input_fingerprint',
            'previous_result_fingerprint','energy_model','payload_fingerprint'} and request['format']==FORMAT and request['execution_version']==VERSION,
            'ENERGY_MODEL_UNSUPPORTED','Versioned opt-in energy request required')
        require(request['payload_fingerprint']==request_fingerprint(request) and request['parent_input_fingerprint']==digest(inp) and
            request['previous_result_fingerprint']==digest(previous_result),'ENERGY_BINDING_MISMATCH','Input/model request or previous evidence fingerprint differs')
        from backend import vertical_fixed_plan as replay
        require(previous_result.get('plan_fingerprint')==digest(inp['plan']) and
            previous_result.get('candidate_fingerprint')==replay.candidate_fingerprint(inp['candidate']) and
            previous_result.get('resource_fingerprint')==digest(inp['resources']) and previous_result.get('limits')==inp['limits'],
            'ENERGY_PARENT_EVIDENCE_MISMATCH','Previous execution does not bind this unchanged plan, candidate, resources and budget')
        params=validate_model(request['energy_model']);context=EnergyContext(digest(inp),params,request_fingerprint(request))
        out=replay.evaluate_vertical_plan(inp['plan'],inp['candidate'],inp['resources'],inp['source_bundle'],inp['limits'],
            measurements=measurements,_research_energy=context)
        executed=True
        out['parent_vertical_trial_id']=out.get('trial_id')
        out['execution_version']=VERSION;out['scope']=SCOPE
        out['previous_feasibility']=previous_result['feasibility'];out['previous_result_fingerprint']=digest(previous_result)
        out['energy_request_fingerprint']=context.request_hash;out['energy_model_parameters']=params
        out['energy_limitation']='Explicit synthetic percentage-point model; coefficients are not measured hardware values, Wh remains unsupported'
        out['trial_id']=digest({'version':VERSION,'parent_input':context.parent_fingerprint,'request':context.request_hash})
        if out['baseline'] is not None and out['candidate'] is not None:
            for cost in out.get('task_costs',[]):
                tid=cost['task_id'];pred=out['candidate']['planned_task_energy'][tid]
                cost['predicted_vertical_energy_pp']=pred['climb_pp']+pred['descent_pp']
                complete=all(out[s]['coverage_status']=='FULL' for s in ('baseline','candidate'))
                cost['vertical_additional_energy_percentage_points']=pred['climb_pp']+pred['descent_pp'] if complete else None
                cost['complete_energy_delta']=pred['total_pp']-out['baseline']['planned_task_energy'][tid]['total_pp'] if complete else None
                cost['prediction_is_not_actual_when_incomplete']=not complete
    except p0.Rejection as e:out['reasons'].append({'code':e.code,'message':str(e)})
    except (ValueError,TypeError,KeyError,IndexError,AttributeError,OverflowError) as e:out['reasons'].append({'code':'ENERGY_INPUT_SCHEMA','message':str(e)})
    elapsed=time.perf_counter()-started
    if executed and elapsed>inp['limits']['wall_seconds']:
        out['execution_status']='ABORTED';out['feasibility']='ABORTED';out['reasons'].append({'code':'ENERGY_TOTAL_WALL_BUDGET','message':'Outer validation/replay exceeded unchanged total wall limit'})
    if measurements is not None:
        if 'total_seconds' in measurements:measurements['base_replay_total_seconds']=measurements['total_seconds']
        measurements['total_seconds']=elapsed
    return out
