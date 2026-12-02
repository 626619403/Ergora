"""Round, trial, and activity-context validation rules for training cycles."""

import hashlib
import json
import math
import re
from datetime import datetime, timedelta
from pathlib import Path

from ergora.runtime import budget_clock
from ergora.storage.assets import decode_record as _decode_record

from .common import (
    ARTIFACT_LIMIT,
    BUDGET_TASK_QUEUE,
    CYCLE_MEASUREMENT_MODES,
    CYCLE_STOP_TASK_QUEUE,
    CYCLE_TASK_QUEUE,
    D_SCOPE,
    LIMIT,
    ROUND_COMMON,
    ROUND_COVERAGE,
    _canonical_sha,
    _digest,
    _exact,
    _match,
    _process,
    cycle_activity_names,
    cycle_workflow_type,
    read_raw,
    read_trial_reference,
    resolve,
)


def trial_failure_fingerprint(manifest: dict, runner: dict, screen_policy: dict, *, actual_identity: dict) -> str:
    """Project semantic and execution identity, excluding incidental experiment IDs."""
    execution = manifest['execution']
    if execution['operation'] != 'training-screen':
        raise ValueError('Known failure reuse requires a typed screen contract')
    plan = {key: value for key, value in execution['plan'].items()
            if key != 'verification_experiment_id'}
    source = runner['configuration_readback']['source']
    fields = (*ROUND_COMMON, 'candidate_commit', 'candidate_config_sha256', 'allowed_changes', 'track')
    if not isinstance(actual_identity, dict) or not actual_identity:
        raise ValueError('Known failure reuse requires authenticated actual input/environment/window evidence')
    return _canonical_sha({'actual': actual_identity, 'manifest': {name: manifest.get(name) for name in fields},
        'source': source, 'screen_plan': plan, 'screen_policy': screen_policy,
        'runner': {name: runner[name] for name in ('command', 'timeout_seconds', 'configuration_readback')}})


def encode_round_content(value: dict) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + '\n').encode('utf-8')


def round_content_sha(value: dict) -> str:
    return hashlib.sha256(encode_round_content(value)).hexdigest()


def round_comparison(records: dict) -> dict:
    experiment = records['experiment']
    manifest = experiment['manifest']
    return {'baseline_id': manifest['baseline_id'], 'baseline_commit': manifest['baseline_commit'],
            'base_config_sha256': manifest['base_config_sha256'],
            'workload_fingerprint': manifest['workload_fingerprint'],
            'candidate_commit': manifest['candidate_commit'],
            'candidate_config_sha256': manifest['candidate_config_sha256'],
            'manifest_sha256': experiment['binding']['manifest_sha']}


def round_anchor(comparison: dict) -> dict:
    return {key: comparison[key] for key in ('baseline_id', 'baseline_commit',
                                            'base_config_sha256', 'workload_fingerprint')}


def validate_round_content(report: dict) -> None:
    """Check content of a schema-validated report, without authenticating its origin."""
    if report['coverage'] != ROUND_COVERAGE:
        raise ValueError('Training round index cannot grant execution, authorization or promotion')
    parent, seen = None, set()
    for item in report['rounds']:
        content = {key: value for key, value in item.items() if key != 'sha256'}
        if item['parent_sha256'] != parent or item['sha256'] != round_content_sha(content):
            raise ValueError('Training round content or predecessor link differs from its SHA256')
        parent = item['sha256']
        if item['experiment_id'] in seen:
            raise ValueError('Training round index contains the same original experiment twice')
        seen.add(item['experiment_id'])
        native = item['native']
        records, evidence, submission, approval = (native[key] for key in ('records', 'evidence', 'submission', 'approval'))
        experiment = records['experiment']
        binding = experiment['binding']
        revision = records['project_revision']
        for view in (records, evidence, submission, *([approval] if approval is not None else [])):
            if view['project'] != report['project']['id'] or view['project_revision'] != revision:
                raise ValueError('Training round observations belong to different projects or revisions')
        if (experiment['experiment_id'] != item['experiment_id'] or binding['experiment_id'] != item['experiment_id']
                or any(view['experiment_id'] != item['experiment_id'] for view in (evidence, submission))
                or evidence['binding'] != binding or evidence['recorded_gate_report'] != experiment['gate_report']):
            raise ValueError('Training round observations have different original experiment bindings or gates')
        files = {**records['baseline_files'], **experiment['files']}
        if any(evidence['files'].get(name) != digest for name, digest in files.items()):
            raise ValueError('Training sources changed between the original record and evidence observations')
        if (item['comparison'] != round_comparison(records)
                or item['comparison']['candidate_commit'] != binding['candidate_sha']
                or item['comparison']['baseline_commit'] != binding['baseline_sha']):
            raise ValueError('Training round comparison differs from its original manifest')
        if round_anchor(item['comparison']) != report['initial_anchor']:
            raise ValueError('Training round index requires one reviewed initial baseline; baseline migration is separate')
        if submission['status'] in ('prepared', 'unknown', 'submitted') and (
                submission['manifest_sha256'] != binding['manifest_sha']
                or submission['confirmation']['binding'] != binding):
            raise ValueError('Training round submission names a different original manifest')
        if submission['status'] == 'submitted':
            if (approval is None or approval['experiment_id'] != item['experiment_id']
                    or approval['run_id'] != submission['run_id']):
                raise ValueError('Training round approval must observe the original submitted run')
        elif approval is not None:
            raise ValueError('Training round approval is not evaluated for an unresolved or unsubmitted ingress')
    previous = report['previous_report']
    if previous is not None and (not 1 <= previous['rounds'] < len(report['rounds'])
            or previous['last_round_sha256'] != report['rounds'][previous['rounds'] - 1]['sha256']):
        raise ValueError('Training round extension does not retain its declared original prefix')


