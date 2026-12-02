"""Cycle snapshot resolution, operation admission, CPU context, and round predecessors."""

import hashlib
import os
import re
from pathlib import Path

from ergora.runtime import budget_clock, processes
from ergora.storage.assets import decode_record as _decode_record

from .common import (
    _CYCLE_LIMIT,
    ARTIFACT_LIMIT,
    BUDGET_TASK_QUEUE,
    CYCLE_CANDIDATE_MODES,
    CYCLE_EXECUTION_MODES,
    CYCLE_MEASUREMENT_MODES,
    CYCLE_OBSERVATION_MODES,
    CYCLE_START_MODES,
    CYCLE_WORK_MODES,
    LIMIT,
    _canonical_sha,
    _cpu_environment,
    _cycle_directory,
    _cycle_reference,
    _digest,
    _exact,
    _match,
    _process,
    _read_cycle_bytes,
    _validate_cycle_snapshot,
    _validate_cycle_supervisor,
    cycle_activity_names,
    read_cycle_supervisor,
    read_raw,
    read_trial_reference,
    resolve,
    validate_cpu_contract_authority,
)
from .records import ExecutionRecords, _round_sources, owner_record
from .rounds import (
    _round_candidate_intent,
    read_round_observation,
    round_acceptance,
    round_pin,
    round_report_binding,
    round_selection,
    round_state,
    validate_budget_binding,
    validate_cycle_activity_context,
    validate_round_content,
    validate_round_predecessor,
)


def _cycle_authorization(payload: dict) -> dict:
    """Retain the original bounded authorization/stop gate without reading a plan."""
    identity, snapshot = payload['identity'], payload['snapshot']
    raw = resolve('_read_cycle_bytes', _read_cycle_bytes)(_cycle_directory(identity) / 'authorization.json', LIMIT)
    if _cycle_reference(raw) != snapshot['authorization_ref']:
        raise ValueError('Cycle authorization differs from its complete original raw reference')
    authorization = _decode_record(raw)
    if (type(authorization.get('schema_version')) is not int or authorization['schema_version'] != 5
            or authorization.get('kind') != 'training-cycle-authorization'
            or authorization.get('sha256') != identity['authorization_sha256']
            or _canonical_sha({key: value for key, value in authorization.items() if key != 'sha256'})
                != identity['authorization_sha256']
            or any(authorization.get(key) != identity[key] for key in
                   ('control_home', 'project', 'cycle_id', 'input_sha256'))
            or authorization.get('clock') != snapshot['budget']['clock']):
        raise ValueError('Cycle operation differs from its original canonical authorization or clock')
    return authorization


def _cycle_snapshot_bytes(plan: dict, authorization: dict, plan_raw: bytes, authorization_raw: bytes) -> dict:
    if (_decode_record(plan_raw) != plan or _decode_record(authorization_raw) != authorization
            or len(plan_raw) > ARTIFACT_LIMIT or len(authorization_raw) > LIMIT
            or hashlib.sha256(plan_raw).hexdigest() != authorization['input_sha256']
            or plan.get('kind') != 'training-cycle-plan'
            or type(plan.get('schema_version')) is not int or plan['schema_version'] != 2
            or authorization.get('kind') != 'training-cycle-authorization'
            or type(authorization.get('schema_version')) is not int or authorization['schema_version'] != 5
            or authorization['sha256'] != _canonical_sha({key: value for key, value in authorization.items() if key != 'sha256'})
            or plan['control_home'] != authorization['control_home']
            or plan['project']['id'] != authorization['project']
            or plan['project']['revision'] != authorization['project_revision']
            or plan['project']['registration']['definition']['execution'] != authorization['execution']
            or authorization['controller']['protocol'] != 'ergora-training-cycle'
            or plan['definition']['execution_scope'] != authorization['controller']['execution_scope']):
        raise ValueError('Cycle snapshot requires the complete original current plan and authorization')
    count = len(plan['definition']['candidates'])
    if not 1 <= count <= 32:
        raise ValueError('Cycle snapshot requires its complete original ordered selection')
    return {'plan_ref': _cycle_reference(plan_raw), 'authorization_ref': _cycle_reference(authorization_raw),
        'budget': {'clock': authorization['clock'], 'policy': plan['definition']['budget']},
        'candidate_count': count}


def _cycle_snapshot(directory: Path, plan: dict, authorization: dict) -> dict:
    """Declare actual original bytes; decoded objects cannot invent raw references."""
    if directory != _cycle_directory(authorization):
        raise ValueError('Cycle snapshot moved outside its fixed original directory')
    return _cycle_snapshot_bytes(plan, authorization,
        resolve('_read_cycle_bytes', _read_cycle_bytes)(directory / 'cycle.json', ARTIFACT_LIMIT),
        resolve('_read_cycle_bytes', _read_cycle_bytes)(directory / 'authorization.json', LIMIT))


