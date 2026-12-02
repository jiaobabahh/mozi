import copy
import unittest
from backend.deconfliction_feasibility import evaluate,aggregate
from experiments.feasibility_cost_study import fixture


def run(name):
    p,tr,c,ctx,end=fixture(name)
    return evaluate(p,tr,c,ctx,start=0,end=end,scenario_id=name,seed=42,input_version='synthetic-cost-v1')


class FeasibilityTests(unittest.TestCase):
    def test_aggregate_three_states_and_no_empty_default_pass(self):
        self.assertEqual(aggregate([]),'UNVERIFIED')
        self.assertEqual(aggregate([{'status':'PASS'}]),'FEASIBLE')  # Rule only, not a fabricated feasible project scenario.
        self.assertEqual(aggregate([{'status':'PASS'},{'status':'UNVERIFIED'}]),'UNVERIFIED')
        self.assertEqual(aggregate([{'status':'FAIL'},{'status':'UNVERIFIED'}]),'INFEASIBLE')
        self.assertEqual(aggregate([{'status':'UNKNOWN_STATUS'}]),'UNVERIFIED')

    def test_two_second_delay_still_on_time_but_capacity_unknown(self):
        r=run('on_time');self.assertEqual(r['status'],'UNVERIFIED');self.assertEqual(r['total_wait_seconds'],2)
        self.assertEqual(r['comparison']['candidate_event_count'],0);self.assertEqual(r['metrics']['on_time_count_change'],0)
        self.assertEqual([o['delay_seconds'] for o in r['order_estimates']],[2,0])

    def test_deadline_miss_not_failed_delivery(self):
        r=run('deadline_miss');self.assertEqual(r['status'],'INFEASIBLE');self.assertEqual(r['metrics']['on_time_count_change'],-1)
        self.assertTrue(r['order_estimates'][0]['baseline_on_time']);self.assertFalse(r['order_estimates'][0]['candidate_on_time'])

    def test_low_battery_is_preexisting_not_invented_wait_drain(self):
        r=run('low_battery');self.assertEqual(r['status'],'INFEASIBLE')
        row=r['battery_estimates'][0];self.assertAlmostEqual(row['candidate_return_battery_percent'],24.9)
        self.assertEqual(row['baseline_return_battery_percent'],row['candidate_return_battery_percent'])
        self.assertEqual(row['waiting_consumption_percentage_points'],0)

    def test_existing_charging_capacity_violation(self):
        r=run('charging_capacity');self.assertEqual(r['status'],'INFEASIBLE')
        failure=next(c for c in r['checks'] if c['constraint']=='charging_capacity' and c['status']=='FAIL')
        self.assertEqual(failure['values']['planned_charge_start_sim_seconds'],0)
        self.assertEqual(failure['values']['earliest_charge_start_sim_seconds'],400)

    def test_launch_slots_not_assumed_from_chargers(self):
        r=run('all_existing_checks_pass');self.assertEqual(r['status'],'UNVERIFIED')
        self.assertEqual([c['constraint'] for c in r['checks'] if c['status']!='PASS'],['launch_and_waiting_resource_capacity'])

    def test_dependency_overlap(self):
        r=run('dependent_overlap');self.assertEqual(r['status'],'INFEASIBLE')
        self.assertTrue(r['dependency_estimates'][0]['known_overlap_order_ids'])

    def test_incomplete_dependency(self):
        r=run('incomplete_dependency');self.assertEqual(r['status'],'UNVERIFIED')
        self.assertTrue(any(c['constraint']=='subsequent_task_chain' and c['status']=='UNVERIFIED' for c in r['checks']))

    def test_missing_battery_and_parameters_are_not_default_passes(self):
        for name in ('missing_battery','missing_parameters','unsupported_wait_state'):
            r=run(name);self.assertIsNone(r['metrics']['battery_consumption_change_percentage_points'])
            self.assertEqual(r['status'],'UNVERIFIED')

    def test_unknown_trajectory(self):
        r=run('unknown_trajectory');self.assertEqual(r['status'],'UNVERIFIED');self.assertFalse(r['order_estimates'])

    def test_third_party_conflict_rechecked(self):
        r=run('third_party');self.assertEqual(r['status'],'INFEASIBLE');self.assertEqual(r['comparison']['new_event_pairs'],[['A','C']])

    def test_twenty_with_later_tasks_is_not_blindly_accepted(self):
        r=run('twenty_multi_task');self.assertEqual(r['status'],'UNVERIFIED');self.assertEqual(len(r['order_estimates']),20)
        self.assertEqual(sum(d['subsequent_task_count'] for d in r['dependency_estimates']),20)
        self.assertEqual(r['metrics']['full_context_order_count'],40)
        self.assertIsNone(r['metrics']['on_time_count_change'])
        self.assertIsNone(r['metrics']['battery_consumption_change_percentage_points'])

    def test_frozen_inputs_and_determinism(self):
        p,tr,c,ctx,end=fixture('on_time');before=copy.deepcopy((p,tr,ctx))
        args=dict(start=0,end=end,scenario_id='S',seed=42,input_version='v1')
        a=evaluate(p,tr,c,ctx,**args);b=evaluate(p,tr,c,ctx,**args)
        self.assertEqual(a,b);self.assertEqual(before,(p,tr,ctx))

    def test_candidate_geometry_tampering_is_not_costed(self):
        p,tr,c,ctx,end=fixture('on_time');p['candidate_tracks']['A'][5]['position']=(114,22,0)
        r=evaluate(p,tr,c,ctx,start=0,end=end,scenario_id='S',seed=42,input_version='v1')
        self.assertEqual(r['status'],'UNVERIFIED');self.assertFalse(r['order_estimates'])

    def test_stale_original_rejected(self):
        p,tr,c,ctx,end=fixture('on_time');p['baseline_analysis']['input_fingerprint']='wrong'
        r=evaluate(p,tr,c,ctx,start=0,end=end,scenario_id='S',seed=42,input_version='v1');self.assertFalse(r['order_estimates'])

    def test_delivery_milestone_requires_service_evidence(self):
        p,tr,c,ctx,end=fixture('on_time');ctx['task-A']['job']['delivered_at']=11
        r=evaluate(p,tr,c,ctx,start=0,end=end,scenario_id='S',seed=42,input_version='v1');self.assertFalse(any(o['drone_id']=='A' for o in r['order_estimates']))