def round_selection(plan: dict, authorization: dict) -> dict:
    manifest = plan['admissions'][0]['observation']['experiment']['manifest']
    return {'count': len(plan['admissions']),
        'common_sha256': _canonical_sha({key: manifest.get(key) for key in ROUND_COMMON}),
        'measurement_sources_sha256': _canonical_sha(authorization['measurement_sources']),
        **({'execution_scope': D_SCOPE} if plan['definition']['execution_scope'] == D_SCOPE else {})}


def round_report_binding(saved, plan, ordinal, previous):
    report = saved['report']
    if (report['project'] != {'id': plan['project']['id'], 'repo': plan['project']['repo'],
                             'registration_sha256': plan['project']['registration']['sha256']}
            or len(report['rounds']) != ordinal + 1):
        raise ValueError('Round index differs from its original registered selection or complete count')
    for index, item in enumerate(report['rounds']):
        selected = plan['definition']['candidates'][index]
        admitted = plan['admissions'][index]['observation']['experiment']
        if (item['experiment_id'] != selected['experiment_id']
                or item['annotation'] != {key: selected[key] for key in ('change', 'next_bottleneck')}
                or item['native']['records']['experiment']['manifest'] != admitted['manifest']
                or item['native']['records']['experiment']['spec'] != admitted['spec']
                or item['native']['records']['experiment']['binding'] != admitted['binding']
                or item['native']['records']['project_revision'] != plan['project']['revision']
                or {key: admitted['manifest'].get(key) for key in ROUND_COMMON} != {
                    key: plan['admissions'][0]['observation']['experiment']['manifest'].get(key) for key in ROUND_COMMON}
                or item['comparison']['manifest_sha256'] != selected['manifest_sha256']):
            raise ValueError('Round index changed a frozen candidate, manifest or annotation')
    if previous is None:
        if report['previous_report'] is not None:
            raise ValueError('First round index cannot replace a prior prefix')
    elif (report['rounds'][:-1] != previous['report']['rounds']
            or report['initial_anchor'] != previous['report']['initial_anchor']
            or report['previous_report'] != {'sha256': previous['sha256'],
                'rounds': len(previous['report']['rounds']),
                'last_round_sha256': previous['report']['rounds'][-1]['sha256']}):
        raise ValueError('Round index differs from its complete original previous prefix')


def round_pin(saved, raw):
    if hashlib.sha256(raw).hexdigest() != saved['sha256']:
        raise ValueError('Round prefix changed its complete original raw bytes after read')
    return {'directory': saved['directory'], 'sha256': saved['sha256'], 'bytes': len(raw),
        'rounds': len(saved['report']['rounds']), 'last_round_sha256': saved['report']['rounds'][-1]['sha256'],
        'initial_anchor_sha256': _canonical_sha(saved['report']['initial_anchor'])}


def round_state(observed, evidence, item, intent):
    """Combine the four original owners; local approval is never a positive predicate."""
    if observed['status'] != 'observed':
        return 'unknown'
    facts, native, runtime, execution = (observed[key] for key in ('facts', 'native', 'runtime', 'execution'))
    if not all(isinstance(value, dict) for value in (native, runtime, execution)):
        return 'unknown'
    binding = intent['observation']['experiment']['binding']
    records, indexed_evidence, submitted = (item['native'][key] for key in ('records', 'evidence', 'submission'))
    experiment = records['experiment']
    detail = runtime.get('status', runtime.get('outcome', {}))
    request = execution['records'].get('request')
    if (evidence != indexed_evidence or evidence['binding'] != binding
            or experiment['binding'] != binding or experiment['manifest'] != intent['observation']['experiment']['manifest']
            or experiment['spec'] != intent['observation']['experiment']['spec']
            or evidence['recorded_gate_report'] != experiment['gate_report']
            or records['project_revision'] != intent['project_revision']
            or submitted['status'] != 'submitted' or facts['submission']['state'] != 'submitted'
            or any(submitted[key] != observed['submission'][key] for key in ('workflow_id', 'run_id', 'intent_sha256'))
            or runtime['workflow_id'] != submitted['workflow_id'] or runtime['run_id'] != submitted['run_id']
            or detail.get('binding') != binding or native.get('job', {}).get('binding') != binding
            or request is None or request['job_id'] != native.get('job', {}).get('job_id')
            or detail.get('job_id') != request['job_id'] or experiment['job_id'] != request['job_id']
            or request['start_intent_sha256'] != _canonical_sha(intent)
            or facts['candidate']['current_project_matches'] is not True
            or facts['candidate']['parent_stop_visible'] is not False
            or evidence['baseline_matches'] is not True or evidence['fence_recorded'] is not False):
        return 'unknown'
    result = experiment['result']
    if ((result is not None and (native['state'] != result['state'] or native.get('detail') != result['detail']))
            or any(evidence['files'].get(name) != digest for name, digest in
                   {**records['baseline_files'], **experiment['files']}.items())):
        return 'unknown'
    gate = evidence['recorded_gate_report']
    if native['state'] in ('FAILED', 'CANCELLED') or (gate is not None and gate['passed'] is False):
        return 'rejected'
    if native['state'] in ('QUEUED', 'RUNNING') or execution['durable_stop_confirmed'] is not True:
        return 'pending'
    if (native['state'] != 'SUCCEEDED' or experiment['recorded_result_state'] != 'SUCCEEDED'
            or execution['executor_stop_confirmed'] is not True or execution['reap_record_observed'] is not True
            or set(execution['record_sha256']) != {'request', 'launch', 'attempt', 'ack', 'stopped'}
            or gate is None or gate['passed'] is not True or evidence['archive_status'] != 'recorded'
            or evidence['archive'] is None or evidence['archive']['artifact_content_status'] != 'not_read'):
        return 'unknown'
    evidence_sha = evidence['archive']['evidence_sha256']
    if gate['evidence_sha256'] != evidence_sha:
        return 'unknown'
    if (runtime['temporal_status'] == 'RUNNING' and runtime['terminal'] is False
            and runtime['phase'] == 'AWAITING_RELEASE' and 'status' in runtime
            and detail.get('evidence_sha') == evidence_sha):
        return 'accepted'
    if (runtime['temporal_status'] == 'COMPLETED' and runtime['terminal'] is True
            and runtime['phase'] in ('RELEASE_EXPIRED', 'INTEGRATION_TASK_CREATED') and 'outcome' in runtime
            and result is not None and detail.get('report_uri') == Path(result['gate']['report']).as_uri()):
        return 'accepted'
    if runtime['temporal_status'] == 'RUNNING' and runtime['terminal'] is False and runtime['phase'] in (
            'QUEUED', 'RUNNING', 'COLLECTING', 'GATING'):
        return 'pending'
    return 'unknown'


