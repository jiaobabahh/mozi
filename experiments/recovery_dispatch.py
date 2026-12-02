"""Bounded recovery validation. Frozen inputs and isolated append-only run archive."""
import argparse
import copy
import json
import hashlib
from pathlib import Path
import shutil

from backend.build_info import capture_build_info
from backend.delivery_benchmark import digest
from backend.delivery_evaluation import evaluate_recovery_scenario
from backend.delivery_store import DeliveryStore
from experiments.multi_uav_baseline import make_document


def protocol(fleet, count, after_pickup=False, both=False):
    doc=make_document(fleet,count)
    # Set explicit radial routes so both pickup evidence and fault phase are auditable.
    import math
    for i,o in enumerate(doc['orders']):
        angle=2*math.pi*(i%fleet)/fleet
        o.update(pickup=[1000*math.cos(angle),1000*math.sin(angle)],
                 dropoff=[2000*math.cos(angle),2000*math.sin(angle)],deadline_minutes=180)
    faults=[{'id':'F-D01','kind':'DRONE_FAILURE','at':150 if after_pickup else 50,'drone_id':'D01'}]
    if both:faults.append({'id':'F-D02','kind':'DRONE_FAILURE','at':150,'drone_id':'D02'})
    return {'document':doc,'fault_plan':faults,'max_reassignments':2,'max_sim_seconds':14400,'step_seconds':5}


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',required=True);args=p.parse_args()
    out=Path(args.output);out.mkdir(parents=True,exist_ok=False)
    store=DeliveryStore(out/'recovery.sqlite3');entries=[];previous={}
    try:
        for family,fleet,count,late,both in [('three',3,6,False,False),('five-wait',5,15,False,False),
                ('five-onboard',5,15,True,False),('ten-load',10,30,False,False),('five-mixed',5,15,False,True)]:
            frozen=protocol(fleet,count,late,both)
            for method in ('shortest','nearest','distance_eta'):
                for repeat in range(2):
                    result=evaluate_recovery_scenario(copy.deepcopy(frozen['document']),method,store=store,
                        **{k:v for k,v in frozen.items() if k!='document'})
                    assert result['completion_status']=='COMPLETED'
                    assert result['metrics']['pending_count']==0
                    snapshot=copy.deepcopy(result['snapshot'])
                    for key in ('id','created_at','started_at','ended_at'):snapshot.pop(key,None)
                    behavior={**result,'snapshot':snapshot};behavior.pop('associated_run_id')
                    fingerprint=digest(behavior);key=family,method
                    assert key not in previous or previous[key]==fingerprint
                    previous[key]=fingerprint
                    entries.append({'family':family,'method':method,'repeat':repeat,'input':copy.deepcopy(frozen),
                        'input_fingerprint':digest(frozen),'behavior_fingerprint':fingerprint,**result})
                    print(json.dumps({'family':family,'method':method,'repeat':repeat,'delivered':result['metrics']['delivered_count'],
                        'failed':result['metrics']['failed_count'],'reassigned':result['recovery_metrics']['reassigned_count']}),flush=True)
    finally:store.close()
    (out/'results.json').write_text(json.dumps({'format':'recovery-validation-v1','entries':entries},ensure_ascii=False,indent=2),encoding='utf8')
    sources=set(capture_build_info()['source_files'])|{'experiments/recovery_dispatch.py','experiments/dynamic_dispatch.py',
        'backend/tests/test_delivery_recovery.py','frontend/tests/deliveryRecovery.test.mjs',
        'frontend/src/services/deliveryRuntime.ts','frontend/src/services/historyReplay.ts',
        'frontend/src/components/LiveDeliveryControls.tsx','frontend/src/components/OrderRecovery.tsx','frontend/src/components/HistoryReplay.tsx'}
    hashes={}
    for source in sources:
        target=out/'source'/source;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(source,target)
        hashes[source]=hashlib.sha256(Path(source).read_bytes()).hexdigest()
    (out/'manifest.json').write_text(json.dumps({'build':capture_build_info(),'source_files':hashes,
        'runs':len(entries),'repeat_pairs':len(previous),'all_repeats_equal':True},indent=2),encoding='utf8')
    print(json.dumps({'runs':len(entries),'pairs':len(previous),'equal':True}))


if __name__=='__main__':main()
