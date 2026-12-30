"""Use the real rolling engine, then corrupt individual pieces of its ledger."""
import unittest

from algorithms.city_delivery import Block
from backend import delivery_rolling, trip_coordination
from backend.delivery_runtime import DeliveryRun
from experiments.urban_audit import audit


def completed_sample():
    scenario = dict(
        name='验收场景', city_name='深圳', center=dict(lon=114.06, lat=22.54),
        stations=[dict(id='H', name='基地', x=0, y=0, charging_slots=1)],
        drones=[dict(id=d, station_id='H', battery_percent=15) for d in ('A', 'B')],
        orders=[], obstacles=[],
    )
    config = dict(source='sample', coordinated=True, city_network=True, tasks={},
                  origins={'A': [0, 0], 'B': [0, 0]}, slots={'H': 1}, free={})
    run = DeliveryRun(114.06, 22.54, scenario=scenario, dispatch_mode='rolling',
                      continuous=config, clock=lambda: 0)
    run.recording.preview = True
    for key, x, at, kg in [('a', 300, 0, 1), ('b', 300, 0, 1),
                           ('c', -300, 0, 1), ('d', 300, 1400, 8)]:
        delivery_rolling.submit(run, [x, 200], [x, -200], kg, 2400,
                                order_id=key, release_at=at, batch=True)
    run.control('start')
    delivery_rolling.advance(run, 10000)
    return run


class UrbanAuditTests(unittest.TestCase):
    def test_pooled_shared_pad_rejected_and_adjacent_charge_slots(self):
        run = completed_sample()
        self.assertEqual(run.metrics()['delivered'], 3)
        self.assertEqual(run.metrics()['rejected'], 1)
        self.assertEqual(len(run.jobs), 2)
        self.assertEqual(run.jobs[0]['charge_seconds'], run.jobs[1]['charge_start'])
        self.assertEqual(audit(run), [])

    def test_duplicate_and_missing_events_and_late_receipt(self):
        run = completed_sample()
        run.events.append(next(e for e in run.events if e['kind'] == 'DELIVERED'))
        run.events[:] = [e for e in run.events if e['kind'] != 'RETURNED']
        run.rolling['inputs'][0]['deadline_at'] = 1
        problems = ' '.join(audit(run))
        self.assertIn('DELIVERED', problems)
        self.assertIn('RETURNED', problems)
        self.assertIn('截止', problems)

    def test_path_energy_and_concurrent_charging(self):
        run = completed_sample()
        first, second = run.jobs
        first['timeline'][1]['edge_id'] = 'invalid'
        first['battery_after'] = 0
        second['charge_start'] = first['charge_start']
        problems = ' '.join(audit(run))
        self.assertIn('航段非法', problems)
        self.assertIn('返航余量', problems)
        self.assertIn('充电位超订', problems)

    def test_duplicate_receipt_and_blocked_geometry(self):
        run = completed_sample()
        pooled = next(job for job in run.jobs if job.get('manifest'))
        pooled['manifest'].append(dict(pooled['manifest'][0]))
        run.scene['blocks'].append(Block(0, 0, 10))
        problems = ' '.join(audit(run))
        self.assertIn('交付、拒绝与输入订单不守恒', problems)
        self.assertIn('穿越障碍', problems)

    def test_final_shifted_trajectories_are_rechecked(self):
        run = completed_sample()
        first, second = run.jobs
        trip_coordination.shift(second, first['start'] - second['start'])
        self.assertIn('相邻起降或交接时隙', ' '.join(audit(run)))
