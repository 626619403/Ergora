"""Identity-bound execution records shared with the dependency-isolated native hook."""

import hashlib
import os
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path

import ergora.configuration.installation as native_resources
from ergora._paths import IMPORT_ROOT, PACKAGE_ROOT
from ergora.experiments.comparison import (
    _frozen_cycle_materials,
    _frozen_stage_sources,
    _round_authority,
    _round_candidate_intent,
    encode_round_content,
    read_round_observation,
    round_acceptance,
    round_anchor,
    round_comparison,
    round_content_sha,
    round_pin,
    round_report_binding,
    round_selection,
    round_state,
    trial_failure_fingerprint,
    trial_pin,
    trial_verdict,
    validate_budget_binding,
    validate_cycle_activity_context,
    validate_cycle_activity_request,
    validate_round_acceptance,
    validate_round_content,
    validate_round_observation,
    validate_round_predecessor,
    validate_round_prefix,
    validate_search_stop_projection,
    validate_trial_entry,
    validate_trial_prefix,
    validate_trial_verdict,
)
from ergora.experiments.execution_context import (
    _cycle_authorization,
    _cycle_cpu_contract,
    _cycle_cpu_frame,
    _cycle_snapshot,
    _cycle_snapshot_bytes,
    _round_predecessors,
    cycle_cpu_context,
    cycle_execution_source,
    cycle_operation_remaining,
    cycle_start_source,
    publish_cpu_process_context,
    read_cycle_cpu_context,
    resolve_cycle_snapshot,
    validate_cpu_budget_context,
    validate_cycle_operation,
)
from ergora.experiments.record_fields import (
    _CYCLE_LIMIT,
    _REQUEST_RETENTION_PROTOCOL,
    ARTIFACT_LIMIT,
    BUDGET_TASK_QUEUE,
    CYCLE_ACTIVITY_NAMES,
    CYCLE_CANDIDATE_MODES,
    CYCLE_EXECUTION_MODES,
    CYCLE_MEASUREMENT_MODES,
    CYCLE_MEMO_KEY,
    CYCLE_OBSERVATION_MODES,
    CYCLE_START_MODES,
    CYCLE_STOP_TASK_QUEUE,
    CYCLE_TASK_QUEUE,
    CYCLE_WORK_MODES,
    D_SCOPE,
    FULL_SCOPE,
    FULL_TRACKING_CHECKPOINT,
    GATE_SOURCES,
    LIMIT,
    MEASUREMENT_SOURCES,
    PROTOCOL,
    ROUND_COMMON,
    ROUND_COVERAGE,
    TRIAL_PROTOCOL,
    PhaseFrames,
    _cpu_context_references,
    _cpu_environment,
    _cpu_material_role,
    _cycle_directory,
    _cycle_reference,
    _cycle_wire_bytes,
    _CycleCapacityError,
    _digest,
    _exact,
    _fd,
    _match,
    _process,
    _read_cycle_bytes,
    _request_retention_envelope,
    _trial_reference_path,
    _validate_cycle_snapshot,
    _validate_cycle_supervisor,
    confirm_gpu_guard,
    cpu_contract_roles,
    cycle_activity_names,
    cycle_workflow_type,
    gpu_control_socket,
    managed_attempt,
    managed_operation,
    read_cycle_supervisor,
    read_raw,
    read_trial_reference,
    recv_gpu_control,
    require_not_skipped,
    skip_decision_path,
    sync_directories,
    validate_cpu_contract_authority,
    validate_cycle_root_request,
)
from ergora.experiments.record_store import (
    CycleAdmission,
    ExecutionRecords,
    _capability,
    _current_capability,
    _round_sources,
    _validate_source_payload,
    inspect_main,
    observe_source_manifest,
    owner_active,
    owner_record,
    validate_owner_context,
    validate_sources,
)
from ergora.experiments.trial_records import (
    _analysis_receipt,
    _complete_cycle_operation,
    read_trial_progress,
    remaining_trial_effects,
    validate_cycle_operation_completion,
)
from ergora.runtime import budget_clock, processes
from ergora.storage.assets import decode_record as _decode_record


def source_capability(installation: Path, ready: dict) -> dict:
    from ergora.storage.assets import canonical_sha256 as canonical_sha

    native_resources.validate_installation(installation, training=True)
    descriptor = installation / 'ergora-native-runtime.json'
    raw = read_raw(descriptor, 65_536)
    declared = native_resources.training_descriptor(raw)
    # Bind this exact declaration around the complete current installation check.
    native_resources.validate_installation(installation, training=True)
    if read_raw(descriptor, 65_536) != raw:
        raise ValueError('Native execution descriptor changed during capability birth')
    return {'protocol': PROTOCOL, 'admission_protocol': declared['protocol_id'],
        'descriptor_sha256': hashlib.sha256(raw).hexdigest(),
        'installation': str(installation), 'native_python': str(installation / '.venv/bin/python'),
        'cycle_ready_sha256': canonical_sha(ready), 'gate_sources': {
            name: hashlib.sha256(read_raw(PACKAGE_ROOT / name)).hexdigest()
            for name in GATE_SOURCES}}


