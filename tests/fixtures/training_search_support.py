"""Shared training search, CPU-screen, and profiling-policy test helpers."""

from __future__ import annotations

import hashlib
import json
import sys
from copy import deepcopy
from pathlib import Path

import pytest
from fixtures.training_cycle_support import (
    native_budget_create,
    stop_controller_test_owner,
)

import ergora.evidence.handoff as handoff
import ergora.experiments.registered_process as training_native
import ergora.experiments.search_space as training_search
import ergora.experiments.service as training


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _canonical_sha(value):
    return _sha(json.dumps(value, ensure_ascii=False, sort_keys=True,
                           separators=(',', ':'), allow_nan=False).encode('utf-8'))


def _profile_policy():
    return {'protocol': 'training-profile', 'tool': 'cprofile-json', 'reader': 'cprofile-json',
        'source_operation': 'cpu-diagnostic', 'phases': ['baseline', 'screen'], 'ranks': [0],
        'window': {'unit': 'source_samples', 'work': 24, 'warmup_work': 0}, 'captures': 1,
        'maximum_seconds': 5, 'max_raw_bytes': 1_048_576, 'max_derived_bytes': 65_536, 'required': True}


def _bind_preparation(request, tmp_path, monkeypatch):
    """Real portable bytes with a substituted original task evidence service."""
    from ergora.evidence.handoff import outcome_reference_state

    template = request['experiment_template']
    original_request = {'task_id': 'analysis-task', 'repository': {
        'base_sha': template['baseline_commit'], 'starting_sha': template['baseline_commit']},
        'input': {'goal': 'Review the fixed CPU integer algorithm, dependencies, data and redundant work',
                  'allowed_changes': list(template['allowed_changes'])}}
    profile = {'artifacts_by_stage': {'inventory': ['flow-map', 'inventory'], 'plan': ['execution-plan']}}
    spec = {'request': original_request, 'profile': profile,
            'request_sha256': _canonical_sha(original_request), 'profile_sha256': _canonical_sha(profile)}
    blobs, jobs = {}, []
    for number, (stage, names) in enumerate(profile['artifacts_by_stage'].items()):
        ident = 'analysis-' + stage
        receipt = {'schema_version': 1, 'job_id': ident, 'job_sha256': str(number + 1) * 64,
            'state': 'SUCCEEDED', 'actor': {'id': 'fixture-reviewer', 'session_id': 'analysis',
                'role': stage, 'kind': 'ci'}, 'candidate_sha': template['baseline_commit'], 'artifacts': []}
        for name in names:
            raw = (name + ': complete CPU preparation source and scope; no training or quality claim.\n').encode()
            digest = _sha(raw)
            blobs[digest] = raw
            receipt['artifacts'].append({'name': name, 'path': 'analysis-task/' + name + '.md', 'sha256': digest})
        jobs.append({'job_id': ident, 'job_sha256': receipt['job_sha256'], 'stage': stage,
            'request_state': 'matches', 'receipt_state': 'SUCCEEDED', 'receipt_sha256': _canonical_sha(receipt),
            'receipt': receipt, 'history_event_ids': [number + 2], 'outcome_reference_state': 'not_recorded'})
    outcome = {'task_id': 'analysis-task', 'request_sha256': spec['request_sha256'],
               'base_sha': template['baseline_commit'], 'candidate_sha': template['candidate_commit']}
    for job in jobs:
        job['outcome_reference_state'] = outcome_reference_state(outcome, job)
    index = {'schema_version': 1, 'project': 'demo', 'task_id': 'analysis-task',
        'workflow_id': 'dev-task/analysis-task', 'run_id': 'analysis-run', 'read_only': True,
        'terminal': True, 'temporal_status': 'COMPLETED', 'lease_released_by_operation': False,
        'execution_success': None, 'published_evidence': 'verified', 'unresolved_jobs': [], 'unexpected_jobs': [],
        'request_sha256': spec['request_sha256'], 'profile_sha256': spec['profile_sha256'],
        'history_jobs_sha256': _canonical_sha([{'job_id': job['job_id'], 'job_sha256': job['job_sha256']}
            for job in sorted(jobs, key=lambda item: item['job_id'])]),
        'contract': {'spec': spec, 'spec_sha256': _canonical_sha(spec), 'creation_sha256': 'c' * 64,
            'submission_sha256': 'd' * 64, 'agent_bindings': {}, 'agent_bindings_sha256': _canonical_sha({}),
            'original_input': spec, 'original_input_sha256': _canonical_sha(spec)},
        'jobs': jobs, 'original_outcome': outcome, 'original_outcome_sha256': _canonical_sha(outcome)}
    path = tmp_path / 'original-preparation.zip'
    saved = handoff.create(index, lambda artifact: blobs[artifact['sha256']], path)
    request['preparation_materials'] = {'packet': {'path': str(path), 'sha256': saved['sha256']},
        'task_id': index['task_id'], 'run_id': index['run_id'], 'artifacts': {
            'flow_map': {'job_id': 'analysis-inventory', 'name': 'flow-map'},
            'inventory': {'job_id': 'analysis-inventory', 'name': 'inventory'},
            'plan': {'job_id': 'analysis-plan', 'name': 'execution-plan'}}}
    from ergora.evidence import original_jobs

    def authenticated(project, home, packet_index):
        if packet_index != index:
            raise ValueError('Preparation handoff differs from the complete original task evidence')

    monkeypatch.setattr(original_jobs, 'authenticate_index', authenticated)
    return index