def resolve_cycle_snapshot(payload: dict) -> tuple[dict, dict]:
    """Verify immutable originals at a business/source gate, never in parent polling."""
    identity, snapshot = payload['identity'], payload['snapshot']
    _validate_cycle_snapshot(snapshot, identity)
    authorization = resolve('_cycle_authorization', _cycle_authorization)(payload)
    directory = _cycle_directory(identity)
    plan_raw = resolve('_read_cycle_bytes', _read_cycle_bytes)(directory / 'cycle.json', ARTIFACT_LIMIT)
    if _cycle_reference(plan_raw) != snapshot['plan_ref'] or snapshot['plan_ref']['sha256'] != identity['input_sha256']:
        raise ValueError('Cycle plan differs from its complete original raw reference')
    plan = _decode_record(plan_raw)
    if (plan['control_home'] != identity['control_home'] or plan['project']['id'] != identity['project']
            or plan['project']['revision'] != authorization['project_revision']
            or plan['project']['registration']['definition']['execution'] != authorization['execution']
            or plan.get('kind') != 'training-cycle-plan'
            or type(plan.get('schema_version')) is not int or plan['schema_version'] != 2
            or plan['definition']['execution_scope'] != authorization['controller']['execution_scope']
            or authorization['controller']['protocol'] != 'ergora-training-cycle'
            or snapshot['budget']['policy'] != plan['definition']['budget']
            or type(snapshot['candidate_count']) is not int
            or snapshot['candidate_count'] != len(plan['definition']['candidates'])
            or not 1 <= snapshot['candidate_count'] <= 32
            or (identity['ordinal'] is not None and not 0 <= identity['ordinal'] < snapshot['candidate_count'])):
        raise ValueError('Cycle declaration differs from its original plan, budget or selection')
    return plan, authorization


