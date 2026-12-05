"""Shared constants, safe I/O primitives, wire framing, and facade binding for execution protocol."""

import hashlib
import json
import os
import re
import stat
import sys
import uuid
from pathlib import Path
from typing import Any

from ergora.experiments.contracts import exact_record_fields, match_record
from ergora.runtime import budget_clock, processes
from ergora.storage.assets import decode_record as _decode_record

_exact = exact_record_fields
_match = match_record


def _canonical_sha(value) -> str:
    # This boundary also runs in the dependency-isolated native interpreter.
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(',', ':'), allow_nan=False).encode('utf-8')).hexdigest()


_CYCLE_LIMIT = 32_768
_REQUEST_RETENTION_PROTOCOL = 'ergora-training-cycle-request-retention'

# PROTOCOL and GATE_SOURCES stay top-level literals because observe_source_manifest
# parses saved protocol source via ast.literal_eval; MEASUREMENT_SOURCES derives from it.
PROTOCOL = 'ergora-training-execution'
GATE_SOURCES = (
    '__init__.py',
    '_paths.py',
    'agents/__init__.py',
    'agents/backend_adapters/__init__.py',
    'agents/backend_adapters/antigravity.py',
    'agents/backend_adapters/base.py',
    'agents/backend_adapters/claude.py',
    'agents/backend_adapters/codex.py',
    'agents/backend_adapters/command.py',
    'agents/backend_adapters/deepseek.py',
    'agents/backend_adapters/headless.py',
    'agents/backend_adapters/miniswe.py',
    'agents/backends.py',
    'agents/candidate_checks.py',
    'agents/check_operations.py',
    'agents/invocation.py',
    'agents/mcp.py',
    'agents/review_requests.py',
    'agents/runs.py',
    'configuration/__init__.py',
    'configuration/bindings.py',
    'configuration/catalog.py',
    'configuration/document_yaml.py',
    'configuration/installation.py',
    'configuration/projects.py',
    'configuration/registration_files.py',
    'configuration/registrations.py',
    'configuration/role_contracts.py',
    'configuration/validation.py',
    'data/components.json',
    'data/large-change-agents.json',
    'data/repository-governance-agents.json',
    'data/schemas/agent-definition.json',
    'data/schemas/candidate-review-context.json',
    'data/schemas/composition-input.json',
    'data/schemas/composition-manifest.json',
    'data/schemas/document-correction-proposal.json',
    'data/schemas/evaluation-manifest.json',
    'data/schemas/evaluation-result.json',
    'data/schemas/issue-observation.json',
    'data/schemas/project-registration.json',
    'data/schemas/retrospective-memory-proposal.json',
    'data/schemas/retrospective-proposal.json',
    'data/schemas/retrospective-workflow-proposal.json',
    'data/schemas/state-backup.json',
    'data/schemas/task-definition.json',
    'data/schemas/task-handoff.json',
    'data/schemas/task-mcp-scope.json',
    'data/schemas/training-cycle.json',
    'data/schemas/training-rounds.json',
    'data/schemas/training-search.json',
    'data/schemas/workflow-definition.json',
    'data/training-agents.json',
    'data/training/compare_runs.py',
    'data/training/installation.json',
    'definitions/__init__.py',
    'definitions/agents.py',
    'definitions/bundles.py',
    'definitions/graph_contracts.py',
    'definitions/skills.py',
    'definitions/workflows.py',
    'development/__init__.py',
    'development/dags.py',
    'development/review/__init__.py',
    'development/review/packets.py',
    'development/review/sources.py',
    'evidence/__init__.py',
    'evidence/agent_sources.py',
    'evidence/handoff.py',
    'evidence/mcp_cleanup.py',
    'evidence/original_jobs.py',
    'execution/__init__.py',
    'execution/fixed_check_jobs.py',
    'execution/fixed_checks.py',
    'execution/registered.py',
    'execution/sandbox.py',
    'execution/verification.py',
    'experiments/__init__.py',
    'experiments/activity_grants.py',
    'experiments/archive.py',
    'experiments/baseline.py',
    'experiments/baseline_evidence.py',
    'experiments/budget.py',
    'experiments/cancellation.py',
    'experiments/comparison.py',
    'experiments/configuration.py',
    'experiments/consent.py',
    'experiments/contracts.py',
    'experiments/cprofile.py',
    'experiments/evidence.py',
    'experiments/execution.py',
    'experiments/execution_context.py',
    'experiments/execution_records.py',
    'experiments/inventory.py',
    'experiments/job_executor.py',
    'experiments/materials.py',
    'experiments/measurement.py',
    'experiments/mlflow.py',
    'experiments/operation_owner.py',
    'experiments/perfctl.py',
    'experiments/preparation.py',
    'experiments/process_monitor.py',
    'experiments/profile_evidence.py',
    'experiments/record_fields.py',
    'experiments/record_store.py',
    'experiments/registered_process.py',
    'experiments/retention.py',
    'experiments/round_index.py',
    'experiments/runner.py',
    'experiments/runner_binding.py',
    'experiments/screen.py',
    'experiments/screen_evidence.py',
    'experiments/search_space.py',
    'experiments/selection_dispatch.py',
    'experiments/service.py',
    'experiments/setup.py',
    'experiments/status.py',
    'experiments/submission.py',
    'experiments/temporal/__init__.py',
    'experiments/temporal/activities.py',
    'experiments/temporal/adapter.py',
    'experiments/temporal/client.py',
    'experiments/temporal/connection.py',
    'experiments/temporal/models.py',
    'experiments/temporal/selection_worker.py',
    'experiments/temporal/selection_workflow.py',
    'experiments/temporal/workflow.py',
    'experiments/trial_records.py',
    'experiments/trials.py',
    'experiments/worker.py',
    'graph/__init__.py',
    'graph/acceptance_contracts.py',
    'graph/acceptance_projection.py',
    'graph/decision_receipts.py',
    'graph/frozen_plan.py',
    'graph/loop.py',
    'graph/receipt_fields.py',
    'graph/receipts.py',
    'graph/signed_notice.py',
    'graph/wake_evidence.py',
    'identity.py',
    'improvement/__init__.py',
    'improvement/document_corrections.py',
    'improvement/kernel.py',
    'improvement/memory.py',
    'improvement/retrospectives.py',
    'interfaces/__init__.py',
    'interfaces/experiment_worker.py',
    'issues/__init__.py',
    'issues/backends.py',
    'issues/identity.py',
    'issues/snapshots.py',
    'runtime/__init__.py',
    'runtime/budget_clock.py',
    'runtime/commands.py',
    'runtime/dispatch_journal.py',
    'runtime/fixed_checks.py',
    'runtime/github_actions_notice.py',
    'runtime/processes.py',
    'runtime/windows_job.py',
    'storage/__init__.py',
    'storage/assets.py',
    'storage/candidate_exports.py',
    'storage/file_exchange.py',
    'storage/git.py',
    'storage/state.py',
    'storage/urls.py',
)
MEASUREMENT_SOURCES = (*GATE_SOURCES, 'experiments/release.py')
FULL_TRACKING_CHECKPOINT = 'training-full-tracking-checkpoint'
BUDGET_TASK_QUEUE = 'ergora-training-budget'
CYCLE_MEMO_KEY = 'ergora.training_cycle_sha256'
CYCLE_MEASUREMENT_MODES = ('collect-round', 'reconcile-round')
CYCLE_START_MODES = ('prepare-candidate', 'confirm-candidate', 'dispatch-candidate')
CYCLE_EXECUTION_MODES = ('request-execution-candidate', 'observe-candidate')
CYCLE_CANDIDATE_MODES = (*CYCLE_START_MODES, 'reconcile-candidate', *CYCLE_EXECUTION_MODES)
CYCLE_WORK_MODES = ('prepare-controller', 'submit-controller', *CYCLE_START_MODES, *CYCLE_EXECUTION_MODES, *CYCLE_MEASUREMENT_MODES)
CYCLE_OBSERVATION_MODES = ('inspect', 'inspect-controller-activity', 'reconcile-controller', 'reconcile-candidate')
LIMIT = 1_048_576
ARTIFACT_LIMIT = 10_000_000
TRIAL_PROTOCOL = 'ergora-training-trial'
D_SCOPE = 'bounded-screen-profile-skip'
FULL_SCOPE = 'ordered-selected-native-once'
ROUND_COVERAGE = {'records': 'saved-observations', 'artifacts': 'index-only', 'runtime_status': 'not_queried',
                  'authorization_status': 'not_evaluated', 'origin_authenticated': False,
                  'execution_success': None, 'promotion_approved': False}
