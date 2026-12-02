"""Analytical fixtures, malformed data, gaps, and 2..20 aircraft oracle checks."""
import copy
from contextlib import closing, redirect_stdout
import csv
from dataclasses import asdict, replace
import json
import gzip
import io
import math
from pathlib import Path
import random
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from algorithms.trajectory_conflicts import Barrier,Config,Sample,_clip,detect,to_enu
from experiments.trajectory_conflict_input import load_archive
from experiments.analyze_trajectory_conflicts import analyze

C=Config(0,0,10,5,10,200)


def geo(e,n,u):
    """Test-only ECEF inverse, equatorial ENU origin; verifies meter fixtures."""
    x,y,z=6378137+u,e,n;p=math.hypot(x,y);lat=math.atan2(z,p*(1-6.6943799901413165e-3))
    for _ in range(10):
        radius=6378137/math.sqrt(1-6.6943799901413165e-3*math.sin(lat)**2)
        height=p/math.cos(lat)-radius
        lat=math.atan2(z,p*(1-6.6943799901413165e-3*radius/(radius+height)))
    return math.degrees(math.atan2(y,x)),math.degrees(lat),height


def track(entries):
    return [Sample(t,i+1,geo(*xyz),'FLYING','RUNNING',order_id='test-order',attempt_id='attempt-1') for i,(t,xyz) in enumerate(entries)]


def result(tracks,**kwargs):return detect(tracks,C,**kwargs)
def semantic(value):return {k:v for k,v in value.items() if k!='stats'}


