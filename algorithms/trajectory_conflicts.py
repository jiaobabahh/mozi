"""Deterministic, read-only proximity screening of historical WGS84 tracks.

No runtime imports, commands, safety standards or automatic flight actions.
Distances use a fixed local ENU basis; time is simulated seconds.
"""
from bisect import bisect_right
from dataclasses import asdict, dataclass
import hashlib
import itertools
import json
import math

VERSION = 'historical-proximity-v1'


@dataclass(frozen=True)
class Config:
    origin_lon: float
    origin_lat: float
    horizontal_m: float
    vertical_m: float
    max_gap_s: float
    max_speed_mps: float
    origin_height_m: float = 0.0
    max_radius_m: float = 20000.0
    time_tolerance_s: float = 1e-9


@dataclass(frozen=True)
class Sample:
    time: float
    seq: int
    # None is an explicit missing observation, never a safe position.
    position: tuple[float, float, float] | None
    phase: str
    run_state: str
    order_id: str | None = None
    attempt_id: str | None = None
    fault_id: str | None = None
    faulted: bool = False
    continuity_known: bool = True
    incoming_break: bool = False
    event_sequence: int | None = None
    battery_percent: float | None = None
    missing_reason: str = ''


@dataclass(frozen=True)
class Barrier:
    time: float
    event_id: int
    kind: str
    drone_id: str | None = None
    order_id: str | None = None


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        allow_nan=False, separators=(',', ':')).encode()).hexdigest()


def finite(value):
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)


def ecef(lon, lat, height):
    """WGS84 geodetic degrees / ellipsoid meters -> ECEF meters."""
    lon, lat = math.radians(lon), math.radians(lat)
    n = 6378137.0 / math.sqrt(1 - 6.6943799901413165e-3 * math.sin(lat)**2)
    return ((n+height)*math.cos(lat)*math.cos(lon),
            (n+height)*math.cos(lat)*math.sin(lon),
            (n*(1-6.6943799901413165e-3)+height)*math.sin(lat))


def to_enu(position, config):
    lon, lat, height = position
    if not all(finite(v) for v in position) or not -180 <= lon <= 180 or not -90 <= lat <= 90:
        raise ValueError('Invalid WGS84 longitude, latitude or ellipsoid height')
    origin = ecef(config.origin_lon, config.origin_lat, config.origin_height_m)
    x, y, z = (v-o for v, o in zip(ecef(lon, lat, height), origin))
    a, b = math.radians(config.origin_lon), math.radians(config.origin_lat)
    result = (-math.sin(a)*x+math.cos(a)*y,
        -math.sin(b)*math.cos(a)*x-math.sin(b)*math.sin(a)*y+math.cos(b)*z,
        math.cos(b)*math.cos(a)*x+math.cos(b)*math.sin(a)*y+math.sin(b)*z)
    if not all(math.isfinite(v) for v in result) or math.dist(result, (0, 0, 0)) > config.max_radius_m:
        raise ValueError('Position outside configured local ENU radius')
    return result


def _validate_config(config):
    if not isinstance(config, Config):
        raise ValueError('Explicit Config is required')
    if not finite(config.origin_lon) or not -180 <= config.origin_lon <= 180 or not finite(config.origin_lat) or not -90 <= config.origin_lat <= 90:
        raise ValueError('Invalid WGS84 origin')
    if not finite(config.origin_height_m):
        raise ValueError('Invalid origin ellipsoid height')
    for key in ('horizontal_m', 'vertical_m', 'max_gap_s', 'max_speed_mps', 'max_radius_m', 'time_tolerance_s'):
        if not finite(getattr(config, key)) or getattr(config, key) <= 0:
            raise ValueError('Configuration must have positive finite '+key)
    if config.time_tolerance_s > 1e-6:
        raise ValueError('Time tolerance is numerical only, at most 1 microsecond')


def _signature(sample):
    return (sample.phase, sample.run_state, sample.order_id, sample.attempt_id, sample.fault_id, sample.faulted)


