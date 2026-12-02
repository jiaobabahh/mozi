from pathlib import Path
import tempfile
import unittest

from backend.build_info import capture_build_info


class BuildInfoTests(unittest.TestCase):
    def test_fingerprint_tracks_runtime_sources_and_remains_a_frozen_value(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'backend').mkdir()
            (root / 'algorithms').mkdir()
            source = root / 'backend/main.py'
            source.write_text('version = 1\n', encoding='utf-8')
            first = capture_build_info(root)
            self.assertEqual(first['runtime_source_sha256'], capture_build_info(root)['runtime_source_sha256'])
            source.write_text('version = 2\n', encoding='utf-8')
            self.assertNotEqual(first['runtime_source_sha256'], capture_build_info(root)['runtime_source_sha256'])
            self.assertEqual(set(first['source_files']), {'backend/main.py'})
            (root / 'backend/.env').write_text('SECRET=not-a-source', encoding='utf-8')
            self.assertNotIn('backend/.env', capture_build_info(root)['source_files'])


if __name__ == '__main__':
    unittest.main()
