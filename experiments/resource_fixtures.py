"""Emit explicit synthetic schedules and separately authored expected answers.

Never calls the reference checker to derive truth.
"""
import copy
import itertools
import json
import hashlib
from pathlib import Path

ACTIONS=('takeoff','landing','waiting','charging')


def station(sid='S',*,shared=False,waiting=2,charging=2):
    pools={'T':1,'L':1,'W':waiting,'C':charging}
    claims={a:[{'pool_id':p,'units':1}] for a,p in zip(ACTIONS,('T','L','W','C'))}
    if shared:
        pools['PAD']=1
        for a in ('takeoff','landing'):claims[a].append({'pool_id':'PAD','units':1})
    relationships=[]
    for a,b in itertools.combinations(ACTIONS,2):
        joint=['PAD'] if shared and {a,b}=={'takeoff','landing'} else []
        relationships.append({'a':a,'b':b,'mode':'shared' if joint else 'independent','shared_pool_ids':joint})
    return {'id':sid,'pools':pools,'action_claims':claims,'action_relationships':relationships}


def document(name,stations=None):
    return {'format':'mozi-resource-research-v1','source':{'kind':'SYNTHETIC_MODEL_ASSUMPTION','trust':'DECLARED_FOR_TEST_ONLY','reference':'hand-authored-task26-'+name},
        'window':{'start':0,'end':150,'unit':'simulation_seconds'},'inventory_complete':True,'reservations_complete':True,
        'cross_station_rule':'explicitly_independent','same_drone_rule':'exclusive_all_occupations',
        'stations':stations if stations is not None else [station()], 'required_activities':[],'reservations':[]}


def add(d,identity,drone,action,start,end,*,sid='S',task=None):
    value={'id':identity,'drone_id':drone,'task_id':task or 'task-'+drone,'station_id':sid,'action':action,'start':start,'end':end}
    d['reservations'].append(value);d['required_activities'].append(copy.deepcopy(value))