def round_acceptance(value, ref, intent):
    sha = _canonical_sha
    facts, runtime, evidence, execution = (value[key] for key in ('facts', 'runtime', 'evidence', 'execution'))
    kind = 'status' if 'status' in runtime else 'outcome'
    detail = runtime[kind]
    return {'observation': ref, 'source_operation_id': value['identity']['operation_id'],
        'candidate': {key: facts['candidate'][key] for key in ('ordinal', 'experiment_id', 'manifest_sha256', 'project_revision')}
            | {'registration_sha256': intent['registration_sha256']},
        'submission': {key: facts['submission'][key] for key in ('intent_sha256', 'workflow_id', 'run_id')}
            | {'spec_sha256': sha(intent['observation']['experiment']['spec'])},
        'execution': {'owner_sha256': sha(execution['owner']), 'record_sha256': execution['record_sha256'],
                      'raw_inventory_sha256': sha(execution['raw_sha256'])},
        'runtime': {'namespace': value['activity_context']['service_namespace'], 'kind': kind, 'phase': runtime['phase'],
            'job_id': detail['job_id'], 'binding_sha256': sha(detail['binding']), 'memo_sha256': sha(intent),
            'evidence_sha': detail['evidence_sha'] if kind == 'status' else None,
            'report_uri': detail['report_uri'] if kind == 'outcome' else None},
        'evidence': {'evidence_sha256': evidence['archive']['evidence_sha256'],
            'gate_report_sha256': sha(evidence['recorded_gate_report']), 'files_sha256': sha(evidence['files'])},
        'common_sha256': value['selection']['common_sha256'],
        'measurement_sources_sha256': value['selection']['measurement_sources_sha256']}


def validate_budget_binding(value):
    common = {'cycle_id', 'authorization_sha256', 'task_queue'}
    if (not isinstance(value, dict) or set(value) not in (common, common | {'controller'})
            or not isinstance(value.get('cycle_id'), str)
            or re.fullmatch('[A-Za-z0-9][A-Za-z0-9_-]{0,79}', value['cycle_id']) is None
            or value.get('task_queue') != BUDGET_TASK_QUEUE):
        raise ValueError('Training intent requires its exact original budget and supported protocol queue')
    _digest(value.get('authorization_sha256'))
    if 'controller' in value:
        controller = value['controller']
        version = controller.get('protocol') if isinstance(controller, dict) else None
        _exact(controller, ('protocol', 'workflow_id', 'run_id', 'intent_sha256', 'ordinal', 'predecessor'), 'Controller binding')
        if (version != 'ergora-training-cycle'
                or not isinstance(controller['workflow_id'], str) or not controller['workflow_id']
                or not isinstance(controller['run_id'], str) or not 1 <= len(controller['run_id']) <= 128
                or controller['run_id'].strip() != controller['run_id']
                or type(controller['ordinal']) is not int or not 0 <= controller['ordinal'] < 32):
            raise ValueError('Controller binding requires its original fixed run and selected ordinal')
        _digest(controller['intent_sha256'])
        validate_round_predecessor(controller['predecessor'], controller['ordinal'])


def validate_trial_entry(value):
    _exact(value, ('ordinal', 'variant_id', 'stage_map_sha256', 'kind', 'predecessor_sha256',
        'sources', 'observation', 'diagnostics', 'sha256'), 'Bounded trial entry')
    if (type(value['ordinal']) is not int or not 0 <= value['ordinal'] < 32 or
            value['kind'] not in ('executed', 'skipped_known_failure')):
        raise ValueError('Bounded trial has no complete typed kind and ordinal')
    for key in ('variant_id', 'stage_map_sha256', 'sha256'):
        _digest(value[key])
    if value['predecessor_sha256'] is not None:
        _digest(value['predecessor_sha256'])
    if _canonical_sha({key: item for key, item in value.items() if key != 'sha256'}) != value['sha256']:
        raise ValueError('Trial entry differs from its complete canonical SHA256')
    if value['kind'] == 'skipped_known_failure':
        _exact(value['sources'], ('decision', 'historical'), 'Skipped trial sources')
        if value['observation'] is not None or value['diagnostics'] is not None:
            raise ValueError('A skipped trial cannot claim current result, profile or analyst effects')
    else:
        _exact(value['sources'], ('operation', 'intent_sha256', 'workflow_id', 'run_id',
            'native_binding', 'job_id', 'managed', 'cleanup'), 'Executed trial sources')
        _exact(value['sources']['managed'], ('request', 'launch', 'attempt', 'ack', 'stopped'), 'Executed managed sources')
        for digest in (value['sources']['intent_sha256'], *value['sources']['managed'].values()):
            _digest(digest)
        _exact(value['diagnostics'], ('profile', 'packet', 'analysis', 'baseline_analysis'), 'Executed diagnostics')
    return value


def validate_trial_prefix(value):
    _exact(value, ('path', 'sha256', 'bytes', 'trials', 'last_trial_sha256'), 'Bounded trial prefix')
    _digest(value['sha256'])
    _digest(value['last_trial_sha256'])
    if (not isinstance(value['path'], str) or not Path(value['path']).is_absolute()
            or '..' in Path(value['path']).parts or type(value['bytes']) is not int
            or not 0 < value['bytes'] <= ARTIFACT_LIMIT or type(value['trials']) is not int
            or not 1 <= value['trials'] <= 32):
        raise ValueError('Bounded prefix requires its complete original path, bytes and logical count')


