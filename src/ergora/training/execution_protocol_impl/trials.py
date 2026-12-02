"""Cycle operation completion, trial analysis receipts, and search progress readers."""

import hashlib
import json
import math
import os
import re
import stat
from pathlib import Path

from ergora.runtime import budget_clock, processes
from ergora.storage.assets import decode_record as _decode_record

from .common import (
    ARTIFACT_LIMIT,
    D_SCOPE,
    LIMIT,
    _canonical_sha,
    _exact,
    _fd,
    _match,
    _process,
    read_cycle_supervisor,
    read_raw,
    read_trial_reference,
    resolve,
    skip_decision_path,
    sync_directories,
)
from .records import CycleAdmission
from .rounds import (
    _frozen_cycle_materials,
    trial_pin,
    trial_verdict,
    validate_budget_binding,
    validate_trial_entry,
    validate_trial_prefix,
    validate_trial_verdict,
)
from .snapshots import resolve_cycle_snapshot, validate_cycle_operation


def validate_cycle_operation_completion(operation_id, authorization, *, receipt_ref=None):
    if not isinstance(operation_id, str) or re.fullmatch('[a-f0-9]{32}', operation_id) is None:
        raise ValueError('Original S completion requires its complete operation ID')
    output = Path(authorization['control_home']) / 'operations/training-cycles' / operation_id
    raw = resolve('read_raw', read_raw)(output / 'completion.json', ARTIFACT_LIMIT)
    proof = _decode_record(raw)
    _exact(proof, ('schema_version', 'kind', 'identity', 'request_sha256', 'helper_stdout', 'process',
        'cleanup', 'prefix', 'analyses', 'owner', 'boot_id', 'observed_complete_ns', 'supervisor'), 'Original S completion')
    request_raw = resolve('read_raw', read_raw)(output / 'request.json', 32_768)
    source = _decode_record(request_raw)
    resolve('validate_cycle_operation', validate_cycle_operation)(source)
    cleanup = resolve('read_trial_reference', read_trial_reference)(proof['cleanup'])
    supervisor = resolve('read_cycle_supervisor', read_cycle_supervisor)(source)
    if (resolve('read_trial_reference', read_trial_reference)(proof['supervisor']) != supervisor or supervisor['supervisor'] != proof['owner'] or
            proof['supervisor']['path'] != str(output / 'supervisor.json')):
        raise ValueError('Original S completion changed its direct-supervisor resource identity')
    helper_raw = resolve('read_raw', read_raw)(output / 'helper/stdout.txt', 32_768)
    helper = _decode_record(helper_raw)
    measurement = helper.get('facts', {}).get('measurement', {})
    _, original_authorization = resolve('resolve_cycle_snapshot', resolve_cycle_snapshot)(source)
    window, policy, clock = source['bootstrap'], source['snapshot']['budget']['policy'], authorization['clock']
    if (type(proof['schema_version']) is not int or proof['schema_version'] != 1 or proof['kind'] != 'training-cycle-operation-completion'
            or original_authorization != authorization or source['identity'] != proof['identity']
            or proof['identity']['operation_id'] != operation_id or proof['request_sha256'] != hashlib.sha256(request_raw).hexdigest()
            or proof['helper_stdout'] != {'path': str(output / 'helper/stdout.txt'), 'bytes': len(helper_raw),
                'sha256': hashlib.sha256(helper_raw).hexdigest()}
            or Path(proof['cleanup']['path']) != output / 'helper/process-cleanup.json'
            or cleanup['owner'] != proof['owner'] or cleanup['model_waited'] is not True
            or cleanup['remaining_children'] != [] or cleanup['returncode'] != 0
            or proof['process'] != {'status': 'succeeded', 'returncode': 0, 'output': str(output / 'helper')}
            or proof['boot_id'] != clock['boot_id'] or type(proof['observed_complete_ns']) is not int
            or not window['started_ns'] <= proof['observed_complete_ns'] < window['deadline_ns']
            or proof['observed_complete_ns'] >= clock['boottime_ns'] + (policy['wall_seconds'] - policy['cleanup_seconds']) * 1_000_000_000
            or helper.get('status') != 'observed' or measurement.get('measurement_state') != 'trial_completed'
            or measurement.get('continuation_ready') is not True or proof['prefix'] != measurement.get('prefix')
            or (receipt_ref is not None and receipt_ref not in proof['analyses'])):
        raise ValueError('Original S completion lacks its actual in-budget typed child and cleanup facts')
    _process(proof['owner'])
    _process(cleanup['model'])
    if (cleanup.get('kind') != 'supervised-process-cleanup' or cleanup['owner']['boot_id'] != proof['boot_id'] or
            any(item.get('process') is None or item['wait_pid'] != item['process']['pid'] or
                type(item['wait_status']) is not int for item in cleanup['descendants'])):
        raise ValueError('Original S actual H/descendant identity or wait proof is incomplete')
    report = resolve('read_trial_reference', read_trial_reference)({key: proof['prefix'][key] for key in ('path', 'sha256', 'bytes')})
    entry = report['trials'][-1]
    if measurement.get('trial') != trial_verdict(entry):
        raise ValueError('Original S completion changed the original typed trial verdict')
    expected_links = [report['baseline_analysis']['analysis']]
    if entry['kind'] == 'executed':
        expected_links.append(entry['diagnostics']['analysis'])
    if proof['analyses'] != expected_links:
        raise ValueError('Original S completion omitted or changed a fixed analyst opportunity')
    for analysis_ref in proof['analyses']:
        opportunity = Path(analysis_ref['path']).parent.parent
        intent = _decode_record(resolve('read_raw', read_raw)(opportunity / 'intent.json', ARTIFACT_LIMIT))
        authority = intent['authority']
        if authority['operation']['identity']['operation_id'] == operation_id:
            attempt = _decode_record(resolve('read_raw', read_raw)(opportunity / 'attempt.json', ARTIFACT_LIMIT))
            confirmation = _decode_record(resolve('read_raw', read_raw)(opportunity / 'confirmation/record.json', ARTIFACT_LIMIT))
            if (attempt['owner'] != cleanup['model'] or confirmation['confirmed_ns'] > proof['observed_complete_ns']):
                raise ValueError('Original S reaped a different analyst H or confirmed it before its phase result')
    # Durable recovery confirms the exact existing raw proof, never replaces it.
    descriptor = resolve('_fd', _fd)(output / 'completion.json')
    try:
        before = os.fstat(descriptor)
        os.fsync(descriptor)
        sync_directories(output, Path(authorization['control_home']) / 'operations/training-cycles')
        after = (output / 'completion.json').stat(follow_symlinks=False)
        if (before.st_dev, before.st_ino) != (after.st_dev, after.st_ino) or resolve('read_raw', read_raw)(output / 'completion.json', ARTIFACT_LIMIT) != raw:
            raise ValueError('Original S completion changed during same-inode durability confirmation')
    finally:
        os.close(descriptor)
    return proof


