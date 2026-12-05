"""Observe original content-addressed training evidence without evaluating or releasing it."""

import hashlib
import json
import math
import os
import sys
import time
from pathlib import Path

import ergora.experiments.execution_records as protocol
from ergora.experiments.archive import retained_artifact
from ergora.experiments.baseline_evidence import (
    _accepted_archive,
    _baseline_reference,
    _managed_archive,
    _measurement,
    _receipt_coverage,
    _reference_projection,
    _resource_coverage,
    _retained_tracking,
    baseline_reference,
)
from ergora.experiments.inventory import (
    _PROFILE_RECEIPT_FIELDS,
    _artifact_refs,
    _artifact_window,
    _cpu_observations,
    _cpu_window_contract,
    _InventoriedFile,
    _Inventory,
    _InventoryArtifact,
    _read_inventory_file,
    _reason,
    _screen_artifact_index,
    build_analysis_packet,
    read_cpu_preparation_admission,
    validate_cpu_applicability,
    validate_trial_diagnostics,
)
from ergora.experiments.materials import profile_selection, read_profile_capture
from ergora.experiments.profile_evidence import (
    _checked_profile_capture,
    _profile_contents,
    cpu_contract_evidence,
    cpu_reuse_identity,
    profile_bundle,
)
from ergora.experiments.registered_process import _training_records
from ergora.experiments.screen_evidence import (
    _native_screen_read,
    _screen_bundle,
    _screen_data,
    _screen_result,
)
from ergora.experiments.trials import (
    _failure_actual_identities,
    _historical_failure,
    _trial_entry_sources,
    _trial_predecessors,
    authenticate_cycle_binding,
    authenticate_cycle_candidate,
    make_skip_decision,
    read_skip_decision,
    validate_context,
    validate_skip_decision,
)
from ergora.runtime import budget_clock
from ergora.storage.assets import decode_record

__all__ = [
    '_PROFILE_RECEIPT_FIELDS',
    '_InventoriedFile',
    '_Inventory',
    '_InventoryArtifact',
    '_accepted_archive',
    '_anchored_profile_receipt',
    '_artifact_refs',
    '_artifact_window',
    '_baseline_reference',
    '_checked_profile_capture',
    '_cpu_observations',
    '_cpu_window_contract',
    '_failure_actual_identities',
    '_historical_failure',
    '_managed_archive',
    '_managed_full_result',
    '_managed_gpu_release',
    '_managed_pending_execution',
    '_managed_screen_decision',
    '_measurement',
    '_native_screen_read',
    '_observe_tracking',
    '_pending_training_authority',
    '_profile_contents',
    '_read_inventory_file',
    '_reason',
    '_receipt_coverage',
    '_recover_profile_capture',
    '_reference_projection',
    '_resource_coverage',
    '_retained_archive',
    '_retained_tracking',
    '_screen_artifact_index',
    '_screen_bundle',
    '_screen_data',
    '_screen_result',
    '_selected_managed_result',
    '_training_records',
    '_trial_entry_sources',
    '_trial_predecessors',
    '_wait_for_managed_full_result',
    'authenticate_cycle_binding',
    'authenticate_cycle_candidate',
    'baseline_reference',
    'budget_clock',
    'build_analysis_packet',
    'cpu_contract_evidence',
    'cpu_reuse_identity',
    'decode_record',
    'inspect',
    'main',
    'make_skip_decision',
    'profile_bundle',
    'profile_selection',
    'protocol',
    'read_cpu_preparation_admission',
    'read_profile_capture',
    'read_skip_decision',
    'validate_context',
    'validate_cpu_applicability',
    'validate_skip_decision',
    'validate_trial_diagnostics',
]


def _retained_archive(project, experiment, payload):
    """Verify an unsuccessful managed job's saved gate and any selected original text window."""
    ident, state = experiment['experiment_id'], experiment['recorded_result_state']
    unavailable = {'status': 'unavailable', 'native_result_state': state}
    if experiment['execution']['operation'] != 'full-verify' or state not in (None, 'FAILED', 'CANCELLED'):
        return {**unavailable, 'reason': 'Original job is outside retained full archive observation'}, None
    if experiment['job_request'] is None or experiment['started'] is None:
        return {**unavailable, 'reason': 'Original native job request or start is missing'}, None

    inventory = _Inventory()
    try:
        chain = protocol.ExecutionRecords(project.project, ident, project.payload['control_home']).load()
        stopped = chain.records['stopped']
        if stopped is None:
            return {**unavailable, 'reason': 'Original managed execution owner has no saved reap record'}, None
        process = stopped['process']
        if state is None and process['status'] == 'succeeded':
            return {**unavailable, 'reason': 'Missing native result has no unsuccessful original executor observation'}, None
        archive, _ = _managed_archive(project, experiment, chain, inventory)
        selected = None
        if payload['artifact'] is not None:
            retained = archive['archive']
            item = retained_artifact(retained, payload)
            raw = inventory.originals[Path(retained['path']) / item['path']].raw
            selected = _artifact_window(raw, item, payload)
        inventory.confirm()
    except (OSError, KeyError, TypeError, ValueError, project.core.Blocked) as error:
        return {**unavailable, 'reason': str(error)}, None
    request = chain.records['request']
    assert request is not None
    return {'status': 'verified', 'native_result_state': state, 'job_id': request['job_id'],
            'run_id': request['run_id'], 'attempt_sha256': chain.sha(chain.records['attempt']),
            'reap_record_sha256': chain.sha(stopped),
            'executor_process': {key: process[key] for key in ('status', 'returncode')},
            **archive}, selected