def trial_pin(path, raw, report):
    return {'path': str(path), 'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw),
        'trials': len(report['trials']), 'last_trial_sha256': report['trials'][-1]['sha256']}


def trial_verdict(entry):
    validate_trial_entry(entry)
    if entry['kind'] == 'skipped_known_failure':
        return {'kind': entry['kind'], 'state': None, 'performance_state': None, 'decision': None}
    observation = resolve('read_trial_reference', read_trial_reference)(entry['observation'])
    return {'kind': 'executed', 'state': observation['native']['state'],
        'performance_state': observation['screen']['performance_state'], 'decision': observation['screen']['decision']}


def validate_trial_verdict(value):
    _exact(value, ('kind', 'state', 'performance_state', 'decision'), 'Typed trial verdict')
    if value['kind'] == 'skipped_known_failure':
        if any(value[key] is not None for key in ('state', 'performance_state', 'decision')):
            raise ValueError('A skipped trial cannot claim a current screen verdict')
        return
    allowed = {'promising': 'promising', 'no_gain': 'stop_direction', 'below_noise': 'stop_direction', 'unavailable': 'inconclusive'}
    if (value['kind'] != 'executed' or value['state'] not in ('SCREEN_COMPLETED', 'SCREEN_REJECTED')
            or (value['state'] == 'SCREEN_COMPLETED' and (value['performance_state'] not in allowed or allowed[value['performance_state']] != value['decision']))
            or (value['state'] == 'SCREEN_REJECTED' and (value['performance_state'], value['decision']) != ('unavailable', 'rejected'))):
        raise ValueError('Trial verdict is outside complete typed screen continuation')


def validate_search_stop_projection(value, original):
    """Validate only a read-only local search summary, never a remote stop grant."""
    _exact(value, ('status', 'selection_count', 'sequence_trials', 'executed_trials', 'skipped_trials',
        'promising_count', 'verified_gain_count', 'full_accepted_count', 'prefix', 'reason', 'coverage',
        'local_effects', 'local_stop', 'termination', 'source_operation_id', 'authorization_sha256', 'input_sha256'),
        'Local search stop projection')
    if (value['authorization_sha256'] != original['authorization_sha256'] or value['input_sha256'] != original['input_sha256']
            or not isinstance(value['source_operation_id'], str) or re.fullmatch('[a-f0-9]{32}', value['source_operation_id']) is None):
        raise ValueError('Search stop projection changed the original birth or source operation')
    counts = ('selection_count', 'sequence_trials', 'executed_trials', 'skipped_trials', 'promising_count',
        'verified_gain_count', 'full_accepted_count')
    if (any(type(value[key]) is not int or value[key] < 0 for key in counts)
            or not 1 <= value['selection_count'] <= 32 or value['sequence_trials'] > value['selection_count']
            or value['executed_trials'] + value['skipped_trials'] != value['sequence_trials']
            or value['promising_count'] > value['executed_trials']
            or value['verified_gain_count'] != 0 or value['full_accepted_count'] != 0):
        raise ValueError('Search stop projection changed the bounded screen-only counts')
    if value['sequence_trials']:
        validate_trial_prefix(value['prefix'])
        if value['prefix']['trials'] != value['sequence_trials']:
            raise ValueError('Search stop projection changed its confirmed complete prefix count')
    elif value['prefix'] is not None:
        raise ValueError('Empty local progress cannot claim a trial prefix')
    if (value['status'] not in ('not_started', 'in_progress', 'partial', 'needs_reconciliation', 'screen_search_completed')
            or value['termination'] not in (None, 'stop', 'budget')
            or value['local_effects']['state'] not in ('quiescent', 'unresolved')):
        raise ValueError('Search stop projection has no typed local termination state')
    coverage = value['coverage']
    if (coverage['runtime_status'] != 'not_queried' or coverage['execution_authorized'] is not False
            or coverage['full_quality_approved'] is not False or coverage['promotion_approved'] is not False
            or coverage['remote_controller_status'] != 'not_queried' or coverage['controller_cancellation_confirmed'] is not None
            or (coverage['executor_stop_confirmed'] is not None and coverage['executor_stop_confirmed'] is not True)):
        raise ValueError('A local search projection cannot assert remote cancellation, full quality or execution')
    local_stop = value['local_stop']
    _exact(local_stop, ('stop_visible', 'identity_matches', 'stop_durable', 'admission_drained'), 'Local search veto facts')
    if any(item is not None and type(item) is not bool for item in local_stop.values()):
        raise ValueError('Local search veto/drain observations must remain typed')
    if value['status'] == 'partial':
        if value['local_effects']['state'] != 'quiescent' or value['local_effects']['unresolved'] or value['termination'] is None:
            raise ValueError('Unresolved original effects cannot become a known partial search')
        if value['termination'] == 'stop' and not (all(local_stop[key] is True for key in
                ('stop_visible', 'identity_matches', 'stop_durable')) and (local_stop['admission_drained'] is True
                    or value['local_effects']['admission_state'] == 'not_admitted')):
            raise ValueError('Known partial stop requires its actual durable local veto/drain or non-admission')
    if value['status'] == 'screen_search_completed' and value['sequence_trials'] != value['selection_count']:
        raise ValueError('An incomplete local prefix cannot be a completed search')
    return value


def validate_round_prefix(value: dict) -> None:
    _exact(value, ('directory', 'sha256', 'bytes', 'rounds', 'last_round_sha256',
                   'initial_anchor_sha256'), 'Cycle round prefix')
    if (not isinstance(value['directory'], str) or not Path(value['directory']).is_absolute()
            or '..' in Path(value['directory']).parts
            or type(value['bytes']) is not int or not 0 < value['bytes'] <= ARTIFACT_LIMIT
            or type(value['rounds']) is not int or not 1 <= value['rounds'] <= 32):
        raise ValueError('Cycle round prefix has an invalid path, length or count')
    for key in ('sha256', 'last_round_sha256', 'initial_anchor_sha256'):
        _digest(value[key])