ROUND_COMMON = ('baseline_id', 'baseline_commit', 'base_config_sha256', 'workload_fingerprint',
           'dataset_manifest_sha256', 'initial_checkpoint_sha256', 'environment_fingerprint',
           'validation_contract_sha256', 'comparison_tool_sha256', 'checks_required',
           'quality_required', 'performance_policy', 'baseline_reference')
CYCLE_ACTIVITY_NAMES = {action: 'ergora.training_cycle.' + action for action in (
    'start', 'reconcile', 'request-execution-or-observe', 'observe-candidate',
    'collect-round', 'reconcile-round', 'stop')}
CYCLE_TASK_QUEUE = 'ergora-training-cycle'
CYCLE_STOP_TASK_QUEUE = 'ergora-training-cycle-stop'


class _CycleCapacityError(ValueError):
    pass


def _read_cycle_bytes(path: Path, limit: int) -> bytes:
    from ergora.storage.assets import is_link

    for selected in (path, *path.parents):
        if is_link(selected):
            raise ValueError('Training cycle records cannot use symlinks or reparse points')
    descriptor = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0))
    with os.fdopen(descriptor, 'rb') as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError('Training cycle records require ordinary files')
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise _CycleCapacityError(f'Complete training cycle record exceeds {limit} bytes; nothing was truncated')
    return raw