class TrajectoryConflictTests(unittest.TestCase):
    def test_wgs84_enu_conversion_has_meter_units(self):
        self.assertEqual(to_enu((0,0,0),C),(0,0,0))
        for a,b in zip(to_enu(geo(100,200,50),C),(100,200,50)):self.assertAlmostEqual(a,b,places=6)
        city=replace(C,origin_lon=114.0579,origin_lat=22.5431)
        self.assertTrue(9<to_enu((114.058,22.5431,120),city)[0]<11)

    def test_separated_always_has_no_event(self):
        r=result({'A':track([(0,(0,0,100)),(10,(0,0,100))]),'B':track([(0,(100,0,100)),(10,(100,0,100))])})
        self.assertEqual(r['events'],[]);self.assertEqual(r['stats']['unknown_pair_seconds'],0)

    def test_swept_crossing_between_samples_is_detected(self):
        r=result({'A':track([(0,(-100,0,100)),(10,(100,0,100))]),'B':track([(0,(0,0,100)),(10,(0,0,100))])})
        self.assertEqual(len(r['events']),1);e=r['events'][0]
        self.assertAlmostEqual(e['start'],4.5,places=6);self.assertAlmostEqual(e['end'],5.5,places=6)
        self.assertAlmostEqual(e['minimum']['time'],5,places=6);self.assertLess(e['minimum']['distance_3d_m'],1e-6)
        self.assertTrue(e['cells']);self.assertIn('raw_samples',e['minimum']['a']['brackets'][0])

    def test_spatial_intersection_at_different_times_is_not_simultaneous(self):
        a=track([(0,(-100,0,100)),(10,(100,0,100))])
        b=track([(0,(0,100,100)),(2,(0,0,100)),(4,(0,-100,100)),(10,(0,-200,100))])
        self.assertFalse(result({'A':a,'B':b})['events'])

    def test_vertical_separation_rejects_horizontal_nearness(self):
        self.assertFalse(result({'A':track([(0,(0,0,100)),(10,(0,0,100))]),'B':track([(0,(1,0,120)),(10,(1,0,120))])})['events'])

    def test_horizontal_separation_rejects_vertical_nearness(self):
        self.assertFalse(result({'A':track([(0,(0,0,100)),(10,(0,0,100))]),'B':track([(0,(20,0,101)),(10,(20,0,101))])})['events'])

    def test_three_devices_and_contiguous_cells_merge_per_pair(self):
        tracks={key:track([(t,(x,0,100)) for t in (0,2,4)]) for key,x in (('A',0),('B',3),('C',6))}
        r=result(tracks);self.assertEqual([e['pair'] for e in r['events']],[('A','B'),('A','C'),('B','C')])
        self.assertTrue(all(e['start']==0 and e['end']==4 for e in r['events']))

    def test_sampling_gap_does_not_create_a_crossing(self):
        tracks={'A':track([(0,(-100,0,100)),(20,(100,0,100))]),'B':track([(0,(0,0,100)),(20,(0,0,100))])}
        r=result(tracks);self.assertFalse(r['events']);self.assertEqual(r['stats']['unknown_pair_seconds'],20)
        self.assertIn('PARTIAL',r['assessment'])

    def test_phase_and_attempt_boundaries_are_unknown_not_interpolated(self):
        a=track([(0,(-100,0,100)),(10,(100,0,100))]);b=track([(0,(0,0,100)),(10,(0,0,100))])
        for change in ({'phase':'EMERGENCY'},{'attempt_id':'attempt-2'},{'faulted':True,'fault_id':'F'},{'run_state':'PAUSED'}):
            r=result({'A':[a[0],replace(a[1],**change)],'B':b})
            self.assertFalse(r['events']);self.assertEqual(r['stats']['unknown_pair_seconds'],10)

    def test_event_barrier_blocks_even_identical_metadata(self):
        tracks={'A':track([(0,(-100,0,100)),(10,(100,0,100))]),'B':track([(0,(0,0,100)),(10,(0,0,100))])}
        r=result(tracks,barriers=(Barrier(5,1,'RESET','A'),))
        self.assertFalse(r['events']);self.assertTrue(r['unknown'])

    def test_unrelated_device_fault_does_not_block_pair(self):
        tracks={'A':track([(0,(-100,0,100)),(10,(100,0,100))]),'B':track([(0,(0,0,100)),(10,(0,0,100))]),'C':track([(0,(1000,0,100)),(10,(1000,0,100))])}
        self.assertTrue(result(tracks,barriers=(Barrier(5,1,'FAULT_TRIGGERED','C'),))['events'])

    def test_explicit_missing_sample_blocks_both_adjacent_intervals(self):
        a=track([(0,(-100,0,100)),(5,(0,0,100)),(10,(100,0,100))]);a[1]=replace(a[1],position=None,missing_reason='missing source')
        r=result({'A':a,'B':track([(0,(0,0,100)),(10,(0,0,100))])})
        self.assertFalse(r['events']);self.assertEqual(r['stats']['unknown_pair_seconds'],10)

    def test_duplicate_time_last_sequence_preserves_versions_and_breaks_incoming(self):
        a=track([(0,(-100,0,100)),(5,(-100,0,100)),(5,(100,0,100)),(10,(100,0,100))])
        r=result({'A':a,'B':track([(0,(100,0,100)),(10,(100,0,100))])})
        self.assertEqual(len(r['events']),1);self.assertEqual(r['events'][0]['start'],5)
        self.assertTrue(any(len(b['raw_samples'])==2 for b in r['events'][0]['minimum']['a']['brackets']))
        self.assertEqual(r['stats']['unknown_pair_seconds'],5)

    def test_positive_points_do_not_merge_across_unknown_gap(self):
        r=result({'A':track([(0,(0,0,100)),(20,(0,0,100))]),'B':track([(0,(1,0,100)),(20,(1,0,100))])})
        self.assertEqual([(e['start'],e['end']) for e in r['events']],[(0,0),(20,20)])

    def test_one_empty_track_is_unassessable_all_empty_is_error(self):
        r=result({'A':[],'B':track([(0,(0,0,100)),(10,(1,0,100))])})
        self.assertEqual(r['assessment'],'UNASSESSABLE');self.assertEqual(r['stats']['unknown_pair_seconds'],10)
        with self.assertRaises(ValueError):result({'A':[],'B':[]})

    def test_nonoverlapping_times_are_unknown_not_safe(self):
        r=result({'A':track([(0,(0,0,100)),(1,(1,0,100))]),'B':track([(5,(0,0,100)),(6,(1,0,100))])})
        self.assertFalse(r['events']);self.assertEqual(r['stats']['known_pair_seconds'],0)

    def test_reversed_time_duplicate_sequence_and_negative_time_are_errors(self):
        b=track([(0,(0,0,100)),(1,(1,0,100))])
        for a in ([b[1],b[0]],[b[0],replace(b[1],seq=1)],[replace(b[0],time=-1)]):
            with self.assertRaises(ValueError):result({'A':a,'B':b})

    def test_bad_coordinates_and_missing_metadata_are_errors(self):
        b=track([(0,(0,0,100))])
        for change in ({'position':(181,0,0)},{'position':(0,91,0)},{'position':(float('nan'),0,0)},
                       {'position':(0,0,float('inf'))},{'phase':''},{'position':None},{'faulted':'yes'}):
            with self.assertRaises(ValueError):result({'A':[replace(b[0],**change)],'B':b})

    def test_configuration_and_coverage_bounds_are_validated(self):
        tr={'A':track([(0,(0,0,100))]),'B':track([(0,(1,0,100))])}
        for cfg in (replace(C,horizontal_m=0),replace(C,vertical_m=True),replace(C,origin_lon=200),replace(C,time_tolerance_s=.1)):
            with self.assertRaises(ValueError):detect(tr,cfg)
        with self.assertRaises(ValueError):result(tr,start=10,end=5)
        with self.assertRaises(ValueError):result(tr,prefilter=3)
        with self.assertRaises(ValueError):result({str(i):tr['A'] for i in range(21)})

    def test_unconfirmed_continuity_and_teleport_are_unknown(self):
        a=track([(0,(-100,0,100)),(1,(100,0,100))]);b=track([(0,(0,0,100)),(1,(0,0,100))])
        for altered,cfg in (([a[0],replace(a[1],continuity_known=False)],C),(a,replace(C,max_speed_mps=50))):
            r=detect({'A':altered,'B':b},cfg);self.assertFalse(r['events']);self.assertTrue(r['unknown'])

    def test_reference_and_pruned_results_match_two_through_twenty(self):
        rng=random.Random(42)
        for count in (2,3,5,10,20):
            tr={f'D{i:02}':track([(t,(rng.uniform(-30,30),rng.uniform(-30,30),rng.uniform(100,115))) for t in (0,3,6,9)]) for i in range(count)}
            before=copy.deepcopy(tr);a=result(tr);b=result(tr,prefilter=False)
            self.assertEqual(semantic(a),semantic(b));self.assertEqual(tr,before)
            self.assertLessEqual(a['stats']['distance_evaluations'],b['stats']['distance_evaluations'])

    def test_repeat_and_dictionary_order_do_not_change_output(self):
        tr={'A':track([(0,(-100,0,100)),(10,(100,0,100))]),'B':track([(0,(0,0,100)),(10,(0,0,100))])}
        self.assertEqual(result(tr),result(dict(reversed(list(tr.items())))))

    def test_clip_tangency_vertical_and_combined_thresholds(self):
        self.assertEqual(_clip((-10,10,0),(10,10,0),10,1),(.5,.5))
        self.assertIsNone(_clip((-10,0,10),(10,0,10),10,5))
        a,b=_clip((-20,-15,-10),(20,15,10),10,5)
        self.assertAlmostEqual(a,.3);self.assertAlmostEqual(b,.7)

    def test_independent_dense_oracle_checks_linear_cell_solver(self):
        rng=random.Random(137)
        for _ in range(100):
            a=tuple(rng.uniform(-25,25) for _ in range(3));b=tuple(rng.uniform(-25,25) for _ in range(3))
            hit=_clip(a,b,10,5)
            for i in range(1001):
                u=i/1000;q=tuple(x+(y-x)*u for x,y in zip(a,b))
                if math.hypot(*q[:2])<=10 and abs(q[2])<=5:
                    self.assertIsNotNone(hit);self.assertTrue(hit[0]-1e-10<=u<=hit[1]+1e-10)
            if hit:
                u=sum(hit)/2;q=tuple(x+(y-x)*u for x,y in zip(a,b))
                self.assertLessEqual(math.hypot(*q[:2]),10+1e-8);self.assertLessEqual(abs(q[2]),5+1e-8)

    def test_asynchronous_knots_align_only_in_trusted_overlap(self):
        a=track([(0,(-100,0,100)),(10,(100,0,100))]);b=track([(2,(0,0,100)),(7,(0,0,100)),(12,(0,0,100))])
        r=result({'A':a,'B':b});self.assertEqual(len(r['events']),1)
        self.assertAlmostEqual(r['events'][0]['start'],4.5);self.assertEqual(r['stats']['unknown_pair_seconds'],4)

    def test_tiny_unknown_cells_are_not_merged_as_one_conflict(self):
        r=result({'A':track([(0,(0,0,100)),(5e-10,(0,0,100))]),'B':track([(0,(1,0,100)),(5e-10,(1,0,100))])})
        self.assertEqual(len(r['events']),2);self.assertEqual(r['stats']['unknown_pair_seconds'],5e-10)

    def test_separate_minima_are_not_claimed_at_joint_minimum(self):
        r=result({'A':track([(0,(-8,0,100)),(10,(8,0,108))]),'B':track([(0,(0,0,100)),(10,(0,0,100))])})
        e=r['events'][0];self.assertLess(e['min_horizontal_m'],1e-6);self.assertLess(e['min_vertical_m'],1e-6)
        self.assertGreater(e['minimum']['horizontal_m'],1);self.assertGreater(e['minimum']['vertical_m'],3)

    def test_event_cursor_catches_barrier_at_left_timestamp(self):
        a=track([(0,(-100,0,100)),(5,(-100,0,100)),(10,(100,0,100))]);a=[replace(p,event_sequence=e) for p,e in zip(a,(0,1,3))]
        r=result({'A':a,'B':track([(0,(0,0,100)),(10,(0,0,100))])},barriers=(Barrier(5,2,'RESET','A'),))
        self.assertFalse(r['events']);self.assertEqual(r['stats']['unknown_pair_seconds'],5)

    def test_enu_radius_and_foreign_barriers_fail_explicitly(self):
        tr={'A':track([(0,(0,0,100))]),'B':track([(0,(1,0,100))])}
        with self.assertRaises(ValueError):result(tr,barriers=(Barrier(0,1,'RESET','foreign'),))
        with self.assertRaises(ValueError):result({'A':track([(0,(30000,0,100))]),'B':tr['B']})


