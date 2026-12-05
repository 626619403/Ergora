"""Finite CPU diagnostic policy, capture identity and observed profile windows."""

import hashlib
import json
import math

from ergora.experiments.contracts import exact_fields, observation_sha256
from ergora.storage.assets import INPUT_LIMIT as LIMIT
from ergora.storage.assets import decode_record, observation_bytes

PROFILE_RECEIPT_FIELDS = ('schema_version', 'kind', 'policy', 'policy_sha256', 'binding', 'managed', 'source',
                           'configuration_request_sha256', 'phase', 'tool', 'reader', 'source_operation', 'status',
                           'reason', 'captures', 'attempts', 'raw_bytes', 'derived_bytes', 'readback')


def validate_profile_policy(policy, capability=None):
    """Validate the explicit finite diagnostic selection; never infer a capture."""
    exact_fields(policy, ('protocol', 'tool', 'reader', 'source_operation', 'phases', 'ranks', 'window',
                    'captures', 'maximum_seconds', 'max_raw_bytes', 'max_derived_bytes', 'required'), 'Profile policy')
    if (policy['protocol'] != 'training-profile' or not isinstance(policy['tool'], str) or not policy['tool']
            or not isinstance(policy['reader'], str) or not policy['reader']
            or not isinstance(policy['source_operation'], str) or not policy['source_operation']):
        raise ValueError('Profile policy requires explicit protocol, tool, reader and source operation')
    if (not isinstance(policy['phases'], list) or not policy['phases']
            or any(phase not in ('baseline', 'screen') for phase in policy['phases'])
            or len(set(policy['phases'])) != len(policy['phases'])
            or not isinstance(policy['ranks'], list) or not policy['ranks']
            or any(type(rank) is not int or rank < 0 for rank in policy['ranks'])
            or len(set(policy['ranks'])) != len(policy['ranks']) or len(policy['ranks']) > 1024):
        raise ValueError('Profile policy requires unique phases and actual nonnegative ranks')
    window = policy['window']
    exact_fields(window, ('unit', 'work', 'warmup_work'), 'Profile window')
    if (window['unit'] not in ('source_samples', 'source_tokens')
            or type(window['work']) is not int or not 0 < window['work'] <= 10_000_000
            or type(window['warmup_work']) is not int or not 0 <= window['warmup_work'] <= 10_000_000
            or type(policy['captures']) is not int or not 1 <= policy['captures'] <= 32
            or type(policy['maximum_seconds']) not in (int, float)
            or not math.isfinite(policy['maximum_seconds']) or not 0 < policy['maximum_seconds'] <= 86400
            or type(policy['max_raw_bytes']) is not int or not 0 < policy['max_raw_bytes'] <= 16 * LIMIT
            or type(policy['max_derived_bytes']) is not int or not 0 < policy['max_derived_bytes'] <= LIMIT
            or type(policy['required']) is not bool):
        raise ValueError('Profile policy requires finite actual window, count, time and complete byte capacities')
    if capability is not None:
        exact_fields(capability, ('protocol', 'operations'), 'Profile capability')
        if (capability['protocol'] != 'training-profile' or not isinstance(capability['operations'], list)
                or not capability['operations']
                or any(not isinstance(operation, str) or not operation for operation in capability['operations'])
                or len(set(capability['operations'])) != len(capability['operations'])):
            raise ValueError('Profile capability requires explicit supported source operations')
    return policy


def profile_policy(manifest, runner):
    """Read only the selected manifest policy; absent historical/manual fields stay absent."""
    policy = manifest['execution'].get('profile')
    if policy is not None:
        if not isinstance(runner.get('configuration_readback'), dict):
            raise ValueError('Profile diagnostic unavailable: no trusted source configuration wrapper')
        validate_profile_policy(policy, runner['configuration_readback'].get('profile'))
        phase = 'screen' if manifest['execution']['operation'] == 'training-screen' else 'baseline'
        if phase not in policy['phases']:
            raise ValueError('Profile policy does not select the actual execution phase')
    return policy


def profile_selection(configuration_sha256, phase, policy, ordinal):
    """Bind the diagnostic window to its original configuration and capture ordinal."""

    identity = observation_sha256({'request': configuration_sha256, 'phase': phase, 'rank': 0, 'capture': ordinal})
    return {'phase': phase, 'rank': 0, 'capture_index': ordinal,
            'window_id': 'profile-window-' + identity[:24], 'run_id': 'profile-run-' + identity[:24],
            'window': policy['window'], 'source_operation': policy['source_operation']}


