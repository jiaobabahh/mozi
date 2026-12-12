import copy
import unittest

from pydantic import ValidationError

from backend.delivery_scenarios import ScenarioDocument, build_scene, example_document, fingerprint


class DeliveryStationResourcesTests(unittest.TestCase):
    def legacy_document(self):
        document = example_document(count=0).model_dump(mode='json')
        for station in document['stations']:
            station.pop('charging_slots', None)
        return document

    def test_legacy_document_round_trip_preserves_content_and_fingerprint(self):
        document = self.legacy_document()
        parsed = ScenarioDocument.model_validate(document)
        self.assertEqual(parsed.model_dump(mode='json'), document)
        self.assertEqual(fingerprint(parsed), fingerprint(document))
        self.assertEqual([station.charging_slots for station in parsed.stations], [16, 16])
        self.assertEqual(build_scene(parsed)['station_charging_slots'],
                         {station['id']: 16 for station in document['stations']})

    def test_explicit_capacity_survives_json_round_trip_and_reaches_runtime_scene(self):
        for capacity in (1, 16):
            with self.subTest(capacity=capacity):
                document = self.legacy_document()
                document['stations'][0]['charging_slots'] = capacity
                parsed = ScenarioDocument.model_validate(document)
                restored = ScenarioDocument.model_validate_json(parsed.model_dump_json())
                self.assertEqual(restored.model_dump(mode='json'), document)
                self.assertEqual(fingerprint(restored), fingerprint(document))
                self.assertEqual(build_scene(restored)['station_charging_slots'][document['stations'][0]['id']],
                                 capacity)

    def test_changing_capacity_changes_fingerprint(self):
        document = self.legacy_document()
        document['stations'][0]['charging_slots'] = 1
        changed = copy.deepcopy(document)
        changed['stations'][0]['charging_slots'] = 2
        self.assertNotEqual(fingerprint(ScenarioDocument.model_validate(document)),
                            fingerprint(ScenarioDocument.model_validate(changed)))

    def test_competing_low_battery_drones_queue_only_with_one_slot(self):
        from backend.delivery_evaluation import evaluate_scenario
        scenario = {
            'name':'充电排队对照', 'city_name':'深圳', 'center':{'lon':114,'lat':22},
            'stations':[{'id':'S','name':'站点','x':0,'y':0}],
            'drones':[{'id':i,'station_id':'S','battery_percent':20} for i in ('D1','D2')],
            'orders':[{'id':i,'pickup':[1000,0],'dropoff':[5000,0]} for i in ('O1','O2')],
            'obstacles':[],
        }
        results=[]
        for slots in (1,2):
            scenario['stations'][0]['charging_slots']=slots
            results.append(evaluate_scenario(scenario,'shortest'))
        one, two = [r['plan']['optimized']['jobs'] for r in results]
        self.assertEqual(2,len({job['drone_id'] for job in one}))
        self.assertGreaterEqual(one[1]['charge_start'],one[0]['start'])
        self.assertEqual(two[0]['charge_start'],two[1]['charge_start'])
        self.assertGreater(results[0]['metrics']['average_wait_seconds'],
                           results[1]['metrics']['average_wait_seconds'])

    def test_invalid_capacities_are_rejected(self):
        for capacity in (0, -1, 17, 1.5, 1.0, True, False, '1', None):
            with self.subTest(capacity=capacity):
                document = self.legacy_document()
                document['stations'][0]['charging_slots'] = capacity
                with self.assertRaises(ValidationError):
                    ScenarioDocument.model_validate(document)

    def test_colocated_stations_keep_separate_capacity_and_drone_membership(self):
        document = self.legacy_document()
        first, second = document['stations']
        first['charging_slots'], second['charging_slots'] = 1, 2
        second.update(x=first['x'], y=first['y'])
        scene = build_scene(document)
        self.assertEqual(scene['station_charging_slots'], {first['id']: 1, second['id']: 2})
        self.assertEqual(scene['homes'][0], scene['homes'][1])
        self.assertEqual([drone['station_id'] for drone in scene['drones']],
                         [drone['station_id'] for drone in document['drones']])


if __name__ == '__main__':
    unittest.main()