def _selected_managed_result(project, locator, label):
    ident = project.core.slug(locator['experiment_id'])
    chain = protocol.ExecutionRecords(project.project, ident, project.payload['control_home']).load()
    request, attempt = (chain.records[key] for key in ('request', 'attempt'))
    if request is None or attempt is None:
        raise ValueError(f'Original {label} request or attempt has not been recorded')
    actual = {key: request[key] for key in ('experiment_id', 'workflow_id', 'run_id', 'job_id', 'native_request_sha256')}
    actual['attempt_sha256'] = hashlib.sha256(chain.originals[chain.folder / 'attempt.json']).hexdigest()
    protocol._match(actual, locator, f'Selected {label} result')
    if request['project_revision'] != project.project_revision:
        raise ValueError(f'Original {label} result differs from the selected registration revision')
    return chain, actual


def _pending_training_authority(project, chain, inventory):
    """Recover the native compute window from the authority bound by the launch."""
    request, launch = (chain.records[name] for name in ('request', 'launch'))
    binding = chain.intent['budget']
    capability = chain.owner['execution_capability']
    protocol.validate_budget_binding(binding)
    cycle = Path(chain.home) / 'training-cycles' / request['project'] / binding['cycle_id']
    authorization = decode_record(inventory.read(cycle, 'authorization.json', 'authorization', evidence=False))
    version = authorization['schema_version']
    if type(version) is not int or version not in (1, 5) or (version == 5) != ('controller' in binding):
        raise ValueError('Pending training execution requires its supported original training authorization')
    clock = authorization['clock']
    protocol._exact(clock, budget_clock.FIELDS, 'Original training clock')
    original = {'kind': 'training-cycle-authorization', 'control_home': chain.home,
                'project': request['project'], 'project_revision': request['project_revision'],
                'cycle_id': binding['cycle_id'], 'execution': chain.execution}
    protocol._match({key: authorization[key] for key in original}, original, 'Original training authorization')
    authorization_sha = chain.sha({key: value for key, value in authorization.items() if key != 'sha256'})
    if (authorization_sha != authorization['sha256'] or authorization_sha != request['authorization_sha256']
            or chain.sha(clock) != launch['clock_sha256'] or capability['installation'] != chain.execution['installation']
            or authorization['registration']['operation_id'] != project.project['registration']['operation_id']):
        raise ValueError('Original training authorization, installation or clock changed')
    plan = decode_record(inventory.read(cycle, 'cycle.json', 'authorization', authorization['input_sha256'],
                                       protocol.ARTIFACT_LIMIT, evidence=False))
    protocol._match(plan['project'], project.project, 'Original training project')
    candidates = [item for item in plan['admissions'] if item['experiment_id'] == chain.ident]
    if (plan['control_home'] != chain.home or len(candidates) != 1
            or chain.sha(candidates[0]['observation']) != chain.sha(chain.intent['observation'])):
        raise ValueError('Original training plan does not admit the selected attempt')
    ready = decode_record(inventory.read(cycle, 'ready.json', 'authorization', evidence=False))
    if (chain.sha(ready) != capability['cycle_ready_sha256'] or ready['authorization_sha256'] != authorization_sha):
        raise ValueError('Original training ready record changed')
    policy = plan['definition']['budget']
    budget_clock.validate(clock, policy['wall_seconds'])
    parent = protocol.CycleAdmission(cycle, authorization) if version == 5 else None
    if parent is not None and request['actor_id'] != authorization['controller']['actor_id']:
        raise ValueError('Original training request differs from its authorized controller actor')
    return clock, policy, parent


def _bind_reader_deadline(payload):
    import ctypes
    import signal

    from ergora.runtime import processes

    caller = payload['reader_parent']
    protocol._process(caller)
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(1, signal.SIGKILL, 0, 0, 0) != 0:  # Linux PR_SET_PDEATHSIG
        raise OSError(ctypes.get_errno(), 'Cannot bind the pending training reader to its caller')
    if os.getppid() != caller['pid'] or processes.identity(caller['pid']) != caller:
        raise ValueError('Pending training reader lost its original caller')
    deadline = payload['reader_deadline']
    if type(deadline) not in (int, float) or not math.isfinite(deadline) or time.monotonic() >= deadline:
        raise ValueError('Pending training execution requires an open original reader deadline')
    return deadline


def _require_live_pending(chain, authority, deadline):
    from ergora.runtime import processes

    clock, policy, parent = authority
    owner, attempt = chain.owner, chain.records['attempt']
    if not protocol.owner_active(chain.budget / 'owner.json', owner):
        raise ValueError('Original training budget owner is no longer active')
    for role in ('supervisor', 'executor'):
        original = attempt[role]
        try:
            state, current = processes.observe_process(original['pid'])
        except (OSError, ValueError) as error:
            raise ValueError('Original training ' + role + ' is unavailable') from error
        if state in ('Z', 'X', 'x') or current != original:
            raise ValueError('Original training ' + role + ' is no longer active')
    if parent is not None:
        parent.check()
    protocol.require_not_skipped(chain.execution, chain.ident)
    # A terminal or fence publication can arrive during the process and source reads.
    for path, reason in ((chain.folder / 'stopped.json', 'original executor has a terminal observation'),
                         (chain.folder.parent / 'result.json', 'original job has a terminal result'),
                         (chain.budget / 'final.json', 'original budget owner has finished'),
                         (chain.root / 'training/fences' / (chain.ident + '.json'), 'original job is fenced')):
        selected = chain.adapter.safe_file(chain.root, path.relative_to(chain.root).as_posix())
        try:
            selected.lstat()
        except FileNotFoundError:
            continue
        raise ValueError('Pending training execution refused: ' + reason)
    if (budget_clock.remaining(clock, policy['wall_seconds'], policy['cleanup_seconds']) <= 0
            or time.monotonic() >= deadline):
        raise ValueError('Original pending training observation has exhausted its window')