def _cpu_environment():
    import platform

    if sys.platform != 'linux':
        raise ValueError('unsupported: known failure reuse has no current CPU platform identity reader')
    system = os.uname()
    try:
        libc = os.confstr('CS_GNU_LIBC_VERSION')
    except (ValueError, OSError) as error:
        raise ValueError('unsupported: current CPU C-library identity is unavailable') from error
    if not libc or not libc.startswith('glibc '):
        raise ValueError('unsupported: current CPU C-library identity is unavailable')
    return {'device': 'CPU', 'python': sys.version, 'implementation': platform.python_implementation(),
        'platform': platform._platform(system.sysname, system.release, system.machine, 'with', libc.replace(' ', '', 1)),  # pyright: ignore[reportAttributeAccessIssue]
        'ranks': [0], 'layout': 'single-process', 'dependencies': 'Python standard library'}


def _validate_cycle_supervisor(record, payload, request_sha256):
    """Validate the same original S record from live storage or archived bytes."""
    identity = payload['identity']
    _exact(record, ('schema_version', 'kind', 'identity', 'request_sha256', 'supervisor',
        *(('cpu_contexts',) if 'cpu_contexts' in record else ())), 'Original cycle supervisor')
    _process(record['supervisor'])
    if (type(record['schema_version']) is not int or record['schema_version'] != 1 or record['kind'] != 'training-cycle-supervisor' or
            record['identity'] != identity or record['request_sha256'] != request_sha256 or
            record['supervisor']['boot_id'] != identity['parent']['boot_id']):
        raise ValueError('Cycle helper lost its original complete direct supervisor identity')
    return record


def read_cycle_supervisor(payload, *, live=False):
    """Bind H to the actual original S, separately from its outer SDK parent."""
    identity = payload['identity']
    output = Path(identity['control_home']) / 'operations/training-cycles' / identity['operation_id']
    raw = read_raw(output / 'request.json', 32_768)
    if _decode_record(raw) != payload:
        raise ValueError('Cycle helper differs from its original retained supervisor request')
    record = _decode_record(read_raw(output / 'supervisor.json'))
    record = _validate_cycle_supervisor(record, payload, hashlib.sha256(raw).hexdigest())
    if live and (os.getppid() != record['supervisor']['pid'] or
            processes.identity(record['supervisor']['pid']) != record['supervisor']):
        raise ValueError('Original direct cycle supervisor ended; no new helper effect is admitted')
    return record