def _prepare(tracks, config, barriers):
    _validate_config(config)
    if not isinstance(tracks, dict) or not 2 <= len(tracks) <= 20 or any(not isinstance(k, str) or not k for k in tracks):
        raise ValueError('Expected 2 through 20 uniquely named tracks')
    prepared = {}
    for drone_id in sorted(tracks):
        if not isinstance(tracks[drone_id], (list, tuple)):
            raise ValueError('Tracks must be ordered sample sequences')
        points = []; previous_time = -1; previous_seq = -1
        for sample in tracks[drone_id]:
            if not isinstance(sample, Sample) or not finite(sample.time) or sample.time < 0:
                raise ValueError('Invalid or negative simulation timestamp')
            if isinstance(sample.seq, bool) or not isinstance(sample.seq, int) or sample.seq <= previous_seq or sample.time < previous_time:
                raise ValueError('Sequence must increase and time must not go backwards')
            if not isinstance(sample.phase, str) or not sample.phase or not isinstance(sample.run_state, str) or not sample.run_state:
                raise ValueError('Phase and run state are required')
            for key in ('order_id', 'attempt_id', 'fault_id'):
                value = getattr(sample, key)
                if value is not None and (not isinstance(value, str) or not value):
                    raise ValueError('Invalid association '+key)
            for key in ('faulted', 'continuity_known', 'incoming_break'):
                if type(getattr(sample, key)) is not bool:
                    raise ValueError('Invalid flag '+key)
            if sample.event_sequence is not None and (type(sample.event_sequence) is not int or sample.event_sequence < 0):
                raise ValueError('Invalid event sequence')
            if sample.battery_percent is not None and (not finite(sample.battery_percent) or not 0 <= sample.battery_percent <= 100):
                raise ValueError('Invalid battery percent')
            if sample.position is None:
                if not sample.missing_reason:
                    raise ValueError('Missing position requires an explicit unknown reason')
                xyz = None
            else:
                if len(sample.position) != 3:
                    raise ValueError('Expected (longitude_deg, latitude_deg, height_m)')
                xyz = to_enu(sample.position, config)
            item = {'sample': sample, 'xyz': xyz, 'versions': [sample], 'break': sample.incoming_break}
            if points and sample.time == previous_time:
                old = points.pop()
                item['versions'] = old['versions']+[sample]
                item['break'] |= old['break'] or old['xyz'] != xyz or _signature(old['sample']) != _signature(sample)
            points.append(item); previous_time = sample.time; previous_seq = sample.seq
        prepared[drone_id] = points
    if not any(prepared.values()):
        raise ValueError('No observations; cannot define an analysis horizon')
    for b in barriers:
        if not isinstance(b, Barrier) or not finite(b.time) or b.time < 0 or type(b.event_id) is not int or b.event_id < 0 or not isinstance(b.kind,str) or not b.kind:
            raise ValueError('Invalid discontinuity barrier')
        if b.drone_id is not None and b.drone_id not in tracks:
            raise ValueError('Barrier refers to a foreign drone')
        if b.order_id is not None and (not isinstance(b.order_id,str) or not b.order_id):
            raise ValueError('Invalid barrier order')
    return prepared


def _edge_reason(a, b, drone, barriers, config):
    left, right = a['sample'], b['sample']; dt = right.time-left.time
    if a['xyz'] is None or b['xyz'] is None:
        return 'missing_observation'
    if b['break']:
        return 'explicit_or_duplicate_checkpoint_break'
    if dt > config.max_gap_s:
        return 'sampling_gap'
    if not left.continuity_known or not right.continuity_known:
        return 'unconfirmed_continuity'
    if _signature(left) != _signature(right):
        return 'state_or_attempt_boundary'
    for event in barriers:
        if event.drone_id is not None and event.drone_id != drone:
            continue
        if event.order_id is not None and event.order_id != left.order_id:
            continue
        between = left.time < event.time <= right.time
        if left.event_sequence is not None and right.event_sequence is not None:
            between = left.event_sequence < event.event_id <= right.event_sequence and left.time <= event.time <= right.time
        if between:
            return 'event_discontinuity:'+event.kind
    if math.dist(a['xyz'], b['xyz']) / dt > config.max_speed_mps:
        return 'implausible_speed_or_teleport'
    return None