def read_profile_capture(raw):
    """Validate finite cProfile JSON and return the capture and its diagnostic text."""

    capture = decode_record(raw)
    exact_fields(capture, ('schema_version', 'kind', 'tool', 'reader', 'source', 'binding', 'managed',
                     'configuration_request_sha256', 'selection', 'actual', 'elapsed_seconds', 'functions'), 'Profile capture')
    if type(capture['schema_version']) is not int or capture['schema_version'] != 1 or capture['kind'] != 'training-cprofile-json' or capture['reader'] != 'cprofile-json':
        raise ValueError('Unsupported profile capture or fixed reader')
    tool = capture['tool']
    exact_fields(tool, ('name', 'version', 'build'), 'Profile tool')
    if tool['name'] != 'cprofile-json' or not all(isinstance(tool[key], str) and tool[key] for key in ('version', 'build')):
        raise ValueError('Profile capture lacks actual tool identity')
    if type(capture['elapsed_seconds']) not in (int, float) or not math.isfinite(capture['elapsed_seconds']) or capture['elapsed_seconds'] < 0:
        raise ValueError('Profile capture has invalid actual duration')
    functions = capture['functions']
    if not isinstance(functions, list) or not functions or len(functions) > 100_000:
        raise ValueError('Profile capture has no complete bounded function table')
    lines = ['cProfile CPU diagnostic; profiled values are excluded from throughput.',
             'calls recursive inline_seconds total_seconds function']
    identities = set()
    for entry in functions:
        exact_fields(entry, ('function', 'calls', 'recursive_calls', 'inline_seconds', 'total_seconds', 'callees'), 'Profile function')
        if not isinstance(entry['function'], str) or not entry['function'] or entry['function'] in identities:
            raise ValueError('Profile capture contains duplicate or invalid function identities')
        identities.add(entry['function'])
        for key in ('calls', 'recursive_calls'):
            if type(entry[key]) is not int or entry[key] < 0:
                raise ValueError('Profile counts must be nonnegative integers')
        for key in ('inline_seconds', 'total_seconds'):
            if type(entry[key]) not in (int, float) or not math.isfinite(entry[key]) or entry[key] < 0:
                raise ValueError('Profile timings must be finite nonnegative numbers')
        if not isinstance(entry['callees'], list) or not all(isinstance(callee, str) and callee for callee in entry['callees']):
            raise ValueError('Profile edges require complete function identities')
        lines.append(f"{entry['calls']} {entry['recursive_calls']} {entry['inline_seconds']:.9g} {entry['total_seconds']:.9g} {json.dumps(entry['function'], ensure_ascii=False)}")
    if any(callee not in identities for entry in functions for callee in entry['callees']):
        raise ValueError('Profile edge points outside the complete function table')
    observation_bytes(capture, 16 * 1_048_576)
    return capture, '\n'.join(lines) + '\n'


def checked_capture(raw, receipt, selection, policy):
    capture, text = read_profile_capture(raw)
    for key in ('source', 'binding', 'managed', 'configuration_request_sha256'):
        if capture[key] != receipt[key]:
            raise ValueError('Profile raw capture differs from its managed receipt')
    actual = capture['actual']
    exact_fields(actual, ('phase', 'rank', 'window_id', 'run_id', 'window', 'input_identity', 'hardware',
                    'work_completed', 'warmup_work_completed', 'measurement_mode'), 'Source profile observation')
    if (capture['selection'] != selection or any(actual[key] != selection[key] for key in ('phase', 'rank', 'window_id', 'run_id', 'window'))
            or type(actual['rank']) is not int or actual['measurement_mode'] != 'profiled' or not isinstance(actual['input_identity'], dict) or not actual['input_identity']
            or not isinstance(actual['hardware'], dict)
            or {key: actual['hardware'].get(key) for key in ('device', 'ranks', 'layout')} != {'device': 'CPU', 'ranks': [0], 'layout': 'single-process'}
            or type(actual['work_completed']) is not int or type(actual['warmup_work_completed']) is not int
            or actual['work_completed'] != policy['window']['work'] or actual['warmup_work_completed'] != policy['window']['warmup_work']):
        raise ValueError('Profile raw source observation differs from its separate actual window')
    hardware = actual['hardware']
    exact_fields(hardware, ('device', 'ranks', 'layout', *(['cpu_execution'] if 'cpu_execution' in hardware else []),
                      *(['core_cpu_execution'] if 'core_cpu_execution' in hardware else [])), 'Profile CPU hardware observation')
    return capture, text