def cycle_workflow_type(protocol: str) -> str:
    if protocol != 'ergora-training-cycle':
        raise ValueError('Historical controller runtime is unavailable for current execution')
    return 'TrainingCycleWorkflow'


def _cpu_material_role(material, *, role, ordinal, manifest, manifest_sha256, runner):
    """Bind a role to complete original C/A/confirmation bytes, without live reads."""
    from ergora.experiments.materials import (
        cpu_contract,
        validate_cpu_preparation_admission,
        validate_preparation_intent,
    )

    contract = cpu_contract(manifest)
    if contract is None:
        if material is not None:
            raise ValueError('CPU admission material is present without its original manifest contract')
        return None
    if material is None:
        raise ValueError('Typed CPU selection lacks its complete original preparation admission')
    _exact(material, ('contract', 'contract_sha256', 'preview_sha256', 'intent_sha256',
        'intent_ref', 'admission_ref', 'intent_utf8', 'admission_utf8'), 'Original CPU preparation material')
    intent_raw, admission_raw = (material[name].encode('utf-8') for name in ('intent_utf8', 'admission_utf8'))
    for raw, key in ((intent_raw, 'intent_ref'), (admission_raw, 'admission_ref')):
        reference = material[key]
        _exact(reference, ('path', 'sha256', 'bytes'), 'Original CPU preparation raw reference')
        if not isinstance(reference['path'], str) or not reference['path']:
            raise ValueError('CPU preparation raw reference lacks its original location')
        if len(raw) != reference['bytes'] or hashlib.sha256(raw).hexdigest() != reference['sha256']:
            raise ValueError('CPU original preparation raw material differs from its recorded reference')
    intent, admission = _decode_record(intent_raw), _decode_record(admission_raw)
    preparation = validate_preparation_intent(intent)
    if (material['preview_sha256'] != preparation['preview_sha256']
            or material['intent_sha256'] != preparation['intent_sha256']):
        raise ValueError('CPU material changed its confirmed preview or saved intent identity')
    raw_manifest = preparation['body']['files']['training/manifests/' + manifest['experiment_id'] + '.json'].encode('utf-8')
    checked = validate_cpu_preparation_admission(admission, intent, raw_manifest, runner)
    if (checked != contract or material['contract'] != contract or material['contract_sha256'] != contract['sha256']
            or _decode_record(raw_manifest) != manifest or hashlib.sha256(raw_manifest).hexdigest() != manifest_sha256):
        raise ValueError('CPU preparation material changed its exact original manifest/source/contract')
    return {'role': role, 'ordinal': ordinal, 'experiment_id': manifest['experiment_id'],
        'manifest_sha256': manifest_sha256, 'contract_sha256': contract['sha256'],
        'admission_sha256': hashlib.sha256(admission_raw).hexdigest(),
        'intent_sha256': preparation['intent_sha256'], 'confirmed_preview_sha256': preparation['preview_sha256']}


