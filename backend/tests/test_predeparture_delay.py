import copy
from dataclasses import replace
import unittest
from algorithms.predeparture_delay import study,DelayPolicy
from algorithms.trajectory_conflicts import Sample,detect
from experiments.predeparture_study import scenario,CONFIG


def run(name,**changes):
    tracks,tasks,policy,end=scenario(name)
    return study(tracks,CONFIG,replace(policy,**changes),tasks,start=0,end=end)


class PredepartureTests(unittest.TestCase):
    def test_crossing_minimum_wait_and_known_coverage(self):
        r=run('crossing');self.assertEqual(r['status'],'FEASIBLE_OFFLINE_PLAN');self.assertEqual(r['total_wait_seconds'],2)
        self.assertEqual(r['comparison']['candidate_event_count'],0);self.assertEqual(r['comparison']['unknown_pair_seconds_change'],0)

    def test_no_conflict_no_intervention(self):
        r=run('already_staggered');self.assertEqual(r['status'],'UNCHANGED_NO_CONFIRMED_CONFLICT');self.assertFalse(r['plan'])

    def test_new_third_party_conflict_rejected(self):
        r=run('third_party');self.assertEqual(r['status'],'NO_CANDIDATE')
        self.assertTrue(any(e.get('comparison',{}).get('new_event_pairs') for e in r['rejected']))

    def test_max_wait_is_not_exceeded(self):self.assertEqual(run('max_wait')['status'],'NO_CANDIDATE')

    def test_unreliable_wait_position_rejected(self):
        r=run('unreliable_pad');self.assertIn('waiting_position_not_station',[e['reason'] for e in r['rejected']])

    def test_gap_never_claims_safe(self):
        r=run('gap');self.assertEqual(r['status'],'NO_CANDIDATE');self.assertTrue(r['baseline_analysis']['unknown'])

    def test_horizon_preserves_all_original_points(self):
        r=run('horizon');self.assertEqual(r['status'],'NO_CANDIDATE')
        self.assertTrue(any(e['reason']=='translated_samples_outside_analysis_horizon' for e in r['rejected']))

    def test_downstream_dependency_rejected(self):
        r=run('dependency');self.assertIn('downstream_task_dependency_unmodelled',[e['reason'] for e in r['rejected']])

    def test_fault_rejected(self):self.assertEqual(run('fault')['status'],'NO_CANDIDATE')

    def test_multiple_conflict_groups_rechecked(self):
        r=run('two_groups');self.assertEqual(r['status'],'FEASIBLE_OFFLINE_PLAN');self.assertEqual(r['total_wait_seconds'],4)
        self.assertEqual(r['comparison']['baseline_event_count'],2);self.assertEqual(len(r['plan']),2)

    def test_twenty_is_deterministic(self):self.assertEqual(run('twenty'),run('twenty'))

    def test_source_unchanged_and_motion_exactly_translated(self):
        tracks,tasks,policy,end=scenario('crossing');before=copy.deepcopy(tracks);r=study(tracks,CONFIG,policy,tasks,start=0,end=end)
        self.assertEqual(tracks,before)
        for plan in r['plan']:
            candidate={s['seq']:s for s in r['candidate_tracks'][plan['drone_id']]}
            self.assertEqual(len(plan['point_mapping']),len(tracks[plan['drone_id']]))
            for mapping in plan['point_mapping']:
                old=next(s for s in tracks[plan['drone_id']] if s.seq==mapping['original_seq']);new=candidate[mapping['candidate_seq']]
                self.assertEqual(tuple(new['position']),old.position)
                self.assertEqual(new['time']-old.time,plan['wait_seconds'] if old.time>=10 else 0)
                self.assertEqual(replace(Sample(**new),seq=old.seq,time=old.time),old)

    def test_detector_integration_matches_export(self):
        r=run('crossing');tr={k:[Sample(**s) for s in ps] for k,ps in r['candidate_tracks'].items()}
        self.assertEqual(r['candidate_analysis'],detect(tr,CONFIG,start=0,end=60,prefilter=False))

    def test_bad_config_and_budget(self):
        for kwargs in ({'step_s':0},{'maximum_wait_s':0},{'max_candidates':0}):
            with self.assertRaises(ValueError):run('crossing',**kwargs)
        r=run('crossing',max_candidates=1);self.assertEqual(r['status'],'NO_CANDIDATE')

    def test_historical_input_never_implicitly_certified(self):
        tr,tasks,p,end=scenario('crossing');r=study(tr,CONFIG,p,tasks,start=0,end=end,source_kind='REAL_HISTORY')
        self.assertEqual(r['status'],'NO_CANDIDATE');self.assertFalse(r['plan'])

    def test_multiple_tasks_for_same_drone_rejected(self):
        tr,tasks,p,end=scenario('crossing');tasks.append(replace(tasks[0],task_id='second-flight'))
        r=study(tr,CONFIG,p,tasks,start=0,end=end)
        self.assertIn('multiple_tasks_require_resimulation',[e['reason'] for e in r['rejected']])

    def test_no_event_with_gap_stays_unconfirmed(self):
        tr,tasks,p,end=scenario('already_staggered');tr['A'].pop(3)
        r=study(tr,CONFIG,p,tasks,start=0,end=end)
        self.assertEqual(r['status'],'UNCHANGED_UNCONFIRMED_ANALYSIS');self.assertFalse(r['plan'])

    def test_finite_horizon_and_resource_budget(self):
        tr,tasks,p,end=scenario('crossing')
        with self.assertRaises(ValueError):study(tr,CONFIG,p,tasks,start=0,end=float('inf'))
        with self.assertRaises(ValueError):study(tr,CONFIG,replace(p,max_candidates=10000),tasks,start=0,end=end)

    def test_remaining_conflict_is_not_discarded(self):
        r=run('crossing',minimum_wait_s=1,maximum_wait_s=1)
        self.assertGreater(r['rejected'][0]['comparison']['candidate_event_count'],0)

    def test_external_events_are_not_silently_time_shifted(self):
        from algorithms.trajectory_conflicts import Barrier
        tr,tasks,p,end=scenario('crossing');r=study(tr,CONFIG,p,tasks,start=0,end=end,barriers=(Barrier(20,1,'RESET','A'),))
        self.assertFalse(r['plan']);self.assertEqual(r['status'],'NO_CANDIDATE')
