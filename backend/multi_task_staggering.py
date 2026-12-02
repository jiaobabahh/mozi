"""Explicit synthetic multi-task waits, using the existing fixed-plan clock.

No dispatcher, history writer, API, changed motion law, or automatic chain repair.
Search is bounded constructive enumeration, not a global optimality claim.
"""
import copy
from dataclasses import dataclass, asdict
from fractions import Fraction
import time

from algorithms.trajectory_conflicts import digest, finite
from algorithms.predeparture_delay import _comparison
from backend import fixed_plan_replay as p0
from backend import fixed_plan_replay_p1 as p1
from backend import fixed_plan_replay_p2 as p2
from backend import fixed_plan_replay_p3 as p3
from backend import vertical_fixed_plan as vf
from backend import vertical_energy as energy
from backend.unified_deconfliction import UnifiedMotion, SCOPE

VERSION = 'multi-task-staggering-v1'
FORMAT = 'mozi-explicit-multi-task-wait-v1'
ANCHOR = 'TASK_START_BEFORE_PICKUP_SERVICE'
RULE = 'EXPLICIT_ABSOLUTE_OFFSETS_NO_EXECUTOR_PROPAGATION'
require = p0._require


@dataclass(frozen=True)
class SearchPolicy:
    step_seconds: float = 2
    max_wait_seconds: float = 38
    max_candidates: int = 24
    wall_seconds: float = 180

    def validate(self):
        require(finite(self.step_seconds) and finite(self.max_wait_seconds) and
                0 < self.step_seconds <= self.max_wait_seconds <= 120 and
                Fraction(str(self.max_wait_seconds)) / Fraction(str(self.step_seconds)) <= 120,
                'WAIT_RANGE', 'Explicit bounded positive wait grid required')
        require(type(self.max_candidates) is int and 1 <= self.max_candidates <= 128 and
                finite(self.wall_seconds) and 0 < self.wall_seconds <= 600,
                'SEARCH_LIMITS', 'Bounded search count and wall time required')


def fingerprint(value):
    return digest({k: v for k, v in value.items() if k != 'payload_fingerprint'})


class WaitMotion(UnifiedMotion):
    """Reuse certified source geometry; explicitly translate successor nodes too.

    UnifiedMotion only admits primary waits. Here it runs with NO controls, then
    the new, separately authorized absolute vector changes time, never position.
    Ground occupation still comes from VerticalMotion.compile and actual events.
    """
    def __init__(self, context, waits):
        p, tasks = context.plan, context.tasks
        zero = {tid: 0 for tid in tasks}
        super().__init__(p, tasks, context.drones, context.sp, context.missions,
                         context.model, context.config, context.prior, (), zero,
                         {tid: 1 for tid in tasks})
        for tid, task in sorted(tasks.items()):
            wait = waits[tid]
            old = copy.deepcopy(self.ms[tid]); start = old['task_start']
            # A primary has a certified stationary WAIT prefix; a successor's
            # ground waiting interval is proven by compile against prior READY.
            if wait and task['predecessor_id'] is None:
                require(any(e['kind'] == 'WAIT' and e['end'] == start and
                            e['start_position'] == e['end_position'] == task['home_position']
                            for e in self.evidence[tid]['phase_segments']),
                        'WAIT_POSITION_UNVERIFIED', 'No certified stationary pre-pickup wait')
            def shift(at):
                return float(Fraction(str(at)) + Fraction(str(wait))) if at >= start else at
            for row in self.rows[tid]: row['time'] = shift(row['time'])
            for edge in self.evidence[tid]['phase_segments']:
                edge['start'], edge['end'] = shift(edge['start']), shift(edge['end'])
            for node in self.evidence[tid]['node_mapping']:
                node['candidate_time'] = shift(node['candidate_time'])
            self.ms[tid] = {key: shift(at) for key, at in old.items()}
            self.times[tid] = [row['time'] for row in self.rows[tid]]
            self.controls[tid] = {'wait_seconds': wait, 'horizontal_speed_scale': 1,
                'original_milestones': old, 'executed_milestones': self.ms[tid]}
        self.energy_model = energy.FleetEnergy(self, context.energy_parameters)


