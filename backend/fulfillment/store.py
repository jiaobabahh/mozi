"""SQLite model for customer, partner and dispatcher order operations."""
import hashlib
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

DEFAULT_DB = Path(__file__).resolve().parents[2] / 'data' / 'fulfillment.sqlite3'
SCHEMA = """
CREATE TABLE IF NOT EXISTS actors (
  name TEXT PRIMARY KEY, role TEXT NOT NULL, scope TEXT NOT NULL, digest TEXT UNIQUE NOT NULL);
CREATE TABLE IF NOT EXISTS wechat_identities (
  subject TEXT PRIMARY KEY, actor TEXT NOT NULL UNIQUE REFERENCES actors(name));
CREATE TABLE IF NOT EXISTS suspended_actors (
  actor TEXT PRIMARY KEY REFERENCES actors(name), suspended_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS web_sessions (
  digest TEXT PRIMARY KEY, actor_digest TEXT NOT NULL REFERENCES actors(digest) ON DELETE CASCADE ON UPDATE CASCADE,
  expires INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS session_expiry ON web_sessions(expires);
CREATE TABLE IF NOT EXISTS products (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, store TEXT NOT NULL, price INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS stations (id TEXT PRIMARY KEY, capacity INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS devices (
  id TEXT PRIMARY KEY, carrier TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 0,
  heartbeat INTEGER, position_at INTEGER);
CREATE TABLE IF NOT EXISTS device_status (
  device TEXT PRIMARY KEY REFERENCES devices(id), latitude REAL, longitude REAL, fix_at INTEGER,
  battery INTEGER, max_payload_g INTEGER, charging INTEGER, telemetry_at INTEGER);
CREATE TABLE IF NOT EXISTS parcel_weights (
  product TEXT PRIMARY KEY REFERENCES products(id), grams INTEGER NOT NULL CHECK(grams>0));
CREATE TABLE IF NOT EXISTS dispatch_policy (
  id INTEGER PRIMARY KEY CHECK(id=1), mode TEXT NOT NULL CHECK(mode IN ('manual','recommend','auto')),
  version INTEGER NOT NULL);
INSERT OR IGNORE INTO dispatch_policy VALUES(1,'recommend',1);
CREATE TABLE IF NOT EXISTS charge_sites (
  station TEXT PRIMARY KEY REFERENCES stations(id), slots INTEGER NOT NULL DEFAULT 1 CHECK(slots BETWEEN 1 AND 8));
CREATE TABLE IF NOT EXISTS charge_requests (
  id INTEGER PRIMARY KEY AUTOINCREMENT, device TEXT NOT NULL UNIQUE REFERENCES devices(id),
  station TEXT NOT NULL REFERENCES charge_sites(station), created INTEGER NOT NULL, admitted INTEGER);
CREATE TABLE IF NOT EXISTS charge_revision (id INTEGER PRIMARY KEY CHECK(id=1), version INTEGER NOT NULL);
INSERT OR IGNORE INTO charge_revision VALUES(1,1);
CREATE TABLE IF NOT EXISTS orders (
  id TEXT PRIMARY KEY, customer TEXT NOT NULL REFERENCES actors(name), request_key TEXT NOT NULL,
  product TEXT NOT NULL REFERENCES products(id), store TEXT NOT NULL, amount INTEGER NOT NULL,
  station TEXT NOT NULL REFERENCES stations(id), scheduled INTEGER, stage TEXT NOT NULL,
  device TEXT REFERENCES devices(id), priority INTEGER NOT NULL DEFAULT 0, reason TEXT NOT NULL DEFAULT '',
  code TEXT, version INTEGER NOT NULL DEFAULT 1, created INTEGER NOT NULL, changed INTEGER NOT NULL,
  pickup_reported INTEGER NOT NULL DEFAULT 0, manual_hold INTEGER NOT NULL DEFAULT 0,
  UNIQUE(customer,request_key));
CREATE INDEX IF NOT EXISTS orders_stage ON orders(stage,device,station);
CREATE INDEX IF NOT EXISTS orders_daily ON orders(stage,changed);
CREATE TABLE IF NOT EXISTS position_reports (
  id INTEGER PRIMARY KEY, order_id TEXT NOT NULL REFERENCES orders(id), device TEXT NOT NULL REFERENCES devices(id),
  latitude REAL NOT NULL, longitude REAL NOT NULL, at INTEGER NOT NULL, altitude_m REAL);
CREATE INDEX IF NOT EXISTS positions_order ON position_reports(order_id,id);
CREATE TABLE IF NOT EXISTS order_routes (
  order_id TEXT PRIMARY KEY REFERENCES orders(id), goal TEXT NOT NULL DEFAULT 'time',
  closed TEXT NOT NULL DEFAULT '', due INTEGER, anchor INTEGER, after_report INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS track_breaks (
  order_id TEXT NOT NULL REFERENCES orders(id), after_report INTEGER NOT NULL,
  PRIMARY KEY(order_id,after_report));
CREATE INDEX IF NOT EXISTS orders_created ON orders(created);
CREATE INDEX IF NOT EXISTS orders_queue ON orders(priority DESC,created,id) WHERE stage='queued';
CREATE INDEX IF NOT EXISTS orders_store_stage ON orders(store,stage,changed DESC);
CREATE INDEX IF NOT EXISTS orders_station_stage ON orders(station,stage,changed DESC);
CREATE INDEX IF NOT EXISTS orders_customer_stage ON orders(customer,stage,changed DESC);
CREATE TABLE IF NOT EXISTS incidents (
  id INTEGER PRIMARY KEY, kind TEXT NOT NULL, order_id TEXT REFERENCES orders(id),
  device TEXT REFERENCES devices(id), owner TEXT NOT NULL, status TEXT NOT NULL,
  opened INTEGER NOT NULL, closed INTEGER);
CREATE UNIQUE INDEX IF NOT EXISTS active_issue ON incidents(kind,ifnull(order_id,''),ifnull(device,''))
  WHERE closed IS NULL;
CREATE INDEX IF NOT EXISTS open_by_order ON incidents(order_id,id) WHERE closed IS NULL;
CREATE INDEX IF NOT EXISTS incidents_closed ON incidents(closed,id);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY, order_id TEXT REFERENCES orders(id), issue INTEGER REFERENCES incidents(id),
  actor TEXT NOT NULL, action TEXT NOT NULL, detail TEXT NOT NULL, at INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS events_order ON events(order_id,id);
CREATE INDEX IF NOT EXISTS events_action_time ON events(action,at,order_id);
CREATE INDEX IF NOT EXISTS events_issue ON events(issue,id);
CREATE TABLE IF NOT EXISTS note_receipts (
  issue INTEGER NOT NULL REFERENCES incidents(id), actor TEXT NOT NULL, request_key TEXT NOT NULL,
  event_id INTEGER NOT NULL REFERENCES events(id), PRIMARY KEY(issue,actor,request_key));
CREATE TABLE IF NOT EXISTS order_support (
  issue INTEGER PRIMARY KEY REFERENCES incidents(id), order_id TEXT NOT NULL REFERENCES orders(id),
  request_key TEXT NOT NULL, message TEXT NOT NULL, reply TEXT, UNIQUE(order_id,request_key));
CREATE TABLE IF NOT EXISTS advisor_reviews (
  id INTEGER PRIMARY KEY REFERENCES events(id), token TEXT NOT NULL UNIQUE, actor TEXT NOT NULL, at INTEGER NOT NULL,
  subject INTEGER NOT NULL REFERENCES incidents(id), order_id TEXT REFERENCES orders(id),
  decision TEXT NOT NULL CHECK(decision IN ('approve','decline')), reason TEXT NOT NULL,
  cause TEXT NOT NULL, action TEXT NOT NULL CHECK(action IN ('assign','reassign','follow')),
  source TEXT, target TEXT, seconds INTEGER, snapshot TEXT NOT NULL,
  binding_event INTEGER REFERENCES events(id));
CREATE INDEX IF NOT EXISTS reviews_time ON advisor_reviews(at);
CREATE INDEX IF NOT EXISTS reviews_subject ON advisor_reviews(subject,id);
CREATE TABLE IF NOT EXISTS advisor_signals (
  review INTEGER NOT NULL REFERENCES advisor_reviews(id), issue INTEGER NOT NULL REFERENCES incidents(id),
  PRIMARY KEY(review,issue));
CREATE INDEX IF NOT EXISTS signals_issue ON advisor_signals(issue,review);
CREATE TABLE IF NOT EXISTS fleet_receipts (
  id INTEGER PRIMARY KEY REFERENCES events(id), token TEXT NOT NULL UNIQUE,
  actor TEXT NOT NULL, objective TEXT NOT NULL, served INTEGER NOT NULL,
  runs INTEGER NOT NULL, charges INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS shared_loads (
  order_id TEXT PRIMARY KEY REFERENCES orders(id), companion TEXT NOT NULL UNIQUE REFERENCES orders(id),
  CHECK(order_id<>companion));
"""

