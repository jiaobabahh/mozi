"""Manually authored schedules are the oracle, never checker-generated answers."""
import copy
import json
from pathlib import Path
import unittest
from experiments.resource_reference import check_resources

FIXTURES=Path(__file__).resolve().parents[2]/'experiments/resource_constraint_fixtures.json'


class ResourceReferenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.cases={c['id']:c for c in json.loads(FIXTURES.read_text(encoding='utf8'))['cases']}

    def document(self,key='A'):return copy.deepcopy(self.cases[key]['document'])

    def test_handwritten_truth_table_all_cases(self):
        for key,case in self.cases.items():
            with self.subTest(key=key):
                r=check_resources(case['document']);self.assertEqual(r['status'],case['expected_status'])
                expected=case['expected_capacity_witness']
                if expected:self.assertTrue(any(all(v.get(k)==value for k,value in expected.items()) for v in r['violations']))

    def test_shared_vs_independent_pads(self):
        self.assertEqual(check_resources(self.document('C'))['status'],'FAIL')
        self.assertEqual(check_resources(self.document('D'))['status'],'PASS')

    def test_half_open_release_boundary(self):self.assertEqual(check_resources(self.document('G'))['violations'],[])

    def test_charging_sufficiency_cannot_hide_takeoff_overload(self):
        r=check_resources(self.document('F'));self.assertTrue(all(v.get('pool_id')!='C' for v in r['violations']))
        self.assertEqual(r['status'],'FAIL')

    def test_wait_charging_drone_mutex_is_separate_from_pool_capacity(self):
        r=check_resources(self.document('M'));self.assertEqual([v['kind'] for v in r['violations']],['same_drone_mutex'])

    def test_wait_and_charging_shared_ground_pool(self):
        r=check_resources(self.document('P'));self.assertEqual(r['status'],'FAIL')
        self.assertTrue(any(v.get('pool_id')=='GROUND' and v['occupied_units']==2 for v in r['violations']))

    def test_station_scoping_and_cross_station_same_drone(self):
        d=self.document('I');self.assertEqual(check_resources(d)['status'],'PASS')
        for array in ('required_activities','reservations'):d[array][1]['drone_id']='A'
        self.assertEqual(check_resources(d)['status'],'FAIL')

    def test_twenty_drone_multiple_windows_repeat_and_no_mutation(self):
        d=self.document('J');before=copy.deepcopy(d);a=check_resources(d);b=check_resources(d)
        self.assertEqual(a,b);self.assertEqual(before,d)
        self.assertEqual(len(d['reservations']),120);self.assertEqual(len({r['drone_id'] for r in d['reservations']}),20)

    def test_nonempty_chain_must_recheck_delayed_reservations(self):
        self.assertEqual(check_resources(self.document('K-before'))['status'],'PASS')
        self.assertEqual(check_resources(self.document('K-after'))['status'],'FAIL')

    def test_missing_capacity_never_defaults(self):
        self.assertEqual(check_resources(self.document('H'))['status'],'UNVERIFIED')
        for value in (None,True,-1,1.5,'1'):
            d=self.document();d['stations'][0]['pools']['T']=value
            self.assertEqual(check_resources(d)['status'],'UNVERIFIED')

    def test_explicit_zero_capacity_means_unavailable(self):
        d=self.document();d['stations'][0]['pools']['T']=0
        self.assertEqual(check_resources(d)['status'],'FAIL')

    def test_missing_duration_or_bad_window(self):
        for value in (None,float('nan'),-1,0):
            d=self.document('G')
            for array in ('required_activities','reservations'):d[array][0]['end']=value
            self.assertEqual(check_resources(d)['status'],'UNVERIFIED')

    def test_unknown_station_or_resource_identity(self):
        d=self.document();d['reservations'][0]['station_id']='unknown'
        self.assertEqual(check_resources(d)['status'],'UNVERIFIED')
        d=self.document();d['stations'][0]['action_claims']['takeoff'][0]['pool_id']='unknown'
        self.assertEqual(check_resources(d)['status'],'UNVERIFIED')

    def test_missing_relationship_or_false_independence(self):
        d=self.document('C');d['stations'][0]['action_relationships'].pop()
        self.assertEqual(check_resources(d)['status'],'UNVERIFIED')
        d=self.document('C');d['stations'][0]['action_relationships'][0]['mode']='independent'
        self.assertEqual(check_resources(d)['status'],'UNVERIFIED')

    def test_coverage_manifest_rejects_missing_and_unbound_bookings(self):
        d=self.document();d['reservations'].pop();self.assertEqual(check_resources(d)['status'],'UNVERIFIED')
        d=self.document();d['reservations'][0]['end']+=1;self.assertEqual(check_resources(d)['status'],'UNVERIFIED')

    def test_real_history_never_promoted(self):self.assertEqual(check_resources(self.document('N'))['status'],'UNVERIFIED')

    def test_incomplete_inventory_or_schedule(self):
        for field in ('inventory_complete','reservations_complete','cross_station_rule','same_drone_rule'):
            d=self.document();d.pop(field);self.assertEqual(check_resources(d)['status'],'UNVERIFIED')

    def test_duplicate_identity(self):
        d=self.document();d['reservations'].append(copy.deepcopy(d['reservations'][0]))
        self.assertEqual(check_resources(d)['status'],'UNVERIFIED')

    def test_unknown_source_and_bad_shape(self):
        for d in (None,{},[],{'format':'bad'}):self.assertEqual(check_resources(d)['status'],'UNVERIFIED')
        d=self.document();d['window']=None;self.assertEqual(check_resources(d)['status'],'UNVERIFIED')

    def test_resource_pass_does_not_change_original_feasibility(self):
        from experiments.feasibility_cost_study import fixture
        from backend.deconfliction_feasibility import evaluate
        p,tr,c,ctx,end=fixture('all_existing_checks_pass')
        self.assertEqual(check_resources(self.document('L'))['status'],'PASS')
        self.assertEqual(self.document('L')['candidate_binding']['study_id'],p['study_id'])
        r=evaluate(p,tr,c,ctx,start=0,end=end,scenario_id='task26-L',seed=42,input_version='synthetic-cost-v1')
        self.assertEqual(r['status'],'UNVERIFIED')
        self.assertFalse(r['full_resimulation'])

    def test_research_station_limit_not_implicitly_expanded(self):
        d=self.document();d['stations']=[{**copy.deepcopy(d['stations'][0]),'id':str(i)} for i in range(9)]
        self.assertEqual(check_resources(d)['status'],'UNVERIFIED')

    def test_missing_action_claim(self):
        d=self.document();d['stations'][0]['action_claims'].pop('waiting')
        self.assertEqual(check_resources(d)['status'],'UNVERIFIED')