def _full_preparations(prepared):
    return [item for item in prepared['experiments'] if item.get('stage', 'full') == 'full']


def make_search_request():
    original = json.loads(Path(__file__).with_name('training-experiment.json').read_bytes())
    template = {key: ('c' * 64 if value == 'REPLACE_SHA256' else value) for key, value in original.items()
                if key not in ('experiment_id', 'candidate_config_sha256', 'performance_policy')}
    # Preserve noncanonical baseline bytes, including its BOM, separately from candidate serialization.
    baseline = '\ufeff{ "training": {"global_batch_size": 128, "micro_batch_size": 4},\n "model": {"width": 64}, "precision": "float32" }\r\n'
    template.pop('execution', None)
    template.update(baseline_reference={'experiment_id': 'original-reference', 'evidence_sha256': 'a' * 64,
                    'reference_sha256': 'b' * 64},
                    baseline_id='baseline-one', baseline_commit='a' * 40, candidate_commit='a' * 40,
                    base_config_sha256=_sha(baseline.encode('utf-8')), contract_approved=True,
                    owner='fixture-owner', author='fixture-implementer',
                    allowed_changes=['Vary global batch size', 'Vary microbatch organization'])
    configuration = json.loads(baseline.lstrip('\ufeff'))
    return {'schema_version': 2, 'kind': 'training-search-request', 'search_id': 'batch-search',
        'experiment_template': template, 'runner': {'runner_template_id': 'trusted', 'max_run_seconds': 300},
        'baseline_configuration': {'format': 'json', 'utf8': baseline, 'sha256': template['base_config_sha256']},
        'configuration': {'format': 'json', 'template': configuration,
            'schema': {'type': 'object', 'additionalProperties': False,
                'required': ['training', 'model', 'precision'], 'properties': {
                    'training': {'type': 'object', 'additionalProperties': False,
                        'required': ['global_batch_size', 'micro_batch_size'], 'properties': {
                            'global_batch_size': {'type': 'integer', 'minimum': 1},
                            'micro_batch_size': {'type': 'integer', 'minimum': 1}}},
                    'model': {'const': {'width': 64}}, 'precision': {'const': 'float32'}}},
            'mutable': [{'path': ['training', 'global_batch_size'], 'change_type': 'batch_size',
                         'allowed_change': template['allowed_changes'][0]},
                        {'path': ['training', 'micro_batch_size'], 'change_type': 'batch_organization',
                         'allowed_change': template['allowed_changes'][1]}]},
        'dimensions': [{'name': 'batch', 'path': ['training', 'global_batch_size'], 'values': [512, 256]}],
        'selection': {'algorithm': 'ordered_grid', 'seed': None, 'max_trials': 3},
        'family_policy': {'version': 'fixed_family', 'family_error_budget': '0.12'},
        'measurement': {'normalization_source_samples': 256,
            'statistics': {'min_pairs': 6, 'bootstrap_resamples': 20000, 'seed': 17},
            'thresholds': {'min_saved_seconds_at_normalization': 0.02, 'min_speedup_percent': 1.5, 'mode': 'all'}},
        'budget': {'wall_seconds': 600, 'cleanup_seconds': 30, 'control_timeout_seconds': 7},
        'screen_policy': {'scheme': 'fixture-cpu-screen-v1', 'requested_tier': 'screened',
            'input_plan': {'scheme': 'fixed-positive-integers-v1', 'sha256': 'a' * 64},
            'window': {'unit': 'source_samples', 'minimum_work': 1, 'maximum_work': 48,
                'warmup_maximum_work': 0, 'maximum_windows': 1, 'maximum_seconds': 10.5},
            'checks': [{'id': kind, 'kind': kind, 'contract_sha256': 'a' * 64, 'source_entrypoint': 'driver.py'}
                for kind in ('finite', 'behavior')], 'resources': [], 'screening': {
                'target': 'throughput', 'minimum_improvement_fraction': 0, 'noise_fraction': 0,
                'comparison_scheme': 'fixture-integer-reference-projection-v1'}},
        'profile_policy': _profile_policy(),
        'preparation_materials': {'packet': {'path': '/original/preparation.zip', 'sha256': 'a' * 64},
            'task_id': 'analysis-task', 'run_id': 'analysis-run', 'artifacts': {
                role: {'job_id': 'analysis-' + role, 'name': role} for role in ('flow_map', 'inventory', 'plan')}},
        'candidate_source': {'kind': 'unchanged_baseline'}}