def cpu_contract_roles(plan):
    """Derive immutable role bindings; prepared full and baseline grant no D effect."""
    from ergora.experiments.materials import validate_preparation_intent

    roles = []
    bounded = plan['definition'].get('execution_scope', FULL_SCOPE) == D_SCOPE
    pairs = plan['stage_admissions'] if bounded else [{'selected': item} for item in plan['admissions']]
    for ordinal, pair in enumerate(pairs):
        _exact(pair, ('screen', 'full') if bounded else ('selected',), 'Original CPU stage role collection')
        for role, selected in sorted(pair.items()):
            item = selected['observation']['experiment']
            material = item.get('cpu_contract_preparation')
            binding = _cpu_material_role(material, role=role, ordinal=ordinal, manifest=item['manifest'],
                manifest_sha256=selected['manifest_sha256'], runner=item['current_runner'])
            if binding is not None:
                binding['operations'] = (['screen', 'profile', 'skip'] if role == 'screen' else
                                         [] if role == 'full' else [item['manifest']['execution']['operation']])
                roles.append(binding)
    baseline = plan.get('cpu_contract_baseline')
    if baseline is not None:
        intent = validate_preparation_intent(_decode_record(baseline['intent_utf8'].encode('utf-8')))
        body = intent['body']
        ident = body['request']['experiment']['experiment_id']
        raw_manifest = body['files']['training/manifests/' + ident + '.json'].encode('utf-8')
        manifest = _decode_record(raw_manifest)
        role = _cpu_material_role(baseline, role='baseline-reference', ordinal=-1, manifest=manifest,
            manifest_sha256=hashlib.sha256(raw_manifest).hexdigest(), runner=body['sources']['runner']['document'])
        selector = plan['admissions'][0]['observation']['experiment']['manifest']['baseline_reference']
        if role is None or selector['experiment_id'] != ident:
            raise ValueError('CPU baseline role differs from the original frozen reference')
        role['operations'] = []
        roles.insert(0, role)
    return roles


def validate_cpu_contract_authority(plan, authorization, experiment_id):
    """Consume exact role bindings while preserving normal effect/clock checks."""
    from ergora.experiments.materials import cpu_contract

    roles = cpu_contract_roles(plan)
    admitted = authorization.get('cpu_contracts')
    if roles:
        if admitted is None or admitted['roles'] != roles:
            raise ValueError('CPU role collection differs from the original birth admission')
    elif admitted is not None:
        raise ValueError('CPU authority is present without its original admitted material')
    selected = next((item for item in plan['admissions'] if item['experiment_id'] == experiment_id), None)
    if selected is None:
        raise ValueError('CPU operation is outside the original selected execution roles')
    contract = cpu_contract(selected['observation']['experiment']['manifest'])
    if contract is not None:
        role = next((item for item in roles if item['experiment_id'] == experiment_id), None)
        if role is None or not role['operations'] or role['contract_sha256'] != contract['sha256']:
            raise ValueError('Prepared CPU material does not authorize this selected operation')
    return contract


def skip_decision_path(execution: dict, experiment_id: str) -> Path:
    """The original submission owner is the sole publisher of this veto."""
    if (not isinstance(experiment_id, str) or
            re.fullmatch('[A-Za-z0-9][A-Za-z0-9_-]{0,79}', experiment_id) is None):
        raise ValueError('Skip decision requires its complete original experiment ID')
    root = Path(execution['state_directory'])
    if not root.is_absolute() or '..' in root.parts:
        raise ValueError('Skip decision requires the original absolute native state directory')
    return root / 'ergora/training-submissions' / (experiment_id + '.skip.json')


def _trial_reference_path(ref):
    """Validate saved reference fields without dereferencing their original location."""
    _exact(ref, ('path', 'sha256', 'bytes'), 'Trial raw reference')
    _digest(ref['sha256'])
    if not isinstance(ref['path'], str):
        raise ValueError('Trial reference requires its original absolute path')
    path = Path(ref['path'])
    if (not path.is_absolute() or '..' in path.parts or type(ref['bytes']) is not int
            or not 0 < ref['bytes'] <= ARTIFACT_LIMIT):
        raise ValueError('Trial reference requires an absolute original path and complete length')
    return path


def _cpu_context_references(value):
    _exact(value, ('parent', 'budget', 'cycle'), 'Original CPU budget references')
    for role in ('parent', 'budget', 'cycle'):
        if role != 'cycle' or value[role] is not None:
            _trial_reference_path(value[role])


def read_trial_reference(ref: dict) -> dict:
    """Read complete immutable JSON bytes without State, SDK, or runtime dispatch."""
    path = _trial_reference_path(ref)
    raw = read_raw(path, ARTIFACT_LIMIT)
    if len(raw) != ref['bytes'] or hashlib.sha256(raw).hexdigest() != ref['sha256']:
        raise ValueError('Trial original raw bytes changed')
    return _decode_record(raw)


