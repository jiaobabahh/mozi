"""A deterministic lunch rush for the operations screen, isolated from the user's data."""
import sqlite3
from contextlib import closing
from functools import lru_cache
from random import Random

from .advisor import advisor, apply_review
from .dispatching import Planner
from .fleet import fleet_plan
from .geography import EXAMPLE, geography
from .operations import DAY, midnight, operations
from .routing import route
from .store import SCHEMA
from .workflow import require, sync

STATIONS={**EXAMPLE['stations'],'竹园站':[114.0559,22.5400],'云杉站':[114.0709,22.5542],
          '书城站':[114.0690,22.5278],'科创站':[114.0981,22.5410]}
STORES=EXAMPLE['stores']


def trial_catalog(db,sites,capacity):
    db.row_factory=sqlite3.Row
    db.executescript(SCHEMA)
    db.executemany('INSERT INTO products VALUES(?,?,?,?)',[
        ('rice','鸡肉饭','禾田厨房',2200),('noodle','拌面','南街面馆',1800)])
    db.executemany('INSERT INTO parcel_weights VALUES(?,?)',[('rice',500),('noodle',400)])
    db.executemany('INSERT INTO stations VALUES(?,?)',[(name,capacity) for name in sites])


def route_exercise():
    """Generate example geometry only. No access to live tasks, reports or IDs."""
    sites=geography(STORES,[dict(id=name) for name in EXAMPLE['stations']],example=True)['sites']
    points={(s['field'],s['name']):s for s in sites}
    flights=[]
    for device,store,station,goal,grams in (
            ('S-01','禾田厨房','海棠站','time',500),
            ('S-02','南街面馆','南门站','energy',400)):
        leg=route(points['store',store],points['station',station],grams,goal)
        flights.append(dict(device=device,store=store,station=station,path=leg['path'],seconds=leg['seconds']))
    return dict(sites=sites,flights=flights)


def fleet_exercise(stamp,objective):
    """A skewed fleet near South Gate, two charging requests and seven free slots."""
    with closing(sqlite3.connect(':memory:')) as db:
        trial_catalog(db,EXAMPLE['stations'],4)
        db.execute("UPDATE stations SET capacity=3 WHERE id='南门站'")
        db.execute('INSERT INTO charge_sites(station) SELECT id FROM stations')
        for i,power in enumerate((91,85,75,76,81,18,20,53,67),1):
            device=f'D-{i:02}'
            lon,lat=EXAMPLE['stations']['海棠站' if i in (1,8) else '南门站']
            db.execute("INSERT INTO devices VALUES(?,'演练配送',?,?,?)",(device,int(i!=9),stamp,stamp))
            db.execute('INSERT INTO device_status VALUES(?,?,?,?,?,?,?,?)',
                       (device,lat,lon,stamp,power,500 if i==1 else 1200,int(i==8),stamp))
        db.execute("INSERT INTO charge_requests VALUES(1,'D-08','海棠站',?,?)",(stamp-60,stamp-60))
        for i in range(9):
            oid=f'EX-{601+i}'
            product='rice' if i in (0,1,6,8) else 'noodle'
            station='海棠站' if i<4 or i==8 else '南门站'
            at=stamp-600+i*60
            db.execute("""INSERT INTO orders(id,customer,request_key,product,store,amount,station,stage,
                        priority,created,changed,manual_hold)
                        SELECT ?,'示例',?,id,store,price,?,'queued',?,?,?,? FROM products WHERE id=?""",
                       (oid,oid,station,2 if i==0 else int(i<4),at-120,at,int(i==8),product))
        return fleet_plan(db,{'name':'演练','role':'observer'},stamp,objective,example=True)


def incident_exercise(stamp,focus):
    """Run one approval against disposable resources. No access to the caller's database."""
    stamp-=stamp%60
    with closing(sqlite3.connect(':memory:')) as db:
        trial_catalog(db,EXAMPLE['stations'],2)
        for name,age,power in [('D-01',830,64),('D-02',20,86),('D-03',470,45),('D-04',10,14)]:
            at=stamp-age
            db.execute("INSERT INTO devices VALUES(?,'演练配送',1,?,?)",(name,at,at))
            db.execute('INSERT INTO device_status VALUES(?,?,?,?,?,1000,0,?)',(name,22.5475,114.054,at,power,at))
        for oid,station,stage,device,age in (
                ('EX-501','海棠站','assigned','D-01',720),
                ('EX-502','南门站','transit','D-03',550),
                ('EX-503','南门站','ready','D-04',450),
                ('EX-504','南门站','queued',None,680),
                ('EX-505','海棠站','pending',None,620)):
            db.execute("""INSERT INTO orders(id,customer,request_key,product,store,amount,station,stage,device,created,changed)
                VALUES(?,'示例',?,'rice','禾田厨房',2200,?,?,?,?,?)""",
                (oid,oid,station,stage,device,stamp-age-90,stamp-age))
        sync(db)
        db.execute('UPDATE incidents SET opened=?',(stamp-120,))
        data=advisor(db,None,stamp,focus=focus,example=True)
        case=data['selected']
        if not case:
            return data
        result=apply_review(db,'演练调度员',dict(case,token='example'),'approve','演练确认',stamp,
                            Planner(db,stamp,example=True))
        remaining=db.execute("""SELECT count(*) FROM advisor_signals s JOIN incidents i ON i.id=s.issue
                                WHERE s.review=? AND i.closed IS NULL""",(result['id'],)).fetchone()[0]
        device=db.execute('SELECT device FROM orders WHERE id=?',(case['order_id'],)).fetchone()[0]
        case['preview']=dict(remaining=remaining,device=device,target=result['target'])
        return data