def publish(path: Path, value: dict, root: Path) -> None:
    """Synchronize an immutable publication; equal retry never grants a launch."""
    from ergora.storage import file_exchange as adapter

    adapter.safe_file(root, path.relative_to(root).as_posix())
    # Check existing bytes with the nonblocking reader before native equal retry.
    with suppress(FileNotFoundError):
        _match(_decode_record(read_raw(path)), value, 'Existing execution record')
    adapter.publish(path, value)
    sync_directories(path.parent, root)


def record_stopped(context: dict, phase: dict, process: dict) -> dict:
    """Called by S only after original processes.run reaps and emits stopped."""
    intent = context['intent']
    chain = ExecutionRecords(context['project'], intent['experiment_id'], intent['control_home']).load()
    request, launch, attempt, ack = (chain.records[name] for name in ('request', 'launch', 'attempt', 'ack'))
    if ack is None or launch is None or attempt is None:
        return chain.observe()
    if launch['execution_phase_id'] != phase['phase_id']:
        raise ValueError('Reaped phase differs from its original launch')
    _match(attempt['supervisor'], processes.identity(os.getpid()), 'Actual reaping supervisor')
    stopped = {'schema_version': 1, 'kind': 'training-execution-stopped', 'protocol': PROTOCOL,
        'request_sha256': chain.sha(request), 'launch_sha256': chain.sha(launch),
        'attempt_sha256': chain.sha(attempt), 'ack_sha256': chain.sha(ack),
        'supervisor': attempt['supervisor'], 'process': process, 'reaped_at': datetime.now(UTC).isoformat()}
    publish(chain.folder / 'stopped.json', stopped, chain.root)
    return ExecutionRecords(context['project'], intent['experiment_id'], intent['control_home']).load().observe(durable=True)


def admit_cycle_capacity(plan: dict, home: str, project: str, cycle_id: str, plan_bytes: int) -> dict:
    """Reject known impossible bulk before birth; future SDK/operator values stay guarded.

    Empty future clock/process/context values are lower bounds, not sampled facts
    or valid grants. Digests have their exact width; unknown byte counts use their
    minimum width so only definite impossibility is rejected before the clock.
    Exact later requests, frames, SDK metadata and root offers remain authoritative.
    """
    digest = '0' * 64
    snapshot = {'plan_ref': {'bytes': plan_bytes, 'sha256': digest},
        'authorization_ref': {'bytes': 1, 'sha256': digest},
        'budget': {'clock': {}, 'policy': plan['definition']['budget']},
        'candidate_count': len(plan['definition']['candidates'])}
    identity = {'protocol': 'ergora-training-cycle-operation', 'operation_id': '0' * 32,
        'mode': 'submit-controller', 'control_home': home, 'project': project, 'cycle_id': cycle_id,
        'input_sha256': digest, 'authorization_sha256': digest, 'ordinal': None, 'parent': {}}
    request = {'identity': identity, 'snapshot': snapshot, 'bootstrap': {}, 'reason': None}
    workflow_input = {'protocol': 'ergora-training-cycle', 'control_home': home, 'project': project,
        'cycle_id': cycle_id, 'input_sha256': digest, 'authorization_sha256': digest}
    shapes = {'request': request,
        'cold-result': {**identity, 'event': 'result', 'result': {'status': 'inspected', 'snapshot': snapshot}},
        'candidate-request': {**request, 'start_context': {'controller': {}}, 'activity_context': {
            'workflow_input': workflow_input, 'activity_source': {}, 'service_namespace': ''}},
        'activity-result': {'workflow_input': workflow_input, 'inspection': {}, 'operations': []}}
    shapes['confirmation-request'] = {**shapes['candidate-request'], 'start_context': {
        'controller': {}, 'origin_operation_id': '0' * 32, 'intent_sha256': digest, 'root_process': {}}}
    shapes['stop-request'] = {**request, 'identity': {**identity, 'mode': 'stop-writer'}, 'reason': ''}
    record = {'operation_id': '0' * 32, 'mode': 'observe-execution', 'ordinal': 0,
        'operation_stopped': True, 'supervisor_returncode': 0, 'result': {}}
    shapes['stop-activity-result'] = {'workflow_input': workflow_input, 'inspection': {},
        'operations': [{**record, 'ordinal': ordinal, 'mode': mode} for ordinal in range(snapshot['candidate_count'])
            for mode in ('notify-owner', 'observe-execution')]
            + [{**record, 'ordinal': None, 'mode': mode} for mode in ('stop-writer', 'drain')]}
    sizes = {name: len(_cycle_wire_bytes(value)) for name, value in shapes.items()}
    execution = plan['project']['registration']['definition']['execution']
    installation = Path(execution['installation'])
    environment = {'PYTHONPATH': str(IMPORT_ROOT), 'ERGORA_EXECUTION_INSTALLATION': str(installation),
        'AGENTFLOW_CONFIG_DIR': execution['config_directory'], 'AGENTFLOW_STATE_DIR': execution['state_directory']}
    roots = [{'protocol': 'ergora-training-cycle-root', 'origin_operation_id': '0' * 32, 'parent': {}, 'window': {},
        'submission': {'project': plan['project'], 'control_home': home, 'experiment_id': candidate['experiment_id'],
            'timeout': plan['definition']['budget']['control_timeout_seconds'], 'intent_sha256': digest,
            'mode': 'controller-owner'}} for candidate in plan['definition']['candidates']]
    sizes['root-request'] = max(len(_cycle_wire_bytes(root)) for root in roots)
    sizes['root-launch'] = max(len(_cycle_wire_bytes({'request': root, 'environment': environment})) for root in roots)
    if any(size > _CYCLE_LIMIT for size in sizes.values()):
        raise _CycleCapacityError('Known complete controller input cannot fit its 32 KiB request/result/root boundary')
    return sizes




