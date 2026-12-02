import copy
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from backend import conflict_analysis_api as api

RUN='5926580e52e04d8ab95127dc653a6022'
DB=api.ROOT/'logs/stage3-0-4-6-final-20261027-01/browser.sqlite3'

class ConflictQueryTests(unittest.TestCase):
    def test_http_is_get_only_and_not_browser_cached(self):
        import asyncio
        from fastapi import FastAPI
        app=FastAPI();app.include_router(api.router)
        async def call(method):
            messages=[]
            async def send(message):messages.append(message)
            async def receive():return {'type':'http.request','body':b'','more_body':False}
            await app({'type':'http','asgi':{'version':'3.0'},'http_version':'1.1','method':method,
                'scheme':'http','path':'/api/delivery/history/R/conflicts','query_string':b'',
                'headers':[],'server':('test',80),'client':('test',1),'root_path':''},receive,send)
            return messages[0]
        with patch.object(api,'read_analysis',return_value={'status':'not_analyzed','run_id':'R'}):
            response=asyncio.run(call('GET'))
            self.assertIn((b'cache-control',b'no-store'),response['headers'])
            self.assertEqual(asyncio.run(call('POST'))['status'],405)
    @classmethod
    def setUpClass(cls):
        cls.archive=api.load_archive(DB,RUN)

    def test_real_zero_unknown_and_readonly(self):
        before=hashlib.sha256(DB.read_bytes()).digest()
        data=api.read_analysis(RUN,DB)
        self.assertFalse(data['result']['events']);self.assertGreater(len(data['result']['unknown']),0)
        self.assertEqual(before,hashlib.sha256(DB.read_bytes()).digest())

    def test_missing_is_not_zero(self):
        self.assertEqual(api.read_analysis('missing',DB)['status'],'not_analyzed')

    def test_path_traversal_rejected(self):
        for value in ('../x','/etc/passwd','x%2fy','a'*65):
            with self.assertRaises(ValueError):api.read_analysis(value,DB)

    def test_synthetic_is_separate(self):
        r=api.read_analysis('synthetic-test',None)
        self.assertTrue(r['synthetic']);self.assertEqual(len(r['result']['events']),1)

    def test_source_fingerprint_mismatch(self):
        archive=replace(self.archive,manifest={**self.archive.manifest,'events_sha256':'wrong'})
        with patch.object(api,'load_archive',return_value=archive):
            with self.assertRaisesRegex(ValueError,'changed'):api.read_analysis(RUN,DB)

    def test_configuration_version_identity_and_corrupt_files(self):
        catalog=json.loads(api.CATALOG.read_text());original=api.pinned(catalog[RUN]['result'])
        for field,value in [('analysis_version','bad'),('input_fingerprint','bad'),('config_fingerprint','bad')]:
            bad=copy.deepcopy(original);bad[field]=value
            with tempfile.TemporaryDirectory(dir=api.ROOT/'logs') as tmp:
                path=Path(tmp)/'result.json';raw=json.dumps(bad).encode();path.write_bytes(raw)
                c=copy.deepcopy(catalog);c[RUN]['result']={'path':str(path),'sha256':hashlib.sha256(raw).hexdigest()}
                with self.assertRaises(ValueError):api.read_analysis(RUN,DB,catalog=c)
        with tempfile.TemporaryDirectory(dir=api.ROOT/'logs') as tmp:
            path=Path(tmp)/'bad.json';path.write_bytes(b'{')
            with self.assertRaises(ValueError):api.pinned({'path':str(path),'sha256':hashlib.sha256(b'{').hexdigest()})

    def test_pin_and_path_protection(self):
        with self.assertRaises(ValueError):api.pinned({'path':'../outside','sha256':'x'})
        c=json.loads(api.CATALOG.read_text());c[RUN]['result']['sha256']='wrong'
        with self.assertRaises(ValueError):api.read_analysis(RUN,DB,catalog=c)

    def test_incomplete_archive_rejected(self):
        archive=replace(self.archive,manifest={**self.archive.manifest,'source_status':'partial'})
        with patch.object(api,'load_archive',return_value=archive):
            with self.assertRaises(ValueError):api.read_analysis(RUN,DB)
