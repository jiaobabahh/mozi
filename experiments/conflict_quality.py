"""Independent analytic fixtures and pair-time classification, not real safety labels."""
from dataclasses import asdict
import itertools
import json
import math
from pathlib import Path
import argparse
from algorithms.trajectory_conflicts import Config,Sample,detect,digest


def geographic(e,n,u):
    # Independent inverse of equatorial ECEF coordinates (x=a+u,y=e,z=n).
    x,y,z=6378137+u,e,n;p=math.hypot(x,y);lat=math.atan2(z,p*(1-6.6943799901413165e-3))
    for _ in range(12):
        radius=6378137/math.sqrt(1-6.6943799901413165e-3*math.sin(lat)**2)
        h=p/math.cos(lat)-radius;lat=math.atan2(z,p*(1-6.6943799901413165e-3*radius/(radius+h)))
    return math.degrees(math.atan2(y,x)),math.degrees(lat),p/math.cos(lat)-6378137/math.sqrt(1-6.6943799901413165e-3*math.sin(lat)**2)


def cases():
    fixed=lambda e,n,u:lambda t:(e,n,u)
    a=fixed(0,0,100)
    # Truth is supplied as an explicit predicate, never by the detector's solver.
    values=[
      ('separated',{'A':a,'B':fixed(1000,0,100)},lambda pair,t:False),
      ('near',{'A':a,'B':fixed(1,0,100)},lambda pair,t:True),
      ('different_pass_times',{'A':lambda t:(-100+20*t,0,100),'B':lambda t:(0,100+20*t,100)},lambda pair,t:False),
      ('horizontal_only',{'A':a,'B':fixed(1,0,200)},lambda pair,t:False),
      ('vertical_only',{'A':a,'B':fixed(1000,0,101)},lambda pair,t:False),
      ('both_near',{'A':a,'B':fixed(1,0,103)},lambda pair,t:True),
      ('between_samples',{'A':lambda t:(-100+20*t,0,100),'B':a},lambda pair,t:4.5<=t<=5.5),
      ('continuous_merge',{'A':a,'B':fixed(1,0,100)},lambda pair,t:True),
      ('vertical_boundary',{'A':a,'B':fixed(0,0,105)},lambda pair,t:True),
      ('gap',{'A':a,'B':fixed(1,0,100)},lambda pair,t:True),
      ('state_break',{'A':a,'B':fixed(1,0,100)},lambda pair,t:True),
      ('missing_observation',{'A':a,'B':fixed(1,0,100)},lambda pair,t:True),
      ('emergency_descent',{'A':a,'B':lambda t:(0,0,110-2*t)},lambda pair,t:2.5<=t<=7.5),
      ('three_near',{'A':a,'B':fixed(1,0,100),'C':fixed(2,0,100)},lambda pair,t:True),
      ('twenty', {f'D{i:02}':fixed(i*100 if i!=1 else 1,0,100) for i in range(20)},lambda pair,t:set(pair)=={'D00','D01'}),
      ('short_approach',{'A':lambda t:(-100+200*t,0,100),'B':a},lambda pair,t:.45<=t<=.55),
    ]
    result=[]
    for name,functions,truth in values:
        end=1 if name=='short_approach' else 20 if name=='gap' else 10
        knots=[0,5,10] if name in ('continuous_merge','missing_observation') else [0,end]
        tracks={k:[Sample(t,i+1,geographic(*fn(t)),'EMERGENCY' if name=='emergency_descent' else 'FLY','RUNNING',
            order_id=k,attempt_id=k+'-1',faulted=name=='emergency_descent',fault_id='F' if name=='emergency_descent' else None) for i,t in enumerate(knots)] for k,fn in functions.items()}
        if name=='state_break':
            tracks['B'][-1]=Sample(end,2,geographic(1,0,100),'FAILED','RUNNING',order_id='B',attempt_id='B-1')
        if name=='missing_observation':
            tracks['B'][1]=Sample(5,2,None,'FLY','RUNNING',order_id='B',attempt_id='B-1',missing_reason='known_test_gap')
        result.append((name,tracks,truth,end))
    return result


def rates(counts):
    return {'precision':counts['TP']/(counts['TP']+counts['FP']) if counts['TP']+counts['FP'] else None,
        'recall':counts['TP']/(counts['TP']+counts['FN']) if counts['TP']+counts['FN'] else None}


def quality():
    totals=dict(TP=0,FP=0,TN=0,FN=0,unknown=0);rows=[]
    for name,tracks,truth,end in cases():
        config=Config(0,0,10,5,10,1000)
        fast=detect(tracks,config,start=0,end=end);reference=detect(tracks,config,start=0,end=end,prefilter=False)
        sem=lambda r:{k:v for k,v in r.items() if k!='stats'}
        assert sem(fast)==sem(reference)==sem(detect(tracks,config,start=0,end=end))
        counts=dict(TP=0,FP=0,TN=0,FN=0,unknown=0);samples=[]
        # Pair × specified evaluation time. Avoid rounding near-boundary roots.
        times=[end*i/40 for i in range(41)]
        for pair in itertools.combinations(sorted(tracks),2):
            for t in times:
                unknown=any(tuple(g['pair'])==pair and (g['start']<t<g['end'] or g['start']==g['end']==t) for g in fast['unknown'])
                predicted=any(tuple(e['pair'])==pair and e['start']-1e-8<=t<=e['end']+1e-8 for e in fast['events'])
                actual=truth(pair,t)
                label='unknown' if unknown else 'TP' if predicted and actual else 'FP' if predicted else 'FN' if actual else 'TN'
                counts[label]+=1;samples.append({'pair':pair,'sim_seconds':t,'truth':actual,'predicted':None if unknown else predicted,'classification':label})
        for key in totals:totals[key]+=counts[key]
        rows.append({'name':name,'counts':counts,'metrics':rates(counts),'samples':samples,'result':fast,'input':{k:[asdict(p) for p in ps] for k,ps in tracks.items()},'end':end})
    totals.update(rates(totals))
    return {'unit':'one unordered UAV pair at one prescribed simulation timestamp; unknown excluded from confusion matrix',
        'truth':'Explicit analytic predicates in fixture definitions; synthetic, no real-world ground truth',
        'totals':totals,'cases':rows,'fixture_fingerprint':digest([{k:v for k,v in row.items() if k in ('name','input','end')} for row in rows])}


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',required=True);a=p.parse_args();out=Path(a.output)
    with out.open('x',encoding='utf8') as f:json.dump(quality(),f,ensure_ascii=False,indent=2,allow_nan=False)
    print(json.dumps(quality()['totals']))
