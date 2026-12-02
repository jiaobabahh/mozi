"""Versioned synthetic speed candidates on the shared fixed-plan event engine.

Original P3 evidence is validated before any derived model is built. Derived
knots are NOT a re-signed P3 input. No scheduler, store, API or flight command.
"""
import copy
from fractions import Fraction
import time

from backend import fixed_plan_replay as p0
from backend import fixed_plan_replay_p1 as p1
from backend import fixed_plan_replay_p2 as p2
from backend import fixed_plan_replay_p3 as p3
from algorithms.trajectory_conflicts import digest, finite
from algorithms.predeparture_delay import _comparison

VERSION = 'fixed-plan-speed-replay-v1'
FORMAT = 'mozi-fixed-plan-speed-candidate-v1'
POLICY = 'EXPLICIT_TASK_SPEED_START_OFFSET_CHARGE_NO_AUTO_PROPAGATION'
SCOPE = 'SYNTHETIC_SPEED_FIXED_PLAN_ONLY_NOT_RUNTIME_OR_REAL_FLIGHT_SAFETY'
require = p0._require


def canonical(plan, resources):
    p, _, r = p2.canonical_inputs(plan, {}, resources)
    return p, r


def validation_witness(plan, resources):
    """Identity candidate for original P3 validation, never an adjusted plan.

    Uses original bindings verbatim. No source fingerprint repair is performed.
    """
    tasks = plan['tasks']
    return {'format': p3.CANDIDATE_FORMAT, 'execution_version': p3.VERSION, 'candidate_id': 'ORIGINAL_PLAN_VALIDATION_ONLY',
            'wait_anchor': 'TASK_START_BEFORE_PICKUP_SERVICE', 'timing_policy': p1.POLICY,
            'wait_seconds_by_task': {t['id']: 0 for t in tasks},
            'charge_windows_by_task': {t['id']: copy.deepcopy(t['charge']) for t in tasks},
            'change_reasons_by_task': {t['id']: 'ORIGINAL UNCHANGED VALIDATION WITNESS' for t in tasks},
            'parent_plan_fingerprint': digest(plan), 'assignment_fingerprint': plan['assignment_fingerprint'],
            'trajectory_fingerprint': plan['trajectory_fingerprint'], 'resource_model_fingerprint': digest(resources)}


def candidate_fingerprint(candidate):
    return digest({k:v for k,v in candidate.items() if k!='payload_fingerprint'})


class SpeedMotion:
    """Pure, per-execution model with fixed task speeds and derived offsets."""
    def __init__(self, tasks, drones, scales):
        self.tasks = copy.deepcopy(tasks)
        self.speeds = {tid: drones[t['drone_id']]['speed_mps']*scales[tid] for tid,t in tasks.items()}
        self.distances = {}; self.evidence = {}
        for tid, original in sorted(tasks.items()):
            prior = Fraction(0); cursor = Fraction(0); mapping = []
            for i, knot in enumerate(original['motion_knots']):
                at = Fraction(str(knot['offset_seconds']))
                if i:
                    moving = knot['position'] != original['motion_knots'][i-1]['position']
                    cursor += (at-prior)/Fraction(str(scales[tid])) if moving else at-prior
                self.tasks[tid]['motion_knots'][i]['offset_seconds'] = float(cursor)
                mapping.append({'node_index': i, 'position': copy.deepcopy(knot['position']),
                                'original_offset_seconds': knot['offset_seconds'], 'execution_offset_seconds': float(cursor)})
                prior = at
            self.tasks[tid]['charge'] = None  # Energy belongs to engine state, not a per-task reset.
            self.distances[tid] = (original['motion_knots'][-1]['offset_seconds']-p1.SERVICE_SECONDS)*drones[original['drone_id']]['speed_mps']
            self.evidence[tid] = {'drone_id': original['drone_id'], 'scale': scales[tid],
                                 'original_speed_mps': drones[original['drone_id']]['speed_mps'],
                                 'execution_speed_mps': self.speeds[tid], 'node_mapping': mapping}

    def compile(self, plan, tasks, waits, charges):
        return p1._compile(plan, self.tasks, waits, charges)

    def motion(self, task, milestones, at, drone):
        tid = task['id']
        return p0._motion(self.tasks[tid], milestones, at, {**drone, 'speed_mps': self.speeds[tid]})

    def flight_distance(self, task_id):
        return self.distances[task_id]