def make_search_input(request, search_request, configuration_source, tmp_path, monkeypatch):
    if sys.platform != 'linux':
        pytest.skip('Native experiment preparation requires Linux/WSL2')
    pytest.importorskip('temporalio')
    state, definition, runtime, prefix, write = request.getfixturevalue('experiments')
    fixture = _execution_fixture_options(request)
    if 'search_id' in fixture:
        search_request['search_id'] = fixture['search_id']
    if 'cpu_contract_declaration' in fixture:
        search_request['cpu_execution_contract'] = deepcopy(fixture['cpu_contract_declaration'])
    baseline = json.loads((prefix / 'baseline.json').read_bytes())
    baseline['config_sha256'] = search_request['baseline_configuration']['sha256']
    write(prefix / 'baseline.json', baseline)
    search_request['experiment_template'].update(baseline_commit=baseline['commit'], candidate_commit=baseline['commit'],
                                                workload_fingerprint=baseline['workload_fingerprint'])
    runner = {'schema_version': 2, 'runner_template_id': 'trusted', 'project': 'demo', 'repo': definition['repo'],
              'command': [str(Path(definition['execution']['installation']) / '.venv/bin/python'),
                          '{configuration_driver}', '{configuration_request}'], 'timeout_seconds': fixture.get('runner_seconds', 20),
              'configuration_readback': {'protocol': 'training-configuration-driver',
                  'source': configuration_source['reference'], 'prepared_json_format': 'json',
                  'baseline_reference_protocol': 'baseline-reference',
                  'screen': {'protocol': 'training-screen', 'scheme': 'fixture-cpu-screen-v1'},
                  'profile': {'protocol': 'training-profile', 'operations': ['cpu-diagnostic']},
                  'manifest_configuration_role': 'source-bytes',
                  'observation_scheme': 'fixture-cpu-configuration-v1'}}
    write(Path(definition['execution']['config_directory']) / 'training-runners/trusted.json', runner)
    configuration_source['screen_plan'] = deepcopy(configuration_source['screen_plan'])
    if 'screen_seconds' in fixture:
        configuration_source['screen_plan']['window']['maximum_seconds'] = fixture['screen_seconds']
    search_request['screen_policy'] = {key: value for key, value in configuration_source['screen_plan'].items()
                                       if key != 'verification_experiment_id'}
    _bind_preparation(search_request, tmp_path, monkeypatch)
    return state, definition, runtime, prefix, search_request