def validate_round_acceptance(value: dict) -> None:
    _exact(value, ('observation', 'source_operation_id', 'candidate', 'submission', 'execution',
                   'runtime', 'evidence', 'common_sha256', 'measurement_sources_sha256'), 'Round acceptance')
    if not isinstance(value['source_operation_id'], str) or re.fullmatch('[a-f0-9]{32}', value['source_operation_id']) is None:
        raise ValueError('Round acceptance requires its original operation ID')
    ref = value['observation']
    _exact(ref, ('path', 'sha256', 'bytes'), 'Round observation reference')
    if (not isinstance(ref['path'], str) or not Path(ref['path']).is_absolute() or '..' in Path(ref['path']).parts
            or type(ref['bytes']) is not int or not 0 < ref['bytes'] <= ARTIFACT_LIMIT):
        raise ValueError('Round observation reference has an invalid path or complete length')
    _digest(ref['sha256'])
    candidate = value['candidate']
    _exact(candidate, ('ordinal', 'experiment_id', 'manifest_sha256', 'project_revision', 'registration_sha256'), 'Accepted candidate')
    if (type(candidate['ordinal']) is not int or not 0 <= candidate['ordinal'] < 32
            or type(candidate['project_revision']) is not int or candidate['project_revision'] < 1
            or not isinstance(candidate['experiment_id'], str)
            or re.fullmatch('[A-Za-z0-9][A-Za-z0-9_-]{0,79}', candidate['experiment_id']) is None):
        raise ValueError('Accepted candidate identity is invalid')
    for key in ('manifest_sha256', 'registration_sha256'):
        _digest(candidate[key])
    submitted = value['submission']
    _exact(submitted, ('intent_sha256', 'workflow_id', 'run_id', 'spec_sha256'), 'Accepted submission')
    for key in ('intent_sha256', 'spec_sha256'):
        _digest(submitted[key])
    for key in ('workflow_id', 'run_id'):
        if not isinstance(submitted[key], str) or not submitted[key].strip():
            raise ValueError('Accepted submission has no original fixed run')
    execution = value['execution']
    _exact(execution, ('owner_sha256', 'record_sha256', 'raw_inventory_sha256'), 'Accepted execution')
    _exact(execution['record_sha256'], ('request', 'launch', 'attempt', 'ack', 'stopped'), 'Accepted execution records')
    for digest in (execution['owner_sha256'], execution['raw_inventory_sha256'], *execution['record_sha256'].values()):
        _digest(digest)
    runtime = value['runtime']
    _exact(runtime, ('namespace', 'kind', 'phase', 'job_id', 'binding_sha256', 'memo_sha256',
                     'evidence_sha', 'report_uri'), 'Accepted runtime')
    if (not isinstance(runtime['namespace'], str) or not runtime['namespace']
            or not isinstance(runtime['job_id'], str) or not runtime['job_id']
            or runtime['kind'] not in ('status', 'outcome')
            or (runtime['kind'] == 'status' and (runtime['phase'] != 'AWAITING_RELEASE' or runtime['report_uri'] is not None))
            or (runtime['kind'] == 'outcome' and (runtime['phase'] not in ('RELEASE_EXPIRED', 'INTEGRATION_TASK_CREATED')
                or runtime['evidence_sha'] is not None or not isinstance(runtime['report_uri'], str)))):
        raise ValueError('Accepted runtime does not name an admissible original phase')
    for digest in (runtime['binding_sha256'], runtime['memo_sha256']):
        _digest(digest)
    if runtime['kind'] == 'status':
        _digest(runtime['evidence_sha'])
    _exact(value['evidence'], ('evidence_sha256', 'gate_report_sha256', 'files_sha256'), 'Accepted evidence')
    for digest in (*value['evidence'].values(), value['common_sha256'], value['measurement_sources_sha256']):
        _digest(digest)


def validate_round_predecessor(value, ordinal: int) -> None:
    if ordinal == 0:
        if value is not None:
            raise ValueError('First selected candidate cannot acquire a predecessor')
        return
    _exact(value, ('prefix', 'acceptance'), 'Cycle predecessor')
    if value['acceptance'].get('kind') in ('executed', 'skipped_known_failure'):
        validate_trial_prefix(value['prefix'])
        validate_trial_entry(value['acceptance'])
        if value['prefix']['trials'] != ordinal or value['acceptance']['ordinal'] != ordinal - 1:
            raise ValueError('Bounded predecessor differs from its complete logical count')
        return
    validate_round_prefix(value['prefix'])
    validate_round_acceptance(value['acceptance'])
    if value['prefix']['rounds'] != ordinal or value['acceptance']['candidate']['ordinal'] != ordinal - 1:
        raise ValueError('Cycle predecessor is not the complete immediately previous prefix')


def validate_cycle_activity_request(value: dict, action: str) -> None:
    workflow_input = value.get('workflow_input') if isinstance(value, dict) else None
    _exact(workflow_input, ('protocol', 'control_home', 'project', 'cycle_id', 'input_sha256', 'authorization_sha256'), 'Cycle workflow input')
    assert isinstance(workflow_input, dict)
    names = cycle_activity_names()
    if workflow_input['protocol'] != 'ergora-training-cycle' or action not in names:
        raise ValueError('Unsupported cycle workflow protocol or action')
    ordinary = action != 'stop'
    fields = ('workflow_input', *(('ordinal', 'predecessor') if ordinary else ('reason',)))
    _exact(value, fields, 'Cycle activity request')
    home = workflow_input['control_home']
    if not isinstance(home, str) or not Path(home).is_absolute() or '..' in Path(home).parts:
        raise ValueError('Cycle activity requires the original absolute control directory')
    for name, maximum in (('project', 63), ('cycle_id', 79)):
        if not isinstance(workflow_input[name], str) or re.fullmatch('[A-Za-z0-9][A-Za-z0-9_-]{0,' + str(maximum) + '}', workflow_input[name]) is None:
            raise ValueError('Cycle activity requires its original portable identity')
    for name in ('input_sha256', 'authorization_sha256'):
        _digest(workflow_input[name])
    if ordinary and (type(value['ordinal']) is not int or not 0 <= value['ordinal'] < 32):
        raise ValueError('Cycle activity requires its original ordinal')
    if ordinary:
        validate_round_predecessor(value['predecessor'], value['ordinal'])
    if action == 'stop' and (not isinstance(value['reason'], str) or not value['reason'].strip()):
        raise ValueError('Cycle stop requires a nonempty reason')


