import unittest
from dataclasses import replace
from experiments.conflict_quality import quality,cases
from algorithms.trajectory_conflicts import Config,detect

class ConflictQualityTests(unittest.TestCase):
    def test_zero_denominators_are_null(self):
        from experiments.conflict_quality import rates
        self.assertEqual(rates(dict(TP=0,FP=0,FN=0)),dict(precision=None,recall=None))
    def test_analytic_pair_time_confusion_matrix(self):
        r=quality();self.assertEqual(r['totals']['FP'],0);self.assertEqual(r['totals']['FN'],0)
        self.assertGreater(r['totals']['unknown'],0);self.assertEqual(len(r['cases']),16)

    def test_repeatable_truth_and_outputs(self):self.assertEqual(quality(),quality())

    def test_short_approach_and_merged_event_bounds(self):
        r={row['name']:row for row in quality()['cases']}
        for name,start,end in [('short_approach',.45,.55),('between_samples',4.5,5.5),('continuous_merge',0,10)]:
            events=r[name]['result']['events'];self.assertEqual(len(events),1)
            self.assertAlmostEqual(events[0]['start'],start,places=7);self.assertAlmostEqual(events[0]['end'],end,places=7)

    def test_unknowns_not_forced_into_negative_samples(self):
        r={row['name']:row for row in quality()['cases']}
        for name in ('gap','state_break','missing_observation'):
            self.assertEqual(r[name]['counts']['unknown'],39);self.assertEqual(r[name]['counts']['FN'],0)

    def test_repeated_timestamp_preserves_all_raw_versions(self):
        _,tracks,_,_=cases()[0];tracks['A'].insert(1,replace(tracks['A'][0],seq=2));tracks['A'][-1]=replace(tracks['A'][-1],seq=3)
        r=detect(tracks,Config(0,0,10,5,10,1000));self.assertEqual(r['stats']['raw_points'],5)

    def test_invalid_coordinates_and_negative_delta_rejected(self):
        for kind in ('coordinate','time'):
            _,tr,_,_=cases()[0];tr['A'][-1]=replace(tr['A'][-1],**({'position':(float('nan'),0,0)} if kind=='coordinate' else {'time':-1}))
            with self.assertRaises(ValueError):detect(tr,Config(0,0,10,5,10,1000))

    def test_archive_cursor_validation_is_not_removed_by_optimization(self):
        import json,sqlite3,tempfile
        from pathlib import Path
        from contextlib import closing
        from backend.tests.test_trajectory_conflicts import make_database
        from experiments.trajectory_conflict_input import load_archive
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'archive.sqlite3';make_database(path)
            with closing(sqlite3.connect(path)) as db,db:
                frame=json.loads(db.execute('SELECT frame FROM delivery_run_frames WHERE seq=2').fetchone()[0])
                frame['event_sequence']=99
                db.execute('UPDATE delivery_run_frames SET frame=? WHERE seq=2',(json.dumps(frame),))
            with self.assertRaisesRegex(ValueError,'absent'):load_archive(path,'R')