def _candidate(candidate, plan, resources, tasks):
    keys = {'format','execution_version','candidate_id','timing_policy','parent_plan_fingerprint',
            'assignment_fingerprint','trajectory_fingerprint','resource_model_fingerprint','speed_by_task',
            'start_offsets_by_task','charge_windows_by_task','change_reasons_by_task','source_trajectory_study','payload_fingerprint'}
    require(isinstance(candidate,dict) and set(candidate)==keys and candidate['format']==FORMAT and
            candidate['execution_version']==VERSION and candidate['timing_policy']==POLICY,
            'MODEL_UNSUPPORTED','Exact speed execution candidate version required')
    require(candidate['payload_fingerprint']==candidate_fingerprint(candidate) and
            candidate['parent_plan_fingerprint']==digest(plan) and
            candidate['assignment_fingerprint']==plan['assignment_fingerprint'] and
            candidate['trajectory_fingerprint']==plan['trajectory_fingerprint'] and
            candidate['resource_model_fingerprint']==digest(resources),
            'SPEED_BINDING_MISMATCH','Candidate payload/source/assignment/knots/resources mismatch')
    require(isinstance(candidate['candidate_id'],str) and bool(candidate['candidate_id']) and
            isinstance(candidate['source_trajectory_study'],str) and bool(candidate['source_trajectory_study']),
            'INPUT_SCHEMA','Named candidate and source research reference required')
    for field in ('speed_by_task','start_offsets_by_task','charge_windows_by_task','change_reasons_by_task'):
        require(isinstance(candidate[field],dict) and set(candidate[field])==set(tasks),
                'INCOMPLETE_TASK_CHAIN','Full fixed task vectors required: '+field)
    scales = {}
    for tid,t in sorted(tasks.items()):
        spec = candidate['speed_by_task'][tid]
        require(isinstance(spec,dict) and set(spec)=={'drone_id','scale'} and spec['drone_id']==t['drone_id'],
                'SPEED_TASK_OWNERSHIP','Speed must bind to correct original task and drone')
        require(finite(spec['scale']) and .7<=spec['scale']<=1,'SPEED_RANGE','Only explicit synthetic slow-only [0.7,1] supported')
        require(finite(candidate['start_offsets_by_task'][tid]) and 0<=candidate['start_offsets_by_task'][tid]<=120 and
                p1._charge_shape(candidate['charge_windows_by_task'][tid]) and
                isinstance(candidate['change_reasons_by_task'][tid],str) and candidate['change_reasons_by_task'][tid].strip(),
                'TIMING_EVIDENCE','Fixed starts, explicit charges and reasons required; no automatic repair')
        scales[tid]=spec['scale']
    return scales