def _execution_fixture_options(request):
    params = getattr(getattr(request.node, 'callspec', None), 'params', {})
    raw = params.get('search_execution', {})
    value = dict(raw.get('execution_fixture', {})) if isinstance(raw, dict) else {}
    if not set(value) <= {'runner_seconds', 'screen_seconds', 'profile_seconds', 'cpu_contract_declaration', 'search_id', 'budget'}:
        raise ValueError('Unknown explicit execution fixture input')
    return value


def make_search_execution(search_input, service, configuration_source, tmp_path, request):
    """External JSON, one unchanged source commit, and the original managed CPU path."""
    state, definition, runtime, prefix, search_request = search_input
    options = dict(getattr(request, 'param', {}))
    fixture = options.pop('execution_fixture', {})
    screen_support = options.pop('screen_support', False)
    profile_selection = deepcopy(options.pop('profile_policy', None))
    if 'profile_seconds' in fixture:
        if profile_selection is None:
            raise ValueError('An explicit profiler fixture cap requires an explicit frozen profile policy')
        profile_selection['maximum_seconds'] = fixture['profile_seconds']
    profile_support = options.pop('profile_support', False)
    if profile_selection is not None:
        search_request['profile_policy'] = profile_selection
    if profile_support:
        runner_path = Path(definition['execution']['config_directory']) / 'training-runners/trusted.json'
        runner = json.loads(runner_path.read_bytes())
        runner['configuration_readback']['profile'] = {'protocol': 'training-profile',
                                                       'operations': ['cpu-diagnostic']}
        runner_path.write_text(json.dumps(runner) + '\n')
    if options.pop('baseline_reference_support', False):
        runner_path = Path(definition['execution']['config_directory']) / 'training-runners/trusted.json'
        runner = json.loads(runner_path.read_bytes())
        runner['configuration_readback']['baseline_reference_protocol'] = 'baseline-reference'
        if screen_support:
            runner['configuration_readback']['screen'] = {'protocol': 'training-screen',
                                                         'scheme': 'fixture-cpu-screen-v1'}
        runner_path.write_text(json.dumps(runner) + '\n')
    baseline = '\ufeff{ "global_batch": 12, "microbatch": 3, "strategy": "redundant-loop"'
    if options:
        baseline += ', ' + json.dumps(options)[1:-1]
    baseline += ' }\r\n'
    search_request['experiment_template']['allowed_changes'].append('Remove redundant exact arithmetic')
    candidate = {'global_batch': 24, 'microbatch': 6, 'strategy': 'closed-form', **options}
    search_request['baseline_configuration'] = {'format': 'json', 'utf8': baseline,
                                               'sha256': _sha(baseline.encode('utf-8'))}
    search_request['configuration'] = {
        'format': 'json', 'template': candidate,
        'schema': {'type': 'object', 'additionalProperties': False,
                   'required': list(candidate), 'properties': {
                       name: {'type': 'integer' if type(value) is int else 'string'}
                       for name, value in candidate.items()}},
        'mutable': [{'path': ['global_batch'], 'change_type': 'batch_size',
                     'allowed_change': search_request['experiment_template']['allowed_changes'][0]},
                    {'path': ['microbatch'], 'change_type': 'batch_organization',
                     'allowed_change': search_request['experiment_template']['allowed_changes'][1]},
                    {'path': ['strategy'], 'change_type': 'execution_parameter',
                     'allowed_change': search_request['experiment_template']['allowed_changes'][2]}]}
    search_request['dimensions'] = [{'name': 'batch', 'path': ['global_batch'], 'values': [24, 48]},
                                    {'name': 'chunk', 'path': ['microbatch'], 'values': [6]}]
    search_request['selection']['max_trials'] = 2
    search_request['measurement'] = {'normalization_source_samples': 48,
        'statistics': {'min_pairs': 4, 'bootstrap_resamples': 1000, 'seed': 73},
        'thresholds': {'min_saved_seconds_at_normalization': .001,
                       'min_speedup_percent': None, 'mode': 'all'}}
    search_request['budget'] = deepcopy(fixture.get('budget', {'wall_seconds': 90, 'cleanup_seconds': 15, 'control_timeout_seconds': 10}))
    search_request['experiment_template'].update(
        base_config_sha256=_sha(baseline.encode('utf-8')), track='E', quality_required=False,
        checks_required=['cpu_exact_configuration'])
    baseline_path = prefix / 'baseline.json'
    baseline_record = json.loads(baseline_path.read_bytes())
    baseline_record['config_sha256'] = search_request['baseline_configuration']['sha256']
    baseline_path.write_text(json.dumps(baseline_record) + '\n')
    source_commit = baseline_record['commit']
    assert configuration_source['git'](Path(definition['repo']), 'ls-tree', '-r', '--name-only', source_commit) == ''
    assert search_request['experiment_template']['baseline_commit'] == source_commit
    assert search_request['experiment_template']['candidate_commit'] == source_commit
    # Manual full bootstrap is a separate business mode; no search may invent a reference.
    directory = tmp_path / 'manual-full-materials'
    (directory / 'configs').mkdir(parents=True)
    (directory / 'baseline-config.json').write_bytes(baseline.encode('utf-8'))
    choices, prepared = [], []
    for ordinal, (grid, combination) in enumerate(training_search._selected(search_request)):
        choice, raw = training_search._choice(search_request, training_search._binding(training._project(state, 'demo')),
                                               ordinal, grid, combination)
        native = deepcopy(choice['stages']['full']['native_request'])
        native['experiment'].pop('baseline_reference')
        if profile_selection is not None:
            native['experiment']['execution']['profile'] = profile_selection
        checked = training.preview_experiment(state, 'demo', **native)
        native = checked['plan']['request']
        choice['stages']['full']['native_request'] = native
        observed = training.prepare_experiment(state, 'demo', **native,
            expected_revision=state.project('demo')['revision'], preview_sha256=checked['preview_sha256'])
        ident = native['experiment']['experiment_id']
        manifest = checked['plan']['files']['training/manifests/' + ident + '.json'].encode()
        prepared.append({'experiment_id': ident, 'manifest_sha256': _sha(manifest), 'status': observed['status']})
        choices.append(choice)
        (directory / choice['configuration']['path']).write_bytes(raw)
    preview = {'plan': {'choices': choices}}
    published = {'experiments': prepared}
    assert not configuration_source['markers'].exists()
    assert not (state.root / 'training-cycles').exists()
    return {'state': state, 'definition': definition, 'runtime': runtime, 'prefix': prefix,
            'request': search_request, 'preview': preview, 'prepared': published, 'directory': directory,
            'markers': configuration_source['markers'], 'service': service, 'tmp_path': tmp_path,
            'baseline_record': baseline_path.read_bytes(), 'screen_plan': configuration_source['screen_plan'],
            'profile_policy': profile_selection,
            'declared_runner_seconds': json.loads((Path(definition['execution']['config_directory']) / 'training-runners/trusted.json').read_bytes())['timeout_seconds']}