def db_path():
    return Path(os.environ.get('MOZI_FULFILLMENT_DB', DEFAULT_DB))

@contextmanager
def transaction(*,write=True):
    db = sqlite3.connect(db_path(), timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    try:
        db.execute('PRAGMA foreign_keys=ON')
        if not write:
            # A deferred BEGIN alone would still let a dashboard query mutate live state.
            db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
        yield db
        db.commit()
    finally:
        db.close()

def initialize():
    db_path().parent.mkdir(parents=True, exist_ok=True)
    with transaction() as db:
        db.executescript(SCHEMA)
        # executescript commits its caller's transaction. Serialize the additive migration.
        db.execute('BEGIN IMMEDIATE')
        db.execute('INSERT OR IGNORE INTO charge_sites(station) SELECT id FROM stations')
        if 'altitude_m' not in {r['name'] for r in db.execute('PRAGMA table_info(position_reports)')}:
            db.execute('ALTER TABLE position_reports ADD COLUMN altitude_m REAL')
        columns={r['name'] for r in db.execute('PRAGMA table_info(orders)')}
        for flag in ('pickup_reported','manual_hold'):
            if flag not in columns:
                db.execute(f'ALTER TABLE orders ADD COLUMN {flag} INTEGER NOT NULL DEFAULT 0')

def digest(key):
    return hashlib.sha256(key.encode()).hexdigest()

LOCAL_CUSTOMER = '微信点餐'
TRIAL_ACTORS = (
    ('调度员','dispatch',''),('运维观察员','observer',''),
    ('禾田店员','merchant','禾田厨房'),('南街店员','merchant','南街面馆'),
    ('东区配送员','carrier','东区配送'),('西区配送员','carrier','西区配送'),
    ('海棠站员','station','海棠站'),('南门站员','station','南门站'),
    (LOCAL_CUSTOMER,'customer',''))

def seed(*, extra_customers=()):
    """Explicitly provision local acceptance resources. Existing keys are never rotated."""
    initialize()
    keys = {}
    with transaction() as db:
        db.executemany('INSERT OR IGNORE INTO products VALUES(?,?,?,?)', [
            ('rice','香菇鸡肉饭','禾田厨房',2200), ('noodle','时蔬拌面','南街面馆',1800)])
        # Trial packed weights. Do not invent values for other items or replace site data.
        db.executemany('INSERT OR IGNORE INTO parcel_weights VALUES(?,?)',[('rice',500),('noodle',400)])
        db.executemany('INSERT OR IGNORE INTO stations VALUES(?,?)', [('海棠站',2),('南门站',1)])
        db.execute('INSERT OR IGNORE INTO charge_sites(station) SELECT id FROM stations')
        db.executemany('INSERT OR IGNORE INTO devices(id,carrier) VALUES(?,?)',
                       [('D-01','东区配送'),('D-02','西区配送')])
        actors = TRIAL_ACTORS + tuple((name,'customer','') for name in extra_customers)
        for name, role, scope in actors:
            if not db.execute('SELECT 1 FROM actors WHERE name=?',(name,)).fetchone():
                key = secrets.token_urlsafe(32)
                db.execute('INSERT INTO actors VALUES(?,?,?,?)',(name,role,scope,digest(key)))
                keys[name] = key
    return keys

def now():
    return int(time.time())

def log(db, actor, action, detail='', order=None, issue=None):
    return db.execute('INSERT INTO events(order_id,issue,actor,action,detail,at) VALUES(?,?,?,?,?,?)',
                      (order,issue,actor,action,detail,now())).lastrowid

if __name__ == '__main__':
    import json
    keys = seed()
    if keys:
        print(json.dumps(keys, ensure_ascii=False, indent=2))
    else:
        print('全部账号已存在。')
