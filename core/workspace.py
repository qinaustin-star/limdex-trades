"""Optional startup recovery; active send state and copy exclusions stay ephemeral."""
from copy import deepcopy
import json
import os
import re
import threading
import time
from uuid import uuid4

from . import state
from .trade_comparisons import validate_entries
from .trade_recipes import recipe_key, visible_entries

lock = threading.RLock()
MAX_BYTES = 25 * 1024 * 1024
_PRIVATE = re.compile(r'cookie|token|secret|verification|ccid|uaid|session|hold', re.I)


def _metadata(value, asset_ids, depth=0):
    if depth > 20:
        raise ValueError('Workspace metadata is too deeply nested')
    if isinstance(value, dict):
        return {key: _metadata(item, asset_ids, depth+1)
                for key, item in value.items() if not _PRIVATE.search(key)}
    if isinstance(value, list):
        return [_metadata(item, asset_ids, depth+1) for item in value]
    return value


def trades(entries):
    if not isinstance(entries, list) or len(entries) > 50000:
        raise ValueError('Invalid workspace trades')
    for offset in range(0, len(entries), 100):
        validate_entries(entries[offset:offset+100])
    clean = []
    for entry in entries:
        offer, _, request, _ = recipe_key(entry)
        asset_ids = {item_id for item_id, _ in offer+request}
        keys = {'path', 'group_name', 'contributionId', 'scope', 'payload', 'generation', 'review', 'reviewItems'}
        row = _metadata({key: value for key, value in entry.items() if key in keys}, asset_ids)
        for field in ('group_name', 'contributionId', 'scope'):
            if field in row and (not isinstance(row[field], str) or len(row[field]) > 2000):
                raise ValueError('Invalid workspace trade name')
        # A generation can contain the whole pricing catalog. Keep only the
        # prices used by this recipe, retaining its original display snapshot.
        def trim(value):
            if not isinstance(value, dict):
                return
            for key, item in value.items():
                if key in ('prices', 'effective_prices') and isinstance(item, dict):
                    value[key] = {str(asset): price for asset, price in item.items() if str(asset) in asset_ids}
                else:
                    trim(item)
        trim(row.get('generation'))
        clean.append(row)
    return clean


def normalize(raw, setup_filter):
    if not isinstance(raw, dict) or raw.get('schema_version', 1) != 1:
        raise ValueError('Unsupported workspace')
    setup = raw.get('setup', {'version': 6})
    if not isinstance(setup, dict) or setup.get('version') != 6:
        raise ValueError('Invalid workspace setup')
    step = raw.get('step', 1)
    if type(step) is not int or step not in (1, 2, 3, 4):
        raise ValueError('Invalid workspace step')
    send_view = raw.get('send_view', 'cards')
    if send_view not in ('cards', 'users', 'inventory'):
        raise ValueError('Invalid workspace view')
    value = {'schema_version': 1, 'setup': setup_filter(setup),
             'results': trades(raw.get('results', [])), 'queue': trades(raw.get('queue', [])),
             'step': step, 'send_view': send_view}
    upgrade_basis = raw.get('upgrade_basis', 'rolimons_value')
    if upgrade_basis not in ('rolimons_value', 'routility_value', 'routility_usd'):
        raise ValueError('Invalid workspace pricing source')
    value['upgrade_basis'] = upgrade_basis
    for field in ('id', 'updated_at', 'user_id'):
        if field in raw:
            value[field] = raw[field]
    json.dumps(value, allow_nan=False)
    return value


def has_work(value):
    if value.get('results') or value.get('queue'):
        return True
    return any(inputs.get('selected') or inputs.get('overrides') or inputs.get('ran_upgrades')
               or inputs.get('combo_targets_by_item') or any(inputs.get('combo_targets', {}).values())
               for inputs in value.get('setup', {}).get('pricing_inputs', {}).values())


def summary(value):
    return {'review': len(visible_entries(value['results'])),
            'staged': len(visible_entries(value['queue'])), 'has_work': has_work(value)}


def read():
    with lock:
        path = state.store_path('workspace.json')
        if not os.path.isfile(path):
            return None
        if os.path.getsize(path) > MAX_BYTES:
            raise ValueError('Workspace is too large')
        with open(path, encoding='utf-8') as stream:
            return json.load(stream)


def save(value, user_id):
    with lock:
        saved = dict(deepcopy(value), id=uuid4().hex, updated_at=time.time(), user_id=str(user_id or ''))
        encoded = json.dumps(saved, ensure_ascii=False, allow_nan=False).encode('utf-8')
        if len(encoded) > MAX_BYTES:
            raise ValueError('Workspace is too large')
        path = state.store_path('workspace.json')
        temp = path + '.' + uuid4().hex + '.tmp'
        try:
            with open(temp, 'wb') as stream:
                stream.write(encoded)
            os.replace(temp, path)
        finally:
            if os.path.exists(temp):
                os.remove(temp)
        return saved


def clear():
    with lock:
        path = state.store_path('workspace.json')
        if os.path.isfile(path):
            os.remove(path)