def validate_cycle_operation(payload: dict) -> None:
    """Bind a bounded operation request without loading application state or SDKs."""
    if not isinstance(payload, dict) or not isinstance(payload.get('identity'), dict):
        raise ValueError('Cycle operation requires its complete identity')
    measurement = payload['identity'].get('mode') in CYCLE_MEASUREMENT_MODES
    input_protocol = 'ergora-training-cycle'
    candidate = payload['identity'].get('mode') in (*CYCLE_CANDIDATE_MODES, *CYCLE_MEASUREMENT_MODES)
    _exact(payload, ('identity', 'snapshot', 'bootstrap', 'reason', *(('start_context',) if candidate else ()), *(('activity_context',) if 'activity_context' in payload else ())), 'Cycle operation')
    identity = payload['identity']
    if 'activity_context' in payload:
        validate_cycle_activity_context(payload['activity_context'], measurement_action=payload['identity']['mode'] if measurement else None)
        original = payload['activity_context']['workflow_input']
        if original['protocol'] != input_protocol:
            raise ValueError('Cycle operation protocol differs from its SDK activity source')
        if any(identity.get(key) != original[key] for key in ('control_home', 'project', 'cycle_id', 'authorization_sha256', *(('input_sha256',) if payload['snapshot'] is not None else ()))):
            raise ValueError('Cycle operation differs from its SDK activity identity')
    if 'activity_context' in payload:
        source = payload['activity_context']['activity_source']
        mode = identity.get('mode')
        names = cycle_activity_names()
        stop_modes = ('stop-writer', 'notify-owner', 'drain', 'observe-execution')
        if (mode in stop_modes and source['activity_type'] != names['stop']) or (mode in CYCLE_START_MODES and source['activity_type'] != names['start']) or (mode == 'reconcile-candidate' and source['activity_type'] not in (names['start'], names['reconcile'])) or (mode == 'request-execution-candidate' and source['activity_type'] != names['request-execution-or-observe']) or (mode == 'observe-candidate' and source['activity_type'] not in (names['request-execution-or-observe'], names['observe-candidate'], *(names['start'], names['reconcile']))) or (mode == 'collect-round' and source['activity_type'] != names['collect-round']) or (mode == 'reconcile-round' and source['activity_type'] not in (names['collect-round'], names['reconcile-round'])) or (mode == 'reconcile-round' and source['activity_type'] == names['collect-round'] and (source['attempt'] == 1)) or (mode in ('inspect', 'prepare-controller', 'submit-controller', 'reconcile-controller')):
            raise ValueError('Cycle operation mode differs from its SDK activity action')
    if identity.get('mode') == 'inspect-controller-activity' and 'activity_context' not in payload:
        raise ValueError('SDK cold inspection requires its actual activity context')
    if identity.get('mode') in (*CYCLE_EXECUTION_MODES, *CYCLE_MEASUREMENT_MODES) and 'activity_context' not in payload:
        raise ValueError('Candidate execution observation requires its actual SDK activity context')
    _exact(identity, ('protocol', 'operation_id', 'mode', 'control_home', 'project', 'cycle_id', 'input_sha256', 'authorization_sha256', 'ordinal', 'parent'), 'Cycle operation identity')
    if identity['protocol'] != 'ergora-training-cycle-operation' or not isinstance(identity['operation_id'], str) or re.fullmatch('[a-f0-9]{32}', identity['operation_id']) is None or (identity['mode'] not in ('inspect', 'inspect-controller-activity', 'prepare-controller', 'submit-controller', 'reconcile-controller', 'stop-writer', 'notify-owner', 'drain', 'observe-execution', *CYCLE_CANDIDATE_MODES, *CYCLE_MEASUREMENT_MODES)):
        raise ValueError('Unsupported cycle operation or observation identity')
    for name, maximum in (('project', 63), ('cycle_id', 79)):
        if not isinstance(identity[name], str) or re.fullmatch('[A-Za-z0-9][A-Za-z0-9_-]{0,' + str(maximum) + '}', identity[name]) is None:
            raise ValueError('Cycle operation requires portable original project and cycle IDs')
    home = identity['control_home']
    if not isinstance(home, str) or not Path(home).is_absolute() or '..' in Path(home).parts:
        raise ValueError('Cycle operation requires its complete absolute control directory')
    _digest(identity['authorization_sha256'])
    _process(identity['parent'])
    ordinal = identity['ordinal']
    if identity['mode'] in ('notify-owner', 'observe-execution', *CYCLE_CANDIDATE_MODES, *CYCLE_MEASUREMENT_MODES):
        if type(ordinal) is not int or not 0 <= ordinal < 32:
            raise ValueError('Cycle target requires its original selected ordinal')
    elif identity['mode'] == 'inspect-controller-activity' and ordinal is not None:
        if type(ordinal) is not int or not 0 <= ordinal < 32:
            raise ValueError('SDK readonly inspection requires its selected logical ordinal')
    elif ordinal is not None:
        raise ValueError('This cycle operation has no selected ordinal')
    if payload['reason'] is not None and (not isinstance(payload['reason'], str) or not payload['reason'].strip()):
        raise ValueError('Cycle stop requires a nonempty reason')
    if identity['mode'] == 'stop-writer' and payload['reason'] is None:
        raise ValueError('Cycle stop writer requires its explicit reason')
    if identity['mode'] in ('inspect', 'inspect-controller-activity'):
        if identity['input_sha256'] is not None or payload['snapshot'] is not None:
            raise ValueError('Cold cycle inspection cannot assume an unverified input or snapshot')
        bootstrap = payload['bootstrap']
        _exact(bootstrap, ('boot_id', 'started_ns', 'deadline_ns'), 'Cycle observation deadline')
        if bootstrap['boot_id'] != identity['parent']['boot_id'] or type(bootstrap['started_ns']) is not int or bootstrap['started_ns'] < 0 or (type(bootstrap['deadline_ns']) is not int) or (bootstrap['deadline_ns'] - bootstrap['started_ns'] < 1000000000):
            raise ValueError('Cold inspection requires its original boot origin and deadline')
        boot, ticks = budget_clock.read_clock()
        if boot != bootstrap['boot_id'] or ticks < bootstrap['started_ns'] or bootstrap['deadline_ns'] > ticks + 10000000000:
            raise ValueError('Readonly inspection exceeds ten remaining seconds or lost its original boot origin')
        return
    _digest(identity['input_sha256'])
    snapshot = payload['snapshot']
    clock, policy = _validate_cycle_snapshot(snapshot, identity)
    if identity['mode'] in CYCLE_WORK_MODES:
        window = payload['bootstrap']
        _exact(window, ('boot_id', 'started_ns', 'deadline_ns'), 'Original cycle operation window')
        if window['boot_id'] != identity['parent']['boot_id'] or window['boot_id'] != clock['boot_id'] or type(window['started_ns']) is not int or (window['started_ns'] < clock['boottime_ns']) or (type(window['deadline_ns']) is not int) or (window['deadline_ns'] - window['started_ns'] > policy['control_timeout_seconds'] * 1000000000) or (window['deadline_ns'] > clock['boottime_ns'] + (policy['wall_seconds'] - policy['cleanup_seconds']) * 1000000000):
            raise ValueError('Ordinary cycle window exceeds its original compute or control allowance')
    if identity['mode'] in ('reconcile-controller', 'reconcile-candidate'):
        window = payload['bootstrap']
        _exact(window, ('boot_id', 'started_ns', 'deadline_ns'), 'Cycle reconciliation deadline')
        if window['boot_id'] != identity['parent']['boot_id'] or type(window['started_ns']) is not int or window['started_ns'] < 0 or (type(window['deadline_ns']) is not int) or (not 1000000000 <= window['deadline_ns'] - window['started_ns'] <= 60000000000):
            raise ValueError('Reconciliation requires one fixed 1 to 60 second observation deadline')
    if identity['mode'] not in (*CYCLE_WORK_MODES, *CYCLE_OBSERVATION_MODES):
        window = payload['bootstrap']
        _exact(window, ('boot_id', 'started_ns', 'deadline_ns'), 'Original SDK stop window')
        if window['boot_id'] != identity['parent']['boot_id'] or window['boot_id'] != clock['boot_id'] or type(window['started_ns']) is not int or (window['started_ns'] < clock['boottime_ns']) or (type(window['deadline_ns']) is not int) or (window['deadline_ns'] > clock['boottime_ns'] + policy['wall_seconds'] * 1000000000):
            raise ValueError('Cycle stop exceeds its original total or lost its original SDK window')
    if candidate:
        context = payload['start_context']
        fields = {'prepare-candidate': ('controller',), 'reconcile-candidate': ('controller',), 'request-execution-candidate': ('controller',), 'observe-candidate': ('controller',), 'collect-round': ('controller',), 'reconcile-round': ('controller',), 'confirm-candidate': ('controller', 'origin_operation_id', 'intent_sha256', 'root_process'), 'dispatch-candidate': ('controller', 'origin_operation_id', 'intent_sha256', 'owner')}
        _exact(context, fields[identity['mode']], 'Original candidate start context')
        resolve('validate_budget_binding', validate_budget_binding)({'cycle_id': identity['cycle_id'], 'authorization_sha256': identity['authorization_sha256'], 'task_queue': BUDGET_TASK_QUEUE, 'controller': context['controller']})
        if context['controller']['ordinal'] != ordinal or context['controller']['protocol'] != input_protocol:
            raise ValueError('Candidate start differs from its original controller ordinal')
        if identity['mode'] in ('confirm-candidate', 'dispatch-candidate'):
            if not isinstance(context['origin_operation_id'], str) or re.fullmatch('[a-f0-9]{32}', context['origin_operation_id']) is None:
                raise ValueError('Candidate start requires its original prepare operation')
            _digest(context['intent_sha256'])
            if identity['mode'] == 'confirm-candidate':
                _process(context['root_process'])
            else:
                resolve('owner_record', owner_record)(context['owner'])


