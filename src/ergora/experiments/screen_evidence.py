"""Screen report validation, artifact bundling, and native screen readback."""

import hashlib
from pathlib import Path
from typing import Literal, overload

from ergora.experiments.baseline_evidence import _baseline_reference, _reference_projection
from ergora.experiments.contracts import exact_record_fields
from ergora.experiments.inventory import (
    _artifact_refs,
    _Inventory,
    _screen_artifact_index,
)
from ergora.experiments.profile_evidence import cpu_contract_evidence, profile_bundle
from ergora.experiments.screen import verify_screen
from ergora.storage.assets import decode_record


def _screen_data(data, request, manifest, read, first_failure):
    from ergora.experiments.materials import execution_plan, validate_cpu_window_identity

    exact_record_fields(data, ('workload', 'windows', 'checks', 'checks_not_run', 'resources', 'artifacts', 'reasons'), 'Screen source report')
    plan = execution_plan(manifest, {'configuration_readback': request['configuration_readback']})['plan']
    return verify_screen(data, request, plan, read, first_failure, validate_cpu_window_identity)


def _screen_bundle(output, request, manifest, *, inventory=None):
    """Read the same immutable typed content for executor and complete historical readers."""
    import ergora.experiments.execution_records as protocol
    from ergora.experiments.materials import observation_bytes

    output = Path(output)
    inventory = _Inventory() if inventory is None else inventory
    raw = inventory.read(output, 'screen-result.json', 'screen')
    result = decode_record(raw)
    protocol._match(request['execution'], manifest['execution'], 'Screen request operation')
    protocol._exact(result, ('schema_version', 'kind', 'binding', 'native_request_sha256', 'configuration_request_sha256',
        'runner_sha256', 'managed', 'source', 'execution_plan_sha256', 'configuration_receipt_ref', 'baseline_reference_read_ref',
        'requested_tier', 'achieved_quality_tier', 'workload', 'windows', 'checks', 'checks_not_run', 'first_failure_ref',
        'resources', 'reference', 'performance_state', 'decision', 'throughput', 'change_fraction', 'artifacts', 'reasons'), 'Screen result')
    expected = {'schema_version': 1, 'kind': 'training-screen-result', 'binding': request['binding'],
        'native_request_sha256': request['native_request_sha256'], 'configuration_request_sha256': request['_raw_sha256'],
        'runner_sha256': request['runner_sha256'], 'managed': request['managed'], 'source': request['configuration_readback']['source'],
        'execution_plan_sha256': protocol.CycleAdmission._sha(request['execution']['plan'])}
    protocol._match({key: result[key] for key in expected}, expected, 'Screen result envelope')
    indexed = _screen_artifact_index(result)
    for item in indexed.values():
        original = inventory.read(output, item['path'], 'screen', item['sha256'], 16 * 1_048_576)
        if len(original) != item['bytes']:
            raise ValueError('Screen artifact length differs from its raw index')

    projection_path = output / 'baseline-reference-projection.json'
    if projection_path not in inventory.originals:
        raise ValueError('Screen reference projection is missing')
    projected = decode_record(inventory.originals[projection_path].raw)
    protocol._exact(projected, ('reference', 'reference_sha256', 'anchor_sha256', 'read_only', 'runtime_status',
        *(['diagnostics'] if 'diagnostics' in projected else []),
        *(['cpu_contract', 'cpu_owner', 'cpu_materials'] if 'cpu_contract' in projected else [])), 'Saved baseline reference projection')
    historical_index = {}
    for entry in projected['reference']['inventory']['entries']:
        if entry['root'] == 'archive':
            item = {key: entry[key] for key in ('path', 'sha256', 'bytes')}
            if item['path'] in historical_index and historical_index[item['path']] != item:
                raise ValueError('Historical baseline reference index is ambiguous')
            historical_index[item['path']] = item
    _artifact_refs(projected['reference']['receipt'], historical_index)
    _artifact_refs(projected['reference']['coverage'], historical_index)

    @overload
    def read(ref, metadata: Literal[True] = True) -> dict: ...

    @overload
    def read(ref, metadata: Literal[False]) -> bytes: ...

    def read(ref, metadata: bool = True) -> dict | bytes:
        item = indexed.get(ref.get('path'))
        if item is None or (len(ref) != 1 and ref != item):
            raise ValueError('Screen report has an unindexed transitive raw reference')
        original = inventory.originals[output / item['path']].raw
        if not metadata:
            return original
        if len(original) > (8 * 1_048_576 if item['path'] == 'baseline-reference-projection.json' else 1_048_576):
            raise ValueError('capacity_exceeded: screen JSON metadata')
        value = decode_record(original)
        if item['path'] == 'baseline-reference-read.json':
            _artifact_refs({key: value[key] for key in ('quality', 'timing', 'resources')}, historical_index)
        elif item['path'] not in ('configuration-receipt.json', 'baseline-reference-projection.json'):
            _artifact_refs(value, indexed)
        return value

    if result['configuration_receipt_ref'] != indexed.get('configuration-receipt.json'):
        raise ValueError('Screen configuration receipt differs from its fixed original path')
    configuration = read(result['configuration_receipt_ref'])
    protocol._match(configuration['request_sha256'], request['_raw_sha256'], 'Screen configuration receipt request')
    for key in ('binding', 'native_request_sha256', 'runner_sha256', 'managed'):
        protocol._match(configuration[key], request[key], 'Screen configuration receipt ' + key)
    for key, value in {'source': request['configuration_readback']['source'],
            'environment_fingerprint': manifest['environment_fingerprint'],
            'execution_plan_sha256': protocol.CycleAdmission._sha(request['execution']['plan']),
            'configurations': request['configurations']}.items():
        protocol._match(configuration[key], value, 'Screen configuration receipt ' + key)
    if result['baseline_reference_read_ref'] != indexed.get('baseline-reference-read.json'):
        raise ValueError('Screen baseline read receipt reference differs from its fixed path')
    reference_read = read(result['baseline_reference_read_ref'])
    projection = read({'path': 'baseline-reference-projection.json'})
    expected_read = _reference_projection(reference_read['projection'], projection, request,
        request['_raw_sha256'], configuration['observations'], manifest)
    protocol._match(reference_read, expected_read, 'Screen same-context baseline read receipt')
    if indexed.get('screen-source-inventory.raw', {}).get('sha256') != request['configuration_readback']['source']['inventory_sha256']:
        raise ValueError('Screen trusted source inventory is missing or changed')
    for index, check in enumerate(request['execution']['plan']['checks']):
        if indexed.get('screen-oracles/' + str(index) + '.raw', {}).get('sha256') != check['contract_sha256']:
            raise ValueError('Screen oracle raw is missing or changed')
    for arm in ('baseline', 'candidate'):
        if indexed.get('screen-configuration-inputs/' + arm + '.raw', {}).get('sha256') != request['configurations'][arm]['source_sha256']:
            raise ValueError('Screen actual configuration raw is missing or changed')
    first = read(result['first_failure_ref']) if result['first_failure_ref'] is not None else None
    if first is not None:
        for key, value in {'kind': 'training-screen-first-failure', 'binding': request['binding'],
                'configuration_request_sha256': request['_raw_sha256'], 'source': request['configuration_readback']['source']}.items():
            protocol._match(first[key], value, 'Screen first failure ' + key)
    data = read({'path': 'screen-source-report.json'})
    _artifact_refs(data, indexed)
    derived = _screen_data(data, request, manifest, read, first)
    protocol._match({key: result[key] for key in derived}, derived, 'Screen derived result')
    observation_bytes(result)
    inventory.confirm()
    bundle = {'result': result, 'raw': raw, 'sha256': hashlib.sha256(raw).hexdigest(),
        'state': 'SCREEN_REJECTED' if result['decision'] == 'rejected' else 'SCREEN_COMPLETED',
        'first_failure': first, 'source_report': data, 'inventory': inventory}
    if request['execution'].get('profile') is not None:
        diagnostics = profile_bundle(output, request['execution']['profile'], request=request, inventory=inventory)
        if diagnostics['receipt_ref'] != indexed.get('profile-receipt.json'):
            raise ValueError('Screen diagnostic receipt is not in its complete original artifact inventory')
        for item in diagnostics['receipt']['captures']:
            if any(indexed.get(item[key]['path']) != item[key] for key in ('raw_ref', 'derived_ref')):
                raise ValueError('Screen diagnostic raw/derived is outside its original artifact inventory')
        bundle['diagnostics'] = {key: value for key, value in diagnostics.items() if key != 'inventory'}
    if request['execution'].get('cpu_contract') is not None:
        bundle['cpu_contract'] = cpu_contract_evidence(output, request, manifest, inventory=inventory)
        bundle['cpu_materials'] = {'output': str(output), 'request': request, 'manifest': manifest}
    inventory.confirm()
    return bundle