def require_not_skipped(execution, experiment_id):
    # Presence is an irreversible veto even when its contents are damaged. A
    # launcher must never turn a corrupt or unresolved decision into absence.
    path = skip_decision_path(execution, experiment_id)
    for parent in (path.parent, *path.parent.parents):
        try:
            meta = parent.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(meta.st_mode) or not stat.S_ISDIR(meta.st_mode) or (
                os.name == 'nt' and getattr(meta, 'st_file_attributes', 0) & 0x400):
            raise ValueError('Skip decision namespace is damaged or unresolved')
    try:
        path.lstat()
    except FileNotFoundError:
        return
    raise ValueError('Known failure skip decision is visible; no new effect is admitted')


def _digest(value):
    if not isinstance(value, str) or re.fullmatch('[a-f0-9]{64}', value) is None:
        raise ValueError('Execution record requires a complete SHA256')


def _process(value):
    _exact(value, ('pid', 'start_ticks', 'boot_id'), 'Process identity')
    if (type(value['pid']) is not int or value['pid'] < 1
            or not isinstance(value['start_ticks'], str) or re.fullmatch('[0-9]+', value['start_ticks']) is None
            or not isinstance(value['boot_id'], str) or re.fullmatch('[a-f0-9-]{36}', value['boot_id']) is None):
        raise ValueError('Execution process identity is invalid')


def _fd(path):
    # O_NONBLOCK is necessary before fstat: opening a FIFO must not wait for a writer.
    for parent in (path, *path.parents):
        try:
            details = parent.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(details.st_mode) or getattr(details, 'st_file_attributes', 0) & 0x400:
            raise ValueError('Execution records cannot use symlinks or reparse points')
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_BINARY', 0)
    descriptor = os.open(path, flags)
    if not stat.S_ISREG(os.fstat(descriptor).st_mode):
        os.close(descriptor)
        raise ValueError('Execution records require ordinary files')
    return descriptor


def read_raw(path: Path, limit: int = LIMIT) -> bytes:
    with os.fdopen(_fd(path), 'rb') as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError('Complete execution record exceeds its read capacity')
    return raw


class PhaseFrames:
    """Read the ordered stopped/result response for one identity-bound helper."""

    def __init__(self, identity: dict, output: Path, result_limit: int):
        self.identity, self.output, self.result_limit = identity, output, result_limit
        self.frames, self.buffer, self.problem = [], bytearray(), None

    def receive(self, raw: bytes) -> None:
        if self.problem is not None:
            return
        self.buffer.extend(raw)
        while b'\n' in self.buffer:
            line, _, rest = self.buffer.partition(b'\n')
            self.buffer = bytearray(rest)
            event = 'stopped' if not self.frames else 'result'
            limit = 65_536 if event == 'stopped' else self.result_limit
            try:
                if len(self.frames) == 2 or len(line) > limit:
                    raise ValueError('Unexpected or oversized training phase frame')
                frame = _decode_record(bytes(line))
                field = 'process' if event == 'stopped' else 'result'
                if (set(frame) != {*self.identity, 'event', field}
                        or any(frame.get(key) != value for key, value in self.identity.items())
                        or frame['event'] != event or not isinstance(frame[field], dict)):
                    raise ValueError('Training phase response differs from its complete original identity or order')
                if event == 'stopped':
                    process = frame[field]
                    if (set(process) != {'status', 'returncode', 'output'}
                            or process['status'] not in ('succeeded', 'failed', 'cancelled', 'timed_out')
                            or (process['returncode'] is not None and type(process['returncode']) is not int)
                            or process['output'] != str(self.output / 'helper')):
                        raise ValueError('Training phase stopped frame has no complete process observation')
                self.frames.append(frame)
            except ValueError as error:
                self.problem = str(error)
                return
        limit = 65_536 if not self.frames else self.result_limit
        if len(self.buffer) > limit:
            self.problem = 'Incomplete training phase frame exceeds its complete response capacity'