def _managed_pending_execution(payload):
    """Verify one live acknowledged attempt without reading its result or lease."""
    from ergora.experiments.materials import confirm_file
    from ergora.experiments.runner_binding import _TrainingProject

    deadline = _bind_reader_deadline(payload)
    project = _TrainingProject(payload)
    chain, locator = _selected_managed_result(project, payload['locator'], 'pending training')
    if (type(project.project_revision) is not int or not chain.requires_tracking_checkpoint()
            or protocol.managed_operation(chain.intent) != 'full-verify'):
        raise ValueError('Pending training execution requires original managed full verification and tracking capability')
    if chain.records['ack'] is None:
        raise ValueError('Original training attempt has no recorded acknowledgement')
    if chain.records['stopped'] is not None:
        raise ValueError('Pending training execution refused: original executor has a terminal observation')

    inventory = _Inventory()
    project.registration(inventory)
    authority = _pending_training_authority(project, chain, inventory)
    attempt = chain.records['attempt']
    owner = chain.owner
    request = chain.records['request']
    assert attempt is not None and owner is not None and request is not None

    _require_live_pending(chain, authority, deadline)
    protocol.validate_sources(owner['execution_capability'])
    for path, raw in chain.originals.items():
        inventory.read(chain.root, path.relative_to(chain.root).as_posix(), 'execution',
                       hashlib.sha256(raw).hexdigest(), 16 * protocol.LIMIT, evidence=False)
    for name in ('request', 'launch', 'attempt', 'ack'):
        path = chain.folder / (name + '.json')
        confirm_file(path, chain.originals[path], chain.root)
    inventory.confirm()
    _require_live_pending(chain, authority, deadline)
    return {'status': 'verified_pending', 'project': project.project['id'],
            'project_revision': project.project_revision, 'registration_sha256': request['registration_sha256'],
            'locator': locator,
            'launch_sha256': hashlib.sha256(chain.originals[chain.folder / 'launch.json']).hexdigest(),
            'acknowledgement_sha256': hashlib.sha256(chain.originals[chain.folder / 'ack.json']).hexdigest()}


def _wait_for_managed_full_result(project, locator, chain, deadline):
    """Observe the original supervisor through the executor's terminal publication."""
    from ergora.runtime import processes

    if type(deadline) not in (int, float) or not math.isfinite(deadline):
        raise ValueError('Training full-result live wait requires the original reader deadline')
    if chain.records['ack'] is None:
        raise ValueError('Original full training result has no acknowledged managed executor')
    supervisor = chain.records['attempt']['supervisor']
    stopped_path = chain.folder / 'stopped.json'
    while time.monotonic() < deadline:
        try:
            supervisor_live = processes.identity(supervisor['pid']) == supervisor
        except (OSError, ValueError):
            supervisor_live = False
        # The supervisor owns publication after executor exit. Re-read after owner loss
        # too, since it may have published and exited since the last sample.
        if not supervisor_live or stopped_path.exists():
            terminal, _ = _selected_managed_result(project, locator, 'full training')
            if any(terminal.originals.get(path) != raw for path, raw in chain.originals.items()):
                raise ValueError('Original full training attempt changed during observation')
            if terminal.records['stopped'] is not None:
                return terminal
            if not supervisor_live:
                raise ValueError('Original full training supervisor exited before publishing its terminal executor')
        time.sleep(max(0, min(.05, deadline - time.monotonic())))
    raise TimeoutError('Original training full-result read reached its deadline')