__all__ = [
    'ARTIFACT_LIMIT',
    'BUDGET_TASK_QUEUE',
    'CYCLE_ACTIVITY_NAMES',
    'CYCLE_CANDIDATE_MODES',
    'CYCLE_EXECUTION_MODES',
    'CYCLE_MEASUREMENT_MODES',
    'CYCLE_MEMO_KEY',
    'CYCLE_OBSERVATION_MODES',
    'CYCLE_START_MODES',
    'CYCLE_STOP_TASK_QUEUE',
    'CYCLE_TASK_QUEUE',
    'CYCLE_WORK_MODES',
    'D_SCOPE',
    'FULL_SCOPE',
    'FULL_TRACKING_CHECKPOINT',
    'GATE_SOURCES',
    'IMPORT_ROOT',
    'LIMIT',
    'MEASUREMENT_SOURCES',
    'PACKAGE_ROOT',
    'PROTOCOL',
    'ROUND_COMMON',
    'ROUND_COVERAGE',
    'TRIAL_PROTOCOL',
    '_CYCLE_LIMIT',
    '_REQUEST_RETENTION_PROTOCOL',
    'CycleAdmission',
    'ExecutionRecords',
    'PhaseFrames',
    '_CycleCapacityError',
    '_analysis_receipt',
    '_capability',
    '_complete_cycle_operation',
    '_cpu_context_references',
    '_cpu_environment',
    '_cpu_material_role',
    '_current_capability',
    '_cycle_authorization',
    '_cycle_cpu_contract',
    '_cycle_cpu_frame',
    '_cycle_directory',
    '_cycle_reference',
    '_cycle_snapshot',
    '_cycle_snapshot_bytes',
    '_cycle_wire_bytes',
    '_decode_record',
    '_digest',
    '_exact',
    '_fd',
    '_frozen_cycle_materials',
    '_frozen_stage_sources',
    '_match',
    '_process',
    '_read_cycle_bytes',
    '_request_retention_envelope',
    '_round_authority',
    '_round_candidate_intent',
    '_round_predecessors',
    '_round_sources',
    '_trial_reference_path',
    '_validate_cycle_snapshot',
    '_validate_cycle_supervisor',
    '_validate_source_payload',
    'admit_cycle_capacity',
    'budget_clock',
    'confirm_gpu_guard',
    'cpu_contract_roles',
    'cycle_activity_names',
    'cycle_cpu_context',
    'cycle_execution_source',
    'cycle_operation_remaining',
    'cycle_start_source',
    'cycle_workflow_type',
    'encode_round_content',
    'gpu_control_socket',
    'inspect_main',
    'managed_attempt',
    'managed_operation',
    'native_resources',
    'observe_source_manifest',
    'owner_active',
    'owner_record',
    'processes',
    'publish',
    'publish_cpu_process_context',
    'read_cycle_cpu_context',
    'read_cycle_supervisor',
    'read_raw',
    'read_round_observation',
    'read_trial_progress',
    'read_trial_reference',
    'record_stopped',
    'recv_gpu_control',
    'remaining_trial_effects',
    'require_not_skipped',
    'resolve_cycle_snapshot',
    'round_acceptance',
    'round_anchor',
    'round_comparison',
    'round_content_sha',
    'round_pin',
    'round_report_binding',
    'round_selection',
    'round_state',
    'skip_decision_path',
    'source_capability',
    'sync_directories',
    'trial_failure_fingerprint',
    'trial_pin',
    'trial_verdict',
    'validate_budget_binding',
    'validate_cpu_budget_context',
    'validate_cpu_contract_authority',
    'validate_cycle_activity_context',
    'validate_cycle_activity_request',
    'validate_cycle_operation',
    'validate_cycle_operation_completion',
    'validate_cycle_root_request',
    'validate_owner_context',
    'validate_round_acceptance',
    'validate_round_content',
    'validate_round_observation',
    'validate_round_predecessor',
    'validate_round_prefix',
    'validate_search_stop_projection',
    'validate_sources',
    'validate_trial_entry',
    'validate_trial_prefix',
    'validate_trial_verdict',
]