def cycle_activity_names() -> dict:
    return CYCLE_ACTIVITY_NAMES


def validate_cycle_root_request(value: dict) -> None:
    """Check the bounded root envelope without reading business files in its caller."""
    _exact(value, ('protocol', 'origin_operation_id', 'parent', 'window', 'submission'), 'Controller root request')
    if (value['protocol'] != 'ergora-training-cycle-root'
            or not isinstance(value['origin_operation_id'], str)
            or re.fullmatch('[a-f0-9]{32}', value['origin_operation_id']) is None):
        raise ValueError('Controller root requires its one original prepare identity')
    _process(value['parent'])
    _exact(value['window'], ('boot_id', 'started_ns', 'deadline_ns'), 'Original root window')
    submission = value['submission']
    _exact(submission, ('project', 'control_home', 'experiment_id', 'timeout', 'intent_sha256', 'mode'),
           'Controller root submission')
    if (submission['mode'] != 'controller-owner' or not isinstance(submission['project'], dict)
            or type(submission['timeout']) is not int or not 1 <= submission['timeout'] <= 60):
        raise ValueError('Controller root requires its complete original submission')
    _digest(submission['intent_sha256'])


def sync_directories(directory: Path, root: Path) -> None:
    for selected in (directory, *directory.parents):
        descriptor = os.open(selected, os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_NOFOLLOW', 0))
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        if selected == root:
            return
    raise ValueError('Execution publication escaped its registered root')


def managed_operation(intent):
    return intent['observation']['experiment']['manifest'].get('execution', {}).get('operation')


def managed_attempt(request, launch, supervisor, executor, sha):
    return {'schema_version': 1, 'kind': 'training-execution-attempt', 'protocol': PROTOCOL,
            'launch_sha256': sha(launch), 'request_sha256': sha(request), 'owner_sha256': request['owner_sha256'],
            'run_id': request['run_id'], 'job_id': request['job_id'], 'native_request_sha256': request['native_request_sha256'],
            'supervisor': supervisor, 'executor': executor}


def gpu_control_socket(phase_id):
    if not isinstance(phase_id, str) or re.fullmatch('[a-f0-9]{32}', phase_id) is None:
        raise ValueError('Invalid original GPU execution phase')
    return '\0ergora-training-gpu-' + phase_id


def recv_gpu_control(channel):
    """Read one bounded packet with its kernel-authenticated process credentials."""
    import socket
    import struct

    size = struct.calcsize('3i')
    raw, credentials, flags, address = channel.recvmsg(1024, socket.CMSG_SPACE(size))
    if flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC):
        raise ValueError('Truncated GPU control packet')
    try:
        pid, uid, _ = next(struct.unpack('3i', data) for level, kind, data in credentials
                           if level == socket.SOL_SOCKET and kind == socket.SCM_CREDENTIALS)
    except (StopIteration, struct.error) as error:
        raise ValueError('GPU control packet has no valid kernel credentials') from error
    return raw, pid, uid, address


def confirm_gpu_guard(binding, supervisor, remaining, stop_requested):
    """Obtain the exact phase owner's ACK before submitting a resource request."""
    import socket
    import time

    phase_id = binding['execution_phase_id']
    address = gpu_control_socket(phase_id)
    message = {'phase_id': phase_id, 'guard': binding['guard_identity'],
               **{name: binding[name] for name in ('attempt_sha256', 'request_sha256', 'lease_id')}}
    raw = json.dumps(message, ensure_ascii=False, allow_nan=False).encode()
    deadline = time.monotonic() + min(1.0, remaining())
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as channel:
        channel.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
        channel.bind(address + '-' + uuid.uuid4().hex)
        window = deadline - time.monotonic()
        if stop_requested() or window <= 0:
            raise TimeoutError('Original GPU guard acknowledgment allowance ended')
        channel.settimeout(window)
        channel.sendto(raw, address)
        while not stop_requested():
            window = min(remaining(), deadline - time.monotonic())
            if window <= 0:
                break
            channel.settimeout(min(.05, window))
            try:
                observed, pid, uid, _ = recv_gpu_control(channel)
            except (TimeoutError, ValueError):
                continue
            if (observed == b'ACK' + raw and uid == os.getuid() and pid == supervisor['pid']
                    and processes.identity(pid) == supervisor and remaining() > 0
                    and time.monotonic() < deadline and not stop_requested()):
                return
    raise TimeoutError('Original GPU supervisor acknowledgment was not received')