def _managed_full_result(payload):
    """Return a bounded original local full result and independently observed resource disposition."""
    from ergora.experiments.materials import confirm_file
    from ergora.experiments.runner_binding import _TrainingProject

    project = _TrainingProject(payload)
    chain, actual = _selected_managed_result(project, payload['locator'], 'full training')
    if not chain.requires_tracking_checkpoint() or protocol.managed_operation(chain.intent) != 'full-verify':
        raise ValueError('Original full verification requires its current managed tracking checkpoint')
    if chain.records['stopped'] is None and 'reader_deadline' in payload:
        chain = _wait_for_managed_full_result(project, actual, chain, payload['reader_deadline'])
    request, stopped = (chain.records[key] for key in ('request', 'stopped'))
    if stopped is None:
        raise ValueError('Original full training result has no saved terminal executor')
    assert request is not None
    process = stopped['process']
    if process['status'] != 'succeeded' or process['returncode'] != 0:
        raise ValueError('Original full training executor did not succeed')

    experiment = _training_records({'project': project.project['id'], 'repo': project.project['repo'],
                                    'experiment_id': chain.ident})['experiment']
    native = experiment['result']
    if (experiment['execution']['operation'] != 'full-verify' or experiment['started'] is None
            or native is None or native['state'] != 'SUCCEEDED' or experiment['gate_report'] is None):
        raise ValueError('Original full training job has no successful native result and gate')
    inventory = _Inventory()
    archive, result_raw = _managed_archive(project, experiment, chain, inventory)
    assert result_raw is not None
    terminal = Path(process['output']) / 'stdout.txt'
    terminal_raw = inventory.read(project.root, terminal.relative_to(project.root).as_posix(),
                                  'execution', evidence=False)
    protocol._match(decode_record(terminal_raw), decode_record(result_raw), 'Original full training executor result')
    tracking = archive['tracking']
    if (tracking['status'] not in ('returned', 'unknown')
            or (tracking['status'] == 'returned' and tracking['run_id'] != native['gate']['mlflow_run_id'])):
        raise ValueError('Original tracking outcome contradicts the native full result')

    confirm_file(chain.folder.parent / 'result.json', result_raw, project.root)
    confirm_file(terminal, terminal_raw, project.root)
    if chain.observe(durable=True)['executor_stop_confirmed'] is not True:
        raise ValueError('Original full training executor cleanup is unconfirmed')
    lease = chain.observe_gpu_lease()
    inventory.confirm()
    return {'status': 'verified', 'project': project.project['id'], 'project_revision': project.project_revision,
            'registration_sha256': request['registration_sha256'], 'locator': actual,
            'native_result_state': native['state'], 'native_result_sha256': hashlib.sha256(result_raw).hexdigest(),
            'reap_record_sha256': hashlib.sha256(chain.originals[chain.folder / 'stopped.json']).hexdigest(),
            'terminal_output_sha256': hashlib.sha256(terminal_raw).hexdigest(),
            'gate_report_sha256': archive['gate_report_sha256'], 'evidence_sha256': archive['archive']['evidence_sha256'],
            'tracking_attempt_sha256': tracking['tracking_attempt_sha256'], 'local_gpu_lease': lease}


def _managed_screen_decision(payload):
    """Observe a complete original screen decision and its scoped diagnostics."""
    from datetime import datetime

    from ergora.experiments.materials import confirm_file
    from ergora.experiments.runner_binding import _TrainingProject

    project = _TrainingProject(payload)
    chain, actual = _selected_managed_result(project, payload['locator'], 'training screen')
    if protocol.managed_operation(chain.intent) != 'training-screen':
        raise ValueError('Selected managed attempt is outside the original screen operation')
    stopped = chain.records['stopped']
    if stopped is None:
        raise ValueError('Original managed screen has no saved terminal executor')
    process = stopped['process']
    if process['status'] != 'succeeded' or process['returncode'] != 0:
        raise ValueError('Original managed screen executor did not succeed')

    assert (
        chain.native is not None
        and chain.records['request'] is not None
        and chain.records['launch'] is not None
        and chain.records['request'] is not None
    )
    job = {'job_id': actual['job_id'], 'binding': chain.native['experiment']['binding']}
    bundle = _screen_result(project, chain.ident, chain.home, job)
    if not bundle['complete']:
        raise ValueError('Original managed screen cleanup is unconfirmed')
    inventory = bundle['inventory']

    def read(path, *, expected=None, limit=protocol.LIMIT):
        return inventory.read(chain.root, path.relative_to(chain.root).as_posix(), 'execution',
                              expected, limit, evidence=False)

    # Bind the verified screen closure to the same original raw attempt we selected.
    for path, raw in chain.originals.items():
        read(path, expected=hashlib.sha256(raw).hexdigest(), limit=16 * protocol.LIMIT)
    config = decode_record(read(chain.folder.parent / 'configuration-request.json', limit=16 * protocol.LIMIT))
    context = config['context']
    protocol.validate_owner_context(context, chain.owner)
    authorization, policy = (context[name] for name in ('authorization', 'policy'))
    clock, clock_sha = authorization['clock'], chain.records['launch']['clock_sha256']
    if (authorization['sha256'] != chain.records['request']['authorization_sha256']
            or chain.sha(clock) != clock_sha):
        raise ValueError('Original managed screen clock or authorization changed')
    budget_clock.validate(clock, policy['wall_seconds'])
    started, reaped, deadline = map(datetime.fromisoformat,
                                    (clock['authorized_at'], stopped['reaped_at'], clock['deadline_at']))
    if not started <= reaped <= deadline:
        raise ValueError('Original managed screen terminal falls outside its authorized clock')

    result_path, terminal = chain.folder.parent / 'result.json', Path(process['output']) / 'stdout.txt'
    result_raw, terminal_raw = read(result_path), read(terminal)
    protocol._match(decode_record(terminal_raw), decode_record(result_raw), 'Original managed screen executor result')
    confirm_file(result_path, result_raw, chain.root)
    confirm_file(terminal, terminal_raw, chain.root)
    lease = chain.observe_gpu_lease()
    inventory.confirm()
    report = bundle['result']
    return {'status': 'verified', 'project': project.project['id'], 'project_revision': project.project_revision,
            'registration_sha256': chain.records['request']['registration_sha256'], 'locator': actual,
            'native_result_state': bundle['state'], 'native_result_sha256': hashlib.sha256(result_raw).hexdigest(),
            'screen_result_sha256': bundle['sha256'], 'terminal_output_sha256': hashlib.sha256(terminal_raw).hexdigest(),
            'reap_record_sha256': hashlib.sha256(chain.originals[chain.folder / 'stopped.json']).hexdigest(),
            'clock_sha256': clock_sha, 'decision': report['decision'], 'performance_state': report['performance_state'],
            'verification_experiment_id': config['execution']['plan']['verification_experiment_id'],
            'full_execution_authorized': False,
            'diagnostics': {'checks': [{key: check[key] for key in ('id', 'kind', 'status', 'contract_sha256')}
                                       for check in report['checks']],
                            'checks_not_run': report['checks_not_run'], 'first_failure_ref': report['first_failure_ref'],
                            'profile_receipt_ref': bundle.get('diagnostics', {}).get('receipt_ref')},
            'local_gpu_lease': lease}


