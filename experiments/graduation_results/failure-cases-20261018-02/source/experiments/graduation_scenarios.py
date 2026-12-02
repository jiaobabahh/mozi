"""Frozen, nested scenario pools for the preregistered single-factor matrix."""
import copy
import hashlib
import json
import random
import shutil
from pathlib import Path, PurePosixPath

from algorithms.city_delivery import Block
from backend.delivery_scenarios import ScenarioDocument, example_document, fingerprint

GENERATOR_VERSION = 'graduation-pools-v1'
BASE = dict(orders=30, drones=4, obstacles=4, deadline_minutes=30, battery_percent=100)
CONFIGS = [{'id': 'M0', **BASE}] + [
    {'id': label, **BASE, field: value}
    for field, values, labels in (
        ('orders', (12, 60), ('orders-12', 'orders-60')),
        ('drones', (2, 8), ('drones-2', 'drones-8')),
        ('obstacles', (0, 8), ('obstacles-0', 'obstacles-8')),
        ('deadline_minutes', (20, 60), ('deadline-20', 'deadline-60')),
        ('battery_percent', (30, 60), ('battery-30', 'battery-60')),
    ) for value, label in zip(values, labels)
]


def canonical_hash(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def file_hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_json(path, value, *, replace=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n'
    if replace:
        temporary = path.with_suffix(path.suffix + '.tmp')
        temporary.write_text(body, encoding='utf-8')
        temporary.replace(path)
    else:
        with path.open('x', encoding='utf-8', newline='\n') as stream:
            stream.write(body)


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def local_path(directory, relative):
    """An input index must never read outside its dataset."""
    part = PurePosixPath(relative)
    if part.is_absolute() or '..' in part.parts or '\\' in relative or ':' in relative:
        raise ValueError(f'Unsafe dataset path: {relative}')
    root = Path(directory).resolve()
    target = root.joinpath(*part.parts).resolve()
    if not target.is_relative_to(root):
        raise ValueError(f'Unsafe dataset path: {relative}')
    return target


def make_pool(seed):
    template = example_document(seed=seed, count=0).model_dump(mode='json')
    obstacles = copy.deepcopy(template['obstacles'])
    homes = [(item['x'], item['y']) for item in template['stations']]
    rng = random.Random(f'{GENERATOR_VERSION}:{seed}:obstacles')
    for _ in range(10000):
        if len(obstacles) == 8:
            break
        item = dict(id=f'障碍-{len(obstacles) + 1}', x=rng.uniform(-3800, 3800),
                    y=rng.uniform(-2800, 2800), half_x=rng.uniform(150, 400), half_y=rng.uniform(150, 450))
        block = Block(item['x'], item['y'], item['half_x'], item['half_y'])
        if any(block.contains(point) for point in homes):
            continue
        x0, y0, x1, y1 = block.bounds()
        if any(not (x1 + 50 < other.bounds()[0] or other.bounds()[2] + 50 < x0 or
                    y1 + 50 < other.bounds()[1] or other.bounds()[3] + 50 < y0)
               for other in (Block(o['x'], o['y'], o['half_x'], o['half_y']) for o in obstacles)):
            continue
        obstacles.append(item)
    if len(obstacles) != 8:
        raise ValueError(f'Seed {seed}: could not generate eight valid obstacles')
    blocks = [Block(o['x'], o['y'], o['half_x'], o['half_y']) for o in obstacles]
    rng = random.Random(f'{GENERATOR_VERSION}:{seed}:orders')

    def point():
        for _ in range(10000):
            candidate = [rng.uniform(-4200, 4200), rng.uniform(-3200, 3200)]
            if not any(block.contains(candidate) for block in blocks):
                return candidate
        raise ValueError(f'Seed {seed}: could not generate a valid endpoint')

    orders = [dict(id=f'订单-{i + 1:03d}', pickup=point(), dropoff=point(),
                   payload_kg=round(rng.uniform(.3, 2.5), 1), deadline_minutes=30) for i in range(60)]
    return {'format': 'graduation-pool-v1', 'generator_version': GENERATOR_VERSION,
            'seed': seed, 'stations': template['stations'], 'obstacles': obstacles, 'orders': orders}


def make_input(pool, config):
    template = example_document(seed=pool['seed'], count=0).model_dump(mode='json')
    template.update(name=f"{config['id']}-seed-{pool['seed']}", city_name='合成城市',
                    stations=copy.deepcopy(pool['stations']),
                    drones=[dict(id=f'配送机-{i + 1:02d}', station_id=f'站点-{i % 2 + 1}',
                                 speed_mps=14, capacity_kg=3, battery_percent=config['battery_percent'])
                            for i in range(config['drones'])],
                    obstacles=copy.deepcopy(pool['obstacles'][:config['obstacles']]),
                    orders=[{**copy.deepcopy(order), 'deadline_minutes': config['deadline_minutes']}
                            for order in pool['orders'][:config['orders']]])
    document = ScenarioDocument.model_validate(template).model_dump(mode='json')
    return {'format': 'graduation-input-v1', 'generator_version': GENERATOR_VERSION,
            'config_id': config['id'], 'config': config, 'seed': pool['seed'],
            'input_fingerprint': fingerprint(document), 'document': document}


def freeze_dataset(directory, seeds, configs=None):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    seeds = list(seeds)
    configs = copy.deepcopy(CONFIGS if configs is None else configs)
    if not seeds or len(set(seeds)) != len(seeds) or len({c['id'] for c in configs}) != len(configs) or not configs:
        raise ValueError('Seeds and configuration IDs must be nonempty and unique')
    index = {'format': 'graduation-dataset-v1', 'generator_version': GENERATOR_VERSION,
             'seeds': seeds, 'configs': configs, 'pools': [], 'inputs': []}
    for seed in seeds:
        pool = make_pool(seed)
        path = f'pools/{seed}.json'
        write_json(directory / path, pool)
        index['pools'].append({'seed': seed, 'path': path, 'sha256': file_hash(directory / path)})
        for config in configs:
            record = make_input(pool, config)
            path = f"scenarios/{config['id']}-{seed}.json"
            write_json(local_path(directory, path), record)
            index['inputs'].append({'config_id': config['id'], 'seed': seed, 'path': path,
                                    'sha256': file_hash(directory / path),
                                    'input_fingerprint': record['input_fingerprint']})
    write_json(directory / 'dataset.json', index)
    return index


def load_dataset(directory):
    """Check file bytes, schema, fingerprints, pools and complete matrix coverage."""
    directory = Path(directory)
    index = read_json(directory / 'dataset.json')
    if index.get('format') != 'graduation-dataset-v1' or index.get('generator_version') != GENERATOR_VERSION:
        raise ValueError('Unsupported dataset version')
    seeds, configs = index['seeds'], index['configs']
    if not seeds or len(set(seeds)) != len(seeds) or not configs or len({c['id'] for c in configs}) != len(configs):
        raise ValueError('Duplicate or empty dataset matrix')
    pools = {}
    for entry in index['pools']:
        path = local_path(directory, entry['path'])
        pool = read_json(path)
        if file_hash(path) != entry['sha256'] or pool['seed'] != entry['seed'] or entry['seed'] in pools:
            raise ValueError('Pool integrity mismatch')
        pools[entry['seed']] = pool
    if set(pools) != set(seeds):
        raise ValueError('Missing or unexpected pool seeds')
    expected = {(c['id'], seed) for c in configs for seed in seeds}
    config_map = {c['id']: c for c in configs}
    records = []
    seen = set()
    for entry in index['inputs']:
        path = local_path(directory, entry['path'])
        record = read_json(path)
        key = record['config_id'], record['seed']
        if key not in expected or key in seen or key != (entry['config_id'], entry['seed']):
            raise ValueError('Duplicate or unexpected input')
        seen.add(key)
        doc = ScenarioDocument.model_validate(record['document'])
        if file_hash(path) != entry['sha256'] or fingerprint(doc) != entry['input_fingerprint']:
            raise ValueError('Input integrity mismatch')
        rebuilt = make_input(pools[key[1]], config_map[key[0]])
        if canonical_hash(record) != canonical_hash(rebuilt):
            raise ValueError('Input does not match frozen pool/configuration')
        records.append(record)
    if seen != expected:
        raise ValueError('Incomplete dataset matrix')
    return index, records


def copy_dataset(source, target, config_ids=None):
    """Copy verified frozen bytes, optionally selecting configurations without resampling."""
    index, _ = load_dataset(source)
    chosen = set(config_ids) if config_ids is not None else {c['id'] for c in index['configs']}
    if not chosen or not chosen <= {c['id'] for c in index['configs']}:
        raise ValueError('Unknown or empty configuration subset')
    target = Path(target)
    target.mkdir(parents=True, exist_ok=False)
    index = copy.deepcopy(index)
    index['configs'] = [c for c in index['configs'] if c['id'] in chosen]
    index['inputs'] = [r for r in index['inputs'] if r['config_id'] in chosen]
    for entry in index['pools'] + index['inputs']:
        destination = local_path(target, entry['path'])
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(local_path(source, entry['path']), destination)
    write_json(target / 'dataset.json', index)
    return index