def _track(points, drone, barriers, config):
    return {'points': points, 'times': [p['sample'].time for p in points],
        'edges': [_edge_reason(a, b, drone, barriers, config) for a, b in zip(points, points[1:])]}


def _at(track, time):
    points, times = track['points'], track['times']
    i = bisect_right(times, time)-1
    if i < 0 or i >= len(points):
        return None, 'outside_recorded_range'
    left = points[i]
    if time == times[i]:
        if left['xyz'] is None:
            return None, left['sample'].missing_reason
        return {'xyz':left['xyz'], 'left':left, 'right':left, 'fraction':0.0}, None
    if i+1 >= len(points):
        return None, 'outside_recorded_range'
    if track['edges'][i]:
        return None, track['edges'][i]
    right = points[i+1]; f=(time-times[i])/(times[i+1]-times[i])
    return {'xyz': tuple(a+(b-a)*f for a,b in zip(left['xyz'],right['xyz'])),
            'left':left,'right':right,'fraction':f}, None


def _evidence(position):
    return {'enu_m':position['xyz'], 'fraction':position['fraction'],
        'brackets': [{'chosen_seq':item['sample'].seq,
                      'raw_samples':[asdict(s) for s in item['versions']]} for item in (position['left'],position['right'])]}


def _distance(a, b):
    dx,dy,dz=(x-y for x,y in zip(a,b))
    return {'horizontal_m':math.hypot(dx,dy),'vertical_m':abs(dz),'distance_3d_m':math.sqrt(dx*dx+dy*dy+dz*dz)}


def _clip(q0, q1, horizontal, vertical):
    """Exact cylinder intersection in a linear relative-motion cell, u in [0,1]."""
    v=tuple(b-a for a,b in zip(q0,q1));lo,hi=0.0,1.0
    aa=v[0]**2+v[1]**2;bb=2*(q0[0]*v[0]+q0[1]*v[1]);cc=q0[0]**2+q0[1]**2-horizontal**2
    if aa == 0:
        if cc > 0:return None
    else:
        discriminant=bb*bb-4*aa*cc
        if discriminant < 0:return None
        root=math.sqrt(discriminant);a=(-bb-root)/(2*aa);b=(-bb+root)/(2*aa)
        lo,hi=max(lo,a),min(hi,b)
    if v[2] == 0:
        if abs(q0[2]) > vertical:return None
    else:
        a,b=sorted(((-vertical-q0[2])/v[2],(vertical-q0[2])/v[2]))
        lo,hi=max(lo,a),min(hi,b)
    return (lo,hi) if lo <= hi else None


def _prefilter(a0,a1,b0,b1,config):
    gaps=[max(0.0,min(a0[k],a1[k])-max(b0[k],b1[k]),min(b0[k],b1[k])-max(a0[k],a1[k])) for k in range(3)]
    return math.hypot(*gaps[:2]) > config.horizontal_m or gaps[2] > config.vertical_m