def _analysis_receipt(ref, plan, authorization, ordinal, phase, packet_sha256, *, provisional_operation_id=None):
    wrapped = resolve('read_trial_reference', read_trial_reference)(ref)
    _exact(wrapped, ('receipt', 'receipt_sha256', 'role'), 'Original analyst owner record')
    receipt = wrapped.get('receipt')
    if not isinstance(receipt, dict):
        raise ValueError('Trial analysis has no original durable owner receipt')
    _exact(receipt, ('schema_version', 'kind', 'slot', 'run_id', 'intent_sha256', 'attempt_sha256',
        'outcome', 'result_sha256', 'cleanup'), 'Original provisional analyst receipt')
    leaf = next(item for item in plan['analyst']['composition']['instances'] if item['path'] == plan['analyst']['instance'])
    if (type(receipt['schema_version']) is not int or receipt['schema_version'] != 1 or
            receipt['kind'] != 'training-cycle-analysis-receipt' or wrapped['role'] != leaf['role']):
        raise ValueError('Original analyst receipt changed its actual frozen role or protocol')
    expected = {'authorization_sha256': authorization['sha256'], 'ordinal': ordinal, 'phase': phase,
        'packet_sha256': packet_sha256, 'definition_digest': plan['analyst']['definition_digest'],
        'binding': plan['analyst']['binding']}
    _match(receipt['slot'], expected, 'Fixed original analyst opportunity')
    if receipt.get('outcome') != 'provisional' or receipt['run_id'] != _canonical_sha(expected)[:32]:
        raise ValueError('Trial analysis result or actual process/MCP cleanup is unconfirmed')
    if wrapped.get('receipt_sha256') != _canonical_sha(receipt):
        raise ValueError('Analyst receipt canonical identity changed')
    storage = Path(authorization['control_home']) / 'runs'
    key = {'authorization_sha256': authorization['sha256'], 'ordinal': ordinal, 'phase': phase}
    folder = storage / ('.cycle-analysis-' + _canonical_sha(key))
    if Path(ref['path']) != folder / 'final/record.json':
        raise ValueError('Analyst receipt moved outside its original opportunity')
    try:
        (folder / 'interrupted').lstat()
    except FileNotFoundError:
        pass
    else:
        raise ValueError('Original analyst opportunity has an irreversible interrupted veto')
    intent = _decode_record(resolve('read_raw', read_raw)(folder / 'intent.json', ARTIFACT_LIMIT))
    attempt = _decode_record(resolve('read_raw', read_raw)(folder / 'attempt.json', ARTIFACT_LIMIT))
    authority = intent['authority']
    preparation = resolve('read_trial_reference', read_trial_reference)(authority['preparation'])
    confirmation = _decode_record(resolve('read_raw', read_raw)(folder / 'confirmation/record.json', ARTIFACT_LIMIT))
    _exact(confirmation, ('schema_version', 'kind', 'run_id', 'receipt_sha256', 'intent_sha256', 'attempt_sha256',
        'operation_sha256', 'owner', 'boot_id', 'confirmed_ns', 'remaining_seconds'), 'Original analyst confirmation')
    if (confirmation['schema_version'] != 1 or confirmation['kind'] != 'training-cycle-analysis-confirmation' or
            confirmation['run_id'] != receipt['run_id'] or confirmation['receipt_sha256'] != wrapped['receipt_sha256'] or
            confirmation['intent_sha256'] != receipt['intent_sha256'] or confirmation['attempt_sha256'] != receipt['attempt_sha256'] or
            confirmation['operation_sha256'] != _canonical_sha(authority['operation']) or confirmation['owner'] != attempt['owner'] or
            confirmation['boot_id'] != attempt['boot_id'] or confirmation['boot_id'] != preparation['boot_id'] or
            type(confirmation['confirmed_ns']) is not int or confirmation['confirmed_ns'] < attempt['started_ns'] or
            confirmation['confirmed_ns'] < preparation['started_ns'] or
            confirmation['confirmed_ns'] - preparation['started_ns'] >= authority['maximum_seconds'] * 1_000_000_000 or
            confirmation['confirmed_ns'] >= authority['operation']['bootstrap']['deadline_ns'] or
            type(confirmation['remaining_seconds']) not in (int, float) or not math.isfinite(confirmation['remaining_seconds']) or
            confirmation['remaining_seconds'] <= 0):
        raise ValueError('Analyst completion lacks its original post-durability budget/cleanup confirmation')
    if (_canonical_sha(intent) != receipt['intent_sha256'] or
            _canonical_sha(attempt) != receipt['attempt_sha256'] or
            attempt['intent_sha256'] != receipt['intent_sha256'] or authority['slot'] != expected or
            intent['project'] != authorization['project'] or intent['run_id'] != receipt['run_id']):
        raise ValueError('Analyst receipt lost its complete original durable attempt')
    from ergora.storage.assets import inventory_tree
    source = storage / (receipt['run_id'] + '.input')
    if inventory_tree(source, max_directories=1000, max_depth=48)[0] != authority['input_digest']:
        raise ValueError('Analyst complete original input tree changed')
    request = _decode_record(resolve('read_raw', read_raw)(source / 'request.json', ARTIFACT_LIMIT))
    if (_decode_record(resolve('read_raw', read_raw)(source / 'composition.json', ARTIFACT_LIMIT)) != plan['analyst']['composition'] or
            request['instance'] != plan['analyst']['instance'] or request['preview_sha256'] != authority['composition_preview_sha256'] or
            request['prompt_sha256'] != authority['prompt_sha256'] or request['task_sha256'] != packet_sha256 or
            hashlib.sha256(resolve('read_raw', read_raw)(source / 'task.txt', ARTIFACT_LIMIT)).hexdigest() != packet_sha256 or
            resolve('read_raw', read_raw)(source / 'prompt.txt', ARTIFACT_LIMIT) != resolve('read_raw', read_raw)(storage / (receipt['run_id'] + '.protocol') / 'prompt.txt', ARTIFACT_LIMIT)):
        raise ValueError('Analyst original packet, prompt or complete definition chain changed')
    if hashlib.sha256(resolve('read_raw', read_raw)(storage / receipt['run_id'] / 'result.json', ARTIFACT_LIMIT)).hexdigest() != receipt['result_sha256']:
        raise ValueError('Analyst original result changed')
    model = receipt['cleanup']['model']
    raw_cleanup = resolve('read_raw', read_raw)(storage / receipt['run_id'] / 'process-cleanup.json', ARTIFACT_LIMIT)
    cleanup = _decode_record(raw_cleanup)
    if (model['state'] != 'reaped' or model['sha256'] != hashlib.sha256(raw_cleanup).hexdigest()
            or cleanup != model['observation'] or cleanup['owner'] != attempt['owner']
            or cleanup['model_waited'] is not True or cleanup['remaining_children'] != [] or cleanup['returncode'] != 0
            or any(item['process'] is None or item['wait_pid'] != item['process']['pid']
                or type(item['wait_status']) is not int for item in cleanup['descendants'])):
        raise ValueError('Analyst original model tree has no actual complete wait/reap proof')
    mcp = receipt['cleanup']['MCP']
    if authority['mode'] == 'text-only':
        if mcp != {'state': 'not_requested'}:
            raise ValueError('Text-only analysis has unexpected MCP effects')
    else:
        scope_raw = resolve('read_raw', read_raw)(storage / (receipt['run_id'] + '.scope.json'), ARTIFACT_LIMIT)
        scope_sha = hashlib.sha256(scope_raw).hexdigest()
        if mcp['state'] != 'closed' or mcp['scope_sha256'] != scope_sha:
            raise ValueError('Analyst original MCP scope changed')
        for phase_name in ('preflight', 'native'):
            raw_audit = resolve('read_raw', read_raw)(storage / (receipt['run_id'] + '.mcp-' + phase_name + '.jsonl'), LIMIT)
            events = [_decode_record(line) for line in raw_audit.splitlines()]
            starts = [event for event in events if event.get('event') == 'started']
            if (len(starts) != 1 or not events or events[-1].get('event') != 'closed' or
                    any(event.get('scope_sha256') != scope_sha or event.get('pid') != starts[0]['pid'] for event in events)):
                raise ValueError('Analyst MCP original lifecycle is incomplete')
            expected_mcp = {'state': 'closed', 'process': starts[0]['identity'], 'audit_sha256': hashlib.sha256(raw_audit).hexdigest()}
            _match(mcp[phase_name], expected_mcp, 'Analyst actual MCP lifecycle')
            try:
                current_mcp = processes.identity(expected_mcp['process']['pid'])
            except (OSError, ValueError):
                current_mcp = None
            if current_mcp == expected_mcp['process']:
                raise ValueError('Original analyst MCP process is still alive')
    operation_id = authority['operation']['identity']['operation_id']
    if provisional_operation_id != operation_id:
        validate_cycle_operation_completion(operation_id, authorization, receipt_ref=ref)
    return receipt