def _request_retention_envelope(payload: dict, size: int) -> dict:
    # These are original supervision inputs, never a replacement authorization.
    policy = payload['snapshot']['budget']['policy']
    clock = payload['snapshot']['budget']['clock']
    window = payload['bootstrap']
    return {'protocol': _REQUEST_RETENTION_PROTOCOL, 'identity': payload['identity'], 'bytes': size,
        'bootstrap': window, 'budget': {'clock': {key: clock[key] for key in budget_clock.FIELDS},
            'policy': {key: policy[key] for key in ('wall_seconds', 'cleanup_seconds')}},
        'deadline_ns': min(window['deadline_ns'], clock['boottime_ns']
            + (policy['wall_seconds'] - policy['cleanup_seconds']) * 1_000_000_000)}


def _validate_cycle_snapshot(snapshot: Any, identity: dict) -> tuple[dict, dict]:
    _exact(snapshot, ('plan_ref', 'authorization_ref', 'budget', 'candidate_count'), 'Original cycle snapshot')
    for name, limit in (('plan_ref', ARTIFACT_LIMIT), ('authorization_ref', LIMIT)):
        reference = snapshot[name]
        _exact(reference, ('bytes', 'sha256'), 'Original cycle raw reference')
        if type(reference['bytes']) is not int or not 0 < reference['bytes'] <= limit:
            raise ValueError('Cycle operation has an invalid original raw record size')
        _digest(reference['sha256'])
    if snapshot['plan_ref']['sha256'] != identity['input_sha256']:
        raise ValueError('Cycle operation differs from its original raw plan identity')
    _exact(snapshot['budget'], ('clock', 'policy'), 'Original cycle budget')
    clock, policy = snapshot['budget']['clock'], snapshot['budget']['policy']
    _exact(policy, ('wall_seconds', 'cleanup_seconds', 'control_timeout_seconds'), 'Original cycle policy')
    if type(policy['wall_seconds']) is not int or type(policy['cleanup_seconds']) is not int or (not 1 <= policy['cleanup_seconds'] < policy['wall_seconds']) or (type(policy['control_timeout_seconds']) is not int) or (not 1 <= policy['control_timeout_seconds'] <= 60):
        raise ValueError('Cycle operation has an invalid original budget policy')
    _exact(clock, budget_clock.FIELDS, 'Original cycle clock')
    budget_clock.validate(clock, policy['wall_seconds'])
    count = snapshot['candidate_count']
    if type(count) is not int or not 1 <= count <= 32 or (identity['ordinal'] is not None and (type(identity['ordinal']) is not int or not 0 <= identity['ordinal'] < count)):
        raise ValueError('Cycle operation has no complete ordered candidate index')
    return clock, policy


def _cycle_directory(identity: dict) -> Path:
    home = identity['control_home']
    if not isinstance(home, str) or not Path(home).is_absolute() or '..' in Path(home).parts:
        raise ValueError('Cycle references require their original absolute control directory')
    for name, maximum in (('project', 63), ('cycle_id', 79)):
        if (not isinstance(identity[name], str)
                or re.fullmatch('[A-Za-z0-9][A-Za-z0-9_-]{0,' + str(maximum) + '}', identity[name]) is None):
            raise ValueError('Cycle references require their original portable project and cycle IDs')
    return Path(home) / 'training-cycles' / identity['project'] / identity['cycle_id']


def _cycle_reference(raw: bytes) -> dict:
    return {'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}


def _cycle_wire_bytes(value: dict) -> bytes:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')
