"""A deterministic lunch rush for the operations screen, isolated from the user's data."""
import sqlite3
from contextlib import closing
from functools import lru_cache
from random import Random

from .geography import EXAMPLE, geography
from .operations import DAY, midnight, operations
from .routing import route
from .store import SCHEMA
from .workflow import require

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
