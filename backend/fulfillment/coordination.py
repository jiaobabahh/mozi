"""Dispatch-only capacity forecasts and a read-only example for an empty workspace."""
import sqlite3
from contextlib import closing

from .batch import batch_plan
from .dispatching import Planner, attach_forecasts
from .store import SCHEMA


def coordination(db,planner,stamp,*,example=False):
    plan,_=batch_plan(db,planner,stamp)
    plan['scenario']='peak' if example else 'live'
    if example:
        plan['token']=None
    # Reservations are held from assignment through pickup verification. The chart
    # counts physical parcels only, without assuming a future pickup or charge release.
    sites={}
    for name,station in planner.stations.items():
        waiting=plan['waiting'][name]
        free=max(0,station['capacity']-station['load'])
        sites[name]=dict(station,onsite=0,incoming=0,waiting=waiting,unknown=0,
                         forecast=[0,0,0,0],additional=[0,0,0,0],gap=max(0,waiting-free),proposed=0)
    for item in plan['matches']:
        site=sites[item['station']]
        site['proposed']+=1
        for index,minutes in enumerate((5,10,15),1):
            if item['seconds']<=minutes*60:
                site['additional'][index]+=1
    trips=[]
    for row in db.execute("""SELECT id,stage,station FROM orders
            WHERE stage IN ('assigned','transit','arrived','ready')"""):
        site=sites[row['station']]
        if row['stage'] in ('ready','arrived'):
            site['onsite']+=1
        else:
            site['incoming']+=1
            trips.append(dict(row))
    attach_forecasts(db,trips,'dispatch',stamp,planner)
    for trip in trips:
        site=sites[trip['station']]
        at=trip['eta']['at']
        if not at or at<=stamp:
            site['unknown']+=1
            continue
        for index,minutes in enumerate((5,10,15),1):
            if at-stamp<=minutes*60:
                site['forecast'][index]+=1
    for site in sites.values():
        site['forecast']=[value+site['onsite'] for value in site['forecast']]
    plan['stations']=sorted(sites.values(),key=lambda s:(-s['gap'],-s['load'],s['id']))
    return plan


def peak_example(stamp):
    """Separate, transient database. It has neither accounts nor a path to live orders."""
    with closing(sqlite3.connect(':memory:')) as db:
        db.row_factory=sqlite3.Row
        db.executescript(SCHEMA)
        db.executemany('INSERT INTO products VALUES(?,?,?,?)',[
            ('rice','鸡肉饭','禾田厨房',2200),('noodle','拌面','南街面馆',1800)])
        db.executemany('INSERT INTO parcel_weights VALUES(?,?)',[('rice',500),('noodle',400)])
        db.executemany('INSERT INTO stations VALUES(?,?)',[('海棠站',3),('南门站',1)])
        for name,payload,power,lon,lat in [('D-01',1500,92,114.054,22.534),('D-02',400,65,114.063,22.538),
                                          ('D-03',1000,77,114.073,22.547),('D-04',900,14,114.079,22.552)]:
            db.execute('INSERT INTO devices VALUES(?,?,1,?,?)',(name,'试算配送',stamp,stamp))
            db.execute('INSERT INTO device_status VALUES(?,?,?,?,?,?,0,?)',(name,lat,lon,stamp,power,payload,stamp))
        for oid,product,station,priority,age,stage,device,hold in (
            ('P-101','noodle','海棠站',2,9,'queued',None,0),
            ('P-102','rice','海棠站',1,7,'queued',None,0),
            ('P-103','rice','海棠站',0,2,'queued',None,0),
            ('P-104','noodle','南门站',0,12,'queued',None,0),
            ('P-105','rice','海棠站',0,3,'queued',None,1),
            ('P-106','rice','海棠站',0,1,'transit','D-03',0),
            ('P-107','rice','南门站',0,5,'ready','D-01',0)):
            db.execute("""INSERT INTO orders(id,customer,request_key,product,store,amount,station,stage,
                device,priority,created,changed,manual_hold)
                SELECT ?,'示例',?,id,store,price,?,?,?,?,?,?,? FROM products WHERE id=?""",
                (oid,oid,station,stage,device,priority,stamp-age*60,stamp-age*60,hold,product))
        db.execute("""INSERT INTO events(order_id,actor,action,detail,at)
                      VALUES('P-107','站点','站点确认交接','',?)""",(stamp-300,))
        db.execute("""INSERT INTO position_reports(order_id,device,latitude,longitude,at)
                      VALUES('P-106','D-03',22.547,114.073,?)""",(stamp,))
        return coordination(db,Planner(db,stamp,example=True),stamp,example=True)