def detect(tracks, config, *, barriers=(), start=None, end=None, prefilter=True):
    """Return evidence/coverage for linear-continuous segments and exact samples.

    Unknown open cells are never reported safe. Interval boundaries are exact
    observations, even if the cell between them is unknown. No clock is advanced.
    """
    if type(prefilter) is not bool:
        raise ValueError('prefilter must be a boolean')
    if isinstance(tracks,dict) and all(isinstance(v,(list,tuple)) for v in tracks.values()) and sum(map(len,tracks.values()))>500000:
        raise ValueError('Prototype point budget exceeded')
    points=_prepare(tracks,config,barriers)
    start=min(p['sample'].time for ps in points.values() for p in ps) if start is None else start
    end=max(p['sample'].time for ps in points.values() for p in ps) if end is None else end
    if not finite(start) or not finite(end) or start < 0 or end < start:
        raise ValueError('Invalid analysis simulation horizon')
    total=sum(len(v) for v in tracks.values())
    if total > 500000:
        raise ValueError('Prototype point budget exceeded')
    index={key:_track(value,key,barriers,config) for key,value in points.items()}
    fingerprint=digest({'tracks':{k:[asdict(s) for s in tracks[k]] for k in sorted(tracks)},
        'barriers':[asdict(b) for b in sorted(barriers,key=lambda x:(x.time,x.event_id,x.kind))], 'start':start,'end':end})
    config_hash=digest(asdict(config));analysis_id=digest({'version':VERSION,'input':fingerprint,'config':config_hash})
    events=[];unknown=[];stats={'raw_points':total,'normalized_points':sum(len(p) for p in points.values()),
        'candidate_pairs':len(tracks)*(len(tracks)-1)//2,'temporal_cells':0,'known_cells':0,'unknown_cells':0,
        'point_evaluations':0,'relative_motion_solves':0,'aabb_rejections':0,'distance_evaluations':0,
        'known_pair_seconds':0.0,'unknown_pair_seconds':0.0}

    for pair in itertools.combinations(sorted(index),2):
        a,b=(index[k] for k in pair)
        times=sorted({start,end,*[t for tr in (a,b) for t in tr['times'] if start <= t <= end]})
        if len(times)*stats['candidate_pairs'] > 5000000:
            raise ValueError('Prototype time-cell budget exceeded')
        spans=[]
        for at in times:
            x,rx=_at(a,at);y,ry=_at(b,at)
            if rx or ry:
                unknown.append({'pair':pair,'start':at,'end':at,'reasons':sorted(set(r for r in (rx,ry) if r))})
                continue
            stats['point_evaluations']+=1
            if prefilter and _prefilter(x['xyz'],x['xyz'],y['xyz'],y['xyz'],config):
                stats['aabb_rejections']+=1;continue
            d=_distance(x['xyz'],y['xyz']);stats['distance_evaluations']+=1
            if d['horizontal_m'] <= config.horizontal_m and d['vertical_m'] <= config.vertical_m:
                spans.append({'start':at,'end':at,'min_horizontal_m':d['horizontal_m'],'min_vertical_m':d['vertical_m'],
                    'minimum':{'time':at,**d,'a':_evidence(x),'b':_evidence(y)},'cells':[]})
        for t0,t1 in zip(times,times[1:]):
            stats['temporal_cells']+=1
            x,rx=_at(a,(t0+t1)/2);y,ry=_at(b,(t0+t1)/2)
            if t1-t0 <= config.time_tolerance_s:
                rx=ry='sub_tolerance_time_cell'
            if rx or ry:
                stats['unknown_cells']+=1;stats['unknown_pair_seconds']+=t1-t0
                reasons=sorted(set(r for r in (rx,ry) if r))
                if unknown and unknown[-1]['pair']==pair and unknown[-1]['end']==t0 and unknown[-1]['reasons']==reasons:
                    unknown[-1]['end']=t1
                else:unknown.append({'pair':pair,'start':t0,'end':t1,'reasons':reasons})
                continue
            stats['known_cells']+=1;stats['known_pair_seconds']+=t1-t0
            # Midpoints identify the trusted bracket even at a discontinuous right endpoint.
            def endpoints(p):
                l,r=p['left'],p['right'];dt=r['sample'].time-l['sample'].time
                def at(t):return tuple(u+(v-u)*(t-l['sample'].time)/dt for u,v in zip(l['xyz'],r['xyz']))
                return at(t0),at(t1)
            a0,a1=endpoints(x);b0,b1=endpoints(y)
            if prefilter and _prefilter(a0,a1,b0,b1,config):
                stats['aabb_rejections']+=1;continue
            q0=tuple(u-v for u,v in zip(a0,b0));q1=tuple(u-v for u,v in zip(a1,b1))
            stats['relative_motion_solves']+=1;hit=_clip(q0,q1,config.horizontal_m,config.vertical_m)
            if hit is None:continue
            lo,hi=hit;speed=tuple(v-u for u,v in zip(q0,q1));denom=sum(v*v for v in speed)
            closest=max(lo,min(hi,-sum(u*v for u,v in zip(q0,speed))/denom)) if denom else lo
            when=t0+(t1-t0)*closest
            # Endpoint t1 can have a new state; only use the validated cell bracket.
            def state_at(p,t):
                l,r=p['left'],p['right'];f=(t-l['sample'].time)/(r['sample'].time-l['sample'].time)
                return {'xyz':tuple(u+(v-u)*f for u,v in zip(l['xyz'],r['xyz'])),'left':l,'right':r,'fraction':f}
            pa,pb=state_at(x,when),state_at(y,when);d=_distance(pa['xyz'],pb['xyz']);stats['distance_evaluations']+=1
            begin=t0 if lo==0 else t0+(t1-t0)*lo
            finish=t1 if hi==1 else t0+(t1-t0)*hi
            hh=speed[0]**2+speed[1]**2
            uh=max(lo,min(hi,-(q0[0]*speed[0]+q0[1]*speed[1])/hh)) if hh else lo
            uz=max(lo,min(hi,-q0[2]/speed[2])) if speed[2] else lo
            cell={'cell_start':t0,'cell_end':t1,'conflict_start':begin,'conflict_end':finish,
                'a_start':_evidence(state_at(x,begin)),'b_start':_evidence(state_at(y,begin)),
                'a_end':_evidence(state_at(x,finish)),'b_end':_evidence(state_at(y,finish))}
            spans.append({'start':begin,'end':finish,
                'min_horizontal_m':math.hypot(q0[0]+speed[0]*uh,q0[1]+speed[1]*uh),
                'min_vertical_m':abs(q0[2]+speed[2]*uz),
                'minimum':{'time':when,**d,'a':_evidence(pa),'b':_evidence(pb)},'cells':[cell]})
        merged=[]
        for s in sorted(spans,key=lambda v:(v['start'],v['end'])):
            if merged and s['start'] <= merged[-1]['end']:
                prior=merged[-1];prior['end']=max(prior['end'],s['end']);prior['cells']+=s['cells']
                prior['min_horizontal_m']=min(prior['min_horizontal_m'],s['min_horizontal_m'])
                prior['min_vertical_m']=min(prior['min_vertical_m'],s['min_vertical_m'])
                if (s['minimum']['distance_3d_m'],s['minimum']['time']) < (prior['minimum']['distance_3d_m'],prior['minimum']['time']):prior['minimum']=s['minimum']
            else:merged.append(s)
        for s in merged:
            events.append({'id':digest({'analysis':analysis_id,'pair':pair,'start':s['start'],'end':s['end']})[:24],
                'pair':pair,'kind':'OFFLINE_POTENTIAL_PROXIMITY',**s})
    return {'schema_version':1,'analysis_version':VERSION,'analysis_id':analysis_id,'input_fingerprint':fingerprint,
        'config_fingerprint':config_hash,'config':asdict(config),'time_horizon':{'start':start,'end':end},
        'method':'WGS84 ECEF -> fixed local ENU; linear trusted cells; inclusive horizontal AND vertical thresholds',
        'events':events,'unknown':sorted(unknown,key=lambda x:(x['pair'],x['start'],x['end'],x['reasons'])),'stats':stats,
        'assessment':('PARTIAL_' if unknown else '')+('PROXIMITY_DETECTED' if events else 'NO_PROXIMITY_DETECTED') if stats['known_cells'] or stats['point_evaluations'] else 'UNASSESSABLE',
        'unknown_semantics':'Continuous open cells are unassessable; exact recorded knots are evaluated separately.',
        'claim':'Software screening only; zero events with unknown intervals is not proof of safety.'}