def validate_cycle_activity_context(value: dict, *, measurement_action: str | None=None) -> None:
    _exact(value, ('workflow_input', 'activity_source', 'service_namespace'), 'Cycle activity context')
    original = value['workflow_input']
    _exact(original, ('protocol', 'control_home', 'project', 'cycle_id', 'input_sha256', 'authorization_sha256'), 'Cycle workflow input')
    source = value['activity_source']
    _exact(source, ('workflow_id', 'workflow_run_id', 'workflow_type', 'workflow_namespace', 'namespace', 'activity_id', 'activity_type', 'task_queue', 'attempt'), 'SDK activity source')
    if any(not isinstance(source[name], str) or not source[name].strip() for name in source if name != 'attempt'):
        raise ValueError('SDK activity requires complete Workflow source information')
    names = cycle_activity_names()
    action = next((key for key, name in names.items() if name == source['activity_type']), None)
    retried_collect = measurement_action == 'reconcile-round' and action == 'collect-round' and (type(source['attempt']) is int) and (source['attempt'] > 1)
    if action is None or (measurement_action is not None and action != measurement_action and (not retried_collect)):
        raise ValueError('SDK activity differs from its registered action')
    request = {'workflow_input': original}
    if action == 'stop':
        request['reason'] = 'validate-source'
    else:
        request['ordinal'] = 0
        request['predecessor'] = None
    validate_cycle_activity_request(request, action)
    queue = CYCLE_STOP_TASK_QUEUE if action == 'stop' else CYCLE_TASK_QUEUE
    if source['workflow_type'] != cycle_workflow_type(original['protocol']) or source['task_queue'] != queue or (not isinstance(value['service_namespace'], str)) or (not value['service_namespace']) or (source['namespace'] != value['service_namespace']) or (source['workflow_namespace'] != value['service_namespace']) or (type(source['attempt']) is not int) or (source['attempt'] < 1):
        raise ValueError('SDK activity type, queue, namespace or attempt differs')