def evaluate_speed_plan(plan, candidate, resources, limits=None, *, measurements=None):
    """Baseline and candidate independent; same causal/battery/resource engine.

    COMPLETE is execution status, evaluation PASS is separate and synthetic-only.
    The public P3 API is never asked to accept transformed motion_knots.
    """
    started=time.perf_counter()
    out={'schema_version':1,'execution_version':VERSION,'status':'UNVERIFIED','evaluation':'UNVERIFIED',
         'reasons':[],'baseline':None,'candidate':None,'comparison':None,'full_delivery_runtime_resimulation':False,
         'energy_limitation':'Existing distance-only consumption: same path has same modeled drain; no real speed-related power or Wh model',
         'scope':SCOPE}
    try:
        limit=copy.deepcopy(p0.LIMITS) if limits is None else dict(limits)
        require(set(limit)==set(p0.LIMITS) and all(finite(v) and 0<v<=p0.LIMITS[k] for k,v in limit.items()) and
                all(type(limit[k]) is int for k in ('max_events','max_output_points')),
                'INVALID_LIMITS','Original bounded P3 budgets required')
        deadline=started+limit['wall_seconds']
        p,r=canonical(plan,resources); c=copy.deepcopy(candidate)
        config,drones,orders,tasks,ph,_,rh=p1._validate(p,validation_witness(p,r),r,limit,profile=p3.PROFILE)
        scales=_candidate(c,p,r,tasks)
        out.update(plan_fingerprint=ph,candidate_fingerprint=candidate_fingerprint(c),resource_fingerprint=rh,
                   assignment_fingerprint=p['assignment_fingerprint'],original_trajectory_fingerprint=p['trajectory_fingerprint'],
                   trial_id=digest({'plan':ph,'candidate':c,'resources':rh,'limits':limit,'version':VERSION}),limits=limit)
        if measurements is not None:measurements['validation_seconds']=time.perf_counter()-started
        for side, coefficients, starts, charges in (
            ('baseline',{tid:1 for tid in tasks},{tid:0 for tid in tasks},{tid:copy.deepcopy(t['charge']) for tid,t in tasks.items()}),
            ('candidate',scales,c['start_offsets_by_task'],c['charge_windows_by_task'])):
            stage={};began=time.perf_counter();model=SpeedMotion(tasks,drones,coefficients)
            try:
                value=p1._execute(p,drones,orders,tasks,r,starts,charges,config,limit,deadline,
                                  scope=SCOPE,measurements=stage,research_motion=model)
            except p0.Rejection as exc:
                value={'execution_status':exc.status,'reasons':[{'code':exc.code,'message':str(exc)}],
                       'events':[],'trajectories':{k:[] for k in drones},'conflict_analysis':None,
                       'declared_model_constraints_satisfied':False}
            if time.perf_counter()>deadline:
                value['execution_status']='ABORTED';value['declared_model_constraints_satisfied']=False
                value['reasons'].append({'code':'POST_EXECUTION_WALL_LIMIT','message':'Research execution/detection returned after original budget'})
            value['coverage_status']='FULL' if value['conflict_analysis'] is not None else 'PARTIAL' if value['events'] else 'NOT_EXECUTED'
            value['fleet_pair_count']=len(drones)*(len(drones)-1)//2
            value['execution_model']={'version':VERSION,'parent_plan_fingerprint':ph,'source_candidate_fingerprint':None if side=='baseline' else candidate_fingerprint(c),
                                      'effective_motion_fingerprint':digest(model.evidence),'task_motion_evidence':model.evidence,
                                      'fixed_start_offsets':copy.deepcopy(starts),'fixed_charge_windows':copy.deepcopy(charges)}
            out[side]=value
            if measurements is not None:
                stage['execution_seconds']=time.perf_counter()-began;measurements[side]=stage
        a,b=out['baseline'],out['candidate'];out['status']=b['execution_status'];out['reasons']=copy.deepcopy(b['reasons'])
        if all(out[s]['coverage_status']=='FULL' for s in ('baseline','candidate')):
            out['comparison']=_comparison(a['conflict_analysis'],b['conflict_analysis'])
            out['comparison'].update(order_denominator=len(orders),
                on_time_before=sum(not x['late_delivered'] for x in a['order_results'] if x['state']=='DELIVERED'),
                on_time_after=sum(not x['late_delivered'] for x in b['order_results'] if x['state']=='DELIVERED'),
                modeled_distance_change_m=sum(v['distance_m'] for v in b['energy_balance'].values())-sum(v['distance_m'] for v in a['energy_balance'].values()))
        if out['status'] in ('FAILED','ABORTED'):
            out['evaluation']='REJECTED' if out['status']=='FAILED' else 'UNVERIFIED'
        elif b['coverage_status']=='FULL' and b['conflict_analysis']['events']:
            out['evaluation']='REJECTED'
            out['reasons'].append({'code':'PROXIMITY_REMAINS_OR_NEW','message':'Execution completion is not conflict clearance'})
        elif out['comparison'] is not None and a['execution_status']=='COMPLETE' and b['execution_status']=='COMPLETE' and \
             b['declared_model_constraints_satisfied'] and not a['conflict_analysis']['unknown'] and \
             out['comparison']['new_event_count']==0 and out['comparison']['unknown_pair_seconds_change']<=0 and \
             all(a['constraint_summary'][k]=='PASS' for k in ('time_and_deadlines','energy_reserve','station_resources','full_trajectory_coverage','fixed_assignments')):
            out['evaluation']='PASS'
        else:
            out['reasons'].append({'code':'EXECUTION_EVIDENCE_INCOMPLETE','message':'No pass without complete comparable baseline and candidate evidence'})
    except p0.Rejection as exc:
        out['status']=exc.status;out['reasons'].append({'code':exc.code,'message':str(exc)})
    except (KeyError,TypeError,ValueError,IndexError,AttributeError,OverflowError) as exc:
        out['status']='UNVERIFIED';out['reasons'].append({'code':'INPUT_SCHEMA','message':str(exc)})
    if measurements is not None:measurements['total_seconds']=time.perf_counter()-started
    return out
