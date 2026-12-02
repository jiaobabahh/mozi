"""Serial, bounded task31 measurement campaign. Never changes runtime defaults."""
import argparse
import csv
import json
from pathlib import Path
import statistics

from algorithms.trajectory_conflicts import digest
from experiments.fixed_plan_p3_fixtures import fixture
from experiments.p3_memory_closeout import run_owned_child


def write(path,value):path.write_text(json.dumps(value,ensure_ascii=False,allow_nan=False,indent=2),encoding='utf8')


def run(output,repeats=3):
    if not 1<=repeats<=3:raise ValueError('One to three bounded repeats')
    out=Path(output);out.mkdir(parents=True,exist_ok=False);rows=[];references={}
    original=Path('logs/task30-fixed-plan-p3-20261028-01/final-results/half_open-input.json')
    def call(case,input_path,mode,index):
        destination=out/f'{case}-{mode}-{index}.json'
        args=['--worker-input',str(input_path.resolve()),'--output',str(destination.resolve()),'--mode',mode]
        monitor=run_owned_child(args,destination,wall_seconds=150 if mode=='diagnostic' else 65,
            memory_mib=512,poll_seconds=.1 if mode=='normal' else .02)
        if not destination.exists():
            row={'case':case,'mode':mode,'repeat':index,'worker_status':'EXTERNAL_ABORT_OR_ERROR','external_stop_reason':monitor['external_stop_reason']}
            rows.append(row);print(row,flush=True);return None
        report=json.loads(destination.read_text(encoding='utf8'))
        assert report['pid']==monitor['owned_pid'],'Wrong monitored process (venv redirector?)'
        assert monitor['exit_code']==0 and monitor['external_stop_reason'] is None,monitor
        if case in references:
            assert report['input_fingerprint']==references[case]['input_fingerprint']
        if mode=='normal' and case not in references:references[case]=report
        matches={side:report['result']['sides'].get(side,{}).get('complete_component_fingerprint')==
                 references[case]['result']['sides'][side]['complete_component_fingerprint'] for side in ('baseline','candidate')}
        complete=report['result']['status']=='COMPLETE'
        if complete:assert all(matches.values()),(case,mode,'Changed full component outputs')
        else:assert mode=='trace' and report['result']['status']=='ABORTED',(case,mode,report['result']['status'])
        report['matches_normal_full_component']=matches;write(destination,report)
        candidate=report['result']['sides'].get('candidate',{});metrics=report['metrics'];cm=metrics.get('candidate',{})
        reference_times=[cm.get(k) for k in ('intended_reference_seconds','executed_reference_seconds')]
        ledger=report['ledger_line_probe']
        rows.append({'case':case,'mode':mode,'repeat':index,'worker_status':report['result']['status'],
            'diagnostic_only':report['diagnostic_only'],'input_fingerprint':report['input_fingerprint'],
            'source_fingerprint':report['source_sha256'],'elapsed_seconds':report['elapsed_seconds'],
            'validation_seconds':metrics.get('validation_seconds'),'candidate_event_seconds':cm.get('event_seconds'),
            'candidate_reference_seconds':sum(reference_times) if all(v is not None for v in reference_times) else None,
            'candidate_detector_seconds':cm.get('detector_seconds'),
            'candidate_ledger_line_probe_seconds':ledger[1]['seconds'] if ledger and len(ledger)==2 else None,
            'python_core_peak_bytes':report['python_execution_peak_bytes'] if complete else None,
            'python_observed_partial_peak_bytes':report['python_execution_peak_bytes'] if not complete else None,
            'python_current_held_bytes':report['python_allocation_held_bytes'],
            'python_after_release_bytes':report['python_after_result_release_bytes'],
            'kernel_peak_through_execution_bytes':report['os_after_execution'].get('peak_working_set_bytes'),
            'kernel_process_lifetime_peak_bytes':monitor['kernel_peak_working_set_bytes'],
            'sampled_peak_working_set_bytes':monitor['sampled_peak_working_set_bytes'],
            'working_set_before_bytes':report['os_before'].get('working_set_bytes'),
            'working_set_after_bytes':report['os_after_execution'].get('working_set_bytes'),
            'events':candidate.get('events'),'points':candidate.get('points'),'reservations':candidate.get('reservations'),
            'delivered':candidate.get('delivered'),'pairs':candidate.get('pairs'),
            'baseline_reasons':report['result']['sides'].get('baseline',{}).get('reasons'),
            'candidate_reasons':candidate.get('reasons'),'full_component_matches':all(matches.values()),
            'diagnostic_wall_seconds':report['diagnostic_wall_seconds'],'external_stop_reason':None})
        print(case,mode,index,report['result']['status'],round(report['elapsed_seconds'],3),flush=True)
        write(out/'progress.json',rows)
        return report
    for n in (5,10,16,20):
        for dense in (False,True):
            case=f'n{n}-'+('dense' if dense else 'normal')
            if dense and n==20:
                payload=json.loads(original.read_text(encoding='utf8'))
            else:
                p,c,r,l,_=fixture('half_open' if dense else f'scale{n}',fleet_size=n)
                payload={'plan':p,'candidate':c,'resource_model':r,'limits':l}
            input_path=out/(case+'-input.json');write(input_path,payload)
            for mode in ('normal','trace','external'):
                for i in range(repeats):call(case,input_path,mode,i)
            call(case,input_path,'ledger',0)
    input_path=out/'n20-dense-input.json'
    for i in range(repeats):call('n20-dense',input_path,'diagnostic',i)
    summary=[]
    for case in sorted({r['case'] for r in rows}):
        for mode in ('normal','trace','external','ledger','diagnostic'):
            values=[r for r in rows if r['case']==case and r['mode']==mode]
            if not values:continue
            row={'case':case,'mode':mode,'count':len(values),'statuses':[r['worker_status'] for r in values]}
            for field in ('elapsed_seconds','python_core_peak_bytes','python_observed_partial_peak_bytes',
                'kernel_peak_through_execution_bytes','kernel_process_lifetime_peak_bytes','candidate_detector_seconds',
                'candidate_event_seconds','candidate_reference_seconds','validation_seconds','candidate_ledger_line_probe_seconds'):
                nums=[r[field] for r in values if r.get(field) is not None]
                row[field]={'median':statistics.median(nums),'min':min(nums),'max':max(nums)} if nums else None
            summary.append(row)
    write(out/'raw-results.json',rows);write(out/'summary.json',summary)
    columns=[k for k in rows[0] if k not in ('baseline_reasons','candidate_reasons')]
    with (out/'measurements.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=columns,extrasaction='ignore');writer.writeheader();writer.writerows(rows)
    print('COMPLETE',len(rows),'owned child runs',flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',required=True);p.add_argument('--repeats',type=int,default=3)
    a=p.parse_args();run(a.output,a.repeats)