def peak_report(stamp,days,station,page):
    require(not station or station in STATIONS,'找不到示例取餐站',422)
    # Limit the cache to generated data. Never cache a user's map or credentials.
    data=sample_day(midnight(stamp),days,station,page)
    return dict(data,tiles=geography([],[])['tiles'])


@lru_cache(maxsize=1)
def sample_catalog(today):
    stamp=today+11*3600+1800
    geo=dict(demo=True,tiles=None,sites=[])
    for field,lookup in [('store',STORES),('station',STATIONS)]:
        for name,(lon,lat) in lookup.items():
            geo['sites'].append(dict(field=field,name=name,latitude=lat,longitude=lon))
    if not hasattr(sqlite3.Connection,'serialize'):
        return stamp,geo,None
    with closing(sqlite3.connect(':memory:')) as db:
        trial_catalog(db,STATIONS,6)
        seed_rush(db,geo,stamp)
        db.commit()
        return stamp,geo,db.serialize()


@lru_cache(maxsize=16)
def sample_day(today,days,station,page):
    stamp,geo,catalog=sample_catalog(today)
    with closing(sqlite3.connect(':memory:')) as db:
        if catalog:
            db.row_factory=sqlite3.Row
            db.deserialize(catalog)
        else:
            trial_catalog(db,STATIONS,6)
            seed_rush(db,geo,stamp)
        data=operations(db,stamp,days,station,page,example_geo=geo)
        for trip in data['archive']:
            trip['sample']=[dict(r) for r in db.execute("""SELECT device,at,latitude,longitude
                FROM position_reports WHERE order_id=? ORDER BY id""",(trip['id'],))]
        return dict(data,scenario='peak',as_of=stamp)


def seed_rush(db,geo,stamp):
    rng=Random(403)
    devices=['S-'+str(i) for i in range(1,7)]
    for i,name in enumerate(devices):
        db.execute('INSERT INTO devices VALUES(?,?,1,?,?)',(name,'模拟运力',stamp,stamp))
        db.execute('INSERT INTO device_status VALUES(?,?,?,?,?,?,0,?)',
                   (name,22.5475,114.0524,stamp,85-i*5,1000,stamp))
    points={p['name']:p for p in geo['sites']}
    plans={}
    def order(created,stage,scheduled=None):
        nonlocal serial
        serial+=1
        oid=f'EX-{serial:04}'
        store=rng.choice(list(STORES))
        product='rice' if store=='禾田厨房' else 'noodle'
        station=rng.choices(list(STATIONS),weights=[34,21,10,14,5,16])[0]
        device=devices[serial%len(devices)] if stage=='collected' else None
        db.execute("""INSERT INTO orders(id,customer,request_key,product,store,amount,station,scheduled,stage,
            device,created,changed) VALUES(?,'示例',?,?,?,2000,?,?,?,?,?,?)""",
            (oid,oid,product,store,station,scheduled,stage,device,created,created))
        if not device:
            return
        goal=rng.choice(['time','time','energy','distance'])
        key=(store,station,goal)
        if key not in plans:
            plans[key]=route(points[store],points[station],500 if product=='rice' else 400,goal)
        plan=plans[key]
        loaded=created+rng.randint(90,300)
        due=loaded+plan['seconds']
        arrived=due+rng.randint(-35,80)
        db.execute('INSERT INTO order_routes(order_id,goal,due) VALUES(?,?,?)',(oid,goal,due))
        db.executemany("INSERT INTO events(order_id,actor,action,detail,at) VALUES(?,'示例',?,'',?)",
                       [(oid,'配送方接货',loaded),(oid,'配送到站',arrived)])
        path=plan['path']
        db.executemany("""INSERT INTO position_reports(order_id,device,latitude,longitude,at)
            VALUES(?,?,?,?,?)""",[(oid,device,p['latitude'],p['longitude'],loaded+(arrived-loaded)*i//(len(path)-1))
                                  for i,p in enumerate(path)])

    serial=0
    for day in range(29,-1,-1):
        start=midnight(stamp)-day*DAY
        for hour,n in enumerate([3,6,4,7,20,28,10,4,3,7,14,18,8,4,2],7):
            for _ in range(n+rng.randrange(3)):
                at=start+hour*3600+rng.randrange(3600)
                if at<=stamp-1500:
                    order(at,'cancelled' if rng.random()<.035 else 'collected')
    for _ in range(2):
        order(stamp-300,'queued')
    for minutes in (8,17,18,24,33,40,52):
        order(stamp-480,'reserved',stamp+60*minutes)
