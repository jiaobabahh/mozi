"""Analyze named browser windows without conflating submission and presentation."""
import argparse
from collections import Counter,defaultdict
import json
from pathlib import Path
import statistics

def analyze(path):
    raw=json.loads(path.read_text(encoding='utf8'));events=raw['traceEvents']
    start=max(e['ts'] for e in events if e.get('name')=='mozi-replay-measure-start')
    end=max(e['ts'] for e in events if e.get('name')=='mozi-replay-measure-end')
    duration=(end-start)/1e6
    # FramePresented is Chrome's whole-browser compositor presentation marker;
    # it cannot be equated to historical position updates or monitor scanout.
    presented=[e for e in events if e.get('name')=='FramePresented' and start<=e['ts']<=end]
    drawings=[e for e in events if e.get('name')=='DrawFrame' and start<=e['ts']<=end]
    timings=defaultdict(float);counts=Counter()
    for e in events:
        if e.get('ph')!='X':continue
        overlap=max(0,min(end,e['ts']+e.get('dur',0))-max(start,e['ts']))
        if overlap:timings[e['name']]+=overlap/1000;counts[e['name']]+=1
    groups={}
    for e in events:
        if e.get('name')!='ProfileChunk':continue
        key=(e['pid'],e.get('id'));g=groups.setdefault(key,{'nodes':{},'samples':[],'deltas':[]})
        data=e['args']['data'];profile=data.get('cpuProfile',{});g['nodes'].update({n['id']:n for n in profile.get('nodes',[])})
        g['samples']+=profile.get('samples',[]);g['deltas']+=data.get('timeDeltas',[])
    functions=[]
    for key,g in groups.items():
        own=Counter();inclusive=Counter()
        for node,delta in zip(g['samples'],g['deltas']):
            own[node]+=delta;seen=set()
            while node in g['nodes'] and node not in seen:
                seen.add(node);inclusive[node]+=delta;node=g['nodes'][node].get('parent')
        for n,node in g['nodes'].items():
            functions.append({**node['callFrame'],'pid':key[0],'self_ms':own[n]/1000,'inclusive_ms':inclusive[n]/1000})
    result={'marked_window_seconds':duration,'chrome_presented_markers':len(presented),'chrome_presentations_per_second':len(presented)/duration,
        'draw_frame_markers':len(drawings),'draw_frames_per_second':len(drawings)/duration,
        'main_timeline_ms':dict(timings),'timeline_calls':dict(counts),
        'top_cpu_self_whole_profile':sorted(functions,key=lambda x:-x['self_ms'])[:25],
        'project_cpu_inclusive_whole_profile':sorted([r for r in functions if '/src/' in r.get('url','')],key=lambda x:-x['inclusive_ms'])[:30],
        'notes':'Timeline totals may include multiple threads and nested spans; do not sum them. CPU samples span entire trace (including start/stop), not just marked window. Presentation markers belong to whole Chrome page/window, not just Cesium and not physical scanout FPS.'}
    path.with_name(path.stem+'-summary.json').write_text(json.dumps(result,indent=2),encoding='utf8')
    return result

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('paths',nargs='+');args=parser.parse_args()
    for p in args.paths:
        r=analyze(Path(p));print(p,round(r['chrome_presentations_per_second'],2),'present/s',round(r['main_timeline_ms'].get('Layout',0),1),'layout ms')