def _screen_result(project, ident, control_home, job):
    """Combine typed content with the original managed records and real durable stop."""
    import ergora.experiments.execution_records as protocol

    guards = _Inventory()
    saved = protocol.ExecutionRecords(project.project, ident, control_home)
    for path in (*(saved.folder / (name + '.json') for name in ('request', 'launch', 'attempt', 'ack', 'stopped')),
                 saved.budget / 'owner.json'):
        guards.read(path.parent, path.name, 'execution', limit=16 * 1_048_576, optional=path.name == 'stopped.json')
    chain = saved.load()
    stop = chain.observe(durable=True)
    complete = all(stop[key] is True for key in ('durable_stop_confirmed', 'executor_stop_confirmed', 'reap_record_observed'))
    stopped_process = chain.records['stopped']['process'] if chain.records['stopped'] is not None else None
    complete &= bool(stopped_process and stopped_process['status'] == 'succeeded' and stopped_process['returncode'] == 0)
    def read_guard(path, limit=16 * 1_048_576):
        return guards.read(path.parent, path.name, 'execution', limit=limit)
    native_result = decode_record(read_guard(chain.folder.parent / 'result.json'))
    if native_result['job_id'] != job['job_id'] or native_result['binding'] != job['binding'] or native_result.get('gate') is not None:
        raise ValueError('Screen native result binding or gate is invalid')
    request_raw = read_guard(chain.folder.parent / 'configuration-request.json')
    request = decode_record(request_raw)
    request['_raw_sha256'] = hashlib.sha256(request_raw).hexdigest()
    manifest_raw = read_guard(chain.root / ('training/manifests/' + ident + '.json'))
    if hashlib.sha256(manifest_raw).hexdigest() != job['binding']['manifest_sha']:
        raise ValueError('Screen original manifest raw changed')
    protocol._match(request['binding'], job['binding'], 'Screen original configuration binding')
    protocol._match(request['managed'], {name + '_sha256': chain.sha(chain.records[name]) for name in ('request', 'launch', 'attempt', 'ack')}, 'Screen original managed chain')
    assert (
        chain.records['request'] is not None
        and chain.native is not None
        and chain.owner is not None
    )
    if request['native_request_sha256'] != chain.records['request']['native_request_sha256'] or request['runner_sha256'] != chain.sha(chain.native['runner']):
        raise ValueError('Screen original native request or runner changed')
    bundle = _screen_bundle(chain.folder.parent / 'run-output', request, decode_record(manifest_raw), inventory=guards)
    ref = native_result.get('screen')
    expected = {'report': str(chain.folder.parent / 'run-output/screen-result.json'), 'report_sha256': bundle['sha256']}
    if ref != expected or native_result['state'] != bundle['state']:
        raise ValueError('Screen native result does not pin its original typed content')
    sources = bundle['result']['artifacts']
    indexed = {item['path']: item for item in sources}
    output = chain.folder.parent / 'run-output'
    source_manifest = decode_record(protocol.read_raw(output / 'screen-execution-sources.json'))
    _artifact_refs(source_manifest, indexed)
    observed = protocol.observe_source_manifest(chain.owner['execution_capability'], source_manifest,
        protocol.read_raw(output / 'baseline-reference-protocol-source.py.txt'), protocol.read_raw(output / 'baseline-reference-native-descriptor.json'))
    if observed['state'] != 'verified' or any(item not in indexed for item in
            ('screen-execution-sources.json', 'baseline-reference-protocol-source.py.txt', 'baseline-reference-native-descriptor.json')):
        raise ValueError('Screen original execution source manifest is unavailable or invalid')
    for path, original in chain.originals.items():
        if read_guard(path) != original:
            raise ValueError('Screen original execution chain changed during collection')
    selected = _baseline_reference(project, control_home, request['baseline_reference'], inventory=guards)
    projection_raw = guards.originals[output / 'baseline-reference-projection.json'].raw
    protocol._match(selected, decode_record(projection_raw), 'Screen original baseline inventory after collection')
    guards.confirm()
    if bundle.get('cpu_contract') is not None:
        bundle['cpu_owner'] = {key: chain.owner[key] for key in ('pid', 'start_ticks', 'boot_id')}
    bundle.update(complete=complete, cleanup={**{key: stop[key] for key in ('durable_stop_confirmed', 'executor_stop_confirmed', 'reap_record_observed')},
        'process': stopped_process}, output=str(output))
    return bundle