def _execute_search(item, *, limit=None, lose_reply=False, wait_completion=False):
    import ergora.experiments.consent as training_cycles

    state, definition, runtime = item['state'], item['definition'], item['runtime']
    request = {'schema_version': 2, 'execution_scope': 'ordered-selected-native-once',
               'budget': item['request']['budget'],
               'candidates': [{'experiment_id': result['experiment_id'], 'manifest_sha256': result['manifest_sha256'],
                               'change': 'External JSON batch/chunk grouping',
                               'next_bottleneck': 'CPU fixture only; no GPU or model-quality claim'}
                              for result in _full_preparations(item['prepared'])]}
    cycle_id = item.get('cycle_id', 'search')
    source = item['tmp_path'] / (cycle_id + '-cycle-input')
    selected = training_cycles.create(state, 'demo', request, source)
    authorized = training_cycles.authorize(state, 'demo', cycle_id, source, selected['sha256'],
                                          state.project('demo')['revision'], confirm=True)
    item['authorization'] = authorized
    authorization_path = state.root / ('training-cycles/demo/' + cycle_id + '/authorization.json')
    original_clock = authorization_path.read_bytes()
    original_authorization = json.loads(original_clock)
    cycle_path = authorization_path.with_name('cycle.json')
    original_cycle = cycle_path.read_bytes()
    assert _sha(original_cycle) == original_authorization['input_sha256']
    original_policy = json.loads(original_cycle)['definition']['budget']
    results = []
    for result in _full_preparations(item['prepared'])[:limit]:
        ident = result['experiment_id']
        record = item['tmp_path'] / (ident + '-service.json')
        item['service'][0]('accepted', budget_scenario='configuration-full', record_path=record)
        try:
            submitted = training_cycles.start(state, 'demo', cycle_id, ident,
                authorized['authorization_sha256'], state.project('demo')['revision'])
            created = native_budget_create(definition, ident, managed=True)
            assert created.returncode == 0, created.stderr
            job = runtime / 'training/jobs' / ident
            native_sha = _sha((job / 'request.json').read_bytes())
            def execute(ident=ident, submitted=submitted, native_sha=native_sha):
                return training.execute(state, 'demo', ident, state.project('demo')['revision'],
                    submitted['intent_sha256'], submitted['run_id'], native_sha, confirm=True)
            if lose_reply and results:
                invoke = training_native.training_execution
                def lose_actual_reply(project, home, operation, payload, invoke=invoke, **kwargs):
                    value = invoke(project, home, operation, payload, **kwargs)
                    if operation == 'request':
                        raise ValueError('Lost actual prepared-JSON execution request reply')
                    return value
                with pytest.MonkeyPatch.context() as patch:
                    patch.setattr(training_native, 'training_execution', lose_actual_reply)
                    with pytest.raises(ValueError, match='Lost actual prepared-JSON'):
                        execute()
            else:
                execute()
            import time

            from ergora.runtime.budget_clock import remaining
            # The observation includes the original cleanup reserve and never creates/renews a budget.
            until = time.monotonic() + max(0, remaining(original_authorization['clock'],
                original_policy['wall_seconds'], 0))
            while not (job / 'managed-execution/stopped.json').exists() and time.monotonic() < until:
                time.sleep(.03)
            assert (job / 'managed-execution/stopped.json').is_file(), 'The original supervisor must reap its executor'
            observed = training.execution(state, 'demo', ident)
            final = None
            if wait_completion:
                final_path = runtime / f'ergora/training-submissions/{ident}.budget/final.json'
                until = time.monotonic() + max(0, remaining(original_authorization['clock'],
                    original_policy['wall_seconds'], 0))
                while not final_path.exists() and time.monotonic() < until:
                    time.sleep(.03)
                assert final_path.is_file(), 'Original budget monitor must collect the typed terminal result'
                final = json.loads(final_path.read_bytes())
            results.append({'experiment_id': ident, 'job': job, 'execution': observed,
                            'submission': submitted, 'native_sha256': native_sha, 'service': record,
                            'budget_final': final})
        finally:
            stop_controller_test_owner(runtime, ident=ident)
        assert authorization_path.read_bytes() == original_clock
        assert cycle_path.read_bytes() == original_cycle
    item['executions'] = results
    return results