def validate_round_observation(value: dict) -> None:
    """Validate the local wire and its duplicated facts, not archive eligibility."""
    _exact(value, ('schema_version', 'kind', 'identity', 'activity_context', 'predecessor', 'selection',
                   'facts', 'runtime', 'native', 'execution', 'evidence', 'prefix'), 'Round observation')
    if type(value['schema_version']) is not int or value['schema_version'] != 1 or value['kind'] != 'training-cycle-round-observation':
        raise ValueError('Unsupported complete round observation')
    identity = value['identity']
    _exact(identity, ('protocol', 'operation_id', 'mode', 'control_home', 'project', 'cycle_id',
                     'input_sha256', 'authorization_sha256', 'ordinal', 'parent'), 'Round observation identity')
    if (identity['protocol'] != 'ergora-training-cycle-operation' or identity['mode'] not in CYCLE_MEASUREMENT_MODES
            or not isinstance(identity['operation_id'], str) or re.fullmatch('[a-f0-9]{32}', identity['operation_id']) is None
            or type(identity['ordinal']) is not int or not 0 <= identity['ordinal'] < 32):
        raise ValueError('Round observation has no original measurement operation')
    _process(identity['parent'])
    for key in ('input_sha256', 'authorization_sha256'):
        _digest(identity[key])
    validate_cycle_activity_context(value['activity_context'], measurement_action=identity['mode'])
    original = value['activity_context']['workflow_input']
    if original['protocol'] != 'ergora-training-cycle' or any(identity[key] != original[key] for key in ('control_home', 'project', 'cycle_id', 'input_sha256', 'authorization_sha256')):
        raise ValueError('Round observation differs from its complete original Workflow input')
    validate_round_predecessor(value['predecessor'], identity['ordinal'])
    selection = value['selection']
    _exact(selection, ('count', 'common_sha256', 'measurement_sources_sha256'), 'Round selection')
    if type(selection['count']) is not int or not identity['ordinal'] < selection['count'] <= 32:
        raise ValueError('Round observation exceeds its original selected count')
    for key in ('common_sha256', 'measurement_sources_sha256'):
        _digest(selection[key])
    validate_round_prefix(value['prefix'])
    home = Path(identity['control_home'])
    expected = home / 'training-cycles' / identity['project'] / identity['cycle_id'] / 'controller/rounds' / str(identity['ordinal'])
    if value['prefix']['directory'] != str(expected) or value['prefix']['rounds'] != identity['ordinal'] + 1:
        raise ValueError('Round observation prefix belongs to another selected position')
    facts = value['facts']
    _exact(facts, ('source_operation_id', 'budget', 'candidate', 'submission', 'execution', 'runtime', 'native', 'request_outcome'), 'Round facts')
    fields = {'budget': ('state', 'work_remaining_seconds', 'total_remaining_seconds', 'control_timeout_seconds',
                         'boot_id', 'boottime_ns', 'observed_at'),
              'candidate': ('ordinal', 'experiment_id', 'manifest_sha256', 'project_revision', 'current_project_matches', 'parent_stop_visible'),
              'submission': ('state', 'intent_sha256', 'workflow_id', 'run_id', 'attempt_saved', 'result_saved'),
              'execution': ('state', 'request_sha256', 'record_sha256', 'reap_record_observed', 'durable_stop_confirmed', 'executor_stop_confirmed'),
              'runtime': ('state', 'workflow_id', 'run_id', 'temporal_status', 'terminal', 'phase', 'binding', 'job_id'),
              'native': ('state', 'job_id')}
    for key, keys in fields.items():
        _exact(facts[key], keys, 'Round ' + key + ' facts')
    if (facts['source_operation_id'] != identity['operation_id'] or type(facts['candidate']['ordinal']) is not int or facts['candidate']['ordinal'] != identity['ordinal']
            or type(facts['candidate']['project_revision']) is not int or facts['candidate']['project_revision'] < 1
            or any(facts['candidate'][key] is not None and type(facts['candidate'][key]) is not bool
                   for key in ('current_project_matches', 'parent_stop_visible'))
            or facts['request_outcome'] not in ('not_attempted', 'existing_only')):
        raise ValueError('Round facts differ from their original read-only operation')
    _digest(facts['candidate']['manifest_sha256'])
    budget = facts['budget']
    if (budget['state'] not in ('valid', 'exhausted', 'unknown') or type(budget['boottime_ns']) is not int
            or type(budget['control_timeout_seconds']) is not int or not 1 <= budget['control_timeout_seconds'] <= 60):
        raise ValueError('Round facts have an invalid original clock')
    for key in ('work_remaining_seconds', 'total_remaining_seconds'):
        number = budget[key]
        if number is not None and (type(number) not in (int, float) or not math.isfinite(number)):
            raise ValueError('Round budget requires finite remaining allowances')
    submitted = facts['submission']
    if (submitted['state'] not in ('not_recorded', 'prepared', 'unknown', 'submitted', 'rejected')
            or type(submitted['attempt_saved']) is not bool or type(submitted['result_saved']) is not bool):
        raise ValueError('Round facts have invalid original submission checkpoints')
    if (facts['execution']['state'] not in ('unknown', 'not_requested', 'requested', 'launch_consumed',
            'attempted', 'acknowledged', 'stop_observed', 'stopped')
            or not isinstance(facts['execution']['record_sha256'], dict)
            or set(facts['execution']['record_sha256']) - {'request', 'launch', 'attempt', 'ack', 'stopped'}):
        raise ValueError('Round execution projection has an invalid original record inventory')
    for digest in facts['execution']['record_sha256'].values():
        _digest(digest)
    if (not isinstance(submitted['workflow_id'], str) or not submitted['workflow_id']
            or (submitted['run_id'] is not None and (not isinstance(submitted['run_id'], str) or not submitted['run_id']))):
        raise ValueError('Round submission requires its original fixed Workflow and run identity')
    if submitted['intent_sha256'] is not None:
        _digest(submitted['intent_sha256'])
    if facts['runtime']['binding'] is not None:
        _exact(facts['runtime']['binding'], ('experiment_id', 'manifest_sha', 'candidate_sha', 'baseline_sha'), 'Round runtime Binding')
        _digest(facts['runtime']['binding']['manifest_sha'])
    for key in ('reap_record_observed', 'durable_stop_confirmed', 'executor_stop_confirmed'):
        if facts['execution'][key] is not None and type(facts['execution'][key]) is not bool:
            raise ValueError('Round execution facts require typed stop observations')
    for key in ('runtime', 'native', 'execution', 'evidence'):
        if not isinstance(value[key], dict):
            raise ValueError('Round observation requires each complete original reader value')
    runtime, native, execution = (value[key] for key in ('runtime', 'native', 'execution'))
    candidate, evidence = facts['candidate'], value['evidence']
    binding = evidence.get('binding')
    _exact(binding, ('experiment_id', 'manifest_sha', 'candidate_sha', 'baseline_sha'), 'Round evidence Binding')
    _exact(native.get('job'), ('binding', 'job_id'), 'Round native Job')
    if (candidate['experiment_id'] != binding['experiment_id'] or candidate['manifest_sha256'] != binding['manifest_sha']
            or evidence.get('project') != identity['project'] or evidence.get('experiment_id') != candidate['experiment_id']
            or evidence.get('project_revision') != candidate['project_revision'] or native['job']['binding'] != binding):
        raise ValueError('Round candidate differs from its complete original native and evidence binding')
    detail = runtime.get('status', runtime.get('outcome', {}))
    if (facts['runtime'] != {'state': 'queried', **{key: runtime.get(key) for key in
            ('workflow_id', 'run_id', 'temporal_status', 'terminal', 'phase')},
            'binding': detail.get('binding'), 'job_id': detail.get('job_id')}
            or facts['native'] != {'state': native.get('state'), 'job_id': native.get('job', {}).get('job_id')}
            or facts['execution']['record_sha256'] != execution.get('record_sha256')
            or facts['execution']['request_sha256'] != execution.get('record_sha256', {}).get('request')
            or any(facts['execution'][key] != execution.get(key) for key in
                   ('reap_record_observed', 'durable_stop_confirmed', 'executor_stop_confirmed'))):
        raise ValueError('Round facts differ from their complete original reader values')


def read_round_observation(ref: dict, *, home: Path, operation_id: str) -> dict:
    _exact(ref, ('path', 'sha256', 'bytes'), 'Round observation reference')
    expected = home / 'operations/training-cycles' / operation_id / 'helper/observation.json'
    if (not isinstance(operation_id, str) or re.fullmatch('[a-f0-9]{32}', operation_id) is None
            or ref['path'] != str(expected) or type(ref['bytes']) is not int or not 0 < ref['bytes'] <= ARTIFACT_LIMIT):
        raise ValueError('Round observation reference differs from its fixed original path or capacity')
    _digest(ref['sha256'])
    raw = resolve('read_raw', read_raw)(expected, ARTIFACT_LIMIT)
    if len(raw) != ref['bytes'] or hashlib.sha256(raw).hexdigest() != ref['sha256']:
        raise ValueError('Round observation differs from its complete original raw reference')
    value = _decode_record(raw)
    validate_round_observation(value)
    if value['identity']['operation_id'] != operation_id or value['identity']['control_home'] != str(home):
        raise ValueError('Round observation identity differs from its original path')
    return value