def cycle_operation_remaining(payload: dict) -> float:
    """Consume one fixed window, original compute or original stop total, never renew."""
    mode = payload['identity']['mode']
    bounded_stop = payload['identity']['protocol'] == 'ergora-training-cycle-operation'
    window = float('inf')
    if mode in (*CYCLE_OBSERVATION_MODES, *CYCLE_WORK_MODES) or bounded_stop:
        bootstrap = payload['bootstrap']
        boot, ticks = budget_clock.read_clock()
        if boot != bootstrap['boot_id'] or ticks < bootstrap['started_ns']:
            raise ValueError('Cycle operation lost its original boot clock')
        window = (bootstrap['deadline_ns'] - ticks) / 1_000_000_000
        if mode in CYCLE_OBSERVATION_MODES:
            return window
    snapshot = payload['snapshot']
    if mode in CYCLE_WORK_MODES:
        return min(window, budget_clock.remaining(snapshot['budget']['clock'],
            snapshot['budget']['policy']['wall_seconds'], snapshot['budget']['policy']['cleanup_seconds']))
    return min(window, budget_clock.remaining(snapshot['budget']['clock'], snapshot['budget']['policy']['wall_seconds']))


def cycle_start_source(payload: dict) -> dict:
    """Read the original prepare request; later phases cannot replace its window."""
    resolve('validate_cycle_operation', validate_cycle_operation)(payload)
    identity = payload['identity']
    if identity['mode'] not in CYCLE_START_MODES:
        raise ValueError('Candidate observation does not grant a start window')
    context = payload['start_context']
    origin = identity['operation_id'] if identity['mode'] == 'prepare-candidate' else context['origin_operation_id']
    source = _decode_record(resolve('read_raw', read_raw)(Path(identity['control_home']) / 'operations/training-cycles' / origin / 'request.json', 32_768))
    resolve('validate_cycle_operation', validate_cycle_operation)(source)
    if source['identity']['mode'] != 'prepare-candidate' or source['identity']['operation_id'] != origin:
        raise ValueError('Candidate start has no matching original prepare request')
    _match({key: value for key, value in identity.items() if key not in ('mode', 'operation_id')},
           {key: value for key, value in source['identity'].items() if key not in ('mode', 'operation_id')},
           'Original candidate operation identity')
    if payload.get('activity_context') != source.get('activity_context'):
        raise ValueError('Original candidate activity context differs from its prepare source')
    for name in ('snapshot', 'bootstrap'):
        _match(payload[name], source[name], 'Original candidate ' + name)
    _match(context['controller'], source['start_context']['controller'], 'Original candidate controller')
    return source