def _confirm_gpu_release(chain, observed):
    if not isinstance(observed['release_ref'], dict):
        raise ValueError('Original training GPU owner did not supply an accepted release proof')
    for path, raw in chain.originals.items():
        if path != chain.folder / 'stopped.json' and protocol.read_raw(path, 16 * protocol.LIMIT) != raw:
            raise ValueError('Original managed attempt changed during GPU release observation')


def _managed_gpu_release(payload):
    """Wait only for the existing original lease under this reader's cutoff."""
    from ergora.experiments.runner_binding import _TrainingProject

    project = _TrainingProject(payload)
    locator, deadline = payload['locator'], payload['reader_deadline']
    if type(deadline) not in (int, float) or not math.isfinite(deadline):
        raise ValueError('Training GPU release requires the original reader deadline')
    names = ('experiment_id', 'workflow_id', 'run_id', 'job_id', 'native_request_sha256', 'attempt_sha256')
    protocol._exact(locator, (*names, 'session_id', 'lease_id'), 'Original training GPU lease locator')
    chain, _ = _selected_managed_result(project, {name: locator[name] for name in names}, 'training GPU release')
    lease_path = chain.folder / 'gpu-lease.json'
    try:
        raw_lease = protocol.read_raw(lease_path)
    except FileNotFoundError as error:
        raise ValueError('Original training GPU lease binding has not been observed') from error

    while time.monotonic() < deadline:
        observed = chain.observe_gpu_lease()
        status = (observed or {}).get('status')
        if observed is None or status not in ('granted', 'consumed', 'released'):
            reason = (observed or {}).get('reason') or status or 'no original lease'
            raise ValueError('Original training GPU release is unavailable: ' + reason)
        identity = ('session_id', 'lease_id', 'attempt_sha256')
        protocol._match({key: observed[key] for key in identity}, {key: locator[key] for key in identity},
                        'Selected original training GPU lease')
        if protocol.read_raw(lease_path) != raw_lease:
            raise ValueError('Original training GPU lease binding changed during observation')
        if status == 'released':
            _confirm_gpu_release(chain, observed)
            if time.monotonic() >= deadline:
                break
            assert chain.records['request'] is not None
            return {'status': 'verified', 'project': project.project['id'],
                    'project_revision': project.project_revision,
                    'registration_sha256': chain.records['request']['registration_sha256'],
                    'locator': locator, 'local_gpu_lease': observed}
        time.sleep(max(0, min(.05, deadline - time.monotonic())))
    raise TimeoutError('Original training GPU release read reached its deadline')


def _observe_tracking(payload):
    from ergora.experiments import tracking
    from ergora.experiments.runner_binding import _TrainingProject

    project = _TrainingProject(payload)
    project.registration()
    ident = project.core.slug(payload['experiment_id'])
    observed = _training_records({'project': project.project['id'], 'repo': project.project['repo'],
                                  'experiment_id': ident})
    experiment = observed['experiment']
    retained, _ = _retained_archive(project, experiment, {'artifact': None})
    if retained['status'] != 'verified':
        raise ValueError('Original retained training archive is unavailable: ' + retained['reason'])
    archive, checkpoint = retained['archive'], retained['tracking']
    if archive['evidence_sha256'] != payload['evidence_sha256']:
        raise ValueError('Tracking observation requires the exact retained evidence SHA-256')
    if checkpoint['status'] not in ('raised', 'unknown'):
        raise ValueError('Tracking observation requires an original checkpoint with an uncertain provider outcome')
    if checkpoint['tracking_attempt_sha256'] != payload['tracking_attempt_sha256']:
        raise ValueError('Tracking observation requires the exact original tracking attempt SHA-256')
    artifact = next((item for item in archive['evidence']['artifacts'] if item['path'] == payload['artifact']), None)
    if artifact is None:
        raise ValueError('Selected tracking artifact is absent from the original retained evidence index')
    metric = tracking.selected_metric(archive['gate_result'], payload['metric'])
    binding = experiment['binding']
    provider = tracking.observe(project.project['id'], binding, retained['job_id'], payload['mlflow_run_id'],
                                payload['metric'], metric, artifact)
    return {'schema_version': 1, 'kind': 'training-tracking-observation', 'project': project.project['id'],
            'experiment_id': ident, 'binding': binding, 'job_id': retained['job_id'], 'native_run_id': retained['run_id'],
            'attempt_sha256': retained['attempt_sha256'], 'evidence_sha256': archive['evidence_sha256'],
            'tracking': checkpoint, 'provider': provider, 'retry_authorized': False}


def _anchored_profile_receipt(project, experiment, output, read):
    """Read the selected receipt through the original result's artifact pin."""
    name = 'profile-receipt.json'
    screen = experiment['screen_ref']
    if screen is not None:
        report = decode_record(read(output / 'screen-result.json', screen['report_sha256']))
        item = _screen_artifact_index(report).get(name)
        if item is None:
            return None
        raw = read(output / name, item['sha256'])
        if len(raw) != item['bytes']:
            raise ValueError('Screen artifact length differs from its raw index')
        return raw

    gate = experiment['gate_report']
    if experiment['recorded_result_state'] != 'SUCCEEDED' or gate is None or gate['passed'] is not True:
        return None
    gate_ref = experiment['result']['gate']
    gate = decode_record(read(output.parent / 'gate-report.json', gate_ref['report_sha256']))
    archive, artifacts = _accepted_archive(project, experiment['experiment_id'], experiment['binding'],
        experiment['baseline_id'], gate, lambda relative: read(project.root / relative), max_artifacts=256)
    item = artifacts.get(name)
    return read(Path(archive['path']) / name, item['sha256']) if item is not None else None


