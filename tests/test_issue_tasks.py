"""Frozen issue data is part of a new task's original input, never a grant."""

import json
from copy import deepcopy

import pytest
from fixtures.issues_support import bind, native

import ergora.issues.application as issues
from ergora.issues import identity as issue_sources


def test_snapshot_validation_keeps_strict_types_and_all_saved_bytes(source):
    bind(source, 'github')
    source.raw = json.dumps(native('github')).encode()
    saved = issues.capture(source.state, 'demo', '7', 2)['snapshot']
    issue_sources.validate_snapshot(saved)
    for change in ('boolean-revision', 'boolean-native', 'huge-native', 'body', 'etag', 'extra'):
        corrupted = deepcopy(saved)
        observed = corrupted['payload']['observation']
        if change == 'boolean-revision':
            observed['project']['revision'] = True
        elif change == 'boolean-native':
            observed['issue']['native_id'] = True
        elif change == 'huge-native':
            observed['issue']['native_id'] = 10 ** 1000
        elif change == 'body':
            observed['issue']['body'] += 'Changed'
        elif change == 'etag':
            observed['response']['etag'] = False
        else:
            observed['issue']['extra'] = 'unexpected'
        with pytest.raises(ValueError, match='snapshot'):
            issue_sources.validate_snapshot(corrupted)