class Context:
    """Private validated, copied research snapshot, scoped to one search/run.

    Accept either native P3 or the existing source-bound Task38 vertical carrier.
    The latter uses its original no-vertical baseline and original synthetic
    meter, not a falsely re-signed P3 plan or a transfer of a legacy PASS.
    """
    def __init__(self, original, *, energy_parameters=None):
        self.original = copy.deepcopy(original)
        require(isinstance(original, dict), 'INPUT_SCHEMA', 'Frozen input object required')
        self.source_bound = original.get('plan', {}).get('format') == vf.FORMAT
        if self.source_bound:
            self.original = energy.canonical_original(self.original)
            self.plan, c, self.resources = (self.original[k] for k in ('plan', 'candidate', 'resources'))
        else:
            require(set(original) == {'plan','resources','limits'}, 'INPUT_SCHEMA', 'Native P3 input fields required')
            self.plan, _, self.resources = p2.canonical_inputs(original['plan'], {}, original['resources'])
            self.original.update(plan=self.plan, resources=self.resources)
        self.limits = copy.deepcopy(self.original['limits'])
        require(set(self.limits) == set(p0.LIMITS) and all(finite(v) and 0 < v <= p0.LIMITS[k]
                for k,v in self.limits.items()) and all(type(self.limits[k]) is int for k in ('max_events','max_output_points')),
                'INVALID_LIMITS', 'Original execution budgets cannot be expanded')
        self.plan_hash, self.resources_hash = digest(self.plan), digest(self.resources)
        self.input_hash = digest(self.original)
        self.energy_parameters = energy.validate_model(energy_parameters) if self.source_bound else None
        witness = vf.validation_witness(self.plan, self.resources)
        if not self.source_bound:
            witness.update(format=p3.CANDIDATE_FORMAT, execution_version=p3.VERSION)
        self.config, self.drones, self.orders, self.tasks, *_ = p1._validate(
            self.plan, witness, self.resources, self.limits, profile=vf.PROFILE if self.source_bound else p3.PROFILE)
        if self.source_bound:
            bundle = self.original['source_bundle']
            vf._validate_candidate(c, self.plan, self.resources, bundle, self.tasks)
            self.sp,self.missions,self.model,self.prior,_ = vf._source_check(
                self.plan,c,bundle,self.config,self.tasks,time.perf_counter()+self.limits['wall_seconds'],{})
        self.context_hash = digest({'version':VERSION,'input':self.input_hash,'energy':self.energy_parameters})

    def candidate(self, waits, *, candidate_id='explicit', reasons=None):
        require(isinstance(waits, dict) and set(waits) <= set(self.tasks), 'TASK_OWNERSHIP', 'Unknown wait task')
        full = {tid: waits.get(tid, 0) for tid in sorted(self.tasks)}
        c = {'format':FORMAT,'version':VERSION,'candidate_id':candidate_id,
            'context_fingerprint':self.context_hash,'parent_plan_fingerprint':self.plan_hash,
            'resource_fingerprint':self.resources_hash,'assignment_fingerprint':self.plan['assignment_fingerprint'],
            'trajectory_fingerprint':self.plan['trajectory_fingerprint'],'wait_anchor':ANCHOR,'timing_policy':RULE,
            'adjustments':[{'drone_id':self.tasks[tid]['drone_id'],'task_id':tid,'wait_seconds':w}
                           for tid,w in full.items() if w != 0],
            'fixed_schedule':{tid:{'drone_id':self.tasks[tid]['drone_id'],
                'original_task_start':self.tasks[tid]['task_start'],
                'candidate_task_start':self.tasks[tid]['task_start']+w,
                'wait_seconds':w,'predecessor_id':self.tasks[tid]['predecessor_id'],
                'locked_charge':copy.deepcopy(self.tasks[tid]['charge']),
                'reason':(reasons or {}).get(tid,'EXPLICIT_WAIT' if w else 'UNCHANGED')}
                for tid,w in full.items()}}
        c['payload_fingerprint'] = fingerprint(c)
        return c

    def _validate_candidate(self, c):
        require(digest(self.plan) == self.plan_hash and digest(self.resources) == self.resources_hash,
                'CONTEXT_MUTATED', 'Validated context must remain frozen')
        require(isinstance(c,dict) and c.get('format') == FORMAT and c.get('version') == VERSION and
                c.get('payload_fingerprint') == fingerprint(c), 'CANDIDATE_BINDING', 'Versioned candidate checksum mismatch')
        require(c.get('context_fingerprint') == self.context_hash and c.get('parent_plan_fingerprint') == self.plan_hash and
                c.get('resource_fingerprint') == self.resources_hash and
                c.get('assignment_fingerprint') == self.plan['assignment_fingerprint'] and
                c.get('trajectory_fingerprint') == self.plan['trajectory_fingerprint'],
                'PLAN_BINDING_MISMATCH', 'Wrong plan, resources, geometry, fixed allocation or model')
        require(c.get('wait_anchor') == ANCHOR and c.get('timing_policy') == RULE,
                'WAIT_ANCHOR', 'No implicit propagation or release-time modification')
        rows = c.get('fixed_schedule')
        require(isinstance(rows,dict) and set(rows) == set(self.tasks), 'INCOMPLETE_TASK_CHAIN', 'Complete fixed timetable required')
        waits = {}
        for tid,t in sorted(self.tasks.items()):
            row = rows[tid]; w = row['wait_seconds']
            require(finite(w) and 0 <= w <= 120, 'WAIT_RANGE', 'Finite absolute wait <=120 seconds required')
            require(row['drone_id'] == t['drone_id'] and row['predecessor_id'] == t['predecessor_id'] and
                    row['original_task_start'] == t['task_start'] and row['candidate_task_start'] == t['task_start']+w and
                    row['locked_charge'] == t['charge'] and isinstance(row['reason'],str) and row['reason'],
                    'TASK_OWNERSHIP', 'Schedule must explicitly bind task, owner, predecessor and unchanged charge')
            waits[tid] = w
        expected = [{'drone_id':self.tasks[tid]['drone_id'],'task_id':tid,'wait_seconds':w}
                    for tid,w in waits.items() if w != 0]
        require(c.get('adjustments') == expected, 'DUPLICATE_CONTROL', 'Adjustment list must equal full schedule, once per task')
        require(set(c) == set(self.candidate({})), 'INPUT_SCHEMA', 'No hidden candidate fields')
        return waits

    def evaluate(self, candidate, baseline=None, *, measurements=None):
        start = time.perf_counter(); timing = measurements if measurements is not None else {}
        row = {'classification':'UNVERIFIED','execution':None,'comparison':None,'reasons':[],
               'candidate_fingerprint':fingerprint(candidate),'context_fingerprint':self.context_hash}
        try:
            waits = self._validate_candidate(candidate); timing['candidate_validation_seconds'] = time.perf_counter()-start
            motion = WaitMotion(self,waits) if self.source_bound else None
            timing['motion_seconds'] = time.perf_counter()-start-timing['candidate_validation_seconds']
            charges = {tid:copy.deepcopy(t['charge']) for tid,t in self.tasks.items()}
            e = p1._execute(self.plan,self.drones,self.orders,self.tasks,self.resources,
                {tid:0 for tid in self.tasks} if motion else waits,charges,self.config,self.limits,
                start+self.limits['wall_seconds'],scope=SCOPE,measurements=timing,research_motion=motion)
            e['coverage_status'] = 'FULL' if e['conflict_analysis'] is not None else 'PARTIAL' if e['events'] else 'NOT_EXECUTED'
            if motion:
                energy.EnergyContext(self.input_hash,self.energy_parameters,fingerprint(candidate)).label(e,motion,self.tasks)
                e['motion_evidence'] = motion.evidence
                checked = [v for v in e['events'] if v['kind'] == 'RESEARCH_MOTION']
                require(not any(v['observed_position'] != v['motion_evidence']['expected_position'] for v in checked),
                        'MOTION_NODE_MISMATCH', 'Retained geometry checkpoint differs')
            row['execution'] = e
            full = e['coverage_status'] == 'FULL'
            summary = e['constraint_summary']
            hard = all(summary[k] == 'PASS' for k in ('time_and_deadlines','energy_reserve','station_resources',
                       'full_trajectory_coverage','fixed_assignments')) and e['execution_status'] == 'COMPLETE'
            cmp = _comparison(baseline['execution']['conflict_analysis'],e['conflict_analysis']) if full and baseline and baseline['execution'].get('conflict_analysis') else None
            row['comparison'] = cmp
            new = cmp['new_event_count'] if cmp else 0
            row['hard_constraints_pass'] = hard
            if e['execution_status'] == 'ABORTED' or time.perf_counter()-start > self.limits['wall_seconds']:
                row['classification'] = 'ABORTED'
            elif e['execution_status'] == 'FAILED' or any(summary[k] == 'FAIL' for k in ('time_and_deadlines','energy_reserve','station_resources')):
                row['classification'] = 'REJECTED'
            elif full and hard and not e['conflict_analysis']['unknown']:
                row['classification'] = 'PASS' if not e['conflict_analysis']['events'] and not new else 'PARTIAL_IMPROVEMENT' if cmp and cmp['candidate_event_count'] < cmp['baseline_event_count'] else 'CONFLICT_REMAINS'
            row['reasons'] = copy.deepcopy(e['reasons'])
            if full and e['conflict_analysis']['events']:row['reasons'].append({'code':'REMAINING_PROXIMITY'})
            if new:row['reasons'].append({'code':'NEW_PROXIMITY','count':new})
            if cmp and cmp['unknown_pair_seconds_change'] > 0:row['classification']='UNVERIFIED';row['reasons'].append({'code':'UNKNOWN_INCREASE'})
            row['metrics'] = execution_metrics(e, waits, self.plan, baseline)
        except p0.Rejection as exc:
            row['classification'] = 'ABORTED' if exc.status == 'ABORTED' else 'REJECTED' if exc.status == 'FAILED' else 'UNVERIFIED'
            row['reasons'].append({'code':exc.code,'message':str(exc)})
        except (KeyError,ValueError,TypeError,IndexError,AttributeError,OverflowError) as exc:
            row['reasons'].append({'code':'INPUT_SCHEMA','message':str(exc)})
        timing['total_seconds'] = time.perf_counter()-start
        row['result_fingerprint'] = digest(row)
        return row


