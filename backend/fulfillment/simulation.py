"""Minute-resolution dispatch sandbox. No business database, real device or write API."""
import sqlite3
from contextlib import closing
from math import ceil

from .batch import optimize, sequential_matches
from .dispatching import Planner
from .geography import EXAMPLE
from .trial import trial_catalog
from .workflow import power_block


def compare_strategies(waves,devices,slots):
    jobs=[]
    for i,n in enumerate(waves):
        for _ in range(n):
            j=len(jobs)
            product,store=('noodle','南街面馆') if j%2==0 else ('rice','禾田厨房')
            jobs.append(dict(id=str(j),version=1,product=product,store=store,device=None,minute=i*15,
                             station='海棠站' if j%5 in (0,1,4) else '南门站'))
    with closing(sqlite3.connect(':memory:')) as db:
        trial_catalog(db,EXAMPLE['stations'],slots)
        for i in range(devices):
            name=f'S-{i+1:02}'
            db.execute("INSERT INTO devices VALUES(?,'模拟运力',1,1,1)",(name,))
            payload,power=(1500,95) if i%3==0 else (400,80) if i%3==1 else (750,88)
            db.execute('INSERT INTO device_status VALUES(?,?,?,1,?,?,0,1)',
                       (name,22.5340,114.054+i*.0005,power,payload))
        cases=[run(Planner(db,1,example=True),jobs,strategy) for strategy in ('single','batch','eco')]
    return dict(waves=waves,devices=devices,slots=slots,cases=cases)


def match(planner,waiting,strategy):
    free={name:s['capacity']-s['load'] for name,s in planner.stations.items()}
    groups={}
    rows=[]
    for order in waiting:
        key=order['product'],order['station']
        if not free[order['station']]:
            continue
        if key not in groups:
            choices=planner.compare(order)['devices']
            groups[key]=[item for item in choices if item['score'] is not None]
        if groups[key]:
            rows.append((order,groups[key]))
    return (sequential_matches if strategy=='single' else optimize)(rows,free)


def run(planner,jobs,strategy):
    if strategy=='eco':
        planner.settings={job['id']:{'goal':'energy'} for job in jobs}
    waiting,flights,frames=[],[],[]
    arrived=on_time=duration=0
    energy=0
    # Reserved slots persist past arrival. A device becomes free at handover (+1),
    # a slot at pickup (+4). A depleted device does not recharge in this experiment.
    for minute in range(61):
        new=[job for job in jobs if job['minute']==minute]
        waiting.extend(new)
        changed=bool(new)
        for at,job,choice in flights:
            name=choice['id']
            station=job['station']
            if minute==at:
                arrived+=1
                duration+=at-job['minute']
                on_time+=int(at-job['minute']<=15)
                energy+=choice['energy']['cost_pct']
            if minute==at+1:
                device=planner.fleet[name]
                device.update(order_id=None,battery=choice['energy']['arrival_pct'])
                device.update({k:planner.points['station',station][k] for k in ('latitude','longitude')})
                device['blocked']=power_block(device)
                planner.recent[name]=planner.recent.get(name,0)+1
                changed=True
            if minute==at+4:
                planner.stations[station]['load']-=1
                changed=True
        if changed and waiting and minute<60:
            for job,choice in match(planner,waiting,strategy):
                waiting.remove(job)
                planner.fleet[choice['id']]['order_id']=job['id']
                planner.stations[job['station']]['load']+=1
                flights.append((minute+ceil(choice['seconds']/60),job,choice))
        frames.append(dict(arrived=arrived,waiting=len(waiting),active=len(flights)-arrived))
    return dict(strategy=strategy,frames=frames,on_time=on_time,
                minutes=round(duration/arrived,1) if arrived else None,
                energy=round(energy/arrived,1) if arrived else None)
