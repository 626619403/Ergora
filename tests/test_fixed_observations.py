"""Fixed checks compare complete, typed original observations."""

import base64
import hashlib
import json
import sys
from pathlib import Path

import pytest

from ergora.execution import verification
from ergora.storage.assets import manifest_digest


def _fixed_observation_checks(cases: list[dict]) -> dict:
    """Small frozen declaration; no oracle or model is executed by this fixture."""
    text = "# Frozen stdlib observation program.\n"
    entry = {"text": text, "sha256": hashlib.sha256(text.encode()).hexdigest(), "executable_bits": 0}
    inventory = {"observe.py": {key: entry[key] for key in ("sha256", "executable_bits")}}
    return {
        "configuration": {
            "format": "fixed-text-observations",
            "coverage": "Observe every declared configuration case without candidate-defined expected values.",
            "entrypoint": "observe.py",
            "source": {"files": {"observe.py": entry}, "digest": manifest_digest(inventory)},
            "runtime": verification.runtime_identity(Path(sys.executable).absolute()),
            "candidate_paths": ["src/config.json"],
            "cases": cases,
            "wall_seconds": 2,
        }
    }


@pytest.mark.parametrize('executable,resolved', [
    ('/opt/ergora/.venv/bin/python', '/usr/bin/python3.12'),
    (r'C:\Ergora\.venv\Scripts\python.exe', r'C:\Python312\python.exe'),
])
def test_saved_fixed_runtime_paths_are_read_without_host_path_rewriting(executable, resolved):
    """Portable data validation; neither program is accessed or executed."""
    from ergora.execution import verification

    checks = _fixed_observation_checks([{'id': 'case', 'input': {}, 'expected': True}])
    checks['configuration']['runtime'] = {'executable': executable, 'resolved': resolved, 'sha256': '1' * 64}
    original = json.dumps(checks, ensure_ascii=False)
    assert verification.validate_checks(checks) is checks
    assert json.dumps(checks, ensure_ascii=False) == original


@pytest.mark.parametrize('expected,observed,matches', [
    ({'nested': [True, {'enabled': 0}]}, {'nested': [1, {'enabled': False}]}, False),
    ([], {}, False), ({}, [], False), ([], [], True), ({}, {}, True),
    ({'b': [None, True], 'a': []}, {'a': [], 'b': [None, True]}, True),
    (-(2**53 - 1), -(2**53 - 1), True), (2**53 - 1, 2**53 - 1, True),
])
def test_fixed_observations_compare_the_exact_nested_value_domain(expected, observed, matches):
    from ergora.execution import verification

    check = {'cases': [{'id': 'case', 'input': None, 'expected': expected}]}
    raw = json.dumps({'observations': [{'case_id': 'case', 'value': observed}]}).encode()
    result = verification.observations(check, raw, 0)
    assert result['passed'] is matches
    assert result['comparisons'][0]['matches'] is matches
    assert base64.b64decode(result['raw_base64'], validate=True) == raw
    assert result['raw_sha256'] == hashlib.sha256(raw).hexdigest()


def test_fixed_observations_normalize_integer_zero_without_erasing_raw_output_identity():
    from ergora.execution import verification

    check = {'cases': [{'id': 'zero', 'input': None, 'expected': 0}]}
    raws = [b'{"observations":[{"case_id":"zero","value":-0}]}',
            b'{ "observations": [ { "value": 0, "case_id": "zero" } ] }']
    results = [verification.observations(check, raw, 0) for raw in raws]
    assert all(result['passed'] for result in results)
    assert results[0]['comparisons'] == results[1]['comparisons']
    assert results[0]['raw_sha256'] != results[1]['raw_sha256']
    assert [base64.b64decode(result['raw_base64'], validate=True) for result in results] == raws