def execution_metrics(e, waits, plan, baseline):
    full=e['coverage_status']=='FULL';cf=e['conflict_analysis'];old=baseline['execution'] if baseline else None
    completed={v['task_id'] for v in e['events'] if v['kind']=='TURNAROUND_COMPLETE'}
    deltas=[]
    for tid,m in sorted(e['milestones'].items()):
        prior=old['milestones'].get(tid) if old else None
        deltas.append({'task_id':tid,'wait_seconds':waits[tid],
            'delivered_delta_seconds':m['delivered_at']-prior['delivered_at'] if prior and full else None,
            'return_delta_seconds':m['station_arrival']-prior['station_arrival'] if prior and full else None})
    return {'completed_tasks':len(completed),'all_tasks':len(plan['tasks']),
        'on_time_orders':sum(o['state']=='DELIVERED' and not o['late_delivered'] for o in e['order_results']),
        'all_orders':len(plan['orders']),'events':len(e['events']),'points':sum(map(len,e['trajectories'].values())),
        'reservations':len(e['executed_reservations']),'ledger_rows':len(e['resource_ledger']),
        'ledger_complete':full and e.get('executed_resource_reference',{}).get('status')=='PASS' and not e['unreleased_resources'],
        'coverage':e['coverage_status'],'conflicts':len(cf['events']) if cf else None,
        'conflict_pair_seconds':sum(v['end']-v['start'] for v in cf['events']) if cf else None,
        'conflict_pairs':len({tuple(v['pair']) for v in cf['events']}) if cf else None,
        'unknown_pair_seconds':cf['stats']['unknown_pair_seconds'] if cf else None,
        'pairs':cf['stats']['candidate_pairs'] if cf else None,'total_wait_seconds':sum(waits.values()),
        'task_changes':deltas,'total_delivery_delta_seconds':sum(v['delivered_delta_seconds'] for v in deltas) if old and full else None,
        'total_model_drain_pp':sum(v['flight_drain_percentage_points'] for v in e.get('energy_balance',{}).values()),
        'wh':None}


