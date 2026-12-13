"""WGS84 dispatch overlays. Only the existing demo catalog has trial coordinates."""
import json
import os
import re
from pathlib import Path


EXAMPLE = {
    'stores': {'禾田厨房': [114.0524, 22.5475], '南街面馆': [114.0564, 22.5319]},
    'stations': {'海棠站': [114.0847, 22.5501], '南门站': [114.087, 22.5335]},
}


def tile_config(value):
    if value == 'off':
        return None
    if value == 'osm':
        return 'osm'
    if not isinstance(value, dict):
        raise ValueError()
    url, credit = value.get('url'), value.get('credit')
    if not isinstance(credit, str) or not credit.strip() or len(credit) > 100:
        raise ValueError()
    if not isinstance(url, str) or not re.fullmatch(r'https://[a-zA-Z0-9.-]+(?::\d+)?/[a-zA-Z0-9_./{}-]+', url):
        raise ValueError()
    if sorted(re.findall(r'{[^}]*}', url)) != ['{x}', '{y}', '{z}']:
        raise ValueError()
    return {'url': url, 'credit': credit}


def geography(stores, stations, *, example=False):
    path = '' if example else os.getenv('MOZI_DISPATCH_MAP', '').strip()
    try:
        config = json.loads(Path(path).read_text(encoding='utf-8-sig')) if path else EXAMPLE
        if not isinstance(config, dict) or config.keys() - {'stores', 'stations', 'tiles'}:
            raise ValueError()
        sites = []
        for field, catalog in [('store', set(stores)), ('station', {s['id'] for s in stations})]:
            group = config.get(field + 's', {})
            if not isinstance(group, dict):
                raise ValueError()
            for name, pair in group.items():
                if not isinstance(pair, list) or len(pair) != 2 or any(type(v) not in (int, float) for v in pair):
                    raise ValueError()
                lon, lat = pair
                if not (-180 <= lon <= 180 and -85.0511 <= lat <= 85.0511):
                    raise ValueError()
                if name in catalog:
                    sites.append(dict(field=field, name=name, longitude=lon, latitude=lat))
        return dict(demo=not path, invalid=False, sites=sites, tiles=tile_config(config.get('tiles', 'osm')))
    except (ValueError, OSError):
        # Never expose the path, raw configuration or example sites on configuration errors.
        return dict(demo=False, invalid=True, sites=[], tiles=None)
