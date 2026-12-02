"""Run the independent reference against saved, manually labelled test schedules."""
import argparse
import copy
import csv
import json
from pathlib import Path
import time
from experiments.resource_reference import check_resources


def run(fixtures,output):
    source=Path(fixtures);data=json.loads(source.read_text(encoding='utf8'));out=Path(output);out.mkdir(parents=True,exist_ok=False)
    rows=[]
    for case in data['cases']:
        original=copy.deepcopy(case['document']);timings=[];result=None
        for _ in range(3):
            start=time.perf_counter();value=check_resources(case['document']);timings.append(time.perf_counter()-start)
            if result is not None:assert result==value
            result=value
        assert original==case['document']
        assert result['status']==case['expected_status'],case['id']
        witness=case['expected_capacity_witness']
        if witness:assert any(all(v.get(k)==w for k,w in witness.items()) for v in result['violations'])
        (out/(case['id']+'.json')).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
        rows.append({'case':case['id'],'expected':case['expected_status'],'actual':result['status'],'violations':len(result['violations']),
            'repeat_equal':True,'input_unchanged':True,'wall_seconds':timings,'input_fingerprint':result['input_fingerprint'],'manual_reason':case['manual_reason']})
    (out/'summary.json').write_text(json.dumps({'fixture_file':str(source),'cases':rows,'claim':'Resource reference only; no whole-delivery FEASIBLE promotion'},ensure_ascii=False,indent=2),encoding='utf8')
    with (out/'truth-results.csv').open('w',encoding='utf-8-sig',newline='') as f:
        columns=['case','expected','actual','violations','repeat_equal','input_unchanged','manual_reason'];w=csv.DictWriter(f,fieldnames=columns);w.writeheader();w.writerows({k:r[k] for k in columns} for r in rows)
    print(json.dumps({status:sum(r['actual']==status for r in rows) for status in ('PASS','FAIL','UNVERIFIED')}))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--fixtures',default='experiments/resource_constraint_fixtures.json');p.add_argument('--output',required=True)
    args=p.parse_args();run(args.fixtures,args.output)
