"""Bounded wait-cost descent with optional rejection-only research acceleration.

Same Context/P3 execution, routes, samples and thresholds. Preview can REJECT
from timing/resource facts or a certified flight-node proximity witness; it can
never accept. Every new accepted timetable is fully replayed on the whole fleet.
"""
import collections
import copy
from dataclasses import asdict,dataclass
from fractions import Fraction
import json
import math
import time
from types import SimpleNamespace

from algorithms.trajectory_conflicts import digest,finite,to_enu
from backend import fixed_plan_replay as p0
from backend import fixed_plan_replay_p1 as p1
from backend import vertical_fixed_plan as vf
from backend.multi_task_staggering import vector_identity
from backend.residual_stagger_refinement import _record,hard_valid
from experiments.resource_reference import check_resources

VERSION='zero-conflict-wait-cost-v1'
FORMAT='mozi-zero-conflict-wait-cost-request-v1'
require=p0._require
shift=lambda at,wait:float(Fraction(str(at))+Fraction(str(wait)))


@dataclass(frozen=True)
class CostPolicy:
    step_seconds:float=1
    max_wait_seconds:float=38
    max_proposals:int=72
    max_rounds:int=3
    wall_seconds:float=180
    full_cache_entries:int=4
    pair_cache_entries:int=1024

    def validate(self):
        require(finite(self.step_seconds) and 0<self.step_seconds<=4 and finite(self.max_wait_seconds) and
            self.step_seconds<=self.max_wait_seconds<=120,'COST_GRID','Explicit positive finite grid required')
        require(type(self.max_proposals) is int and 1<=self.max_proposals<=128 and
            type(self.max_rounds) is int and 1<=self.max_rounds<=8 and finite(self.wall_seconds) and 0<self.wall_seconds<=600 and
            type(self.full_cache_entries) is int and 0<=self.full_cache_entries<=4 and
            type(self.pair_cache_entries) is int and 0<=self.pair_cache_entries<=2048,
            'COST_BUDGET','Bounded proposals, time and local cache required')


def fingerprint(request):return digest({k:v for k,v in request.items() if k!='payload_fingerprint'})


def make_request(context,seed,baseline,policy):
    policy.validate()
    q={'format':FORMAT,'version':VERSION,'context_fingerprint':context.context_hash,
       'seed_candidate_fingerprint':seed['candidate']['payload_fingerprint'],
       'seed_result_fingerprint':seed['result']['result_fingerprint'],
       'baseline_result_fingerprint':baseline['result']['result_fingerprint'],
       'policy':asdict(policy),'objective':['TOTAL_EXPLICIT_TASK_WAIT_SECONDS','TOTAL_DELIVERY_DELTA_SECONDS'],
       'acceptance':'COMPLETE_ALL_TASKS_ALL_PAIRS_ZERO_PROXIMITY_ZERO_UNKNOWN_ALL_ORDERS_ONTIME_ALL_HARD_CONSTRAINTS',
       'source':'TASK42_NEW_SYNTHETIC_WAIT_COST_RESEARCH_NO_RUNTIME_CHANGE'}
    q['payload_fingerprint']=fingerprint(q);return q


def neighborhood(plan,vector,policy):
    """Same finite operator order in plain and accelerated modes, duplicates too."""
    step=Fraction(str(policy.step_seconds));levels=sorted({w for w in vector.values() if w>0})
    for level in dict.fromkeys([*levels[:6],*levels[-1:]]):
        yield {'kind':'SUFFIX_REDUCTION','threshold_seconds':level}, {
            tid:shift(w,-step) if w>=level else w for tid,w in vector.items()}
    high=sorted(plan['task_order'],key=lambda d:(-sum(vector[t] for t in plan['task_order'][d]),d))
    positive=[d for d in high if all(vector[t]>0 for t in plan['task_order'][d])]
    low=min(positive,key=lambda d:(sum(vector[t] for t in plan['task_order'][d]),d)) if positive else None
    for did in high[:4]:
        v=dict(vector)
        for tid in plan['task_order'][did]:v[tid]=shift(v[tid],-step)
        yield {'kind':'CHAIN_REDUCTION','drone_id':did},v
    for did in high[:2]:
        for tid in plan['task_order'][did]:
            yield {'kind':'TASK_REDUCTION','task_id':tid},{**vector,tid:shift(vector[tid],-step)}
    for kind in ('PAIR_TRANSFER','CHAIN_SWAP'):
        for did in high[:2]:
            if low is None or low==did:continue
            a,b=plan['task_order'][did],plan['task_order'][low]
            if len(a)!=len(b):continue
            v=dict(vector)
            for x,y in zip(a,b):
                v[x],v[y]=(shift(vector[x],-step),shift(vector[y],step)) if kind=='PAIR_TRANSFER' else (vector[y],vector[x])
            yield {'kind':kind,'from_drone':did,'to_drone':low},v
    for did in high[:2]:
        chain=plan['task_order'][did]
        if len(chain)==2:
            a,b=chain
            yield {'kind':'INTRA_CHAIN_REBALANCE','drone_id':did}, {
                **vector,a:shift(vector[a],-step),b:shift(vector[b],step)}