def _round_candidate_intent(intent, plan, admission, ordinal):
    """Bind the complete local intent, including an unborn prepare candidate."""
    authorization, project = admission.authorization, plan['project']
    resolve('validate_budget_binding', validate_budget_binding)(intent['budget'])
    admission.bind(intent, plan)
    expected = {'schema_version': 1, 'operation': 'start', 'control_home': authorization['control_home'],
        'project': project['id'], 'repo': project['repo'], 'execution': authorization['execution'],
        'registration_sha256': project['registration']['sha256'],
        'experiment_id': plan['definition']['candidates'][ordinal]['experiment_id'],
        'workflow_id': 'perf-experiment/' + plan['definition']['candidates'][ordinal]['experiment_id'],
        'project_revision': authorization['project_revision'], 'operation_id': intent['operation_id'],
        'observation': plan['admissions'][ordinal]['observation'], 'budget': intent['budget']}
    if (type(intent['schema_version']) is not int or type(intent['project_revision']) is not int
            or not isinstance(intent['operation_id'], str) or re.fullmatch('[a-f0-9]{32}', intent['operation_id']) is None
            or intent['budget']['controller']['ordinal'] != ordinal):
        raise ValueError('Round candidate has no original complete intent identity')
    _match(intent, expected, 'Complete original round candidate intent')


def _frozen_stage_sources(plan):
    """Authenticate both actual prepared stages at every current effect boundary."""
    if plan['definition']['execution_scope'] != D_SCOPE:
        return
    from ergora.training.materials import preparation_preview_body, relative
    execution = plan['project']['registration']['definition']['execution']
    state_root, config_root = Path(execution['state_directory']), Path(execution['config_directory'])
    for ordinal, choice in enumerate(plan['search']['plan']['choices']):
        for name in ('screen', 'full'):
            stage = choice['stages'][name]
            reference = plan['preparation_sources'][ordinal][name]
            expected_path = state_root / 'ergora/training-preparations' / (stage['experiment_id'] + '.intent.json')
            if reference['path'] != str(expected_path):
                raise ValueError('Stage preparation intent moved outside its original native identity')
            original = resolve('read_trial_reference', read_trial_reference)(reference)
            _match(preparation_preview_body(original), stage['native_plan'], 'Complete original native stage preparation preview')
            for path, text in stage['native_plan']['files'].items():
                raw = resolve('read_raw', read_raw)(state_root / relative(path), 16 * LIMIT)
                if raw != text.encode('utf-8'):
                    raise ValueError('Original prepared stage file changed: ' + path)
            admitted = plan['stage_admissions'][ordinal][name]['observation']
            for path, expected_sha in {**admitted['baseline_files'], **admitted['experiment']['files']}.items():
                prefix, path_relative = path.split('/', 1)
                root = state_root if prefix == 'state' else config_root if prefix == 'config' else None
                if root is None or hashlib.sha256(resolve('read_raw', read_raw)(root / relative(path_relative), 16 * LIMIT)).hexdigest() != expected_sha:
                    raise ValueError('Original prepared stage source inventory changed: ' + path)


def _frozen_cycle_materials(plan, directory):
    if plan['definition']['execution_scope'] != D_SCOPE:
        return
    from ergora.storage.assets import inventory_tree
    observed = {}
    for name in ('search', 'analyst'):
        _, files, _ = inventory_tree(directory / name, max_directories=1000, max_depth=48)
        observed.update({name + '/' + key: item for key, item in files.items()})
    _match(observed, plan['material_files'], 'Complete frozen search and analyst material')


def _round_authority(plan, admission, ready):
    """Read the exact original authorization, plan, ready and compute window."""
    authorization, sha = admission.authorization, admission._sha
    if type(authorization['schema_version']) is not int or authorization['schema_version'] != 5:
        raise ValueError('Complete round authentication requires the original schema3 authorization')
    if sha({key: value for key, value in authorization.items() if key != 'sha256'}) != authorization['sha256']:
        raise ValueError('Complete round authorization changed its original canonical SHA256')
    admission._authorization()
    raw_plan = resolve('read_raw', read_raw)(admission.directory / 'cycle.json', ARTIFACT_LIMIT)
    if hashlib.sha256(raw_plan).hexdigest() != authorization['input_sha256'] or _decode_record(raw_plan) != plan:
        raise ValueError('Complete original cycle input changed')
    _frozen_cycle_materials(plan, admission.directory)
    project, policy = plan['project'], plan['definition']['budget']
    if (plan['control_home'] != authorization['control_home'] or project['id'] != authorization['project']
            or project['revision'] != authorization['project_revision']
            or project['registration']['definition']['execution'] != authorization['execution']
            or project['registration']['operation_id'] != authorization['registration']['operation_id']):
        raise ValueError('Original round authorization differs from its registered project')
    _match(_decode_record(resolve('read_raw', read_raw)(admission.directory / 'ready.json')), ready, 'Original cycle ready')
    _match(ready, {'schema_version': 1, 'kind': 'training-cycle-ready',
        'authorization_sha256': authorization['sha256'], 'admissions_sha256': sha(plan['admissions']),
        'project_revision': authorization['project_revision'], 'checked_at': ready['checked_at']}, 'Complete cycle ready')
    checked = datetime.fromisoformat(ready['checked_at'])
    if (checked.utcoffset() != timedelta(0) or checked.isoformat() != ready['checked_at']
            or not datetime.fromisoformat(authorization['clock']['authorized_at']) <= checked
                < datetime.fromisoformat(authorization['clock']['deadline_at']) - timedelta(seconds=policy['cleanup_seconds'])):
        raise ValueError('Original cycle ready is outside its computation window')
    admission.validate_lock()

    def active():
        admission.check()
        if budget_clock.remaining(authorization['clock'], policy['wall_seconds'], policy['cleanup_seconds']) <= 0:
            raise ValueError('Original round authentication computation allowance is exhausted')

    active()
    return raw_plan, active
