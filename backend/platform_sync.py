"""Copy a bounded batch of newly queued parcels into an existing simulation.

The ledger is part of the same local checkpoint as the rolling events. It is
never included in the portable export or used to modify fulfillment.
"""
from math import dist

from backend.delivery_continuous import Task
from backend.delivery_rolling import submit, advance
from backend.platform_decisions import device_ref
from backend.trip_coordination import occupied


def append_batch(run, receipt, command, candidates, stations, skipped):
    """Called under the registry's single-run lock, after releasing the business read."""
    if not run.coordinated or run.continuous['source'] != 'orders':
        raise ValueError('仅业务协同推演支持同步待派单')
    ledger = run.rolling.setdefault('sync', {'orders':[], 'commands':{}})
    commands = ledger['commands']
    if command in commands:
        return commands[command]
    run.sync()
    if run.state == 'STOPPED':
        raise ValueError('推演已结束，请新建协同推演')
    config = run.continuous
    review = receipt['_review']
    known = {item['ref'] for item in receipt['items'] + ledger['orders']}
    merchants = dict(review['merchants'])
    merchants.update((i['merchant_ref'],i['merchant']) for i in ledger['orders'])
    homes = dict(zip(run.scene['station_ids'],run.scene['homes'],strict=True))
    limit = min(8, 200-len(run.rolling['inputs']))
    added = 0

    def local(point):
        return run._geo_to_local(dict(lon=point['longitude'], lat=point['latitude']))

    for row, task in candidates:
        ref = row['ref']
        if ref in known:
            continue
        name = row['station']
        site = review['stations'].get(device_ref(name))
        start, end = local(row['pickup']), local(row['dropoff'])
        seconds = task['remaining_seconds']
        if (added >= limit or not task['candidates'] or seconds <= 0 or site not in homes
                or dist(homes[site],end)>1 or max(map(abs,(*start,*end)))>10000
                or not any(d['capacity']*1000 >= row['grams'] for d in run.scene['drones'])):
            skipped += 1
            continue
        # No inferred releases. A smaller observed capacity can restrict future
        # assignments, but cannot take an aircraft off an already committed leg.
        free = min(config['free'][site], stations[name]['capacity'] - stations[name]['load'])
        if occupied(run,site) >= free:
            skipped += 1
            continue
        config['free'][site] = free
        merchant_ref = device_ref(row['store'])
        merchant = merchants.setdefault(merchant_ref,f'取货点-{len(merchants)+1}')
        index = len(run.rolling['inputs'])+1
        while (tid := f'同步-{index:03}') in config['tasks']:
            index += 1  # An earlier manual insertion may already use this alias.
        rule = Task(at=run.elapsed, deadline=run.elapsed+seconds, priority=task['priority'],
                    station=site, merchant=merchant, goal=task['goal'], closed=task['closed'])
        config['tasks'][tid] = rule.model_dump(mode='json')
        submit(run,start,end,row['grams']/1000,max(60,min(86400,seconds)),order_id=tid,
               deadline_at=rule.deadline,priority=rule.priority,batch=True)
        ledger['orders'].append(dict(ref=ref, at=row['created'], version=row['version'], task=tid,
                                     merchant_ref=merchant_ref, merchant=merchant, synced=True,
                                     remaining_seconds=seconds, goal=rule.goal, closed=rule.closed))
        known.add(ref)
        added += 1
    if added:
        if run.state == 'RUNNING':
            advance(run,run.elapsed)
        run.recording.capture(run)
    result = dict(added=added, skipped=skipped)
    commands[command] = result
    # Retain a bounded retry window, plus the permanent order-level deduplication.
    if len(commands)>256:
        del commands[next(iter(commands))]
    return result
