"""One isolated export worker; never writes the supplied source database."""
import argparse
import contextlib
import ctypes
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import time
import tracemalloc
from unittest.mock import patch


def peak_rss():
    if os.name=='nt':
        from ctypes import wintypes
        class Counters(ctypes.Structure):
            _fields_=[('cb',wintypes.DWORD),('faults',wintypes.DWORD)]+[(n,ctypes.c_size_t) for n in ('peak','working','p1','p2','n1','n2','page','peakpage')]
        c=Counters();c.cb=ctypes.sizeof(c)
        kernel=ctypes.WinDLL('kernel32');kernel.GetCurrentProcess.restype=wintypes.HANDLE
        psapi=ctypes.WinDLL('psapi');psapi.GetProcessMemoryInfo.argtypes=[wintypes.HANDLE,ctypes.POINTER(Counters),wintypes.DWORD]
        if not psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(),ctypes.byref(c),c.cb):raise OSError('RSS unavailable')
        return c.peak
    import resource
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss*1024


def worker(args):
    from backend.delivery_store import DeliveryStore, HistoryExportLimit
    from backend import experiment_export as export
    out=Path(args.output).resolve();out.mkdir(parents=True,exist_ok=False)
    source=sqlite3.connect(Path(args.db).resolve().as_uri()+'?mode=ro',uri=True)
    destination=sqlite3.connect(out/'copy.sqlite3');source.backup(destination);source.close();destination.close()
    store=DeliveryStore(out/'copy.sqlite3')
    default_status=None
    default_wall=None
    if args.variant=='before':
        default_start=time.perf_counter()
        try:
            a=export.build_export(store,args.run_id,args.format);a.close();default_status='PASS'
        except HistoryExportLimit as error:default_status=str(error)
        default_wall=time.perf_counter()-default_start
    if args.clean:
        artifact=None
        try:
            with contextlib.ExitStack() as stack:
                if args.variant=='before':
                    stack.enter_context(patch.object(export,'MAX_SOURCE_BYTES',128*1024*1024))
                    stack.enter_context(patch.object(export,'MAX_OUTPUT_BYTES',128*1024*1024))
                start=time.perf_counter();cpu=time.process_time()
                artifact=export.build_export(store,args.run_id,args.format)
                wall=time.perf_counter()-start;cpu=time.process_time()-cpu;rss=peak_rss()
            disk=artifact.file.peak_bytes if hasattr(artifact.file,'peak_bytes') else artifact.size if artifact.file._rolled else 0
            size,digest=artifact.size,artifact.sha256
            with (out/('export.'+args.format)).open('wb') as file:
                for chunk in artifact.chunks():file.write(chunk)
            result={'variant':args.variant,'format':args.format,'clean':True,'wall_seconds':wall,'cpu_seconds':cpu,
                'os_process_peak_bytes':rss,'python_tracemalloc_peak_bytes':None,'temporary_disk_peak_bytes':disk,
                'artifact_bytes':size,'artifact_sha256':digest,'source_file':export.__file__,
                'baseline_default_result':default_status,'baseline_default_wall_seconds':default_wall,
                'residual_open_tempfiles':int(not artifact.closed),'component_measurements':{},
                'measurement_note':'No SQL/encoder/file probes or tracemalloc. OS peak includes imports/default precheck. Download and content validation excluded.'}
            (out/'result.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf8');print(json.dumps(result),flush=True)
        finally:
            if artifact:artifact.close()
            store.close()
        return
    measurements={};active=[False];tracked=[]
    def timed(label,callback,*a,**kw):
        if not active[0]:return callback(*a,**kw)
        start=time.perf_counter()
        try:return callback(*a,**kw)
        finally:measurements[label]=measurements.get(label,0)+time.perf_counter()-start
    class Cursor(sqlite3.Cursor):
        def execute(self,*a,**kw):return timed('sqlite_native_seconds',super().execute,*a,**kw)
        def fetchone(self):return timed('sqlite_native_seconds',super().fetchone)
        def fetchall(self):return timed('sqlite_native_seconds',super().fetchall)
        def __next__(self):return timed('sqlite_native_seconds',super().__next__)
    class Connection(sqlite3.Connection):
        def cursor(self,*a,**kw):return super().cursor(factory=Cursor)
        def execute(self,*a,**kw):return self.cursor().execute(*a,**kw)
    class FileProbe:
        def __init__(self,file):self.file=file;self.disk_peak=0
        def write(self,value):
            result=self.file.write(value)
            if not hasattr(self.file,'_rolled') or self.file._rolled:self.disk_peak=max(self.disk_peak,self.file.tell())
            return result
        def __getattr__(self,name):return getattr(self.file,name)
    original_init=export.ExportArtifact.__init__
    def artifact_init(self,*a,**kw):
        original_init(self,*a,**kw);self.file=FileProbe(self.file);tracked.append(self.file)
    original_connect=sqlite3.connect
    def connect(*a,**kw):return original_connect(*a,**{**kw,'factory':Connection})
    # The store's pre-existing connection predates the patch. Reopen it using
    # the same native timing subclass, without changing schema or PRAGMAs.
    store.db.close();store.db=connect(out/'copy.sqlite3',check_same_thread=False)
    original_iter=json.JSONEncoder.iterencode
    def encoding(self,*a,**kw):
        iterator=iter(original_iter(self,*a,**kw))
        while True:
            try:chunk=timed('json_iterencode_inclusive_seconds',next,iterator)
            except StopIteration:return
            yield chunk
    original_loads=json.loads
    def loads(*a,**kw):return timed('json_decode_seconds',original_loads,*a,**kw)
    artifact=None
    try:
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(export.ExportArtifact,'__init__',artifact_init))
            stack.enter_context(patch('sqlite3.connect',connect))
            stack.enter_context(patch.object(json.JSONEncoder,'iterencode',encoding))
            stack.enter_context(patch('json.loads',loads))
            if args.variant=='before':
                # Diagnostic comparable generation only: production baseline's
                # original rejection is recorded separately, not called fixed.
                stack.enter_context(patch.object(export,'MAX_SOURCE_BYTES',128*1024*1024))
                stack.enter_context(patch.object(export,'MAX_OUTPUT_BYTES',128*1024*1024))
            if args.trace:tracemalloc.start()
            active[0]=True;start=time.perf_counter();cpu=time.process_time()
            artifact=export.build_export(store,args.run_id,args.format)
            wall=time.perf_counter()-start;cpu=time.process_time()-cpu;active[0]=False
            rss=peak_rss();heap=tracemalloc.get_traced_memory()[1] if args.trace else None
            if args.trace:tracemalloc.stop()
        size,digest=artifact.size,artifact.sha256
        with (out/('export.'+args.format)).open('wb') as file:
            for chunk in artifact.chunks():file.write(chunk)
        result={'variant':args.variant,'run_id':args.run_id,'format':args.format,'tracemalloc_enabled':args.trace,
            'source_file':export.__file__,'source_sha256':hashlib.sha256(Path(export.__file__).read_bytes()).hexdigest(),
            'baseline_default_result':default_status,'baseline_default_wall_seconds':default_wall,'wall_seconds':wall,'cpu_seconds':cpu,'os_process_peak_bytes':rss,
            'python_tracemalloc_peak_bytes':heap,'artifact_bytes':size,'artifact_sha256':digest,
            'temporary_disk_peak_bytes':max(f.disk_peak for f in tracked),'residual_open_tempfiles':sum(not f.closed for f in tracked),
            'component_measurements':measurements,
            'measurement_note':'iterencode includes lazy frame fetch/projection in after; components overlap. ZIP wall includes compression/CSV. OS peak includes imports; file validation excluded.'}
        (out/'result.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf8')
        print(json.dumps(result),flush=True)
    finally:
        if artifact:artifact.close()
        store.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--db',required=True);parser.add_argument('--run-id',required=True)
    parser.add_argument('--format',choices=('json','zip'),required=True);parser.add_argument('--variant',choices=('before','after'),required=True)
    parser.add_argument('--output',required=True);parser.add_argument('--trace',action='store_true')
    parser.add_argument('--clean',action='store_true')
    worker(parser.parse_args())