def acceptable(row,context):
    if not hard_valid(row):return False
    e=row['execution'];m=row['metrics'];cf=e.get('conflict_analysis')
    return cf is not None and not cf['events'] and not cf['unknown'] and e.get('declared_model_constraints_satisfied') is True and \
        m['completed_tasks']==len(context.tasks) and m['on_time_orders']==len(context.orders) and \
        m['pairs']==len(context.drones)*(len(context.drones)-1)//2 and m['ledger_complete']


def objective(row,vector):
    m=row['metrics']
    return (m['total_wait_seconds'],m['total_delivery_delta_seconds'],tuple(vector[k] for k in sorted(vector)))


def compact(row):
    e=row.get('execution');cf=e.get('conflict_analysis') if e else None
    return {'classification':row['classification'],'metrics':row.get('metrics'),'reasons':row['reasons'],
        'result_fingerprint':row['result_fingerprint'],'constraints':e.get('constraint_summary') if e else None,
        'known_intervals':[{k:v[k] for k in ('pair','start','end')} for v in cf['events']] if cf else None,
        'actual_execution_status':e.get('execution_status') if e else None}


class RejectionPreview:
    """Cached original clock/ENU cells. Never an alternative acceptance detector."""
    def __init__(self,context,baseline,capacity):
        self.ctx=context;self.ms=copy.deepcopy(baseline['result']['execution']['milestones'])
        self.cells={};self.pair_cache=collections.OrderedDict();self.capacity=capacity;self.pair_hits=0
        self.shifted_cells=collections.OrderedDict();self.shifted_hits=0
        # Only source-bound motion is certified ENU-linear at these nodes. The
        # native P3 WGS84 interpolator receives time/resource screening only.
        if context.source_bound:
            for tid,ev in baseline['result']['execution']['motion_evidence'].items():
                cells=[]
                for edge in ev['phase_segments']:
                    if edge['kind'] not in ('HORIZONTAL','LAYER_CRUISE'):continue
                    if not 0<edge['end']-edge['start']<=context.config.max_gap_s:continue
                    cells.append((edge['start'],edge['end'],to_enu(edge['start_position'],context.config),
                        to_enu(edge['end_position'],context.config),edge['start_position'],edge['end_position']))
                self.cells[tid]=tuple(cells)

    def calendar(self,waits):
        ctx=self.ctx;charges={tid:t['charge'] for tid,t in ctx.tasks.items()}
        if ctx.source_bound:
            clock={tid:{k:shift(at,waits[tid]) for k,at in m.items()} for tid,m in self.ms.items()}
            actions,ms=vf.VerticalMotion.compile(SimpleNamespace(ms=clock),ctx.plan,ctx.tasks,
                                                 {tid:0 for tid in ctx.tasks},charges)
        else:actions,ms=p1._compile(ctx.plan,ctx.tasks,waits,charges)
        for tid,m in ms.items():
            order=ctx.orders[ctx.tasks[tid]['order_id']]
            if m['task_start']<order['release_at']:
                return {'code':'ORDER_NOT_RELEASED','task_id':tid,'predicted_start':m['task_start'],'release_at':order['release_at'],'unit':'simulation_seconds'}
            if m['delivered_at']>order['deadline_at']:
                return {'code':'DEADLINE_MISSED','task_id':tid,'predicted_delivery':m['delivered_at'],'deadline_at':order['deadline_at'],'unit':'simulation_seconds','actual_delivery_not_executed':True}
        template=copy.deepcopy(ctx.resources);template.update(required_activities=actions,reservations=actions)
        reference=check_resources(template)
        if reference['status']=='FAIL':return {'code':'RESOURCE_REFERENCE_FAIL','violations':reference['violations']}
        # UNVERIFIED does not become a false safe result; defer to full replay.
        return None

    def _shifted(self,tid,wait):
        key=(tid,float(wait))
        if key in self.shifted_cells:
            self.shifted_hits+=1;self.shifted_cells.move_to_end(key);return self.shifted_cells[key]
        result=tuple((shift(c[0],wait),shift(c[1],wait),*c[2:],c[0],c[1]) for c in self.cells[tid])
        self.shifted_cells[key]=result
        if len(self.shifted_cells)>256:self.shifted_cells.popitem(last=False)
        return result

    def _pair(self,a,wa,b,wb):
        key=(a,float(wa),b,float(wb))
        if key in self.pair_cache:
            self.pair_hits+=1;self.pair_cache.move_to_end(key);return copy.deepcopy(self.pair_cache[key])
        left,right=self._shifted(a,wa),self._shifted(b,wb);i=j=0;witness=None;cfg=self.ctx.config
        while i<len(left) and j<len(right):
            x,y=left[i],right[j];xa,xb=x[:2];ya,yb=y[:2]
            lo,hi=max(xa,ya),min(xb,yb)
            if lo<=hi:
                # lo/hi is an actual retimed motion-node timestamp of one UAV.
                # Context checkpoints guarantee a full-fleet SAMPLE at that
                # time. No across-gap interpolation or arbitrary physical point.
                for at in dict.fromkeys((lo,hi)):
                    fx=(at-xa)/(xb-xa);fy=(at-ya)/(yb-ya)
                    p=tuple(u+(v-u)*fx for u,v in zip(x[2],x[3]));q=tuple(u+(v-u)*fy for u,v in zip(y[2],y[3]))
                    horizontal=math.hypot(p[0]-q[0],p[1]-q[1]);vertical=abs(p[2]-q[2])
                    # 0.1mm is a conservative round-trip guard, not a changed
                    # threshold. Boundary/uncertain cases go to full replay.
                    if horizontal<cfg.horizontal_m-1e-4 and vertical<cfg.vertical_m-1e-4:
                        witness={'code':'KNOWN_NODE_PROXIMITY','task_pair':[a,b],
                            'pair':[self.ctx.tasks[a]['drone_id'],self.ctx.tasks[b]['drone_id']],
                            'time':at,'horizontal_m':horizontal,'vertical_m':vertical,
                            'positions_enu_m':[p,q],'fractions':[fx,fy],
                            'original_cells':[{'start':x[6],'end':x[7],'positions':[x[4],x[5]],'wait':wa},
                                              {'start':y[6],'end':y[7],'positions':[y[4],y[5]],'wait':wb}],
                            'evidence':'Retimed certified ENU flight cells; endpoint time is guaranteed full-executor motion checkpoint/SAMPLE'}
                        break
            if witness:break
            if xb<=yb:i+=1
            else:j+=1
        if self.capacity:
            self.pair_cache[key]=copy.deepcopy(witness)
            if len(self.pair_cache)>self.capacity:self.pair_cache.popitem(last=False)
        return witness

    def reject(self,waits,current):
        try:
            reason=self.calendar(waits)
            if reason:return reason
        except p0.Rejection as exc:return {'code':exc.code,'message':str(exc),'model_status':exc.status}
        ids=sorted(self.cells)
        for i,a in enumerate(ids):
            for b in ids[i+1:]:
                if self.ctx.tasks[a]['drone_id']==self.ctx.tasks[b]['drone_id']:continue
                if waits[a]==current[a] and waits[b]==current[b]:continue
                witness=self._pair(a,waits[a],b,waits[b])
                if witness:return witness
        return None