def _profile_recovery_chain(project, experiment, payload, attempt_sha256, capture_sha256):
    for digest in (attempt_sha256, capture_sha256):
        protocol._digest(digest)
    chain = protocol.ExecutionRecords(project.project, experiment['experiment_id'], payload['control_home']).load()
    if (chain.records['stopped'] is None
            or chain.records['request'] is None
            or chain.records['request']['project_revision'] != project.project_revision):
        raise ValueError('Profile recovery requires the stopped original managed execution and registration')
    original_attempt = hashlib.sha256(chain.originals[chain.folder / 'attempt.json']).hexdigest()
    if original_attempt != attempt_sha256:
        raise ValueError('Profile recovery requires the exact raw original attempt SHA-256')
    return chain


def _profile_receipt_status(profile_receipt_raw, identity, policy):
    from ergora.experiments.materials import observation_sha256

    profile_receipt = None
    if profile_receipt_raw is not None:
        receipt = decode_record(profile_receipt_raw)
        protocol._exact(receipt, _PROFILE_RECEIPT_FIELDS, 'Original profile receipt')
        expected_receipt = {**identity, 'kind': 'training-profile-receipt', 'schema_version': 1,
            'policy': policy, 'policy_sha256': observation_sha256(policy),
            **{key: policy[key] for key in ('tool', 'reader', 'source_operation')}}
        protocol._match({key: receipt[key] for key in expected_receipt}, expected_receipt, 'Original profile receipt')
        states = {'complete': ('complete',), 'unavailable': ('not_run',), 'not_run': ('not_run',),
                  'failed': ('failed', 'not_run')}
        status, reason, readback = (receipt[key] for key in ('status', 'reason', 'readback'))
        valid_reason = reason is None if status == 'complete' else isinstance(reason, str) and bool(reason)
        if (not isinstance(status, str) or readback not in states.get(status, ()) or not valid_reason
                or not isinstance(receipt['captures'], list) or not isinstance(receipt['attempts'], list)):
            raise ValueError('Original profile receipt has invalid diagnostic status')
        profile_receipt = {'sha256': hashlib.sha256(profile_receipt_raw).hexdigest(),
                           'status': status, 'reason': reason, 'readback': readback}
    return profile_receipt


def _capture_policy(plan, runner, ordinal):
    policy = plan.get('profile')
    phase = 'screen' if plan['operation'] == 'training-screen' else 'baseline'
    capability = (runner.get('configuration_readback') or {}).get('profile')
    if (policy is None or not capability or ordinal >= policy['captures']
            or (policy['tool'], policy['reader'], policy['source_operation'], policy['ranks'])
            != ('cprofile-json', 'cprofile-json', 'cpu-diagnostic', [0])
            or policy['source_operation'] not in capability['operations']):
        raise ValueError('Original policy has no matching supported CPU profile capture')
    return phase, policy


