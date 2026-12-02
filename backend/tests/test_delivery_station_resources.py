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