def _complete_cycle_operation(payload, request_raw, stdout_raw, process, output, stopped):
    """Only the original S can observe the successful real H wait and subtree reap."""
    observed = _decode_record(stdout_raw)
    measurement = observed['facts']['measurement']
    validate_trial_verdict(measurement['trial'])
    pin, entry = measurement['prefix'], measurement['acceptance']
    validate_trial_prefix(pin)
    validate_trial_entry(entry)
    report = resolve('read_trial_reference', read_trial_reference)({key: pin[key] for key in ('path', 'sha256', 'bytes')})
    if (process != {'status': 'succeeded', 'returncode': 0, 'output': str(output / 'helper')}
            or observed.get('status') != 'observed' or measurement['continuation_ready'] is not True
            or measurement['index_state'] != 'durable' or report['trials'][-1] != entry
            or measurement.get('trial') != trial_verdict(entry)):
        raise ValueError('Original S cannot confirm a partial or unsuccessful typed helper operation')
    cleanup_path = output / 'helper/process-cleanup.json'
    cleanup_raw = resolve('read_raw', read_raw)(cleanup_path, ARTIFACT_LIMIT)
    cleanup = _decode_record(cleanup_raw)
    if (cleanup['owner'] != processes.identity(os.getpid()) or cleanup['model_waited'] is not True
            or cleanup['returncode'] != 0 or cleanup['remaining_children'] != [] or cleanup['model'] is None
            or any(item['wait_pid'] != item['process']['pid'] or type(item['wait_status']) is not int
                   for item in cleanup['descendants'])):
        raise ValueError('Original S has no complete actual H and descendant reap proof')
    plan, authorization = resolve('resolve_cycle_snapshot', resolve_cycle_snapshot)(payload)
    if plan['definition']['execution_scope'] != D_SCOPE or authorization['controller']['execution_scope'] != D_SCOPE:
        raise ValueError('Typed bounded completion cannot acquire a full controller scope')
    supervisor = resolve('read_cycle_supervisor', read_cycle_supervisor)(payload)
    if supervisor['supervisor'] != cleanup['owner']:
        raise ValueError('Completion was not published by the original S resource owner')
    supervisor_raw = resolve('read_raw', read_raw)(output / 'supervisor.json')
    links = [report['baseline_analysis']]
    if entry['kind'] == 'executed':
        links.append({key: entry['diagnostics'][key] for key in ('packet', 'analysis')})
    analyses = []
    for link in links:
        wrapped = resolve('read_trial_reference', read_trial_reference)(link['analysis'])
        receipt = wrapped['receipt']
        phase, ordinal = receipt['slot']['phase'], receipt['slot']['ordinal']
        authority = _decode_record(resolve('read_raw', read_raw)(Path(link['analysis']['path']).parent.parent / 'intent.json', ARTIFACT_LIMIT))['authority']
        own = authority['operation']['identity']['operation_id'] == payload['identity']['operation_id']
        attempt = _decode_record(resolve('read_raw', read_raw)(Path(link['analysis']['path']).parent.parent / 'attempt.json', ARTIFACT_LIMIT))
        if own and attempt['owner'] != cleanup['model']:
            raise ValueError('Original S did not reap the H that owned this analyst opportunity')
        _analysis_receipt(link['analysis'], plan, authorization, ordinal, phase,
            _canonical_sha(resolve('read_trial_reference', read_trial_reference)(link['packet'])),
            provisional_operation_id=payload['identity']['operation_id'] if own else None)
        analyses.append(link['analysis'])
    from ergora.training.materials import confirm_file
    for path, original_raw in ((output / 'request.json', request_raw), (output / 'helper/stdout.txt', stdout_raw), (cleanup_path, cleanup_raw)):
        confirm_file(path, original_raw, Path(authorization['control_home']) / 'operations/training-cycles')
    if stopped():
        raise ValueError('Original S observed helper completion outside its original parent/window')
    boot, ticks = budget_clock.read_clock()
    proof = {'schema_version': 1, 'kind': 'training-cycle-operation-completion',
        'identity': payload['identity'], 'request_sha256': hashlib.sha256(request_raw).hexdigest(),
        'helper_stdout': {'path': str(output / 'helper/stdout.txt'), 'bytes': len(stdout_raw),
                          'sha256': hashlib.sha256(stdout_raw).hexdigest()},
        'process': process, 'cleanup': {'path': str(cleanup_path), 'bytes': len(cleanup_raw),
            'sha256': hashlib.sha256(cleanup_raw).hexdigest()}, 'prefix': pin, 'analyses': analyses,
        'owner': processes.identity(os.getpid()), 'boot_id': boot, 'observed_complete_ns': ticks,
        'supervisor': {'path': str(output / 'supervisor.json'), 'sha256': hashlib.sha256(supervisor_raw).hexdigest(), 'bytes': len(supervisor_raw)}}
    # This record persists an already observed normal child completion, not a new
    # effect or a claim that a later directory fsync finished before this stamp.
    from ergora.training.materials import publish_material
    publish_material(output / 'completion.json', json.dumps(proof, ensure_ascii=False, sort_keys=True,
        separators=(',', ':'), allow_nan=False).encode('utf-8'), Path(authorization['control_home']) / 'operations/training-cycles')
    validate_cycle_operation_completion(payload['identity']['operation_id'], authorization)