@pytest.mark.parametrize('raw', [
    b'{"observations":[{"case_id":"case","value":1.0}]}',
    b'{"observations":[{"case_id":"case","value":1e0}]}',
    b'{"observations":[{"case_id":"case","value":NaN}]}',
    b'{"observations":[{"case_id":"case","value":Infinity}]}',
    b'{"observations":[{"case_id":"case","value":9007199254740992}]}',
    b'{"observations":[{"case_id":"case","value":-9007199254740992}]}',
    b'{"observations":[{"case_id":"case","value":"\\ud800"}]}',
    b'{"observations":[{"case_id":"case","value":1,"value":1}]}',
    b'{"observations":[{"case_id":"case","value":1},{"case_id":"case","value":1}]}',
    b'{"observations":[]}',
    b'{"observations":[{"case_id":"extra","value":1}]}',
    b'{"observations":[{"case_id":"case","value":1},{"case_id":"extra","value":1}]}',
    b'{"observations":[{"case_id":"case","value":1}],"passed":true}',
    b'{"observations":', b'\xff',
])
def test_fixed_observations_cannot_accept_malformed_or_replacement_case_evidence(raw):
    from ergora.execution import verification

    check = {'cases': [{'id': 'case', 'input': None, 'expected': 1}]}
    result = verification.observations(check, raw, 0)
    assert result['passed'] is False and result['failure']
    assert not result['comparisons']
    assert base64.b64decode(result['raw_base64'], validate=True) == raw
    assert result['raw_sha256'] == hashlib.sha256(raw).hexdigest()


@pytest.mark.parametrize('raw,returncode', [(None, 0), (b'{"observations":[{"case_id":"case","value":1}]}', 9)])
def test_fixed_exit_or_missing_output_cannot_replace_observation_acceptance(raw, returncode):
    from ergora.execution import verification

    check = {'cases': [{'id': 'case', 'input': None, 'expected': 1}]}
    result = verification.observations(check, raw, returncode)
    assert result['passed'] is False and result['failure'] and not result['comparisons']
    assert result['raw_sha256'] == (hashlib.sha256(raw).hexdigest() if raw is not None else None)


@pytest.mark.parametrize('field', ['input', 'expected'])
@pytest.mark.parametrize('value', [1.0, {'nested': [2**53]}, '\ud800'])
def test_fixed_declarations_validate_case_inputs_and_expected_values_at_the_same_boundary(field, value):
    from ergora.execution import verification

    case = {'id': 'case', 'input': [], 'expected': {}}
    case[field] = value
    checks = _fixed_observation_checks([case])
    with pytest.raises(ValueError):
        verification.validate_checks(checks)


def test_fixed_script_input_cannot_substitute_nested_integer_for_boolean():
    from copy import deepcopy

    from ergora.execution import verification

    check = _fixed_observation_checks([{'id': 'case', 'input': {'nested': [True]}, 'expected': None}])['configuration']
    expected_subject = {'candidate_sha': 'a' * 40}
    oid = hashlib.sha1(b'blob 2\0{}', usedforsecurity=False).hexdigest()
    repository = {'candidate': {'commit': expected_subject['candidate_sha'],
        'files': {'src/config.json': {'git_object': oid, 'mode': '100644'}}},
        'blobs': {oid: {'text': '{}', 'sha256': hashlib.sha256(b'{}').hexdigest()}}, 'scope': ['src/config.json']}
    original = verification.script_input('configuration', check, expected_subject, repository)
    replacement = deepcopy(original)
    replacement['cases'][0]['input']['nested'] = [1]
    assert verification.sha(replacement) != verification.sha(original)
    with pytest.raises(ValueError, match='case set'):
        verification.validate_input(replacement, 'configuration', check, expected_subject)


def test_deep_fixed_values_preserve_complete_comparisons_and_raw_output():
    """Compact artifact encoding must not narrow the valid observation domain."""
    import base64

    from ergora.execution import verification

    observed = [0] * 1000
    for _ in range(54):
        observed = [observed]
    raw = json.dumps({'observations': [{'case_id': 'case', 'value': observed}]}, separators=(',', ':')).encode()
    assert len(raw) < verification.OBSERVATION_BYTES
    check = {'cases': [{'id': 'case', 'input': {}, 'expected': observed}]}
    result = verification.observations(check, raw, 0)
    assert result['passed'] is True and result['comparisons'][0]['matches'] is True
    assert base64.b64decode(result['raw_base64'], validate=True) == raw
    assert result['raw_sha256'] == hashlib.sha256(raw).hexdigest()