def _recover_profile_capture(project, experiment, payload):
    """Render one durable original CPU capture using only saved, bounded data."""
    from ergora.experiments.materials import execution_plan

    attempt_sha256 = payload['profile_attempt_sha256']
    capture_sha256 = payload['profile_capture_sha256']
    chain = _profile_recovery_chain(project, experiment, payload, attempt_sha256, capture_sha256)
    inventory = _Inventory()
    project.registration(inventory)

    def read(path, expected=None, limit=protocol.LIMIT, *, optional=False):
        return inventory.read(chain.root, path.relative_to(chain.root).as_posix(),
                              'profile-recovery', expected, limit, evidence=False, optional=optional)

    for path, raw in chain.originals.items():
        read(path, hashlib.sha256(raw).hexdigest(), 16 * protocol.LIMIT)
    job = chain.folder.parent
    output = job / 'run-output'
    for name in (chain.prefix + '/result.json', 'training/fences/' + chain.ident + '.json'):
        expected = experiment['files'].get('state/' + name)
        saved = read(chain.root / name, expected, optional=True)
        if (saved is None) != (expected is None):
            raise ValueError('Original result or fence changed during profile recovery')
    config_raw = read(job / 'configuration-request.json', limit=16 * protocol.LIMIT)
    assert config_raw is not None
    config = decode_record(config_raw)
    config_sha256 = hashlib.sha256(config_raw).hexdigest()
    checkpoint_path = chain.folder / 'profile-captures' / (capture_sha256 + '.json')
    checkpoint_raw = read(checkpoint_path, optional=True)
    if checkpoint_raw is None:
        raise ValueError('Original durable profile capture checkpoint is missing')
    checkpoint = decode_record(checkpoint_raw)
    ordinal = checkpoint.get('capture_index')
    protocol._match(checkpoint, chain.profile_capture_checkpoint(config_sha256, capture_sha256, ordinal),
                    'Original profile capture checkpoint')
    assert (
        chain.native is not None
        and chain.records['request'] is not None
        and chain.records['launch'] is not None
        and chain.owner is not None
    )
    runner = chain.native['runner']
    binding = chain.native['experiment']['binding']
    manifest_raw = read(chain.root / 'training/manifests' / (chain.ident + '.json'), binding['manifest_sha'])
    assert manifest_raw is not None
    manifest = decode_record(manifest_raw)
    plan = execution_plan(manifest, runner)
    expected_config = {'binding': binding, 'native_request_sha256': chain.records['request']['native_request_sha256'],
        'runner_sha256': chain.sha(runner), 'configuration_readback': runner['configuration_readback'],
        'execution': plan, 'output': str(output), 'execution_phase_id': chain.records['launch']['execution_phase_id'],
        'managed': {name + '_sha256': chain.sha(chain.records[name]) for name in ('request', 'launch', 'attempt', 'ack')}}
    protocol._match({key: config.get(key) for key in expected_config}, expected_config, 'Original profile configuration request')
    if chain.sha(config.get('context')) != chain.owner['context_sha256']:
        raise ValueError('Original profile configuration has a different managed context')
    phase, policy = _capture_policy(plan, runner, ordinal)
    identity = {'binding': binding, 'managed': config['managed'], 'source': runner['configuration_readback']['source'],
                'configuration_request_sha256': config_sha256, 'phase': phase}
    selection = profile_selection(config_sha256, phase, policy, ordinal)
    capture_path = output / f'profile/{phase}-0-{ordinal}.json'
    original = read(capture_path, capture_sha256, policy['max_raw_bytes'], optional=True)
    if original is None:
        raise ValueError('Original durable profile capture bytes are missing')
    capture, text = _checked_profile_capture(original, identity, selection, policy, config)
    if capture['elapsed_seconds'] > policy['maximum_seconds']:
        raise ValueError('Original profile capture exceeds its selected sub-cap')
    derived = text.encode('utf-8')
    if len(derived) > policy['max_derived_bytes']:
        raise ValueError('capacity_exceeded: selected profile derived evidence')
    profile_receipt_raw = _anchored_profile_receipt(project, experiment, output, read)
    profile_receipt = _profile_receipt_status(profile_receipt_raw, identity, policy)
    inventory.confirm()
    return {'status': 'derived_from_original_capture', 'native_result_state': experiment['recorded_result_state'],
        'job_id': chain.records['request']['job_id'], 'run_id': chain.records['request']['run_id'],
        'attempt_sha256': attempt_sha256, 'capture_sha256': capture_sha256,
        'capture_checkpoint_sha256': hashlib.sha256(checkpoint_raw).hexdigest(), 'selection': selection,
        'original_profile_receipt': profile_receipt,
        'reap_record_sha256': hashlib.sha256(chain.originals[chain.folder / 'stopped.json']).hexdigest(),
        'derived': _artifact_window(derived, {
            'path': capture_path.with_suffix('.txt').relative_to(output).as_posix(),
            'sha256': hashlib.sha256(derived).hexdigest()}, payload)}


def _read_screen(project, experiment, payload, result):
    binding, ident = experiment['binding'], result['experiment_id']
    native = experiment['job_request']
    job = {'binding': binding, 'job_id': native['job_id']}
    bundle = _screen_result(project, ident, payload['control_home'], job)
    result.update(screen_status='complete' if bundle['complete'] else 'cleanup_unavailable',
        screen={'result_sha256': bundle['sha256'], 'report': bundle['result'], 'cleanup': bundle['cleanup']})
    if payload['artifact'] is not None:
        if payload.get('evidence_sha256') is not None or payload.get('screen_result_sha256') != bundle['sha256']:
            raise ValueError('Screen artifact read requires the exact screen result SHA-256')
        item = next((item for item in bundle['result']['artifacts'] if item['path'] == payload['artifact']), None)
        if item is None:
            raise ValueError('Selected artifact is absent from the original screen index')
        raw = bundle['inventory'].originals[Path(bundle['output']) / item['path']].raw
        result['artifact'] = _artifact_window(raw, item, payload)
        bundle['inventory'].confirm()
    return result


def _integration_ticket(project, ident, binding, evidence_sha, document):
    ticket_id = ident + '-' + evidence_sha[:16]
    ticket_path = 'training/integration-tickets/' + ticket_id + '.json'
    try:
        ticket = document(ticket_path)
    except FileNotFoundError:
        ticket = None
    if ticket is not None:
        receipt_id = project.core.slug(ticket['approval_receipt_id'])
        expected_ticket = {'schema_version': 1, 'kind': 'local-integration-revalidation',
                           'project': project.project['id'], 'binding': binding, 'evidence_sha256': evidence_sha,
                           'approval_receipt_id': receipt_id, 'automatic_merge': False}
        if project.sha(ticket) != project.sha(expected_ticket):
            raise ValueError('Integration ticket differs from the original project, binding or evidence')
        return {'task_id': ticket_id, 'task_url': (project.root / ticket_path).as_uri(),
                                        'record': ticket, 'approval_currently_valid': None}
    return None


