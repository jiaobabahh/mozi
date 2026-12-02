"""Frozen archival inputs and distinct unit-test synthetic variants."""
import copy
import json
from pathlib import Path

from algorithms.trajectory_conflicts import digest
from backend.vertical_energy import FORMAT,VERSION,canonical_original,request_fingerprint
from experiments.fixed_plan_p2_fixtures import bind
from experiments.vertical_fixed_fixtures import seal_execution

PREVIOUS=Path('logs/task36-vertical-fixed-plan-20261029-01/final-study')
ELIGIBLE=('clear','already_safe','chain','charge_execute','pad_boundary','five','twenty')


def load(path):return json.loads(Path(path).read_text(encoding='utf8'))


def parameters():return load('experiments/synthetic_vertical_energy_parameters.json')


def request_for(original,previous,model):
    request={'format':FORMAT,'execution_version':VERSION,'parent_input_fingerprint':digest(canonical_original(original)),
        'previous_result_fingerprint':digest(previous),'energy_model':copy.deepcopy(model)}
    request['payload_fingerprint']=request_fingerprint(request);return request


def fixture(name='clear'):
    original=load(PREVIOUS/(name+'-input.json'));previous=load(PREVIOUS/(name+'-result.json'))
    return original,request_for(original,previous,parameters()),previous


def new_synthetic(name):
    """New TEST_ONLY input, never overwrite or relabel an archived trial."""
    original,_,previous=fixture('charge_execute' if name=='locked_full_charge' else 'chain' if name in ('preflight_charge','charging_capacity','unmodeled_slope') else 'clear')
    p,c,r=original['plan'],original['candidate'],original['resources']
    p['scenario_id']='energy-independent-test-'+name
    if name=='vertical_reserve':p['drones'][0]['battery_percent']=25.9
    elif name=='initial_low':p['drones'][0]['battery_percent']=24
    elif name=='preflight_charge':
        p['drones'][0]['battery_percent']=99.8
        next(t for t in p['tasks'] if t['id']=='T-A')['charge']={'start':0,'seconds':1}
    elif name=='charging_capacity':
        p['drones'][0]['battery_percent']=99.8
        next(t for t in p['tasks'] if t['id']=='T-A')['charge']={'start':0,'seconds':1}
        r['stations'][0]['pools']['C']=0
    elif name=='locked_full_charge':
        p['drones'][0]['battery_percent']=50
        t=next(t for t in p['tasks'] if t['id']=='T-A');drone=p['drones'][0]
        horizontal_pp=(t['motion_knots'][-1]['offset_seconds']-30)*drone['speed_mps']/1000*1.5
        next(t for t in p['tasks'] if t['id']=='T-A2')['charge']['seconds']=(100-50+horizontal_pp)/.2
    elif name=='unmodeled_slope':
        t=next(t for t in p['tasks'] if t['id']=='T-A2')
        t['dropoff_position'][2]+=10
        for knot in t['motion_knots'][1:3]:knot['position'][2]+=10
    else:raise ValueError(name)
    p,c,r=bind(p,c,r);seal_execution(c);original.update(plan=p,candidate=c,resources=r)
    # Obtain genuine unmodeled reference evidence for this NEW test input.
    # It is not an independent expected energy answer and never saved as history.
    from backend.vertical_fixed_plan import evaluate_vertical_plan
    previous=evaluate_vertical_plan(original['plan'],original['candidate'],original['resources'],original['source_bundle'],original['limits'])
    return original,request_for(original,previous,parameters()),previous