def cycle_execution_source(payload: dict, intent: dict) -> None:
    """Bind Execution's last request gate to this H's immutable SDK operation."""
    resolve('validate_cycle_operation', validate_cycle_operation)(payload)
    identity = payload['identity']
    if (identity['mode'] != 'request-execution-candidate'
            or payload['activity_context']['activity_source']['attempt'] != 1):
        raise ValueError('Only the first authenticated execution request activity may publish a request')
    source = _decode_record(resolve('read_raw', read_raw)(Path(identity['control_home']) / 'operations/training-cycles'
                             / identity['operation_id'] / 'request.json', 32_768))
    _match(payload, source, 'Complete execution operation source')
    plan, _ = resolve('resolve_cycle_snapshot', resolve_cycle_snapshot)(source)
    binding = intent['budget']
    if (any(identity[key] != value for key, value in {
            'control_home': intent['control_home'], 'project': intent['project'],
            'cycle_id': binding['cycle_id'], 'authorization_sha256': binding['authorization_sha256']}.items())
            or payload['start_context']['controller'] != binding.get('controller')
            or any(payload['activity_context']['activity_source'][key] != binding['controller'][target]
                   for key, target in (('workflow_id', 'workflow_id'), ('workflow_run_id', 'run_id')))
            or plan['definition']['candidates'][identity['ordinal']]['experiment_id'] != intent['experiment_id']
            or payload['activity_context']['workflow_input']['input_sha256'] != identity['input_sha256']
            or processes.identity(identity['parent']['pid']) != identity['parent']):
        raise ValueError('Execution request lost its original controller, candidate or live parent source')


def _cycle_cpu_contract(payload):
    """Select C from the exact original cycle bytes, without app/native imports."""
    from ergora.training.materials import cpu_contract, validate_cpu_execution_contract

    identity = payload['identity']
    ordinal = identity['ordinal']
    if (identity['mode'] not in ('prepare-candidate', 'request-execution-candidate')
            or ordinal is None or identity['input_sha256'] is None):
        return None
    plan, authorization = resolve('resolve_cycle_snapshot', resolve_cycle_snapshot)(payload)
    admitted = plan['admissions'][ordinal]['observation']['experiment']
    contract = cpu_contract(admitted['manifest'])
    if contract is not None:
        validate_cpu_execution_contract(contract, runner=admitted['current_runner'])
        resolve('validate_cpu_contract_authority', validate_cpu_contract_authority)(plan, authorization, admitted['experiment_id'])
    return contract