def make_database(path):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('CREATE TABLE delivery_runs(id TEXT,state TEXT,saved_at TEXT,record TEXT,summary TEXT)')
        db.execute('CREATE TABLE delivery_run_frames(run_id TEXT,seq INTEGER,time REAL,frame TEXT)')
        record={'schema_version':1,'algorithm_version':'delivery-runtime-recovery-v1','created_at':'2026-01-01T00:00:00Z',
            'saved_at':'2026-01-01T00:00:10Z','state':'STOPPED','elapsed':10,'event_sequence':0,'events':[],'orders':[],
            'scene':{'frame':{'lon':0,'lat':0},'drones':[{'id':'A'},{'id':'B'}]},
            'recording':{'origin':'recorded','sequence':2,'last_time':10,'stride':1},'recovery':{'attempts':[]}}
        db.execute('INSERT INTO delivery_runs VALUES(?,?,?,?,?)',('R','STOPPED',record['saved_at'],json.dumps(record),json.dumps({'saved_at':record['saved_at']})))
        for seq,t in ((1,0),(2,10)):
            f={'seq':seq,'time':t,'state':'RUNNING','event_sequence':0,'kind':'sample','drones':[
                {'id':k,'position':dict(zip(('lon','lat','alt'),geo(i*100,0,100))),'phase':'站内待命','order_id':None,'battery':90} for i,k in enumerate(('A','B'))]}
            db.execute('INSERT INTO delivery_run_frames VALUES(?,?,?,?)',('R',seq,t,json.dumps(f)))


class ConflictArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.path=Path(self.temp.name)/'archive.sqlite3';make_database(self.path)

    def test_loader_is_readonly_and_preserves_saved_at_independence(self):
        before=self.path.read_bytes();a=load_archive(self.path,'R');self.assertEqual(self.path.read_bytes(),before)
        with closing(sqlite3.connect(self.path)) as db, db:
            record=json.loads(db.execute('SELECT record FROM delivery_runs').fetchone()[0]);record['saved_at']='2026-01-01T00:00:11Z'
            db.execute('UPDATE delivery_runs SET saved_at=?,record=?,summary=?',(record['saved_at'],json.dumps(record),json.dumps({'saved_at':record['saved_at']})))
        b=load_archive(self.path,'R');self.assertEqual(result(a.tracks)['analysis_id'],result(b.tracks)['analysis_id'])

    def test_loader_missing_device_is_explicit_unknown(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            f=json.loads(db.execute('SELECT frame FROM delivery_run_frames WHERE seq=2').fetchone()[0]);f['drones'].pop()
            db.execute('UPDATE delivery_run_frames SET frame=? WHERE seq=2',(json.dumps(f),))
        a=load_archive(self.path,'R');r=result(a.tracks)
        self.assertEqual(r['stats']['unknown_pair_seconds'],10)

    def test_partial_archive_warns_without_filling_tail(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            r=json.loads(db.execute('SELECT record FROM delivery_runs').fetchone()[0]);r['elapsed']=20
            db.execute('UPDATE delivery_runs SET record=?',(json.dumps(r),))
        a=load_archive(self.path,'R');self.assertEqual(a.manifest['source_status'],'partial')
        self.assertTrue(detect(a.tracks,C,start=a.start,end=a.end)['unknown'])

    def test_loader_rejects_inconsistent_wall_metadata(self):
        with closing(sqlite3.connect(self.path)) as db, db:db.execute("UPDATE delivery_runs SET saved_at='different'")
        with self.assertRaisesRegex(ValueError,'saved_at'):load_archive(self.path,'R')

    def test_loader_rejects_reversed_time_or_bad_column_time(self):
        with closing(sqlite3.connect(self.path)) as db, db:db.execute('UPDATE delivery_run_frames SET time=-1 WHERE seq=2')
        with self.assertRaises(ValueError):load_archive(self.path,'R')

    def test_missing_run_and_no_frames_are_errors(self):
        with self.assertRaises(ValueError):load_archive(self.path,'missing')
        with closing(sqlite3.connect(self.path)) as db, db:db.execute('DELETE FROM delivery_run_frames')
        with self.assertRaises(ValueError):load_archive(self.path,'R')

    def test_input_budget_rejects_without_truncating_or_writing(self):
        before=self.path.read_bytes()
        for name in ('MAX_RECORD_BYTES','MAX_FRAME_BYTES','MAX_ARCHIVE_BYTES','MAX_FRAMES'):
            with patch('experiments.trajectory_conflict_input.'+name,1):
                with self.assertRaisesRegex(ValueError,'resource budget'):load_archive(self.path,'R')
        self.assertEqual(before,self.path.read_bytes())

    def test_cli_json_csv_and_all_original_observations(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            for seq,payload in db.execute('SELECT seq,frame FROM delivery_run_frames').fetchall():
                frame=json.loads(payload);frame['drones'][1]['position']=dict(zip(('lon','lat','alt'),geo(1,0,100)))
                db.execute('UPDATE delivery_run_frames SET frame=? WHERE seq=?',(json.dumps(frame),seq))
        before=self.path.read_bytes();out=Path(self.temp.name)/'analysis'
        with redirect_stdout(io.StringIO()):
            analyze(self.path,'R',out,dict(horizontal_m=10,vertical_m=5,max_gap_s=10,max_speed_mps=200))
        payload=json.loads((out/'conflicts.json').read_text());self.assertEqual(len(payload['events']),1)
        self.assertEqual(payload['events'][0]['end'],10)
        with (out/'conflicts.csv').open(encoding='utf-8-sig',newline='') as f:rows=list(csv.DictReader(f))
        self.assertEqual(len(rows),1);self.assertAlmostEqual(float(rows[0]['min_distance_3d_m']),1)
        with gzip.open(out/'observations.jsonl.gz','rt',encoding='utf8') as f:observations=[json.loads(line) for line in f]
        self.assertEqual(len(observations),4);self.assertEqual({r['drone_id'] for r in observations},{'A','B'})
        self.assertEqual(self.path.read_bytes(),before)

    def test_cli_refuses_incomplete_source_instead_of_success_claim(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            r=json.loads(db.execute('SELECT record FROM delivery_runs').fetchone()[0]);r['elapsed']=20
            db.execute('UPDATE delivery_runs SET record=?',(json.dumps(r),))
        out=Path(self.temp.name)/'incomplete'
        with self.assertRaisesRegex(ValueError,'complete archive'):
            analyze(self.path,'R',out,dict(horizontal_m=10,vertical_m=5,max_gap_s=10,max_speed_mps=200))
        self.assertFalse((out/'conflicts.json').exists())


if __name__=='__main__':unittest.main()