def remaining_trial_effects(plan, authorization, directory, completed, *, ready):
    """Observe original uncompleted opportunity namespaces, without a new state owner."""
    from ergora.training.materials import relative

    count = len(plan['admissions'])
    result = {'state': 'quiescent', 'checked_from_ordinal': completed, 'unresolved': [],
        'controller_delivery': 'unknown', 'admission_state': 'unknown'}

    def unresolved(ordinal, kind):
        result['state'] = 'unresolved'
        result['unresolved'].append({'ordinal': ordinal, 'kind': kind})

    def present(path):
        for parent in path.parents:
            try:
                ancestor = parent.lstat()
            except FileNotFoundError:
                continue
            if not stat.S_ISDIR(ancestor.st_mode) or getattr(ancestor, 'st_file_attributes', 0) & 0x400:
                raise ValueError('Uncompleted opportunity root is not an ordinary directory')
        try:
            details = path.lstat()
        except FileNotFoundError:
            return False
        if stat.S_ISLNK(details.st_mode) or getattr(details, 'st_file_attributes', 0) & 0x400:
            raise ValueError('Uncompleted opportunity namespace is symlinked or reparsed')
        return True

    try:
        if type(completed) is not int or not 0 <= completed <= count:
            raise ValueError('Local progress has no complete original ordinal boundary')
        directory = Path(directory)
        admission = resolve('CycleAdmission', CycleAdmission)(directory, authorization)
        delivery = admission.submission()
        result['controller_delivery'] = delivery['status']
        has_lock = present(directory / 'controller/admission.lock')
        if has_lock:
            if resolve('read_raw', read_raw)(directory / 'controller/admission.lock', LIMIT):
                raise ValueError('Original controller admission lock is damaged')
            result['admission_state'] = 'established'
        elif not ready and delivery['status'] == 'not_prepared':
            result['admission_state'] = 'not_admitted'
        else:
            unresolved(None, 'missing_original_admission_lock')
        if completed < count and delivery['status'] in ('unknown', 'rejected'):
            unresolved(None, 'unresolved_controller_delivery')
        execution = authorization['execution']
        state_root = Path(execution['state_directory'])
        submission_root = state_root / 'ergora/training-submissions'
        for parent in (submission_root, *submission_root.parents):
            if present(parent) and not parent.is_dir():
                raise ValueError('Original opportunity root is not an ordinary directory')
        if completed == 0:
            key = {'authorization_sha256': authorization['sha256'], 'ordinal': -1, 'phase': 'baseline'}
            if (present(Path(authorization['control_home']) / 'runs' / ('.cycle-analysis-' + _canonical_sha(key)))
                    or present(directory / 'controller/analysis/baseline--1')):
                unresolved(-1, 'unconfirmed_baseline_analysis')
        for ordinal in range(completed, count):
            selected = plan['admissions'][ordinal]
            ident = relative(selected['experiment_id'])
            if '/' in ident:
                raise ValueError('Local progress requires a portable original experiment ID')
            for path in submission_root.glob(ident + '.*'):
                if path.name == ident + '.lock':
                    if resolve('read_raw', read_raw)(path, LIMIT):
                        unresolved(ordinal, 'damaged_submission_lock')
                elif path.name == ident + '.intent.json':
                    intent = _decode_record(resolve('read_raw', read_raw)(path, 16 * LIMIT))
                    expected = {'schema_version': 1, 'operation': 'start', 'control_home': authorization['control_home'],
                        'project': authorization['project'], 'repo': plan['project']['repo'], 'execution': execution,
                        'registration_sha256': plan['project']['registration']['sha256'], 'experiment_id': ident,
                        'workflow_id': 'perf-experiment/' + ident, 'project_revision': authorization['project_revision'],
                        'operation_id': intent.get('operation_id'), 'observation': selected['observation'], 'budget': intent.get('budget')}
                    _match(intent, expected, 'Original static unsubmitted intent')
                    if (type(intent['schema_version']) is not int or not isinstance(intent['operation_id'], str)
                            or re.fullmatch('[a-f0-9]{32}', intent['operation_id']) is None):
                        raise ValueError('Original static intent is incomplete')
                    resolve('validate_budget_binding', validate_budget_binding)(intent['budget'])
                    if (intent['budget']['authorization_sha256'] != authorization['sha256']
                            or intent['budget']['cycle_id'] != authorization['cycle_id']
                            or intent['budget']['controller']['ordinal'] != ordinal):
                        raise ValueError('Original static intent changed its born controller selection')
                else:
                    # Attempts, replies, rejections, budget-root reservations,
                    # skips without their complete prefix, and unknown records
                    # all require original-identity reconciliation.
                    unresolved(ordinal, 'consumed_submission_opportunity')
            if present(state_root / 'training/jobs' / ident):
                unresolved(ordinal, 'uncompleted_native_job')
            if present(state_root / 'training/fences' / (ident + '.json')):
                unresolved(ordinal, 'uncompleted_native_fence')
            key = {'authorization_sha256': authorization['sha256'], 'ordinal': ordinal, 'phase': 'screen'}
            if (present(Path(authorization['control_home']) / 'runs' / ('.cycle-analysis-' + _canonical_sha(key)))
                    or present(directory / 'controller/analysis' / ('screen-' + str(ordinal)))):
                unresolved(ordinal, 'unconfirmed_screen_analysis')
            if present(directory / 'controller/trials' / str(ordinal)):
                unresolved(ordinal, 'unconfirmed_trial_collection')
        return result
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as error:
        unresolved(None, 'unavailable_or_corrupt_original_record')
        result['reason'] = str(error)
        return result