def inspect(payload: dict) -> dict:
    from ergora.experiments.materials import read_raw
    from ergora.experiments.runner_binding import _TrainingProject

    project = _TrainingProject(payload)
    project.registration()
    ident = project.core.slug(payload['experiment_id'])
    observed = _training_records({'project': project.project['id'], 'repo': project.project['repo'],
                                  'experiment_id': ident})
    experiment = observed['experiment']
    binding, gate = experiment['binding'], experiment['gate_report']
    files = {**observed['baseline_files'], **experiment['files']}

    def read(relative):
        raw = read_raw(project.adapter.safe_file(project.root, relative))
        files['state/' + relative] = hashlib.sha256(raw).hexdigest()
        return raw

    result = {'project': project.project['id'], 'project_revision': project.project['revision'],
              'experiment_id': ident, 'binding': binding, 'read_only': True, 'runtime_status': 'not_queried',
              'execution_success': None, 'approval_status': 'not_evaluated', 'integration_verified': None,
              'baseline_matches': experiment['baseline_matches'], 'baseline_error': experiment['baseline_error'],
              'fence_recorded': experiment['fence_recorded'], 'recorded_gate_report': gate,
              'archive_status': 'no_accepted_archive', 'archive': None, 'artifact': None,
              'screen': None, 'screen_status': 'not_recorded',
              'integration_ticket': None, 'files': files,
              'artifact_limit_bytes': 16_777_216, 'response_limit_bytes': 8_388_608,
              'scope': 'Saved native records only; no live phase, statistical re-evaluation, artifact-wide verification, authorization or integration completion claim'}
    if payload.get('profile_capture_sha256') is not None:
        return {**result, 'archive_status': 'not_evaluated', 'screen_status': 'not_evaluated',
                'scope': 'Read-only rendering of one saved original CPU profile capture',
                'profile_recovery': _recover_profile_capture(project, experiment, payload)}
    if payload.get('retained_archive'):
        retained, selected = _retained_archive(project, experiment, payload)
        result['retained_archive'] = retained
        result['scope'] = ('Saved native records and bounded retained archive verification; '
                           'no live runtime query, statistical re-evaluation, authorization or integration completion claim')
        if payload['artifact'] is not None:
            if retained['status'] != 'verified':
                raise ValueError('Selected retained training artifact is unavailable: ' + retained['reason'])
            return {**result, 'artifact': selected}
    if experiment.get('screen_ref') is not None:
        return _read_screen(project, experiment, payload, result)
    return _read_full(project, experiment, payload, result, read)


def _full_artifact(project, payload, archive, artifacts):
    from ergora.experiments.materials import read_raw

    evidence_sha = archive['evidence_sha256']
    prefix = Path(archive['path']).relative_to(project.root).as_posix() + '/'
    if payload['evidence_sha256'] != evidence_sha:
        raise ValueError('Artifact read requires the exact observed evidence SHA-256')
    item = artifacts.get(payload['artifact'])
    if item is None:
        raise ValueError('Selected artifact is absent from the original evidence index')
    raw = read_raw(project.adapter.safe_file(project.root, prefix + item['path']), 16_777_216)
    if hashlib.sha256(raw).hexdigest() != item['sha256']:
        raise ValueError('Artifact bytes differ from the original evidence digest')
    return _artifact_window(raw, item, payload)


def _read_full(project, experiment, payload, result, read):

    ident, binding, gate = result['experiment_id'], experiment['binding'], experiment['gate_report']
    def document(relative: str) -> dict:
        value = json.loads(read(relative))
        if not isinstance(value, dict):
            raise ValueError('Training evidence record must be a JSON object: ' + relative)
        return value

    if payload.get('screen_result_sha256') is not None:
        raise ValueError('Full archive artifact requires its full evidence SHA-256')
    if gate is None or gate['passed'] is not True:
        if payload['artifact'] is not None:
            raise ValueError('No accepted archive is recorded for the selected artifact')
        return result
    if experiment['recorded_result_state'] != 'SUCCEEDED':
        if payload.get('retained_archive'):
            return result
        raise ValueError('Accepted training evidence has no successful original job result')
    archive, artifacts = _accepted_archive(project, ident, binding, experiment['baseline_id'], gate, read)
    result.update(archive_status='recorded', archive=archive)
    evidence_sha = archive['evidence_sha256']
    if payload['artifact'] is not None:
        result['artifact'] = _full_artifact(project, payload, archive, artifacts)

    result['integration_ticket'] = _integration_ticket(project, ident, binding, evidence_sha, document)
    return result


def main() -> None:
    from ergora.execution.registered import Blocked
    from ergora.experiments.runner_binding import _native_bytes

    try:
        raw = sys.stdin.buffer.read(16 * 1_048_576 + 1)
        if len(raw) > 16 * 1_048_576:
            raise ValueError('capacity_exceeded: complete training reader request')
        payload = decode_record(raw)
        if payload['operation'] not in ('inspect', 'baseline-reference', 'tracking-observe', 'native-poll', 'collect-screen',
                                        'managed-full-result', 'managed-screen-decision', 'managed-gpu-release',
                                        'managed-pending-execution'):
            raise ValueError('Unsupported training evidence operation')
        if payload['operation'] in ('native-poll', 'collect-screen'):
            result = _native_screen_read(payload)
        elif payload['operation'] == 'tracking-observe':
            result = _observe_tracking(payload)
        elif payload['operation'] == 'managed-full-result':
            result = _managed_full_result(payload)
        elif payload['operation'] == 'managed-screen-decision':
            result = _managed_screen_decision(payload)
        elif payload['operation'] == 'managed-gpu-release':
            result = _managed_gpu_release(payload)
        elif payload['operation'] == 'managed-pending-execution':
            result = _managed_pending_execution(payload)
        else:
            result = (
                inspect(payload)
                if payload['operation'] == 'inspect'
                else baseline_reference(payload)
            )
        sys.stdout.write(_native_bytes(result, 'Training evidence response', 8_388_608).decode('utf-8'))
    except (OSError, ValueError, KeyError, TypeError, Blocked) as error:
        raise SystemExit('BLOCKED: ' + str(error)) from error


if __name__ == '__main__':
    main()