def _score(row, vector):
    m=row['metrics']
    return (m['conflicts'],m['conflict_pair_seconds'],m['total_wait_seconds'],tuple(vector[k] for k in sorted(vector)))


def vector_identity(vector):
    """Task IDs plus exact rational seconds; 2, 2.0 share a cache key."""
    require(isinstance(vector,dict) and all(isinstance(k,str) and finite(v) and 0<=v<=120
            for k,v in vector.items()), 'WAIT_RANGE', 'Finite named wait vector required')
    return digest({tid:str(Fraction(str(w))) for tid,w in sorted(vector.items())})


def search(context, policy, *, on_result=None):
    """Bounded prefix construction plus two explicit whole-fleet schedules.

    Rank drones by baseline incident pair-duration, then ID; give rank i an
    absolute i*step offset for EVERY task in its chain. Compare every prefix on
    the full fleet, including infeasible prefixes. Never reuse a failed prefix
    as a patched execution. One uniform negative control and reverse rank are
    evaluated only if budget remains. Counts bound actual unique candidates.
    """
    policy.validate();began=time.perf_counter();deadline=began+policy.wall_seconds
    baseline_candidate=context.candidate({},candidate_id='BASELINE')
    timing={};baseline=context.evaluate(baseline_candidate,measurements=timing)
    if on_result:on_result('BASELINE',baseline_candidate,baseline,timing)
    out={'version':VERSION,'policy':asdict(policy),'context_fingerprint':context.context_hash,
         'baseline':baseline,'selected':None,'evaluated':[],'search_evaluations':0,
         'deduplicated':0,'stop_reason':None,'global_optimality_proven':False}
    if not baseline.get('execution') or not baseline['execution'].get('conflict_analysis'):
        out['stop_reason']='BASELINE_NOT_FULL';return out
    cf=baseline['execution']['conflict_analysis']
    if cf['unknown']:
        out['stop_reason']='BASELINE_UNKNOWN';return out
    if not cf['events']:
        out['stop_reason']='NO_CONFIRMED_CONFLICT';return out
    incidence={did:0. for did in context.drones}
    for ev in cf['events']:
        for did in ev['pair']:incidence[did]+=ev['end']-ev['start']
    # Millisecond rounding ONLY determines a stable ranking among effectively
    # symmetric drones, not distance or event classification.
    ranking=sorted(incidence,key=lambda did:(-round(incidence[did],3),did))
    out['ranking']=[{'drone_id':d,'incident_pair_seconds':incidence[d]} for d in ranking]
    vectors=[];current={tid:0 for tid in context.tasks}
    for i,did in enumerate(ranking[1:],1):
        delay=float(i*Fraction(str(policy.step_seconds)))
        if delay>policy.max_wait_seconds:break
        for tid in context.plan['task_order'][did]:current[tid]=delay
        vectors.append(('PREFIX_'+str(i),dict(current)))
    for label,ids in [('REVERSE',list(reversed(ranking))),('UNIFORM',ranking)]:
        vector={tid:(float(i*Fraction(str(policy.step_seconds))) if label=='REVERSE' else policy.step_seconds)
                for i,did in enumerate(ids) for tid in context.plan['task_order'][did]}
        if max(vector.values())<=policy.max_wait_seconds:vectors.append((label,vector))
    seen={vector_identity({tid:0 for tid in context.tasks})};best=_score(baseline,{tid:0 for tid in context.tasks})
    for label,vector in vectors:
        if out['search_evaluations']>=policy.max_candidates:out['stop_reason']='CANDIDATE_LIMIT';break
        if time.perf_counter()>deadline:out['stop_reason']='SEARCH_WALL_LIMIT';break
        identity=vector_identity(vector)
        if identity in seen:out['deduplicated']+=1;continue
        seen.add(identity);c=context.candidate(vector,candidate_id=label,
            reasons={tid:'EXPLICIT_CHAIN_TRANSLATION rank schedule; unchanged charge; no auto propagation' for tid in vector})
        metrics={};value=context.evaluate(c,baseline,measurements=metrics)
        out['search_evaluations']+=1
        if on_result:on_result(label,c,value,metrics)
        accepted=value.get('hard_constraints_pass',False) and value.get('metrics',{}).get('unknown_pair_seconds')==0 and value['classification']!='ABORTED'
        improves=accepted and _score(value,vector)<best
        out['evaluated'].append({'candidate_id':label,'candidate_fingerprint':fingerprint(c),
            'result_fingerprint':value['result_fingerprint'],'classification':value['classification'],
            'metrics':value.get('metrics'),'reasons':value['reasons'],'retained_partial_or_pass':improves})
        if improves:
            best=_score(value,vector);out['selected']={'candidate':c,'result':value}
    if out['stop_reason'] is None:out['stop_reason']='DECLARED_ENUMERATION_EXHAUSTED'
    if time.perf_counter()>deadline:out['stop_reason']='SEARCH_WALL_LIMIT'
    out['selection_status']='IMPROVED' if out['selected'] else 'NO_IMPROVEMENT'
    out['result_fingerprint']=digest(out)
    return out