def read_trial_progress(plan, authorization, directory):
    """Read saved S/H facts without State, SDK or loading the native installation.

    Effect admission separately revalidates full current native/oracle evidence.
    This projection authenticates saved bytes, fixed runs and original S waits.
    """
    count = len(plan['admissions'])
    result = {'status': 'not_started', 'selection_count': count, 'sequence_trials': 0, 'executed_trials': 0,
        'skipped_trials': 0, 'promising_count': 0, 'verified_gain_count': 0, 'full_accepted_count': 0,
        'prefix': None, 'reason': None, 'coverage': {'records': 'saved-authenticated-local-prefix',
            'runtime_status': 'not_queried', 'current_native_oracle_revalidation': False,
            'execution_authorized': False, 'full_quality_approved': False, 'promotion_approved': False}}
    root = Path(directory) / 'controller/trials'
    try:
        root.lstat()
    except FileNotFoundError:
        return result
    try:
        from ergora.storage.assets import is_link
        if is_link(root) or not root.is_dir():
            raise ValueError('Saved trial index requires an ordinary original directory')
        if any(not item.name.isdecimal() or int(item.name) >= count for item in root.iterdir()):
            raise ValueError('Saved trial index contains an undeclared logical ordinal')
        _frozen_cycle_materials(plan, Path(directory))
        previous = []
        for ordinal in range(count):
            path = root / str(ordinal) / 'trials.json'
            try:
                raw = resolve('read_raw', read_raw)(path, ARTIFACT_LIMIT)
            except FileNotFoundError:
                if (root / str(ordinal)).exists():
                    result.update(status='in_progress', reason='Original trial collection has no confirmed complete prefix')
                break
            report = _decode_record(raw)
            _exact(report, ('schema_version', 'kind', 'authorization_sha256', 'stage_map_sha256',
                'source_operation_id', 'baseline_analysis', 'trials'), 'Saved bounded prefix')
            if (type(report['schema_version']) is not int or report['schema_version'] != 1 or report['kind'] != 'training-cycle-trial-prefix'
                    or report['authorization_sha256'] != authorization['sha256']
                    or report['stage_map_sha256'] != _canonical_sha(plan['stage_map'])
                    or len(report['trials']) != ordinal + 1):
                raise ValueError('Saved bounded prefix differs from the complete original selection')
            _match(report['trials'][:-1], previous, 'Saved original trial prefix')
            entry = validate_trial_entry(report['trials'][-1])
            stage = plan['stage_map'][ordinal]
            if (entry['ordinal'] != ordinal or entry['variant_id'] != stage['variant_id']
                    or entry['stage_map_sha256'] != report['stage_map_sha256']
                    or entry['predecessor_sha256'] != (previous[-1]['sha256'] if previous else None)):
                raise ValueError('Saved trial changed its original ordinal, stage or predecessor')
            proof = validate_cycle_operation_completion(report['source_operation_id'], authorization)
            pin = trial_pin(path, raw, report)
            _match(proof['prefix'], pin, 'Saved original S-confirmed prefix')
            baseline = report['baseline_analysis']
            _analysis_receipt(baseline['analysis'], plan, authorization, -1, 'baseline',
                _canonical_sha(resolve('read_trial_reference', read_trial_reference)(baseline['packet'])))
            verdict = trial_verdict(entry)
            validate_trial_verdict(verdict)
            if entry['kind'] == 'skipped_known_failure':
                decision = resolve('read_trial_reference', read_trial_reference)(entry['sources']['decision'])
                if (decision['authorization_sha256'] != authorization['sha256'] or decision['ordinal'] != ordinal
                        or decision['experiment_id'] != plan['admissions'][ordinal]['experiment_id']
                        or decision['manifest_sha256'] != plan['admissions'][ordinal]['manifest_sha256']
                        or decision['variant_id'] != stage['variant_id'] or decision['stage_map_sha256'] != report['stage_map_sha256']
                        or decision['sha256'] != _canonical_sha({key: value for key, value in decision.items() if key != 'sha256'})):
                    raise ValueError('Saved skipped trial lost its authoritative original decision')
                path_decision = skip_decision_path(authorization['execution'], decision['experiment_id'])
                if resolve('read_raw', read_raw)(path_decision, ARTIFACT_LIMIT) != resolve('read_raw', read_raw)(Path(entry['sources']['decision']['path']), ARTIFACT_LIMIT):
                    raise ValueError('Saved skip decision differs from its original ingress veto')
                for reference in entry['sources']['historical'].values():
                    resolve('read_trial_reference', read_trial_reference)(reference)
                result['skipped_trials'] += 1
            else:
                observation = resolve('read_trial_reference', read_trial_reference)(entry['observation'])
                _match(observation['experiment'], plan['admissions'][ordinal]['observation']['experiment'], 'Saved original screen input')
                execution = resolve('read_trial_reference', read_trial_reference)(entry['sources']['cleanup'])
                if (not all(execution.get(key) is True for key in ('durable_stop_confirmed', 'executor_stop_confirmed', 'reap_record_observed'))
                        or execution['record_sha256'] != entry['sources']['managed']):
                    raise ValueError('Saved trial has no complete original managed cleanup')
                for path_raw, expected_sha in execution['raw_sha256'].items():
                    actual_path = Path(path_raw)
                    if not actual_path.is_relative_to(Path(authorization['execution']['state_directory'])):
                        raise ValueError('Saved execution inventory escaped its original native root')
                    if hashlib.sha256(resolve('read_raw', read_raw)(actual_path, 16 * LIMIT)).hexdigest() != expected_sha:
                        raise ValueError('Saved original managed execution raw changed')
                for reference in observation['screen']['artifacts']:
                    from ergora.training.materials import relative
                    artifact = Path(authorization['execution']['state_directory']) / 'training/jobs' / plan['admissions'][ordinal]['experiment_id'] / 'run-output' / relative(reference['path'])
                    artifact_raw = resolve('read_raw', read_raw)(artifact, 16 * LIMIT)
                    if len(artifact_raw) != reference['bytes'] or hashlib.sha256(artifact_raw).hexdigest() != reference['sha256']:
                        raise ValueError('Saved original screen/profile artifact changed')
                packet = resolve('read_trial_reference', read_trial_reference)(entry['diagnostics']['packet'])
                _analysis_receipt(entry['diagnostics']['analysis'], plan, authorization, ordinal, 'screen', _canonical_sha(packet))
                resolve('read_trial_reference', read_trial_reference)(entry['diagnostics']['profile'])
                result['executed_trials'] += 1
                result['promising_count'] += int(verdict['state'] == 'SCREEN_COMPLETED' and verdict['performance_state'] == 'promising')
            result.update(sequence_trials=ordinal + 1, prefix=pin, status='in_progress')
            previous = report['trials']
        if result['sequence_trials'] == count:
            result.update(status='screen_search_completed', reason=None)
        return result
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as error:
        return {**result, 'status': 'needs_reconciliation', 'reason': str(error)}
