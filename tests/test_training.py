"""Offline training observations preserve the native identity and uncertainty."""

import hashlib
import json
import subprocess
import sys
from copy import deepcopy
from pathlib import Path

import pytest
from fixtures.registrations_support import make_training_observation_installation

import ergora.configuration.registrations as registrations
import ergora.experiments.service as training


@pytest.fixture(scope='module')
def installation(tmp_path_factory):
    return make_training_observation_installation(tmp_path_factory)


def test_native_identity_gate_failure_and_unknown_do_not_mutate_records(experiments):
    state, definition, runtime, prefix, _ = experiments
    before = {p: p.read_bytes() for p in runtime.rglob('*') if p.is_file()}
    project_before = state.project('demo')
    page = training.inspect(state, 'demo')
    assert [item['experiment_id'] for item in page['items']] == ['alpha', 'beta']
    assert page['runtime_status'] == 'not_queried' and not page['errors']
    first, second = page['items']
    assert first['recorded_result_state'] == 'SUCCEEDED' and first['recorded_gate']['passed'] is False
    assert second['started_recorded'] and second['recorded_result_state'] is None and second['recorded_gate'] is None
    detail = training.inspect(state, 'demo', 'alpha')['experiment']
    assert detail['manifest'] == json.loads((prefix / 'experiments/alpha/manifest.json').read_bytes())
    assert detail['binding']['manifest_sha'] == hashlib.sha256((prefix / 'experiments/alpha/manifest.json').read_bytes()).hexdigest()
    assert detail['negative_result']['detail'] == 'Synthetic negative result'
    assert detail['recorded_gate']['mlflow_run_id'] == 'recorded-synthetic-run'
    assert state.project('demo') == project_before
    assert {p: p.read_bytes() for p in runtime.rglob('*') if p.is_file()} == before


def test_pagination_advances_across_broken_entries_and_baseline_drift(experiments):
    state, _, _, prefix, write = experiments
    write(prefix / 'experiments/a-broken/manifest.json', {'invalid': True})
    first = training.inspect(state, 'demo', limit=1)
    assert first['items'] == [] and first['errors'][0]['experiment_id'] == 'a-broken' and first['next_after']
    second = training.inspect(state, 'demo', limit=1, after=first['next_after'])
    assert second['items'][0]['experiment_id'] == 'alpha' and second['next_after']
    third = training.inspect(state, 'demo', limit=1, after=second['next_after'])
    assert third['items'][0]['experiment_id'] == 'beta' and third['next_after'] is None
    baseline = json.loads((prefix / 'baseline.json').read_bytes())
    baseline['config_sha256'] = 'e' * 64
    write(prefix / 'baseline.json', baseline)
    item = training.inspect(state, 'demo', 'alpha')['experiment']
    assert item['baseline_matches'] is False and 'config' in item['baseline_error']
    assert item['recorded_result_state'] == 'SUCCEEDED'


@pytest.mark.parametrize('mutation,error', [
    ('manifest', 'manifest bytes'), ('spec', 'spec differs'), ('runner', 'Git repository'),
    ('result', 'immutable binding'), ('gate', 'result SHA'), ('gate-path', 'outside'),
])
def test_corrupted_binding_or_gate_fails_without_hiding_other_experiments(experiments, mutation, error):
    state, definition, runtime, prefix, write = experiments
    paths = {'manifest': prefix / 'experiments/alpha/manifest.json', 'spec': runtime / 'training/specs/alpha.json',
             'runner': runtime / 'training/jobs/alpha/request.json', 'result': runtime / 'training/jobs/alpha/result.json',
             'gate': runtime / 'training/jobs/alpha/gate-report.json', 'gate-path': runtime / 'training/jobs/alpha/result.json'}
    path = paths[mutation]
    value = json.loads(path.read_bytes())
    if mutation == 'manifest':
        value['notes'] += 'changed'
    elif mutation == 'spec':
        value['binding']['candidate_sha'] = '0' * 40
    elif mutation == 'runner':
        value['runner']['repo'] = definition['repo'] + '-other'
    elif mutation == 'result':
        value['binding']['manifest_sha'] = '0' * 64
    elif mutation == 'gate':
        value['passed'] = True
    else:
        value['gate']['report'] = str(prefix / 'baseline.json')
    write(path, value)
    with pytest.raises(ValueError, match=error):
        training.inspect(state, 'demo', 'alpha')
    observed = training.inspect(state, 'demo')
    assert [item['experiment_id'] for item in observed['items']] == ['beta']
    assert error in observed['errors'][0]['error']