def fixtures():
    cases=[]
    def save(name,d,status,reason,witness=None):cases.append({'id':name,'document':d,'expected_status':status,'manual_reason':reason,'expected_capacity_witness':witness})
    d=document('A',[station(shared=True)])
    for drone,wait_end,land in [('A',2,10),('B',3,11)]:
        add(d,'W'+drone,drone,'waiting',0,wait_end);add(d,'T'+drone,drone,'takeoff',wait_end,wait_end+1);add(d,'L'+drone,drone,'landing',land,land+1)
    save('A',d,'PASS','W peak 2 <= 2; PAD windows [2,3),[3,4),[10,11),[11,12) do not overlap.')
    d=document('B');add(d,'TA','A','takeoff',10,12);add(d,'TB','B','takeoff',10,12)
    save('B',d,'FAIL','T has two simultaneous units, capacity one.',{'station_id':'S','pool_id':'T','start':10,'end':12,'occupied_units':2,'capacity_units':1})
    for name,shared,status in [('C',True,'FAIL'),('D',False,'PASS')]:
        d=document(name,[station(shared=shared)]);add(d,'LA','A','landing',10,12);add(d,'TB','B','takeoff',11,13)
        save(name,d,status,'Shared PAD peak 2 on [11,12).' if shared else 'T and L explicitly independent, each peak 1.',
            {'station_id':'S','pool_id':'PAD','start':11,'end':12,'occupied_units':2,'capacity_units':1} if shared else None)
    d=document('E',[station(waiting=1)]);add(d,'WA','A','waiting',0,4);add(d,'WB','B','waiting',1,3)
    save('E',d,'FAIL','Extended wait blocks the second drone on [1,3).',{'station_id':'S','pool_id':'W','start':1,'end':3,'occupied_units':2,'capacity_units':1})
    d=document('F',[station(charging=4)])
    for key in ('A','B'):add(d,'C'+key,key,'charging',0,5);add(d,'T'+key,key,'takeoff',10,12)
    save('F',d,'FAIL','C peak 2 <= 4, but T peak 2 > 1.',{'station_id':'S','pool_id':'T','start':10,'end':12,'occupied_units':2,'capacity_units':1})
    d=document('G');add(d,'TA','A','takeoff',0,1);add(d,'TB','B','takeoff',1,2)
    save('G',d,'PASS','Release at t=1 happens before acquire; peak is 1.')
    d=document('H');d['stations'][0]['pools']['T']=None;add(d,'TA','A','takeoff',0,1)
    save('H',d,'UNVERIFIED','Missing capacity is not infinity or a default charging capacity.')
    d=document('I',[station('S1'),station('S2')]);add(d,'TA','A','takeoff',10,12,sid='S1');add(d,'TB','B','takeoff',10,12,sid='S2')
    save('I',d,'PASS','Separate declared stations each have T peak 1, not combined peak 2.')
    d=document('J',[station('S1',shared=True,waiting=10),station('S2',shared=True,waiting=10)])
    for station_index in range(2):
        for i in range(10):
            drone=f'D{station_index*10+i+1:02}'
            for cycle in (0,60):
                depart=cycle+3*i+1;task=f'{drone}-cycle-{cycle}';prefix=task+'-'
                add(d,prefix+'W',drone,'waiting',cycle,depart,sid=f'S{station_index+1}',task=task)
                add(d,prefix+'T',drone,'takeoff',depart,depart+1,sid=f'S{station_index+1}',task=task)
                add(d,prefix+'L',drone,'landing',depart+1,depart+2,sid=f'S{station_index+1}',task=task)
    save('J',d,'PASS','20 drones / 40 tasks / 120 reservations. Each station W peak 10; shared PAD windows are disjoint.')
    d=document('K-before',[station(shared=True)])
    for identity,action,start,end,task in [('W1','waiting',0,10,'T1'),('T1','takeoff',10,11,'T1'),('L1','landing',11,12,'T1'),('W2','waiting',12,13,'T2'),('T2','takeoff',13,14,'T2'),('L2','landing',14,15,'T2')]:
        add(d,identity,'A',action,start,end,task=task)
    save('K-before',d,'PASS','A completes task-1 station occupations before task-2 occupations.')
    after=copy.deepcopy(d);after['source']['reference']='hand-authored-task26-K-after'
    for array in ('reservations','required_activities'):
        for r in after[array]:
            if r['task_id']=='T1':
                if r['action']!='waiting':r['start']+=2
                r['end']+=2
    save('K-after',after,'FAIL','First task shifts 2s; unchanged next takeoff competes with first landing on [13,14), and the drone is double-booked.',
        {'station_id':'S','pool_id':'PAD','start':13,'end':14,'occupied_units':2,'capacity_units':1})
    # Bind L to a real prior *synthetic* candidate, not to a real historical run.
    source=Path(__file__).resolve().parents[1]/'logs/stage3-1-2-20261028-01/validated-results/on_time-input.json'
    value=json.loads(source.read_text(encoding='utf8'));proposal=value['proposal'];contexts=value['contexts']
    assert proposal['source_kind']=='SYNTHETIC_TEST' and proposal['wait_seconds_by_drone']=={'A':2,'B':0.0}
    d=document('L',[station('S-A',shared=True,waiting=1),station('S-B',shared=True,waiting=1)])
    d['candidate_binding']={'study_id':proposal['study_id'],'source_kind':'PRIOR_SYNTHETIC_TEST_ONLY','source_file':str(source.relative_to(source.parents[3])),'source_file_sha256':hashlib.sha256(source.read_bytes()).hexdigest()}
    for key in ('A','B'):
        job=contexts['task-'+key]['job'];wait=proposal['wait_seconds_by_drone'][key]
        assert job['start']==10 and job['return_at']==110
        # In this fixture only, pickup equals home; first positive-distance leg
        # begins at t=40, not at the legacy DEPARTED/job.start t=10.
        assert job['depart_at']==40
        add(d,'W'+key,key,'waiting',0,40+wait,sid='S-'+key)
        add(d,'T'+key,key,'takeoff',40+wait,41+wait,sid='S-'+key)
        add(d,'L'+key,key,'landing',job['return_at']+wait,job['return_at']+wait+1,sid='S-'+key)
        add(d,'POST-W'+key,key,'waiting',job['return_at']+wait+1,150,sid='S-'+key)
    save('L',d,'PASS','Declared 1s occupations: A W[0,42),T[42,43),L[112,113),W[113,150); B W[0,40),T[40,41),L[110,111),W[111,150). This fixture first moves at 40; legacy job.start 10 is not a physical takeoff interval.')
    d=document('M');add(d,'WA','A','waiting',0,2);add(d,'CA','A','charging',1,3)
    save('M',d,'FAIL','Pools each fit, but one drone cannot be in exclusive waiting and charging states on [1,2).')
    d=document('N');d['source']['kind']='REAL_HISTORY';add(d,'TA','A','takeoff',0,1)
    save('N',d,'UNVERIFIED','Toy capacity declarations do not promote real history to a proven resource plan.')
    d=document('P');add(d,'WA','A','waiting',0,2);add(d,'CB','B','charging',1,3)
    s=d['stations'][0];s['pools']['GROUND']=1
    for action in ('waiting','charging'):s['action_claims'][action].append({'pool_id':'GROUND','units':1})
    for relation in s['action_relationships']:
        if {relation['a'],relation['b']}=={'waiting','charging'}:relation.update(mode='shared',shared_pool_ids=['GROUND'])
    save('P',d,'FAIL','Separate W/C capacities each suffice, but two drones share one ground-occupancy pool on [1,2).',
        {'station_id':'S','pool_id':'GROUND','start':1,'end':2,'occupied_units':2,'capacity_units':1})
    return {'format':'mozi-resource-truth-fixtures-v1','truth_origin':'Separate hand-authored arithmetic and time tables, not checker-generated expected outputs','cases':cases}


if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('--output',required=True);a=p.parse_args()
    with Path(a.output).open('x',encoding='utf8') as f:json.dump(fixtures(),f,ensure_ascii=False,indent=2)
