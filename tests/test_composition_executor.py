"""Versioned formal review uses the original six-stage evidence owners."""

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest
from fixtures.registrations_support import design_policy

from ergora._paths import PACKAGE_ROOT

pytestmark = pytest.mark.skipif(sys.platform != 'linux', reason='Formal execution requires Linux / WSL2')


@pytest.mark.parametrize('version,native_missing', [(1, False), (2, False), (1, True), (2, True)])
def test_native_legacy_job_obeys_registered_design_policy_before_claim(tmp_path, version, native_missing):
    pytest.importorskip('temporalio')
    (tmp_path / 'design-policy.json').write_text(json.dumps(design_policy()), encoding='utf-8')
    fixture = Path(__file__).parent / 'fixtures/reference_acceptance.py'
    mode = 'design-policy-legacy-v' + str(version) + ('-missing-native' if native_missing else '')
    result = subprocess.run([sys.executable, str(fixture), str(tmp_path), 'repository-governance', 'command', mode],
                            capture_output=True, text=True, timeout=60)
    (tmp_path / 'fixture.stdout.txt').write_text(result.stdout)
    (tmp_path / 'fixture.stderr.txt').write_text(result.stderr)
    assert result.returncode == 0, result.stdout + result.stderr
    summary = json.loads(result.stdout)
    if summary.get('skip'):
        pytest.skip(summary['skip'])
    assert summary['executor_sha256'] == hashlib.sha256(
        (PACKAGE_ROOT / 'development/runtime/executor.py').read_bytes()).hexdigest()
    assert summary['legacy_request_root']
    if native_missing:
        assert summary['saved_task_identity_unchanged']
    if version == 2:
        assert summary['rejected'] == mode and set(summary['starts'].values()) == {0}
        assert summary['registration']['design']['execution_supported'] is False
    elif native_missing:
        assert summary['state'] == 'FAILED' and summary['poll_received_terminal']
        assert summary['starts']['body'] == 1 and summary['starts']['prepare'] == 0
        assert summary['starts']['model'] == summary['starts']['commands'] == 0
    else:
        assert summary['allowed'] == mode and summary['frozen_selection']


@pytest.mark.parametrize('problem', ['missing-control', 'repo-mismatch'])
@pytest.mark.parametrize('frozen', [False, True])
def test_native_legacy_control_failure_keeps_receipt_or_frozen_selection(tmp_path, problem, frozen):
    pytest.importorskip('temporalio')
    fixture = Path(__file__).parent / 'fixtures/reference_acceptance.py'
    mode = 'legacy-control-' + ('frozen-' if frozen else '') + problem
    result = subprocess.run([sys.executable, str(fixture), str(tmp_path), 'repository-governance', 'command', mode],
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    summary = json.loads(result.stdout)
    if summary.get('skip'):
        pytest.skip(summary['skip'])
    assert summary['state'] == ('SUCCEEDED' if frozen else 'FAILED')
    assert summary['poll_received_terminal'] and summary['frozen_selection'] == frozen