def _prepare_cpu_screens(item, cases):
    """Use one real B archive, then prepare each fixed screen through the public owner."""
    source = _execute_search(item, limit=1)[0]
    source_gate = json.loads((source['job'] / 'gate-report.json').read_bytes())
    assert source_gate['passed'] is True, source_gate
    saved = training.baseline_reference(item['state'], 'demo', source['experiment_id'],
                                        evidence_sha256=source_gate['evidence_sha256'])
    selector = {'experiment_id': source['experiment_id'], 'evidence_sha256': source_gate['evidence_sha256'],
                'reference_sha256': saved['reference_sha256']}
    source_manifest = json.loads((item['runtime'] / f"training/manifests/{source['experiment_id']}.json").read_bytes())
    for field in ('local_project', 'runner_template_id', 'baseline_sha', 'candidate_sha', 'max_run_seconds',
                  'configuration_inputs'):
        source_manifest.pop(field, None)
    prepared = []
    for index, case in enumerate(cases):
        ident = 'cpu-screen-' + str(index)
        candidate = {'global_batch': 24, 'microbatch': 6, 'strategy': 'closed-form', **case}
        candidate_raw = (json.dumps(candidate, sort_keys=True, indent=2) + '\n').encode()
        plan = deepcopy(item['screen_plan'])
        plan['verification_experiment_id'] = ident + '-verification'
        plan['resources'][0]['required'] = case.get('fault') == 'screen-required-resource'
        draft = {**source_manifest, 'experiment_id': ident, 'candidate_config_sha256': _sha(candidate_raw),
                 'baseline_reference': selector, 'execution': {'operation': 'training-screen', 'plan': plan}}
        if item['request'].get('cpu_execution_contract') is not None:
            draft['execution']['cpu_contract'] = item['request']['cpu_execution_contract']
        if item.get('profile_policy') is not None:
            draft['execution']['profile'] = item['profile_policy']
        materials = {'format': 'json',
            'baseline': {'utf8': item['request']['baseline_configuration']['utf8'],
                         'sha256': item['request']['baseline_configuration']['sha256']},
            'candidate': {'utf8': candidate_raw.decode(), 'sha256': _sha(candidate_raw)}}
        preview = training.preview_experiment(item['state'], 'demo', draft, 'trusted',
            max_run_seconds=120, configuration_materials=materials)
        result = training.prepare_experiment(item['state'], 'demo', draft, 'trusted',
            preview['project_revision'], preview['preview_sha256'], max_run_seconds=120,
            configuration_materials=materials)
        assert result['status'] == 'prepared'
        manifest_raw = (item['runtime'] / f'training/manifests/{ident}.json').read_bytes()
        spec = json.loads((item['runtime'] / f'training/specs/{ident}.json').read_bytes())
        assert spec['binding']['manifest_sha'] == _sha(manifest_raw)
        assert result['experiment_id'] == spec['binding']['experiment_id'] == ident
        prepared.append({**result, 'manifest_sha256': _sha(manifest_raw)})
    selected = {**item, 'prepared': {'experiments': prepared}, 'cycle_id': 'screen',
                'request': {**item['request'], 'budget': {'wall_seconds': 240, 'cleanup_seconds': 20,
                                                       'control_timeout_seconds': 10}},
                'reference_source': source, 'reference_saved': saved, 'reference_selector': selector}
    return selected
