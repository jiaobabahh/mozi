from pathlib import Path
import tempfile
import unittest

from experiments.graduation_failure_cases import run_failure_suite, verify_failure_suite
from experiments.graduation_scenarios import file_hash, read_json, write_json


class GraduationFailureCasesTests(unittest.TestCase):
    def test_all_boundary_cases_and_frozen_checkpoint_survive_archive_reopening(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / 'suite'
            result = run_failure_suite(output)
            self.assertEqual(result['status'], 'SUCCEEDED')
            self.assertEqual(len(result['runs']), 21)
            before = file_hash(output / 'lifecycle.sqlite3')
            checked = verify_failure_suite(output)
            self.assertEqual(checked['cases'], 8)
            self.assertEqual(checked['strategy_runs_recomputed'], 21)
            self.assertEqual(file_hash(output / 'lifecycle.sqlite3'), before)
            self.assertNotEqual(result['lifecycle']['before_fingerprint'], result['lifecycle']['after_fingerprint'])

    def test_rehashed_archive_still_cannot_disguise_a_wrong_rejection_reason(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / 'suite'
            manifest = run_failure_suite(output)
            relative = 'runs/F2-shortest.json'
            record = read_json(output / relative)
            record['evaluation']['orders'][0]['candidates'][0]['reason'] = '任务正常'
            write_json(output / relative, record, replace=True)
            for entry in manifest['files']:
                if entry['path'] == relative:
                    entry['sha256'] = file_hash(output / relative)
            write_json(output / 'manifest.json', manifest, replace=True)
            with self.assertRaisesRegex(ValueError, 'Incorrect rejection'):
                verify_failure_suite(output)


if __name__ == '__main__':
    unittest.main()