def test_shared_storage_never_exposes_another_project(experiments):
    state, definition, _, _, _ = experiments
    other = deepcopy(definition)
    other['id'] = 'other'
    other['tracker']['project'] = 'local/other'
    registrations.register(state, other, 0)
    assert training.inspect(state, 'other')['items'] == []
    with pytest.raises(ValueError):
        training.inspect(state, 'other', 'alpha')


@pytest.mark.parametrize('experiments', ['shared-directories'], indirect=True)
def test_config_and_state_can_share_the_same_registered_directory(experiments):
    state, _, _, _, _ = experiments
    page = training.inspect(state, 'demo')
    assert [item['experiment_id'] for item in page['items']] == ['alpha', 'beta'] and not page['errors']
    detail = training.inspect(state, 'demo', 'alpha')['experiment']
    assert 'config/training-runners/trusted.json' in detail['files']
    assert 'state/training/manifests/alpha.json' in detail['files']
    assert detail['recorded_gate']['passed'] is False


def test_repository_ownership_requires_current_runner_or_original_request(experiments):
    state, definition, runtime, _, _ = experiments
    current = Path(definition['execution']['config_directory']) / 'training-runners/trusted.json'
    original_runner = current.read_bytes()
    current.unlink()
    assert training.inspect(state, 'demo', 'alpha')['experiment']['current_runner'] is None
    for name in ('request.json', 'started.json', 'result.json', 'gate-report.json'):
        (runtime / 'training/jobs/alpha' / name).unlink()
    with pytest.raises(ValueError, match='Git repository.*both missing'):
        training.inspect(state, 'demo', 'alpha')
    page = training.inspect(state, 'demo')
    assert [item['experiment_id'] for item in page['items']] == ['beta'] and page['errors']
    current.write_bytes(original_runner)
    assert training.inspect(state, 'demo', 'alpha')['experiment']['job_id'] is None


def test_read_limits_and_symlinks_are_enforced(experiments):
    from ergora.experiments.materials import read_raw

    state, _, runtime, prefix, _ = experiments
    original = prefix / 'experiments/alpha/manifest.json'
    oversized = (json.dumps({**json.loads(original.read_bytes()), 'notes': 'x' * 1_048_576}) + '\n').encode()
    original.write_bytes(oversized)
    before = {p: p.read_bytes() for p in runtime.rglob('*') if p.is_file() and not p.is_symlink()}
    with pytest.raises(ValueError):
        read_raw(original)
    with pytest.raises(ValueError):
        training.inspect(state, 'demo', 'alpha')
    assert {p: p.read_bytes() for p in runtime.rglob('*') if p.is_file() and not p.is_symlink()} == before
    if sys.platform != 'win32':
        target = runtime / 'training/manifests/alpha.json'
        target_raw = target.read_bytes()
        original.unlink()
        original.symlink_to(target)
        with pytest.raises(ValueError):
            training.inspect(state, 'demo', 'alpha')
        assert original.is_symlink() and target.read_bytes() == target_raw



def test_cli_http_and_application_share_the_same_offline_observation(experiments):
    state, _, _, _, _ = experiments
    pytest.importorskip('fastapi')
    pytest.importorskip('httpx')
    from fastapi.testclient import TestClient

    from ergora.interfaces.web import create_app

    headers = {'Origin': 'http://127.0.0.1:8977', 'X-Ergora-Request': '1'}
    with TestClient(create_app(state.root), base_url=headers['Origin'], headers=headers) as client:
        for args, path, expected in [(['list', 'demo', '--limit', '1'], '/api/projects/demo/training?limit=1',
                                      training.inspect(state, 'demo', limit=1)),
                                     (['show', 'demo', 'alpha'], '/api/projects/demo/training/alpha',
                                      training.inspect(state, 'demo', 'alpha'))]:
            response = client.get(path)
            assert response.status_code == 200 and response.json() == expected
            cli = subprocess.run([sys.executable, '-m', 'ergora', '--home', str(state.root), 'run', 'experiment', *args],
                                 capture_output=True, text=True, encoding='utf-8', timeout=30)
            assert cli.returncode == 0, cli.stderr
            assert json.loads(cli.stdout) == expected
        assert client.get('/assets/training.js').status_code == 200