def verify_profile_bundle(output, policy, inventory, verify_capture, *, request=None, receipt_raw=None):
    """Check the original bounded raw and derived bytes for each capture opportunity."""
    validate_profile_policy(policy)
    if receipt_raw is None:
        receipt_raw = inventory.read(output, 'profile-receipt.json', 'profile')
    receipt = decode_record(receipt_raw)
    exact_fields(receipt, PROFILE_RECEIPT_FIELDS, 'Profile receipt')
    if (type(receipt['schema_version']) is not int or receipt['schema_version'] != 1 or receipt['kind'] != 'training-profile-receipt'
            or receipt['policy'] != policy or receipt['policy_sha256'] != observation_sha256(policy)
            or receipt['tool'] != policy['tool'] or receipt['reader'] != policy['reader']
            or receipt['source_operation'] != policy['source_operation']
            or receipt['phase'] not in policy['phases']):
        raise ValueError('Profile receipt differs from the frozen diagnostic policy')
    if request is not None:
        for key, expected in {'binding': request['binding'], 'managed': request['managed'],
                'source': request['configuration_readback']['source'],
                'configuration_request_sha256': request['_raw_sha256'],
                'phase': 'screen' if request['execution']['operation'] == 'training-screen' else 'baseline'}.items():
            if receipt[key] != expected:
                raise ValueError('Profile receipt differs from its original managed ' + key)
    if (receipt['status'] not in ('complete', 'unavailable', 'not_run', 'failed')
            or not isinstance(receipt['captures'], list) or not isinstance(receipt['attempts'], list)):
        raise ValueError('Profile receipt has unknown capture actuality')
    maximum = policy['captures'] * len(policy['ranks'])
    if len(receipt['captures']) > maximum or len(receipt['attempts']) > maximum:
        raise ValueError('Profile receipt exceeds its frozen opportunity count')
    attempts = set()
    for attempt in receipt['attempts']:
        exact_fields(attempt, ('selection', 'capture', 'readback', 'reason'), 'Profile attempt')
        selected = attempt['selection']
        if (not isinstance(selected, dict) or type(selected.get('rank')) is not int
                or type(selected.get('capture_index')) is not int):
            raise ValueError('Profile attempt lacks its original typed selection')
        key = (selected['rank'], selected['capture_index'])
        if key in attempts or selected['rank'] not in policy['ranks'] or type(selected['capture_index']) is not int or not 0 <= selected['capture_index'] < policy['captures']:
            raise ValueError('Profile receipt repeats or changes an attempted opportunity')
        attempts.add(key)
        if attempt['capture'] not in ('complete', 'failed') or attempt['readback'] not in ('complete', 'not_run', 'failed'):
            raise ValueError('Profile attempt remains unknown')
    if receipt['status'] == 'complete':
        if (receipt['reason'] is not None or receipt['readback'] != 'complete' or len(receipt['captures']) != maximum
                or len(receipt['attempts']) != maximum or any(item['capture'] != 'complete' or item['readback'] != 'complete' or item['reason'] is not None for item in receipt['attempts'])):
            raise ValueError('Profile capture/readback is incomplete')
    elif not isinstance(receipt['reason'], str) or not receipt['reason']:
        raise ValueError('Unavailable/failed profile requires its actual reason')
    if receipt['status'] in ('unavailable', 'not_run'):
        if receipt['captures'] or receipt['attempts'] or receipt['readback'] != 'not_run' or receipt['raw_bytes'] != 0 or receipt['derived_bytes'] != 0:
            raise ValueError('Unavailable profile cannot claim a capture/readback opportunity')
        for rank in policy['ranks']:
            for ordinal in range(policy['captures']):
                for suffix in ('.json', '.txt'):
                    if inventory.read(output, f"profile/{receipt['phase']}-{rank}-{ordinal}{suffix}",
                            'profile', optional=True) is not None:
                        raise ValueError('Unavailable diagnostic already has an original capture opportunity')
    elif receipt['status'] == 'failed' and receipt['readback'] not in ('failed', 'not_run'):
        raise ValueError('Failed diagnostic cannot claim complete readback')
    raw_items, derived_items = [], []
    if receipt['captures']:
        if policy['tool'] != 'cprofile-json' or policy['reader'] != 'cprofile-json' or policy['source_operation'] != 'cpu-diagnostic' or policy['ranks'] != [0]:
            raise ValueError('Profile receipt claims an unsupported actual operation')
        raw_items, derived_items, total_raw, total_derived, elapsed, selections = [], [], 0, 0, 0, set()
        for item in receipt['captures']:
            exact_fields(item, ('raw_ref', 'derived_ref', 'selection'), 'Profile capture index')
            selection = item['selection']
            exact_fields(selection, ('phase', 'rank', 'capture_index', 'window_id', 'run_id', 'window', 'source_operation'), 'Profile selection')
            ordinal = selection['capture_index']
            if (selection['phase'] != receipt['phase'] or type(selection['rank']) is not int or selection['rank'] not in policy['ranks']
                    or type(ordinal) is not int or not 0 <= ordinal < policy['captures']
                    or selection['window'] != policy['window'] or selection['source_operation'] != policy['source_operation']
                    or (selection['rank'], ordinal) in selections):
                raise ValueError('Profile capture selection differs from its frozen rank/window/count')
            selections.add((selection['rank'], ordinal))
            if not any(attempt['selection'] == selection and attempt['capture'] == 'complete' for attempt in receipt['attempts']):
                raise ValueError('Profile raw capture lacks its original durable opportunity')
            if selection != profile_selection(receipt['configuration_request_sha256'], receipt['phase'], policy, ordinal):
                raise ValueError('Profile IDs differ from the original separate diagnostic window')
            for key, suffix in (('raw_ref', '.json'), ('derived_ref', '.txt')):
                ref = item[key]
                exact_fields(ref, ('path', 'sha256', 'bytes'), 'Profile raw reference')
                expected_path = f"profile/{receipt['phase']}-{selection['rank']}-{ordinal}{suffix}"
                if ref['path'] != expected_path or type(ref['bytes']) is not int or ref['bytes'] < 0:
                    raise ValueError('Profile reference differs from its fixed original capture path')
            raw = inventory.read(output, item['raw_ref']['path'], 'profile', item['raw_ref']['sha256'], policy['max_raw_bytes'])
            derived = inventory.read(output, item['derived_ref']['path'], 'profile', item['derived_ref']['sha256'], policy['max_derived_bytes'])
            if len(raw) != item['raw_ref']['bytes'] or len(derived) != item['derived_ref']['bytes']:
                raise ValueError('Profile original raw/derived bytes differ from their complete receipt')
            capture, text = verify_capture(raw, receipt, selection, policy, request)
            if derived != text.encode('utf-8'):
                raise ValueError('Profile fixed-reader readback differs from exact derived text')
            total_raw += len(raw)
            total_derived += len(derived)
            elapsed += capture['elapsed_seconds']
            raw_items.append({'ref': item['raw_ref'], 'capture': capture})
            derived_items.append({'ref': item['derived_ref'], 'text': text})
        if (total_raw != receipt['raw_bytes'] or total_derived != receipt['derived_bytes']
                or total_raw > policy['max_raw_bytes'] or total_derived > policy['max_derived_bytes']
                or (receipt['status'] == 'complete' and elapsed > policy['maximum_seconds'])):
            raise ValueError('capacity_exceeded: complete profile raw/derived evidence')
    if not receipt['captures'] and (receipt['raw_bytes'] != 0 or receipt['derived_bytes'] != 0):
        raise ValueError('Profile receipt claims bytes without original captured files')
    inventory.confirm()
    return {'receipt': receipt, 'receipt_ref': {'path': 'profile-receipt.json', 'sha256': hashlib.sha256(receipt_raw).hexdigest(), 'bytes': len(receipt_raw)},
            'raw': raw_items, 'derived': derived_items, 'status': receipt['status'],
            'required_satisfied': receipt['status'] == 'complete',
            'gaps': [] if receipt['status'] == 'complete' else [{'code': receipt['status'], 'reason': receipt['reason']}], 'inventory': inventory}


def verify_independent_window(capture, owner, phase, unprofiled_ids):
    """Reject diagnostic observations reused as unprofiled measurements."""
    selection = capture["selection"]
    if selection['phase'] != phase or any(selection[key] in unprofiled_ids for key in ('run_id', 'window_id')):
        raise ValueError('CPU reuse mixes original profile and unprofiled windows')
    if (any(capture[key] != owner[key] for key in ('binding', 'managed'))
            or {key: value for key, value in capture['source'].items() if key != 'repo'}
               != {key: value for key, value in owner['source'].items() if key != 'repo'}):
        raise ValueError('CPU profile hardware observation changed its original binding')
