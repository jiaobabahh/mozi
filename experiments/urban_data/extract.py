"""Build the Midtown fixture offline, or fetch a fresh pair of public sources."""

import argparse
import json
from itertools import combinations
from math import dist
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlencode
from urllib.request import urlopen

from algorithms.city_delivery import Block, LocalFrame, SAFETY_MARGIN

HERE = Path(__file__).resolve().parent
CENTER = (-73.983, 40.754)
EAST, NORTH = LocalFrame(*CENTER).scales()
STATIONS = 'https://data.ny.gov/resource/5f5g-n3cz.json'
BUILDINGS = 'https://data.cityofnewyork.us/resource/5zhs-2jue.geojson?' + urlencode({
    '$where': 'height_roof > 660 and bin < 2000000',
    '$limit': 1000,
})


def local(lon, lat):
    return (lon - CENTER[0]) * EAST, (lat - CENTER[1]) * NORTH


def inside(lon, lat):
    x, y = local(lon, lat)
    return abs(x) <= 2500 and abs(y) <= 2500


def download():
    with urlopen(STATIONS, timeout=30) as response:
        stations = json.load(response)
        station_date = response.headers['Last-Modified']
    with urlopen(BUILDINGS, timeout=30) as response:
        buildings = json.load(response)['features']
        building_date = response.headers['Last-Modified']
    if max(len(stations), len(buildings)) >= 1000:
        raise ValueError('Source may have been truncated. Paginate before updating the fixture.')
    points, blocks = [], []
    for station in stations:
        lon, lat = float(station['longitude']), float(station['latitude'])
        if station['borough'] == 'M' and inside(lon, lat):
            points.append(dict(id='MTA-' + station['complex_id'], name=station['display_name'],
                               lon=lon, lat=lat))
    for feature in buildings:
        fields = feature['properties']
        if fields.get('last_status_type') != 'Constructed' or fields['feature_code'] != '2100':
            continue
        geom = feature['geometry']
        if geom['type'] != 'MultiPolygon':
            raise ValueError('Unexpected building geometry')
        xs, ys = zip(*(p for polygon in geom['coordinates'] for ring in polygon for p in ring))
        if inside(min(xs), min(ys)) and inside(max(xs), max(ys)):
            blocks.append(dict(id='OTI-' + str(fields['doitt_id']), west=min(xs), south=min(ys),
                               east=max(xs), north=max(ys), roof_ft=float(fields['height_roof'])))
    return dict(city='纽约曼哈顿中城', center=list(CENTER),
                points=sorted(points, key=lambda x: x['id']),
                blocks=sorted(blocks, key=lambda x: x['id']),
                sources=[dict(url=STATIONS, last_modified=station_date),
                         dict(url=BUILDINGS, last_modified=building_date)])


def spread(rows, xy, first):
    """Add the farthest feature from the sample so far. IDs break distance ties."""
    if len(rows) < 24:
        raise ValueError('Too few usable records to reproduce the sample size')
    picked = [first]
    while len(picked) < 24:
        remaining = (row for row in rows if row not in picked)
        picked.append(min(remaining, key=lambda r: (
            -min(dist(xy(r), xy(other)) for other in picked), r['id'])))
    return picked


def select(data):
    def center(b):
        return local((b['west'] + b['east']) / 2, (b['south'] + b['north']) / 2)

    def location(p):
        return local(p['lon'], p['lat'])

    def clear(p, b):
        return (max(b['west'] - p['lon'], p['lon'] - b['east']) * EAST > SAFETY_MARGIN or
                max(b['south'] - p['lat'], p['lat'] - b['north']) * NORTH > SAFETY_MARGIN)

    if data['center'] != list(CENTER):
        raise ValueError('Unexpected reference frame')
    for key in ('points', 'blocks'):
        if len({r['id'] for r in data[key]}) != len(data[key]):
            raise ValueError('Duplicate source ID')
    blocks = spread(data['blocks'], center, max(data['blocks'], key=lambda b: b['roof_ft']))
    available = [p for p in data['points'] if all(clear(p, b) for b in blocks)]
    points = spread(available, location, min(available, key=lambda p: dist(location(p), (0, 0))))
    return dict(data, points=points, blocks=blocks)


def encode(data):
    return (json.dumps(data, indent=2, ensure_ascii=False) + '\n').encode()


def audit(city):
    """Test the fixture on the full-anchor graph, independently of order releases."""
    from backend.city_airways import AirwayGraph, LAYERS, initial_state

    points = [local(p['lon'], p['lat']) for p in city['points']]
    blocks = []
    for b in city['blocks']:
        x0, y0 = local(b['west'], b['south'])
        x1, y1 = local(b['east'], b['north'])
        if x1 <= x0 or y1 <= y0 or b['roof_ft'] <= 660:
            raise ValueError(f"Invalid building {b['id']}")
        blocks.append(Block((x0+x1)/2, (y0+y1)/2, (x1-x0)/2, (y1-y0)/2))
    if len(set(points)) != len(points) or any(b.contains(p) for p in points for b in blocks):
        raise ValueError('Duplicate point or blocked anchor')
    for a, b in combinations(blocks, 2):
        x0, y0, x1, y1 = a.bounds()
        x2, y2, x3, y3 = b.bounds()
        if min(x1, x3) > max(x0, x2) and min(y1, y3) > max(y0, y2):
            raise ValueError('Inflated envelopes overlap')
    pairs = list(combinations(points, 2))
    blocked = sum(any(b.crosses(p, q) for b in blocks) for p, q in pairs)
    print(f'Blocked straight segments: {blocked}/{len(pairs)}')
    run = SimpleNamespace(frame=LocalFrame(*CENTER), rolling=dict(airways=initial_state(), inputs=[]),
                          scene=dict(blocks=blocks, homes=points, orders=[], drones=[]))
    graph = AirwayGraph(run)
    print(f'Full-anchor graph: {len(graph.points)} nodes, {len(graph.edges)} edges')
    for level in LAYERS:
        for p, q in pairs:
            graph.path(graph.node(p), graph.node(q), level, [])
        print(f'{level} m: {len(pairs)} pairs connected')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--download', type=Path, metavar='NEW_DIRECTORY',
                        help='Save a new data vintage outside the existing fixture.')
    parser.add_argument('--audit', action='store_true', help='Check geometry and graph connectivity.')
    args = parser.parse_args()
    if args.download:
        data = download()
        city = select(data)
        args.download.mkdir(parents=True, exist_ok=False)
        (args.download / 'candidates.json').write_bytes(encode(data))
        (args.download / 'city.json').write_bytes(encode(city))
    else:
        data = json.loads((HERE / 'candidates.json').read_text(encoding='utf-8'))
        city = select(data)
        if city != json.loads((HERE / 'city.json').read_text(encoding='utf-8')):
            raise ValueError('Frozen sample differs from the selected source records')
    for key in ('points', 'blocks'):
        print(f"{key}: {len(city[key])} of {len(data[key])}")
    if args.audit:
        audit(city)


if __name__ == '__main__':
    main()