class EvaluationSession:
    """Per-search bounded caches, bound to source/model/budget/config fingerprints."""
    def __init__(self,context,baseline,policy,optimized):
        self.ctx=context;self.baseline=baseline;self.policy=policy;self.optimized=optimized
        self.stamp=self._stamp();self.full_cache=collections.OrderedDict();self.preview_cache={}
        self.preview=RejectionPreview(context,baseline,policy.pair_cache_entries) if optimized else None
        self.counts=collections.Counter();self.full_keys=set()

    def _stamp(self):
        return digest({'context':self.ctx.context_hash,'plan':self.ctx.plan,'resources':self.ctx.resources,
            'limits':self.ctx.limits,'energy':self.ctx.energy_parameters,'detector':asdict(self.ctx.config),
            'baseline':self.baseline['result']['result_fingerprint']})

    def evaluate(self,candidate,vector,current):
        start=time.perf_counter();require(self._stamp()==self.stamp,'CACHE_BINDING','Source, budget, config or model changed')
        self.ctx._validate_candidate(candidate)
        key=(vector_identity(vector),candidate['payload_fingerprint']);self.counts['evaluations_requested']+=1
        if self.optimized and key in self.full_cache:
            self.counts['full_cache_hits']+=1;self.full_cache.move_to_end(key)
            load_start=time.perf_counter();row=json.loads(self.full_cache[key])
            return row,{'path':'FULL_CACHE','cache_load_seconds':time.perf_counter()-load_start,
                'total_seconds':time.perf_counter()-start},None
        elapsed=0.
        if self.optimized:
            if key in self.preview_cache:
                self.counts['rejection_cache_hits']+=1
                return None,{'path':'REJECTION_CACHE','total_seconds':time.perf_counter()-start},copy.deepcopy(self.preview_cache[key])
            began=time.perf_counter();self.counts['prescreen_calls']+=1;reason=self.preview.reject(vector,current)
            elapsed=time.perf_counter()-began
            if reason:
                self.preview_cache[key]=copy.deepcopy(reason);self.counts['prescreen_rejected']+=1
                return None,{'path':'PRESCREEN_REJECT','prescreen_seconds':elapsed,'total_seconds':time.perf_counter()-start},reason
        timing={};full_started=time.perf_counter();row=self.ctx.evaluate(candidate,self.baseline['result'],measurements=timing)
        self.counts['full_executions']+=1;self.full_keys.add(key)
        timing['full_call_wall_seconds']=time.perf_counter()-full_started
        timing['executor_seconds']=timing['total_seconds'];timing['prescreen_seconds']=elapsed;timing['path']='FULL_EXECUTION'
        if self.optimized and self.policy.full_cache_entries:
            store_start=time.perf_counter()
            # JSON bytes are immutable and preserve every execution field. A
            # cache hit parses a fresh tree, so callers cannot mutate the cache.
            # This avoids deep-copying thousands of nested order-state maps.
            self.full_cache[key]=json.dumps(row,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode('utf8')
            if len(self.full_cache)>self.policy.full_cache_entries:self.full_cache.popitem(last=False)
            timing['cache_store_seconds']=time.perf_counter()-store_start
        timing['total_seconds']=time.perf_counter()-start
        return row,timing,None


def optimize(context,seed,baseline,request,*,optimized=True,measurements=None):
    began=time.perf_counter();times=measurements if measurements is not None else {}
    out={'version':VERSION,'status':'UNVERIFIED','reasons':[],'rounds':[],'proposals':[],
        'selected':None,'stop_reason':None,'global_optimality_proven':False}
    try:
        require(isinstance(request,dict) and request.get('format')==FORMAT and request.get('version')==VERSION and
            request.get('payload_fingerprint')==fingerprint(request),'COST_BINDING','Bound request required')
        policy=CostPolicy(**request['policy']);policy.validate();vector=_record(context,seed);base_vector=_record(context,baseline)
        require(acceptable(seed['result'],context) and all(w==0 for w in base_vector.values()),'ZERO_SEED_REQUIRED','Complete zero/unknown-free seed and original baseline required')
        require(request==make_request(context,seed,baseline,policy),'COST_BINDING','Wrong source, seed, model or objective')
        require(all(w<=policy.max_wait_seconds for w in vector.values()),'COST_GRID','Seed outside explicit bounds')
        deadline=began+policy.wall_seconds;session=EvaluationSession(context,baseline,policy,optimized)
        times['binding_and_index_seconds']=time.perf_counter()-began
        current=seed;initial_total=sum(vector.values());seen=set();number=0
        for round_index in range(policy.max_rounds):
            best=current;best_vector=vector
            rr={'round':round_index+1,'before_wait_seconds':sum(vector.values()),'before_candidate':current['candidate']['payload_fingerprint']}
            out['rounds'].append(rr)
            for move,proposal in neighborhood(context.plan,vector,policy):
                if number>=policy.max_proposals:out['stop_reason']='PROPOSAL_LIMIT';break
                if time.perf_counter()>deadline:out['stop_reason']='SEARCH_WALL_LIMIT';break
                number+=1
                proposal={tid:float(w) for tid,w in proposal.items()}
                identity=vector_identity(proposal) if all(0<=w<=policy.max_wait_seconds for w in proposal.values()) else None
                entry={'position':number,'round':round_index+1,'move':move,'vector_fingerprint':identity,'accepted':False}
                out['proposals'].append(entry)
                if any(w<0 or w>policy.max_wait_seconds for w in proposal.values()) or sum(proposal.values())>initial_total:
                    entry['path']='GRID_OR_TOTAL_BOUND';continue
                if proposal==vector:entry['path']='UNCHANGED';continue
                entry['duplicate_vector']=identity in seen;seen.add(identity)
                c=context.candidate(proposal,candidate_id='COST_'+identity[:20],
                    reasons={tid:'TASK42 explicit absolute fixed timetable; same service/route/charge' for tid in proposal})
                row,timing,reason=session.evaluate(c,proposal,vector)
                times.setdefault('proposals',[]).append({'position':number,**timing})
                entry.update(path=timing['path'],candidate_fingerprint=c['payload_fingerprint'],rejection_evidence=reason,
                    full_result=compact(row) if row is not None else None)
                if row is not None and acceptable(row,context):
                    entry['accepted']=True
                    if objective(row,proposal)<objective(best['result'],best_vector):
                        best={'candidate':c,'result':row};best_vector=proposal;entry['new_best']=True
                        out['best_found_position']=number
            rr.update(after_wait_seconds=sum(best_vector.values()),after_candidate=best['candidate']['payload_fingerprint'])
            if best is current:
                if out['stop_reason'] is None:out['stop_reason']='NO_ZERO_COST_IMPROVEMENT'
                break
            current,vector=best,best_vector
            if out['stop_reason'] is not None:break
        out['selected']=current;out['status']='IMPROVED' if current is not seed else 'NO_IMPROVEMENT'
        out['stop_reason']=out['stop_reason'] or 'ROUND_LIMIT'
        if time.perf_counter()>deadline:out['stop_reason']='SEARCH_WALL_LIMIT'
        out['counts']={'raw_proposals':number,'unique_vectors':len(seen),
            'duplicate_proposals':sum(e.get('duplicate_vector',False) for e in out['proposals']),
            **dict(session.counts),'unique_full_vectors':len(session.full_keys),
            'pair_cache_hits':session.preview.pair_hits if session.preview else 0,
            'shifted_cell_cache_hits':session.preview.shifted_hits if session.preview else 0}
        out['decision_fingerprint']=digest({'version':VERSION,'request':fingerprint(request),'rounds':out['rounds'],
            'trace':[(e['vector_fingerprint'],e['accepted']) for e in out['proposals']],
            'selected_candidate':current['candidate']['payload_fingerprint'],'selected_result':current['result']['result_fingerprint'],
            'stop_reason':out['stop_reason']})
    except p0.Rejection as exc:
        out['status']='ABORTED' if exc.status=='ABORTED' else 'UNVERIFIED';out['reasons'].append({'code':exc.code,'message':str(exc)})
    except (KeyError,TypeError,ValueError,AttributeError,IndexError) as exc:
        out['reasons'].append({'code':'COST_SCHEMA','message':str(exc)})
    times['total_seconds']=time.perf_counter()-began
    out['result_fingerprint']=digest(out)
    return out
