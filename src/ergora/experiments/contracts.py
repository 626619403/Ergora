"""Frozen experiment inputs and content-addressed baseline selectors."""

import hashlib
import json
import math
import re
from typing import Any

from ergora.storage.assets import INPUT_LIMIT as LIMIT
from ergora.storage.assets import canonical_json_bytes, observation_bytes
from ergora.storage.assets import relative_input_path as relative


def exact_fields(value, fields, label):
    if not isinstance(value, dict) or set(value) != set(fields):
        raise ValueError(label + ' has unsupported or missing fields')


def observation_sha256(value):
    return hashlib.sha256(observation_bytes(value)).hexdigest()


def require_digest(value):
    if not isinstance(value, str) or re.fullmatch('[a-f0-9]{64}', value) is None:
        raise ValueError('Configuration inputs require complete raw SHA256 identities')


def json_configuration(raw):
    """Validate data only; preserve its original UTF-8 bytes, including a signature."""
    if not 0 < len(raw) <= LIMIT:
        raise ValueError('Complete configuration input exceeds its 1 MiB capacity')

    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('Configuration JSON has duplicate object keys')
            result[key] = value
        return result

    def constant(value):
        raise ValueError('Configuration JSON requires finite values')

    try:
        value = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=pairs, parse_constant=constant)
        if not isinstance(value, dict):
            raise ValueError('Complete configuration input must be a JSON object')
        pending: list[tuple[object, int]] = [(value, 0)]
        count = 0
        while pending:
            item, depth = pending.pop()
            count += 1
            if depth > 64 or count > 100_000:
                raise ValueError('Complete configuration input exceeds its JSON bounds')
            if isinstance(item, dict):
                pending.extend((child, depth + 1) for child in item.values())
            elif isinstance(item, list):
                pending.extend((child, depth + 1) for child in item)
            elif isinstance(item, float) and not math.isfinite(item):
                raise ValueError('Configuration JSON requires finite values')
        json.dumps(value, ensure_ascii=False, allow_nan=False).encode('utf-8')
    except (UnicodeError, RecursionError) as error:
        raise ValueError('Configuration input requires bounded valid UTF-8 JSON') from error
    return value


def material_plan(ident, materials):
    """Return native fixed-path descriptors and exact bytes, without effects."""
    if not isinstance(ident, str) or re.fullmatch('[A-Za-z0-9][A-Za-z0-9_-]{0,79}', ident) is None:
        raise ValueError('Configuration materials require the original experiment ID')
    exact_fields(materials, ('format', 'baseline', 'candidate'), 'Configuration materials')
    if materials['format'] != 'json':
        raise ValueError('Configuration execution unavailable for this material format')
    descriptor: dict[str, Any] = {'kind': 'prepared-json', 'format': 'json'}
    files = {}
    for arm in ('baseline', 'candidate'):
        item = materials[arm]
        exact_fields(item, ('utf8', 'sha256'), 'Configuration material')
        require_digest(item['sha256'])
        if not isinstance(item['utf8'], str):
            raise ValueError('Configuration material requires complete UTF-8 data')
        raw = item['utf8'].encode('utf-8')
        json_configuration(raw)
        if hashlib.sha256(raw).hexdigest() != item['sha256']:
            raise ValueError('Configuration material raw bytes differ from their SHA256')
        path = 'training/configurations/' + ident + '/' + arm + '.json'
        files[path] = raw
        descriptor[arm] = {'path': path, 'sha256': item['sha256'], 'bytes': len(raw)}
    return descriptor, files


def input_descriptor(manifest):
    """The manifest alone selects the input source; absent means ordinary full."""
    value = manifest.get('configuration_inputs')
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError('Configuration inputs require an exact descriptor')
    if value.get('kind') == 'git-source':
        exact_fields(value, ('kind', 'path'), 'Git configuration inputs')
        relative(value['path'])
        return value
    exact_fields(value, ('kind', 'format', 'baseline', 'candidate'), 'Prepared configuration inputs')
    if value['kind'] != 'prepared-json' or value['format'] != 'json':
        raise ValueError('Configuration execution unavailable for this input source or format')
    ident = manifest['experiment_id']
    if not isinstance(ident, str) or re.fullmatch('[A-Za-z0-9][A-Za-z0-9_-]{0,79}', ident) is None:
        raise ValueError('Configuration input descriptor requires the original experiment ID')
    for arm, key in (('baseline', 'base_config_sha256'), ('candidate', 'candidate_config_sha256')):
        item = value[arm]
        exact_fields(item, ('path', 'sha256', 'bytes'), 'Prepared configuration input')
        if item['path'] != 'training/configurations/' + ident + '/' + arm + '.json':
            raise ValueError('Prepared configuration input differs from its original native path')
        require_digest(item['sha256'])
        if (item['sha256'] != manifest[key] or type(item['bytes']) is not int
                or not 0 < item['bytes'] <= LIMIT):
            raise ValueError('Prepared configuration input differs from its manifest raw identity')
    return value


def baseline_selector(manifest):
    """Validate the immutable same-project archive selection, without observing it."""
    value = manifest.get('baseline_reference')
    if value is None:
        return None
    exact_fields(value, ('experiment_id', 'evidence_sha256', 'reference_sha256'), 'Baseline reference selector')
    if not isinstance(value['experiment_id'], str) or re.fullmatch('[A-Za-z0-9][A-Za-z0-9_-]{0,79}', value['experiment_id']) is None:
        raise ValueError('Baseline reference requires an exact original experiment ID')
    for key in ('evidence_sha256', 'reference_sha256'):
        require_digest(value[key])
    return value


def exact_record_fields(value, keys, label):
    if not isinstance(value, dict) or set(value) != set(keys):
        raise ValueError(label + ' has incomplete or unexpected fields')


def match_record(actual, expected, label):
    if canonical_json_bytes(actual) != canonical_json_bytes(expected):
        raise ValueError(label + ' differs from its complete original identity')


def require_cpu_window_contract(proof, request):
    contract = request['execution'].get('cpu_contract')
    if (contract is None or proof.get('contract_sha256') != contract['sha256']
            or proof.get('preparation') != request.get('cpu_contract_preparation')):
        raise ValueError('Core CPU window differs from its original typed contract/acceptance')