def _native_screen_read(payload):
    """Fixed no-spawn child body; native parents transmit only their Job and core paths."""
    import ergora.experiments.execution_records as protocol
    from ergora.experiments.materials import relative
    from ergora.experiments.runner_binding import _TrainingProject

    root, config = Path(payload['state_directory']), Path(payload['config_directory'])
    if root.resolve() != root or config.resolve() != config:
        raise ValueError('Native reader requires original canonical core paths')
    job = payload['job']
    ident = job['binding']['experiment_id']
    if relative(ident) != ident or '/' in ident:
        raise ValueError('Native reader requires one exact experiment ID')
    folder = root / 'training/jobs' / ident
    native = decode_record(protocol.read_raw(folder / 'request.json', 16 * 1_048_576))
    if native['job_id'] != job['job_id'] or native['experiment']['binding'] != job['binding']:
        raise ValueError('Native reader Job differs from its original request')
    try:
        result = decode_record(protocol.read_raw(folder / 'result.json'))
    except FileNotFoundError:
        result = None
    if result is None:
        return {'job': job, 'state': 'RUNNING' if (folder / 'started.json').exists() else 'QUEUED', 'detail': ''}
    if result['job_id'] != job['job_id'] or result['binding'] != job['binding']:
        raise ValueError('Native result binding changed')
    if payload['operation'] == 'native-poll' and result['state'] not in ('SCREEN_COMPLETED', 'SCREEN_REJECTED'):
        return {'job': job, 'state': result['state'], 'detail': result['detail']}
    request = decode_record(protocol.read_raw(folder / 'configuration-request.json', 16 * 1_048_576))
    context = request['context']
    project = _TrainingProject({'project': context['project'], 'control_home': context['intent']['control_home']})
    if project.root != root or project.config != config or request['binding'] != job['binding']:
        raise ValueError('Native screen reader context differs from its original core paths')
    project.registration()
    if payload['operation'] == 'native-poll':
        chain = protocol.ExecutionRecords(project.project, ident, context['intent']['control_home']).load()
        stopped = chain.observe(durable=True)
        if not all(stopped[key] is True for key in ('durable_stop_confirmed', 'executor_stop_confirmed', 'reap_record_observed')):
            return {'job': job, 'state': 'RUNNING', 'detail': 'screen_result_recorded; cleanup_pending'}
        assert chain.records['stopped'] is not None
        process = chain.records['stopped']['process']
        if process['status'] != 'succeeded' or process['returncode'] != 0:
            return {'job': job, 'state': 'FAILED', 'detail': 'screen_result_recorded; original executor process failed'}
        return {'job': job, 'state': result['state'], 'detail': result['detail']}
    bundle = _screen_result(project, ident, context['intent']['control_home'], job)
    if not bundle['complete']:
        raise ValueError('Screen cleanup_pending: original durable stop is incomplete')
    return {'job': job, 'state': bundle['state'], 'result_sha256': bundle['sha256'],
        'report_uri': (folder / 'run-output/screen-result.json').as_uri(), 'summary': bundle['result']['decision']}