def publish_cpu_process_context(contract, role, binding, path, root):
    """Publish one actual owner's original frame using the shared material ABI."""
    from ergora.training.materials import cpu_context_observation, observation_bytes, publish_material

    if not path.exists():
        raw = observation_bytes(cpu_context_observation(contract, role, binding), ARTIFACT_LIMIT)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        publish_material(path, raw, root)
    raw = resolve('read_raw', read_raw)(path, ARTIFACT_LIMIT)
    return {'path': str(path), 'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw)}


def validate_cpu_budget_context(context, *, expected_budget=None, require_complete=False, reader=None):
    """Check saved parent→budget observations independently of normal effect consent."""
    from ergora.training.materials import cpu_contract, validate_cpu_context_observation

    reader = resolve('read_trial_reference', read_trial_reference) if reader is None else reader
    intent = context['intent']
    contract = cpu_contract(intent['observation']['experiment']['manifest'])
    material = context.get('cpu_context')
    if contract is None:
        if material is not None:
            raise ValueError('CPU budget material lacks its original typed contract')
        return None
    if material is None:
        raise ValueError('Typed CPU budget lacks its original owned process observations')
    if require_complete and expected_budget is None:
        raise ValueError('unsupported: CPU budget matching lacks its original normal owner identity')
    _exact(material, ('parent', 'budget', 'cycle'), 'Original CPU budget context')
    binding = {'intent_sha256': _canonical_sha(intent), 'authorization_sha256': context['authorization']['sha256']}
    parent, budget = (reader(material[role]) for role in ('parent', 'budget'))
    parent_identity = {name: parent['subject'][name] for name in ('pid', 'start_ticks', 'boot_id')}
    expected_parent = parent_identity
    controller = intent['budget'].get('controller')
    if material['cycle'] is not None:
        cycle = reader(material['cycle'])
        operation = cycle['operation']
        if (controller is None or operation['mode'] != 'prepare-candidate'
                or operation['ordinal'] != controller['ordinal']
                or operation['authorization_sha256'] != context['authorization']['sha256']
                or any(operation[key] != intent[key] for key in ('control_home', 'project'))
                or operation['cycle_id'] != intent['budget']['cycle_id']):
            raise ValueError('CPU budget context differs from its original controller birth/ordinal')
        request = reader(cycle['request_ref'])
        plan, _ = resolve('resolve_cycle_snapshot', resolve_cycle_snapshot)(request)
        if plan['definition']['candidates'][operation['ordinal']]['experiment_id'] != intent['experiment_id']:
            raise ValueError('CPU budget context differs from its original selected experiment')
        expected_parent = cycle['subjects']['parent']
    elif controller is not None:
        raise ValueError('Typed controller CPU budget lacks its original P/S/H admission')
    parent_stable = validate_cpu_context_observation(parent, contract=contract, role='parent', binding=binding,
        expected_subject=expected_parent, require_complete=require_complete)
    budget_stable = validate_cpu_context_observation(budget, contract=contract, role='budget', binding=binding,
        expected_subject=expected_budget, require_complete=require_complete)
    if budget['subject']['parent_pid'] != parent_identity['pid']:
        raise ValueError('CPU budget subject differs from its original actual spawn parent')
    if require_complete and parent_stable != budget_stable:
        raise ValueError('CPU placement changed between actual spawn thread and budget root')
    if material['cycle'] is not None:
        stable = resolve('read_cycle_cpu_context', read_cycle_cpu_context)(material['cycle'], contract=contract,
            require_complete=require_complete, reader=reader)
        if require_complete and stable != budget_stable:
            raise ValueError('CPU budget placement changed from its original P/S/H admission')
    return budget_stable


def _cycle_cpu_frame(payload, role, *, capture=False):
    """Read/publish one original role's bounded frame in its operation namespace."""
    from ergora.training.materials import cpu_context_observation, observation_bytes, publish_material

    identity = payload['identity']
    contract = resolve('_cycle_cpu_contract', _cycle_cpu_contract)(payload)
    if contract is None:
        return None
    path = Path(identity['control_home']) / 'operations/training-cycles' / identity['operation_id'] / ('cpu-' + role + '.json')
    if capture and not path.exists():
        if resolve('cycle_operation_remaining', cycle_operation_remaining)(payload) <= 0:
            raise ValueError('Original operation allowance ended before CPU context observation')
        frame = cpu_context_observation(contract, role, {'operation': identity})
        raw = observation_bytes(frame, ARTIFACT_LIMIT)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        publish_material(path, raw, Path(identity['control_home']) / 'operations/training-cycles')
        if resolve('cycle_operation_remaining', cycle_operation_remaining)(payload) <= 0:
            raise ValueError('Original operation allowance ended during CPU context publication')
    raw = resolve('read_raw', read_raw)(path, ARTIFACT_LIMIT)
    return {'path': str(path), 'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw)}


def cycle_cpu_context(payload, *, capture=False):
    """Bind original P/S/H frames; later readers never observe their own subject."""
    from ergora.training.materials import observation_bytes, publish_material

    contract = resolve('_cycle_cpu_contract', _cycle_cpu_contract)(payload)
    if contract is None:
        return None
    identity = payload['identity']
    root = Path(identity['control_home']) / 'operations/training-cycles' / identity['operation_id']
    path = root / 'cpu-context.json'
    if capture and not path.exists():
        supervisor = resolve('read_cycle_supervisor', read_cycle_supervisor)(payload, live=True)
        declared = supervisor.get('cpu_contexts')
        if declared is None:
            raise ValueError('Typed CPU helper lacks its original parent/supervisor observations')
        helper = _cycle_cpu_frame(payload, 'helper', capture=True)
        request_raw = resolve('read_raw', read_raw)(root / 'request.json', _CYCLE_LIMIT)
        supervisor_raw = resolve('read_raw', read_raw)(root / 'supervisor.json', ARTIFACT_LIMIT)
        value = {'schema_version': 1, 'kind': 'training-cycle-cpu-context', 'operation': identity,
            'contract_sha256': contract['sha256'],
            'request_ref': {'path': str(root / 'request.json'), 'sha256': hashlib.sha256(request_raw).hexdigest(), 'bytes': len(request_raw)},
            'supervisor_ref': {'path': str(root / 'supervisor.json'), 'sha256': hashlib.sha256(supervisor_raw).hexdigest(), 'bytes': len(supervisor_raw)},
            'environment': _cpu_environment(),
            'subjects': {'parent': identity['parent'], 'supervisor': supervisor['supervisor'],
                         'helper': processes.identity(os.getpid())},
            'frames': {**declared, 'helper': helper}}
        raw = observation_bytes(value, ARTIFACT_LIMIT)
        publish_material(path, raw, Path(identity['control_home']) / 'operations/training-cycles')
    raw = resolve('read_raw', read_raw)(path, ARTIFACT_LIMIT)
    reference = {'path': str(path), 'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw)}
    resolve('read_cycle_cpu_context', read_cycle_cpu_context)(reference, payload=payload, require_complete=False)
    return reference


def read_cycle_cpu_context(reference, *, payload=None, contract=None, require_complete=True, reader=None):
    """Validate saved role subjects, ownership edges and independent stable facts."""
    from ergora.training.materials import validate_cpu_context_observation

    reader = resolve('read_trial_reference', read_trial_reference) if reader is None else reader
    value = reader(reference)
    _exact(value, ('schema_version', 'kind', 'operation', 'contract_sha256', 'request_ref', 'supervisor_ref', 'environment', 'subjects', 'frames'),
        'Original CPU operation context')
    identity = value['operation']
    root = Path(identity['control_home']) / 'operations/training-cycles' / identity['operation_id']
    if reference['path'] != str(root / 'cpu-context.json'):
        raise ValueError('CPU context moved outside its original operation namespace')
    if (value['request_ref']['path'] != str(root / 'request.json')
            or value['supervisor_ref']['path'] != str(root / 'supervisor.json')):
        raise ValueError('CPU request/supervisor references moved outside their original owner')
    original = reader(value['request_ref'])
    if (value['schema_version'] != 1 or value['kind'] != 'training-cycle-cpu-context'
            or original['identity'] != identity
            or (payload is not None and original != payload)):
        raise ValueError('CPU context differs from its original operation request')
    original_contract = resolve('_cycle_cpu_contract', _cycle_cpu_contract)(original)
    if contract is not None and original_contract != contract:
        raise ValueError('CPU context changed its original selected contract')
    contract = original_contract
    if contract is None or contract['sha256'] != value['contract_sha256']:
        raise ValueError('CPU context differs from its original admitted contract')
    supervisor = _validate_cycle_supervisor(reader(value['supervisor_ref']), original, value['request_ref']['sha256'])
    _exact(value['subjects'], ('parent', 'supervisor', 'helper'), 'CPU role subjects')
    _exact(value['frames'], ('parent', 'supervisor', 'helper'), 'CPU role frame references')
    if (value['subjects']['parent'] != identity['parent'] or value['subjects']['supervisor'] != supervisor['supervisor']
            or {name: value['frames'][name] for name in ('parent', 'supervisor')} != supervisor.get('cpu_contexts')):
        raise ValueError('CPU role subjects differ from the original process owners')
    stable = []
    for role in ('parent', 'supervisor', 'helper'):
        frame_ref = value['frames'][role]
        if frame_ref['path'] != str(root / ('cpu-' + role + '.json')):
            raise ValueError('CPU role frame moved outside its original owner')
        frame = reader(frame_ref)
        normalized = validate_cpu_context_observation(frame, contract=contract, role=role,
            binding={'operation': identity}, expected_subject=value['subjects'][role], require_complete=require_complete)
        if role != 'parent' and frame['subject']['parent_pid'] != value['subjects']['parent' if role == 'supervisor' else 'supervisor']['pid']:
            raise ValueError('CPU context lacks its actual original P/S/H parent edge')
        stable.append(normalized)
    if require_complete and (stable[0] != stable[1] or stable[1] != stable[2]):
        raise ValueError('CPU placement changed across the original P/S/H handoff')
    return stable[-1]


def _round_predecessors(plan, admission, ready, controller, active):
    """Read every pinned original in a selected predecessor chain."""
    authorization, project, sha = admission.authorization, plan['project'], admission._sha
    ordinal = controller['ordinal']
    predecessor, extension, result, namespace = controller['predecessor'], None, [], None
    for index in range(ordinal - 1, -1, -1):
        active()
        validate_round_predecessor(predecessor, index + 1)
        pin, acceptance = predecessor['prefix'], predecessor['acceptance']
        directory = admission.folder / 'rounds' / str(index)
        if pin['directory'] != str(directory) or {path.name for path in directory.iterdir()} != {'rounds.json'}:
            raise ValueError('Previous round prefix differs from its fixed original directory')
        raw = resolve('read_raw', read_raw)(directory / 'rounds.json', ARTIFACT_LIMIT)
        saved = {'directory': str(directory), 'sha256': hashlib.sha256(raw).hexdigest(), 'report': _decode_record(raw)}
        if round_pin(saved, raw) != pin:
            raise ValueError('Previous round pin differs from its complete raw original index')
        validate_round_content(saved['report'])
        if extension is not None:
            round_report_binding(extension, plan, index + 1, saved)
        value = read_round_observation(acceptance['observation'], home=Path(authorization['control_home']),
                                       operation_id=acceptance['source_operation_id'])
        ident = plan['definition']['candidates'][index]['experiment_id']
        chain = resolve('ExecutionRecords', ExecutionRecords)(project, ident, authorization['control_home']).load()
        original = chain.intent
        resolve('_round_candidate_intent', _round_candidate_intent)(original, plan, admission, index)
        _round_sources(authorization, ready, chain.owner)
        assert chain.owner is not None and original is not None and chain.records['request'] is not None
        if (chain.owner['intent_sha256'] != sha(original)
                or chain.owner['authorization_sha256'] != authorization['sha256']):
            raise ValueError('Previous round owner differs from its original intent or authorization')
        source_path = Path(authorization['control_home']) / 'operations/training-cycles' / acceptance['source_operation_id']
        source = _decode_record(resolve('read_raw', read_raw)(source_path / 'request.json', 32_768))
        resolve('validate_cycle_operation', validate_cycle_operation)(source)
        reply = _decode_record(resolve('read_raw', read_raw)(source_path / 'helper/stdout.txt', 32_768))
        selection = round_selection(plan, authorization)
        _, original_authorization = resolve('resolve_cycle_snapshot', resolve_cycle_snapshot)(source)
        expected_snapshot = _cycle_snapshot(admission.directory, plan, authorization)
        measurement = {'measurement_state': 'accepted', 'index_state': 'durable', 'continuation_ready': True,
                       'prefix': pin, 'acceptance': acceptance}
        expected_reply = {'status': 'observed', 'facts': {
            **value['facts'], 'selection': selection, 'measurement': measurement}}
        _match(reply, expected_reply, 'Complete original accepted helper projection')
        if (value['identity'] != source['identity'] or value['identity']['ordinal'] != index
                or value['activity_context'] != source['activity_context'] or source['snapshot'] != expected_snapshot
                or original_authorization != authorization
                or value['prefix'] != pin or value['selection'] != selection
                or value['predecessor'] != original['budget']['controller']['predecessor']
                or source['start_context']['controller'] != original['budget']['controller']
                or any(source['activity_context']['activity_source'][key] != original['budget']['controller'][target]
                       for key, target in (('workflow_id', 'workflow_id'), ('workflow_run_id', 'run_id')))
                or value['activity_context']['workflow_input'] != admission.controller_intent()['workflow_input']
                or round_acceptance(value, acceptance['observation'], original) != acceptance):
            raise ValueError('Previous acceptance differs from its complete original source operation or candidate')
        current_namespace = value['activity_context']['service_namespace']
        if namespace is not None and current_namespace != namespace:
            raise ValueError('Previous round observations changed the original service namespace')
        namespace = current_namespace
        observed = chain.observe(durable=True)
        if (any(observed[key] != value['execution'][key] for key in ('owner', 'records', 'record_sha256', 'raw_sha256'))
                or observed['durable_stop_confirmed'] is not True or observed['executor_stop_confirmed'] is not True):
            raise ValueError('Previous accepted execution complete original inventory changed')
        evidence = value['evidence']
        if not isinstance(evidence['files'], dict):
            raise ValueError('Previous evidence requires its complete original file mapping')
        for name, expected in evidence['files'].items():
            prefix, relative = name.split('/', 1)
            root = chain.root if prefix == 'state' else chain.config if prefix == 'config' else None
            if root is None or Path(relative).is_absolute() or '..' in Path(relative).parts:
                raise ValueError('Previous evidence file is outside its frozen native roots')
            _digest(expected)
            if hashlib.sha256(resolve('read_raw', read_raw)(chain.adapter.safe_file(root, relative))).hexdigest() != expected:
                raise ValueError('Previous evidence original raw file changed: ' + name)
        submitted = saved['report']['rounds'][-1]['native']['submission']
        if (submitted['intent_sha256'] != sha(original)
                or submitted['workflow_id'] != chain.records['request']['workflow_id']
                or submitted['run_id'] != chain.records['request']['run_id']
                or round_state({'status': 'observed', 'submission': submitted, **value}, evidence,
                               saved['report']['rounds'][-1], original) != 'accepted'):
            raise ValueError('Previous original observation does not authenticate all four accepted facts')
        result.append((saved, value, original, observed))
        extension, predecessor = saved, original['budget']['controller']['predecessor']
        active()
    if extension is not None:
        round_report_binding(extension, plan, 0, None)
    validate_round_predecessor(predecessor, 0)
    return result
