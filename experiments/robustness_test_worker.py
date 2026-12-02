"""Own bounded test child: full executions, compact parent assertion views.

The measured experiment artifacts remain FULL and untouched. A test suite does
not need to retain every per-edge evidence object for all19 runs in its parent,
whose lifetime peak working set is also used by an older benchmark test.
"""
import argparse
import gc
from pathlib import Path

from algorithms.trajectory_conflicts import digest
from backend.unified_deconfliction import study
from experiments.run_robustness_study import read,save,NAMES,active_input,verify_frozen


def execute(root,output):
    output.mkdir(exist_ok=False);verify_frozen(root)
    for name in NAMES:
        data=read(active_input(root,name));before=digest(data)
        value=study(data['original'],data['request'],data['sources'])
        assert before==digest(data),'Test execution mutated read-only input'
        view={'status':value['status'],'raw_result_fingerprint':digest(value),'groups':{}}
        for method,group in value['groups'].items():
            e=group.get('execution');compact=None
            if e is not None:
                keys=('engine_status','coverage_status','declared_model_constraints_satisfied','constraint_summary',
                      'milestones','order_results','resource_ledger','energy_checks','synthetic_energy_accounting')
                compact={k:e.get(k) for k in keys}
                cf=e.get('conflict_analysis')
                compact['conflict_analysis']={'stats':cf['stats'],
                    'events':[{k:ev[k] for k in ('id','pair','start','end')} for ev in cf['events']]} if cf else None
                compact['trajectories']=e.get('trajectories') if name=='third_intercept_three' else {}
                compact['motion_evidence']={'T-A':{'nodes':e['motion_evidence']['T-A']['nodes']}} if name=='chain_roomy_five' else {}
            view['groups'][method]={k:group.get(k) for k in ('classification','execution_status','metrics','comparison','reasons')}
            view['groups'][method]['execution']=compact
        save(output/(name+'.json'),view)
        del view,value,data;gc.collect()
    verify_frozen(root)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    args=p.parse_args();execute(args.root,args.output)
