"""Immutable local dispatch evidence and validation for an active Campaign."""

import errno
import hashlib
import json
import os
import re
import stat
import tempfile
from copy import deepcopy
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

from ergora.definitions.bundles import parse_json
from ergora.development.envelopes import identity
from ergora.development.verification import validate_fixed_check_locator, validate_fixed_check_source
from ergora.storage.assets import decode_record, fsync_directory

WORKFLOW_TYPE = 'ErgoraCampaign'
OPENING_MEMO = 'ergora.campaign.opening_sha256'
ATTEMPT_MEMO = 'ergora.campaign.attempt_sha256'
MAX_PLAN_BYTES = 65_536
MAX_RECORD_BYTES = 2 * MAX_PLAN_BYTES
MAX_FIXED_TASKS = 8
FIXED_TASK_UPDATE_PREFIX = 'ergora-campaign-check:'
FIXED_OWNER_UPDATE_PREFIX = 'ergora-campaign-owner-check:'
CHECK_WAKE_SOURCES = ('manual_update', 'owner_update')
ROLLOVER_UPDATE_PREFIX = 'ergora-campaign-rollover:'
ACCEPTANCE_UPDATE_PREFIX = 'ergora-campaign-acceptance:'
CLAIM_UPDATE_PREFIX = 'ergora-campaign-claim:'
MAX_ACCEPTANCE_CONTRACTS = 8
MAX_ACCEPTANCE_DECISIONS = 32
MAX_ACCEPTANCE_CLAIMS = 32
ACCEPTANCE_WORK_UNIT_DISPOSITIONS = (
    'accepted_work_unit',
    'rejected_variant_closed',
    'inconclusive_retained',
    'failed_attempt_retained',
    'awaiting_dispatch_decision',
)
ACCEPTANCE_NON_ACCEPTING_DISPOSITIONS = frozenset({
    'rejected_variant_closed',
    'inconclusive_retained',
    'failed_attempt_retained',
    'awaiting_dispatch_decision',
})
ACCEPTANCE_PARENT_OUTCOMES = (
    'accepted',
    'closed_legitimately',
    'open_with_successors',
    'open_waiting',
)
ACCEPTANCE_TERMINAL_OUTCOMES = frozenset({'accepted', 'closed_legitimately'})
ACCEPTANCE_PRODUCER_ROLES = (
    'fixed_check_owner',
    'work_unit_owner',
    'specialist',
    'ci_provider',
    'reviewer',
    'human_approver',
    'campaign_owner',
)
ACCEPTANCE_EVIDENCE_IDENTITY_FIELDS = (
    'producer',
    'producer_role',
    'task_id',
    'work_unit_id',
    'attempt_id',
    'receipt_sha256',
    'scope',
    'head_sha',
    'candidate_sha',
    'plan_sha256',
    'decision_id',
)
FIXED_CHECK_LOCATOR = ('operation_id', 'request_file_sha256', 'job_sha256', 'candidate_sha')
FIXED_CHECK_TERMINAL = ('receipt_sha256', 'fixed_results_sha256')
FIXED_TASK_LOCATOR = (*FIXED_CHECK_LOCATOR, 'project_revision', 'job_id', 'authorization_sha256', 'verification_sha256')
FIXED_TASK_SOURCE = (*FIXED_TASK_LOCATOR, *FIXED_CHECK_TERMINAL)
PENDING_JOB_STATES = ('queued', 'attempted')
READBACK_CLEANUP_SECONDS = 0.8
READBACK_ACTIVITY = 'ergora_campaign_fixed_check_readback'
FIXED_CHECK_RECOVERY_ACTIVITY = 'ergora_campaign_fixed_check_receipt_recovery'
TRAINING_READBACK_ACTIVITY = 'ergora_campaign_training_full_result_readback'
TRAINING_RESULT_SOURCE = 'training_full_result'
FULL_RESULT_RECOVERY_ACTIVITY = 'ergora_campaign_training_full_result_recover_receipt'
FULL_RESULT_REOBSERVATION_ACTIVITY = 'ergora_campaign_training_full_result_reobserve'
TRAINING_RESULT_DIGESTS = ('native_result_sha256', 'reap_record_sha256', 'terminal_output_sha256',
                           'gate_report_sha256', 'evidence_sha256', 'tracking_attempt_sha256')
TRAINING_SCREEN_ACTIVITY = 'ergora_campaign_training_screen_result_readback'
TRAINING_SCREEN_SOURCE = 'training_screen_result'
SCREEN_OWNER_NOTICE_SIGNAL = 'ergora_campaign_screen_owner_notice'
SCREEN_OWNER_NOTICE_RECORD = 'screen-owner-notice'
EXTERNAL_NOTICE_RECORD = 'external-owner-notice'
SCREEN_OWNER_NOTICE_ACTIVITY = 'ergora_campaign_check_screen_owner_notice'
SCREEN_RESULT_RECOVERY_ACTIVITY = 'ergora_campaign_training_screen_result_recover_receipt'
TRAINING_SCREEN_DIGESTS = ('native_result_sha256', 'screen_result_sha256', 'terminal_output_sha256',
                           'reap_record_sha256', 'clock_sha256')
TRAINING_SCREEN_PROOF = ('native_result_state', 'decision', 'performance_state', 'verification_experiment_id',
                         'full_execution_authorized', 'diagnostics')
TRAINING_GPU_RELEASE_ACTIVITY = 'ergora_campaign_training_gpu_release_readback'
TRAINING_GPU_RELEASE_SOURCE = 'training_gpu_release'
RELEASE_RECOVERY_ACTIVITY = 'ergora_campaign_recover_training_gpu_release'
READBACK_ALREADY_ADMITTED = 'readback_already_admitted'
RECIPIENT_ACTIVITY = 'ergora_campaign_codex_recipient'
ASSIGNMENT_ATTEMPT = 'assignment-attempt'
ASSIGNMENT_REFUSAL = 'assignment-refusal'
# Last whole UTC second supported by both Python datetime and protobuf Timestamp.
MAX_EXPIRY = 253_402_300_799


def safe_id(value):
    return isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}', value) is not None


def sha256(value):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value) is not None


def uuid_text(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value
    except ValueError:
        return False


def workflow_id(project, campaign):
    return f'ergora-campaign:{project}:{campaign}'


def worker_queue(project, campaign, scheduler, creation_id):
    suffix = identity({'queue': scheduler['task_queue'], 'creation_id': creation_id})
    return f'ergora-campaign-{project}-{campaign}-{suffix}'


def project_selection(state, project, revision, *, plan=None):
    """Read the scheduler and published registration for the approved project revision."""
    from ergora.configuration import projects, registrations

    if project['revision'] != revision:
        raise ValueError('Project revision changed; use the original approved revision before dispatch')
    if (plan is not None and training_readback_task(readback_task({'plan': plan}))
            and 'training-optimization' not in project.get('registration', {}).get('definition', {}).get('templates', ())):
        raise ValueError('Campaign training result requires the selected registered training project')
    config = projects.effective_configuration(project)
    scheduler = config['layers']['scheduler']
    if scheduler['source']['kind'] != 'project' or scheduler['binding']['tool'] != 'temporal':
        raise ValueError('Campaign creation requires an explicitly bound Temporal scheduler')
    if not scheduler['validation']['valid']:
        raise ValueError(scheduler['validation']['error'])
    return {'registration': registrations.publication_identity(state.root, project),
            'configuration_sha256': config['sha256'], 'scheduler': scheduler['binding']}


def verify_registration(state, opening):
    """Verify the original published registration for this saved campaign."""
    from ergora.configuration import registrations

    selected = opening['registration']
    original = registrations.published_project(state.root, opening['project'], selected['operation_id'],
                                               selected['intent_sha256'])
    if original['registration']['sha256'] != selected['sha256'] or original['revision'] > opening['project_revision']:
        raise ValueError('Campaign original registration identity differs')
    return original


def require_check_project(state, opening):
    """Return the same project snapshot that matches the original fixed-check authority."""
    project = state.project(opening['project'])
    selected = project_selection(state, project, opening['project_revision'], plan=opening['plan'])
    if any(opening[key] != value for key, value in selected.items()):
        raise ValueError('Original project registration or scheduler changed before task observation')
    return project


def _validate_goal_policy(plan):
    policy = plan['goal_policy']
    if not isinstance(policy, dict) or policy.keys() != {'parent_task_id'} or not safe_id(policy['parent_task_id']):
        raise ValueError('Campaign goal_policy requires an exact parent_task_id')
    tasks = plan.get('tasks', [])
    if (len(tasks) != 1 or training_readback_task(tasks[0]) or 'readback' in tasks[0] or 'assignment' in plan):
        raise ValueError('Campaign Goal Mode requires one manually observed fixed-check task')
    contracts = plan.get('acceptance_contracts', [])
    if len(contracts) != 1 or contracts[0]['parent_task_id'] != policy['parent_task_id']:
        raise ValueError('Campaign Goal Mode requires the selected frozen acceptance contract')
    task_ids = [tasks[0]['task_id']]
    if contracts[0].get('task_ids') != task_ids or contracts[0].get('required_work_units') != task_ids:
        raise ValueError('Campaign Goal Mode acceptance must require the original fixed-check work unit')


def validate_plan(plan):
    required = {'schema_version', 'goal', 'acceptance', 'baseline_commit', 'evidence_format', 'limits'}
    optional = {'tasks', 'rollover', 'assignment', 'acceptance_contracts', 'goal_policy'}
    if (not isinstance(plan, dict) or set(plan) - optional != required
            or type(plan['schema_version']) is not int or plan['schema_version'] != 1):
        raise ValueError('Campaign plan requires schema_version 1 and the complete record-only fields')
    for name in ('goal', 'acceptance', 'evidence_format'):
        if not isinstance(plan[name], str) or not plan[name].strip() or '\0' in plan[name]:
            raise ValueError(f'Campaign plan {name} must be nonempty text')
    if (not isinstance(plan['baseline_commit'], str)
            or re.fullmatch(r'[0-9a-f]{40}(?:[0-9a-f]{24})?', plan['baseline_commit']) is None):
        raise ValueError('Campaign baseline_commit requires a full lowercase Git object ID')
    limits = plan['limits']
    if (not isinstance(limits, dict) or set(limits) != {'expires_at'} or type(limits['expires_at']) is not int
            or not 1 <= limits['expires_at'] <= MAX_EXPIRY):
        raise ValueError('Campaign expiry requires a representable absolute UTC Unix second')
    if 'tasks' in plan:
        validate_tasks(plan['tasks'])
        task = readback_task({'plan': plan})
        if task is not None and task['readback']['deadline_at'] > limits['expires_at']:
            raise ValueError('Campaign readback window exceeds the original expiry')
    if 'rollover' in plan and (plan['rollover'] is not True or rollover_task({'plan': plan}) is None):
        raise ValueError('Campaign rollover requires one manually observed pending fixed check')
    if 'acceptance_contracts' in plan:
        if 'rollover' in plan:
            raise ValueError('Campaign acceptance contracts require a single original Run')
        validate_acceptance_contracts(plan['acceptance_contracts'], plan.get('tasks', ()))
    if 'assignment' in plan:
        validate_assignment(plan)
    if 'goal_policy' in plan:
        _validate_goal_policy(plan)
    # Also rejects unpaired Unicode surrogates before an intent can be saved.
    identity(plan)


def validate_tasks(tasks):
    if not isinstance(tasks, list) or not 1 <= len(tasks) <= MAX_FIXED_TASKS:
        raise ValueError(f'Campaign plan requires 1–{MAX_FIXED_TASKS} original tasks when configured')
    dependencies = {}
    scheduled = False
    for task in tasks:
        optional = {'readback', 'recipient', 'wake_on_observe', 'wake_on_owner_notice', 'arm_wait_on_worker',
                    'owner_notice_through_deadline', 'admit_completed_before_first_wait', 'wake_on_screen_owner_notice',
                    'recover_fixed_check_receipt', 'recover_screen_receipt',
                    'recover_release_receipt', 'recover_full_result_receipt', 'reobserve_full_result_after_reader_loss',
                    'github_actions_notice'}
        if not isinstance(task, dict) or task.keys() - optional != {'task_id', 'depends_on', 'source'}:
            raise ValueError('Campaign task requires task_id, depends_on and an exact source')
        task_id, parents, source = task['task_id'], task['depends_on'], task['source']
        if not safe_id(task_id) or task_id in dependencies:
            raise ValueError('Campaign task requires a unique safe ID')
        if not isinstance(parents, list) or not all(safe_id(item) for item in parents) or len(set(parents)) != len(parents):
            raise ValueError('Campaign task dependencies require distinct safe IDs')
        if training_readback_task(task):
            source_keys = {'kind', 'locator'}
            if 'wait_for_live' in source:
                if source['kind'] != TRAINING_RESULT_SOURCE or source['wait_for_live'] is not True:
                    raise ValueError('Campaign live wait requires an explicitly selected managed full training result')
                source_keys.add('wait_for_live')
            if (parents or 'readback' not in task or 'wake_on_observe' in task
                    or source.keys() != source_keys or not isinstance(source['locator'], dict)):
                raise ValueError('Campaign training result requires one root task with a guarded readback and exact locator')
            try:
                training_readback_action(task)
            except TypeError as error:
                raise ValueError('Campaign training result requires the complete original locator') from error
            pending = True
        else:
            pending = isinstance(source, dict) and source.get('pending') is True
            required = {*FIXED_TASK_LOCATOR, 'pending'} if pending else set(FIXED_TASK_SOURCE)
            if (not isinstance(source, dict) or source.keys() != required
                    or type(source['project_revision']) is not int or source['project_revision'] < 1
                    or not isinstance(source['job_id'], str) or re.fullmatch(r'check-[0-9a-f]{40}-[0-9a-f]{24}', source['job_id']) is None
                    or not all(sha256(source[key]) for key in ('authorization_sha256', 'verification_sha256'))):
                raise ValueError('Campaign task source requires the exact original fixed-check Job identity')
            locator = {key: source[key] for key in FIXED_CHECK_LOCATOR}
            if pending:
                validate_fixed_check_locator(locator)
            else:
                validate_fixed_check_source({**locator, **{key: source[key] for key in FIXED_CHECK_TERMINAL}})
        if 'readback' in task:
            window = task['readback']
            if (scheduled or not pending or not isinstance(window, dict) or window.keys() != {'due_at', 'deadline_at'}
                    or type(window['due_at']) is not int or type(window['deadline_at']) is not int
                    or not 1 <= window['due_at'] < window['deadline_at'] <= MAX_EXPIRY):
                raise ValueError('Campaign admits one original readback window on an explicitly pending task')
            scheduled = True
        if 'recipient' in task:
            validate_recipient(task['recipient'])
            if 'readback' not in task:
                raise ValueError('Campaign Codex recipient requires the selected original timed readback')
        if 'wake_on_observe' in task and (task['wake_on_observe'] is not True or 'recipient' not in task):
            raise ValueError('Campaign manual wake requires an explicitly enabled original timed recipient')
        if 'wake_on_owner_notice' in task and (task['wake_on_owner_notice'] is not True
                or task.get('wake_on_observe') is not True or training_readback_task(task)):
            raise ValueError('Campaign owner notification requires the selected common fixed-check wake')
        if 'arm_wait_on_worker' in task and (task['arm_wait_on_worker'] is not True
                or task.get('wake_on_owner_notice') is not True or parents):
            raise ValueError('Campaign Worker arming requires an explicitly selected root fixed-check owner notice')
        if 'owner_notice_through_deadline' in task and (task['owner_notice_through_deadline'] is not True
                or task.get('arm_wait_on_worker') is not True):
            raise ValueError('Campaign extended owner notice requires an explicitly selected automatic first wait')
        if 'github_actions_notice' in task:
            if (task.get('owner_notice_through_deadline') is not True
                    or task.get('admit_completed_before_first_wait') is not True):
                raise ValueError('GitHub Actions notice requires observation through the original deadline '
                                 'and admission of a completed first observation')
            from ergora.campaigns.github_actions_notice import validate_source

            validate_source(task['github_actions_notice'])
        if 'admit_completed_before_first_wait' in task and (
                task['admit_completed_before_first_wait'] is not True or task.get('arm_wait_on_worker') is not True):
            raise ValueError('Campaign completed first observation requires automatic fixed-check owner observation')
        if 'wake_on_screen_owner_notice' in task and (not screen_owner_notice_task(task) or 'recipient' not in task):
            raise ValueError('Campaign screen owner notification requires the selected original screen and recipient')
        if 'recover_fixed_check_receipt' in task and (task['recover_fixed_check_receipt'] is not True
                or task.get('wake_on_observe') is not True or training_readback_task(task)):
            raise ValueError('Campaign fixed-check receipt recovery requires the selected common fixed-check wake')
        if 'recover_release_receipt' in task and (task['recover_release_receipt'] is not True
                or not training_gpu_release_task(task) or 'recipient' not in task):
            raise ValueError('Campaign receipt recovery requires the selected original GPU release and recipient')
        if 'recover_screen_receipt' in task and (task['recover_screen_receipt'] is not True
                or not training_screen_task(task) or 'recipient' not in task):
            raise ValueError('Campaign receipt recovery requires the selected original training screen and recipient')
        if 'recover_full_result_receipt' in task and (task['recover_full_result_receipt'] is not True
                or not training_readback_task(task) or source['kind'] != TRAINING_RESULT_SOURCE or 'recipient' not in task):
            raise ValueError('Campaign receipt recovery requires the selected original full training result and recipient')
        if 'reobserve_full_result_after_reader_loss' in task and (not reobservation_task(task)
                or not training_readback_task(task) or source['kind'] != TRAINING_RESULT_SOURCE
                or source.get('wait_for_live') is not True or 'recipient' not in task
                or 'recover_full_result_receipt' in task):
            raise ValueError('Campaign re-observation requires a selected live full-result wait and recipient')
        dependencies[task_id] = parents
    if any(parent not in dependencies for parents in dependencies.values() for parent in parents):
        raise ValueError('Campaign task dependency is absent from the frozen plan')
    try:
        TopologicalSorter(dependencies).prepare()
    except CycleError as error:
        raise ValueError('Campaign task dependencies contain a cycle') from error


def tasks_by_id(opening):
    return {task['task_id']: task for task in opening['plan'].get('tasks', ())}


def training_readback_task(task):
    return task is not None and isinstance(task['source'], dict) and task['source'].get('kind') in (
        TRAINING_RESULT_SOURCE, TRAINING_SCREEN_SOURCE, TRAINING_GPU_RELEASE_SOURCE)


def training_screen_task(task):
    return training_readback_task(task) and task['source']['kind'] == TRAINING_SCREEN_SOURCE


def screen_owner_notice_task(task):
    return training_screen_task(task) and task.get('wake_on_screen_owner_notice') is True


def screen_owner_notice(opening, run_id, task, reap_sha):
    if not screen_owner_notice_task(task) or not sha256(reap_sha):
        raise ValueError('Campaign screen notice requires its selected original reap digest')
    return {'opening_sha256': identity(opening), 'run_id': run_id, 'task_id': task['task_id'],
            'source_sha256': identity(task['source']), 'reap_record_sha256': reap_sha}


def require_screen_owner_notice(opening, run_id, task, notice):
    if (not isinstance(notice, dict)
            or notice != screen_owner_notice(opening, run_id, task, notice.get('reap_record_sha256'))):
        raise ValueError('Campaign screen notice differs from the frozen original source')
    return notice


def screen_owner_notice_activity_id(notice):
    return SCREEN_OWNER_NOTICE_RECORD + ':' + identity(notice)


def screen_owner_reap_digest(registered, task):
    from ergora.training.execution_protocol import PROTOCOL, read_raw

    locator = task['source']['locator']
    root = Path(registered['registration']['definition']['execution']['state_directory'])
    folder = root / 'training/jobs' / locator['experiment_id'] / 'managed-execution'
    raw = read_raw(folder / 'stopped.json')
    attempt = read_raw(folder / 'attempt.json')
    reap = decode_record(raw)
    if (hashlib.sha256(attempt).hexdigest() != locator['attempt_sha256']
            or reap.get('kind') != 'training-execution-stopped' or reap.get('protocol') != PROTOCOL
            or reap.get('attempt_sha256') != identity(decode_record(attempt))):
        raise ValueError('Campaign screen notice requires the reap from its original native attempt')
    return hashlib.sha256(raw).hexdigest()


def training_gpu_release_task(task):
    return training_readback_task(task) and task['source']['kind'] == TRAINING_GPU_RELEASE_SOURCE


def training_readback_action(task):
    if training_gpu_release_task(task):
        from ergora.runtime.action_observations import TrainingGpuRelease

        return TrainingGpuRelease(**task['source']['locator'])
    if training_screen_task(task):
        from ergora.runtime.action_observations import TrainingScreenDecision

        return TrainingScreenDecision(**task['source']['locator'])
    from ergora.runtime.action_observations import TrainingFullResult

    return TrainingFullResult(**task['source']['locator'], wait_for_live=task['source'].get('wait_for_live', False))


def has_pending_checks(opening):
    return any(task['source'].get('pending') is True for task in tasks_by_id(opening).values())


def rollover_task(opening):
    plan = opening['plan']
    tasks = plan.get('tasks', ())
    if plan.get('rollover') is True and len(tasks) == 1:
        task = tasks[0]
        if task['source'].get('pending') is True and 'readback' not in task and 'recipient' not in task:
            return task
    return None


def readback_task(opening):
    return next((task for task in opening['plan'].get('tasks', ()) if 'readback' in task), None)


def fixed_owner_cutoff(task):
    window = task['readback']
    if task.get('owner_notice_through_deadline') is True:
        return window['deadline_at'] - READBACK_CLEANUP_SECONDS
    return window['due_at']


def external_notice_scope(opening, run_id, task):
    return {'kind': 'github_actions', 'opening_sha256': identity(opening), 'run_id': run_id,
            'task_id': task['task_id'], 'source_sha256': identity(task['source'])}


def read_external_notice_payload(path):
    return _bytes(path, MAX_RECORD_BYTES)


def readback_activity(task):
    if training_gpu_release_task(task):
        return TRAINING_GPU_RELEASE_ACTIVITY
    if training_screen_task(task):
        return TRAINING_SCREEN_ACTIVITY
    return TRAINING_READBACK_ACTIVITY if training_readback_task(task) else READBACK_ACTIVITY


def local_readback_stop(opening):
    return recipient_task(opening) is not None or training_readback_task(readback_task(opening))


def validate_recipient(recipient):
    if (not isinstance(recipient, dict)
            or recipient.keys() != {'session_id', 'parent_run_id', 'intent_id', 'prompt', 'timeout_seconds'}
            or not all(safe_id(recipient[key]) for key in ('session_id', 'parent_run_id', 'intent_id'))
            or not isinstance(recipient['prompt'], str) or not recipient['prompt'].strip() or '\0' in recipient['prompt']
            or type(recipient['timeout_seconds']) is not int or not 1 <= recipient['timeout_seconds'] <= 3600):
        raise ValueError('Campaign Codex recipient requires an exact session, parent, intent, prompt and bounded timeout')


def recipient_task(opening):
    task = readback_task(opening)
    return task if task is not None and 'recipient' in task else None


def assignment_task(opening):
    return opening['plan'].get('assignment', {}).get('next_task')


def recipient_delivery_attempts(opening, intent):
    if not intent['wake_id'].startswith('codex-assignment:'):
        return 1
    assigned = assignment_task(opening)
    return 2 if assigned is not None and 'successor' in assigned and assigned['task_id'] == intent.get('task_id') else 1


def training_assignment_task(opening):
    task = recipient_task(opening)
    if task is not None and assignment_task(opening) is not None:
        source = task['source']
        if source.get('kind') == TRAINING_RESULT_SOURCE and source.get('wait_for_live') is True:
            return task
    return None


def validate_assignment(plan):
    assignment = plan['assignment']
    first = recipient_task({'plan': plan})
    if (first is None or 'rollover' in plan or not isinstance(assignment, dict)
            or assignment.keys() != {'assignee', 'waiting_task_id', 'next_task'}
            or assignment['waiting_task_id'] != first['task_id']):
        raise ValueError('Campaign assignment requires the original selected waiting task')
    if training_readback_task(first) and training_assignment_task({'plan': plan}) is None:
        raise ValueError('Campaign training assignment requires the selected managed full-result live wait')
    assignee, task = assignment['assignee'], assignment['next_task']
    if (not isinstance(assignee, dict) or assignee.keys() != {'role', 'generation'}
            or not safe_id(assignee['role']) or type(assignee['generation']) is not int or assignee['generation'] < 1):
        raise ValueError('Campaign assignment requires one exact role and permission generation')
    if (not isinstance(task, dict) or task.keys() - {'successor'} != {'task_id', 'recipient'} or not safe_id(task['task_id'])
            or task['task_id'] in tasks_by_id({'plan': plan})):
        raise ValueError('Campaign assignment requires a distinct independent task ID')
    validate_recipient(task['recipient'])
    if task['recipient']['session_id'] == first['recipient']['session_id']:
        raise ValueError('Campaign independent task requires a separately selected native session')
    if 'successor' in task:
        if training_readback_task(first) or first.get('arm_wait_on_worker') is True:
            raise ValueError('Campaign assignment successor requires a fixed check with an explicit waiting observation')
        selected = task['successor']
        contracts = acceptance_contracts_by_id({'plan': plan})
        if (not isinstance(selected, dict) or selected.keys() != {'parent_task_id', 'obligation_id', 'scope'}
                or not safe_id(selected['parent_task_id']) or not safe_id(selected['obligation_id'])
                or not _nonblank_text(selected['scope'])
                or selected['parent_task_id'] not in contracts
                or selected['obligation_id'] not in contracts[selected['parent_task_id']]['declared_obligations']):
            raise ValueError('Campaign assignment successor must select a declared acceptance obligation')


def require_recipient_binding(binding):
    paths = ('source_executable', 'payload_executable')
    if (not isinstance(binding, dict)
            or binding.keys() != {*paths, 'context_digest', 'role', 'native_id', 'payload_sha256', 'device', 'inode', 'size'}
            or not all(isinstance(binding[key], str) and Path(binding[key]).is_absolute() and '\0' not in binding[key] for key in paths)
            or not safe_id(binding['role']) or not uuid_text(binding['native_id'])
            or not sha256(binding['context_digest']) or not sha256(binding['payload_sha256'])
            or any(type(binding[key]) is not int or binding[key] <= 0 for key in ('device', 'inode', 'size'))):
        raise ValueError('Campaign Codex recipient lacks the original native context and executable binding')


def wake_intent(opening, run_id, task, readback):
    scope = {'opening_sha256': identity(opening), 'workflow_id': opening['workflow_id'], 'run_id': run_id,
             'task_id': task['task_id'], 'source': readback, 'expires_at': opening['plan']['limits']['expires_at']}
    return {'wake_id': 'codex-recipient:' + identity(scope), **scope}


def require_assignment_bindings(first, independent, role):
    require_recipient_binding(first)
    require_recipient_binding(independent)
    if first['role'] != role or independent['role'] != role:
        raise ValueError('Campaign assignment bindings differ from the one frozen assignee')
    if first['native_id'] == independent['native_id']:
        raise ValueError('Campaign assignment requires two distinct native threads')


def require_training_assignment_wait(opening, receipt):
    task = training_assignment_task(opening)
    if task is None:
        raise ValueError('Campaign did not select a managed training assignment wait')
    expected = {'status': 'verified_pending', 'project': opening['project'],
                'project_revision': opening['project_revision'],
                'registration_sha256': opening['registration']['sha256'], 'locator': task['source']['locator']}
    if (not isinstance(receipt, dict) or receipt.keys() != {*expected, 'launch_sha256', 'acknowledgement_sha256'}
            or identity({key: receipt[key] for key in expected}) != identity(expected)
            or not all(sha256(receipt[key]) for key in ('launch_sha256', 'acknowledgement_sha256'))):
        raise ValueError('Campaign training assignment differs from its exact original pending attempt')
    return receipt


def assignment_intent(opening, run_id, waiting=None):
    assignment = opening['plan']['assignment']
    if training_assignment_task(opening) is not None:
        waiting = require_training_assignment_wait(opening, opening.get('training_wait'))
    assert waiting is not None
    source = {'waiting_task_id': assignment['waiting_task_id'], 'waiting_receipt_sha256': identity(waiting)}
    scope = {'opening_sha256': identity(opening), 'workflow_id': opening['workflow_id'], 'run_id': run_id,
             'task_id': assignment['next_task']['task_id'], 'source': source,
             'expires_at': opening['plan']['limits']['expires_at']}
    return {'wake_id': 'codex-assignment:' + identity(scope), **scope}


def is_completed_first_owner_notice(task, update_id, job):
    return (task.get('admit_completed_before_first_wait') is True
            and isinstance(update_id, str) and update_id.startswith(FIXED_OWNER_UPDATE_PREFIX)
            and isinstance(job, dict) and job.get('status') == 'succeeded' and 'waiting_receipt_sha256' not in job)


def check_wake_source(task, waiting, receipt):
    job = receipt.get('job', {}) if receipt is not None else {}
    update_id = receipt.get('update_id') if receipt is not None else None
    waiting_digest = identity(waiting) if waiting is not None else None
    if (task.get('wake_on_observe') is not True or receipt is None or not isinstance(update_id, str)
            or receipt.get('decision') != 'observed' or receipt.get('task_id') != task['task_id']
            or job.get('status') != 'succeeded' or job.get('waiting_receipt_sha256') != waiting_digest
            or (waiting is None and not is_completed_first_owner_notice(task, update_id, job))
            or (waiting is not None and (waiting.get('decision') != 'waiting_job'
                                         or waiting.get('task_id') != task['task_id']
                                         or waiting.get('run_id') != receipt.get('run_id')))):
        raise ValueError('Campaign check wake requires its original accepted wait and terminal Update')
    kind = 'owner_update' if update_id.startswith(FIXED_OWNER_UPDATE_PREFIX) else 'manual_update'
    return {'kind': kind, 'update_id': update_id,
            **({'waiting_receipt_sha256': waiting_digest} if waiting is not None else {}),
            'observation_sha256': receipt['observation_sha256'], **{key: job[key] for key in FIXED_CHECK_TERMINAL}}


def readback_ready_tasks(task, readback):
    if (task is not None and (task.get('wake_on_observe') is True or training_readback_task(task))
            and readback.get('status') == 'available'):
        return {task['task_id']}
    return set()


def same_check_observation(first, second):
    return all(first[key] == second.get(key) for key in ('observation_sha256', *FIXED_CHECK_TERMINAL))


def readback_grant(opening, run_id, task, waiting):
    common = {'opening_sha256': identity(opening), 'run_id': run_id, 'task_id': task['task_id']}
    if training_readback_task(task):
        if task['source']['kind'] != TRAINING_RESULT_SOURCE:
            common['source_kind'] = task['source']['kind']
        return {**common, 'source_sha256': identity(task['source']), **task['readback']}
    return {**common, 'waiting_receipt_sha256': identity(waiting), **task['readback']}


def readback_id(grant):
    match grant.get('source_kind'):
        case 'training_gpu_release':
            return 'training-gpu-release-readback:' + identity(grant)
        case 'training_screen_result':
            return 'training-screen-result-readback:' + identity(grant)
    prefix = 'training-full-result-readback:' if 'source_sha256' in grant else 'fixed-check-readback:'
    return prefix + identity(grant)


def receipt_recovery_activity(task):
    if task is not None:
        if task.get('recover_fixed_check_receipt') is True:
            return FIXED_CHECK_RECOVERY_ACTIVITY
        if task.get('recover_release_receipt') is True:
            return RELEASE_RECOVERY_ACTIVITY
        if task.get('recover_screen_receipt') is True:
            return SCREEN_RESULT_RECOVERY_ACTIVITY
        if task.get('recover_full_result_receipt') is True:
            return FULL_RESULT_RECOVERY_ACTIVITY


def receipt_recovery_id(grant):
    if 'waiting_receipt_sha256' in grant:
        prefix = 'fixed-check-receipt-recovery:'
    else:
        prefix = {TRAINING_GPU_RELEASE_SOURCE: 'training-gpu-release-recovery:',
                  TRAINING_SCREEN_SOURCE: 'training-screen-result-recovery:'}.get(
                      grant.get('source_kind'), 'training-full-result-recovery:')
    return prefix + identity(grant)


def readback_reports_terminal(task):
    return task is not None and (task['source'].get('kind') == TRAINING_RESULT_SOURCE
                                 or receipt_recovery_activity(task) in (FIXED_CHECK_RECOVERY_ACTIVITY,
                                                                        SCREEN_RESULT_RECOVERY_ACTIVITY))


def receipt_recovery_proof(grant, reply):
    if (not isinstance(reply, dict)
            or reply.keys() != {'recovery_activity_id', 'recovery_receipt_sha256', 'original_result'}
            or reply['recovery_activity_id'] != receipt_recovery_id(grant)
            or not sha256(reply['recovery_receipt_sha256'])):
        raise ValueError('Campaign receipt recovery differs from the original read grant')
    return {field: reply[field] for field in ('recovery_activity_id', 'recovery_receipt_sha256')}


def reobservation_task(task):
    return task is not None and task.get('reobserve_full_result_after_reader_loss') is True


def reobservation_id(grant):
    return 'training-full-result-reobservation:' + identity(grant)


def readback_followup_activity(task):
    return FULL_RESULT_REOBSERVATION_ACTIVITY if reobservation_task(task) else receipt_recovery_activity(task)


def readback_followup_id(task, grant):
    return reobservation_id(grant) if reobservation_task(task) else receipt_recovery_id(grant)


def readback_followup_result(task, grant, reply):
    if not reobservation_task(task):
        return receipt_recovery_proof(grant, reply), reply['original_result'], readback_id(grant)
    activity_id = reobservation_id(grant)
    fields = ('reobservation_activity_id', 'reobservation_interruption_sha256')
    if (not isinstance(reply, dict) or reply.keys() != {*fields, 'reobserved_result'}
            or reply['reobservation_activity_id'] != activity_id or not sha256(reply['reobservation_interruption_sha256'])):
        raise ValueError('Campaign re-observation differs from the original read grant')
    return {field: reply[field] for field in fields}, reply['reobserved_result'], activity_id


def readback_reference(grant):
    field = 'source_sha256' if 'source_sha256' in grant else 'waiting_receipt_sha256'
    if 'source_kind' in grant:
        return {field: grant[field], 'source_kind': grant['source_kind']}
    return {field: grant[field]}


def _training_lease_matches(observation, attempt_sha256):
    # The training reader rechecks the original owner. The Campaign only
    # preserves that observation with its own original result and attempt.
    lease = observation['local_gpu_lease']
    if lease is None:
        return True
    if (not isinstance(lease, dict) or lease.get('read_only') is not True or not safe_id(lease.get('status'))
            or lease.get('attempt_sha256', attempt_sha256) != attempt_sha256):
        return False
    if lease['status'] == 'released':
        return (lease.get('attempt_sha256') == attempt_sha256 and isinstance(lease.get('release_ref'), dict)
                and safe_id(lease.get('session_id'))
                and all(sha256(lease.get(key)) for key in ('lease_id', 'request_id', 'request_sha256')))
    return True


def _training_gpu_release_matches(observation, locator):
    lease = observation.get('local_gpu_lease')
    if not isinstance(lease, dict) or lease.get('status') != 'released':
        return False
    if (not _training_lease_matches(observation, locator['attempt_sha256'])
            or any(lease.get(key) != locator[key] for key in ('session_id', 'lease_id'))):
        return False
    release = lease['release_ref']
    proof = release.get('proof_ref')
    return (type(release.get('sequence')) is int and release['sequence'] > 0
            and isinstance(proof, dict) and sha256(proof.get('raw_sha256'))
            and proof.get('relative_path') == f'proofs/{locator["lease_id"]}/stopped.json')


def _screen_diagnostic_ref(ref):
    return ref is None or (isinstance(ref, dict) and ref.keys() == {'path', 'sha256', 'bytes'}
                           and isinstance(ref['path'], str) and bool(ref['path'])
                           and sha256(ref['sha256']) and type(ref['bytes']) is int and ref['bytes'] >= 0)


def _screen_diagnostics_match(diagnostics):
    if (not isinstance(diagnostics, dict)
            or diagnostics.keys() != {'checks', 'checks_not_run', 'first_failure_ref', 'profile_receipt_ref'}
            or not isinstance(diagnostics['checks'], list) or not isinstance(diagnostics['checks_not_run'], list)):
        return False
    return (all(isinstance(check, dict) and check.keys() == {'id', 'kind', 'status', 'contract_sha256'}
                and isinstance(check['id'], str) and bool(check['id']) and check['kind'] in ('finite', 'behavior')
                and check['status'] in ('PASS', 'FAIL') and sha256(check['contract_sha256'])
                for check in diagnostics['checks'])
            and all(isinstance(check_id, str) and bool(check_id) for check_id in diagnostics['checks_not_run'])
            and _screen_diagnostic_ref(diagnostics['first_failure_ref'])
            and _screen_diagnostic_ref(diagnostics['profile_receipt_ref']))


def _screen_decision_matches(observation, locator):
    state, performance, decision = (observation.get(key) for key in ('native_result_state', 'performance_state', 'decision'))
    verdict = (performance, decision)
    valid = ((state == 'SCREEN_REJECTED' and verdict == ('unavailable', 'rejected'))
             or (state == 'SCREEN_COMPLETED' and verdict in (
                 ('promising', 'promising'), ('no_gain', 'stop_direction'),
                 ('below_noise', 'stop_direction'), ('unavailable', 'inconclusive'))))
    followup = observation.get('verification_experiment_id')
    return (valid and observation.get('full_execution_authorized') is False
            and isinstance(followup, str) and re.fullmatch('[A-Za-z0-9][A-Za-z0-9_-]{0,79}', followup) is not None
            and followup != locator['experiment_id'] and _screen_diagnostics_match(observation.get('diagnostics')))


def readback_result(opening, task, activity_id, result):
    if result['activity_id'] != activity_id or not sha256(result['reader_cleanup_sha256']):
        raise ValueError('Original training readback result identity differs' if training_readback_task(task) else
                         'Original fixed-check readback result identity differs')
    observation = result['observation']
    if not training_readback_task(task):
        return original_check_evidence(opening, task, observation)
    locator = task['source']['locator']
    screen = training_screen_task(task)
    release = training_gpu_release_task(task)
    error = ('Campaign readback requires the exact accepted original GPU release' if release else
             'Campaign readback requires the exact verified original screen decision' if screen else
             'Campaign readback requires the exact successful original full training result')
    if (not isinstance(observation, dict) or observation.get('status') != 'verified'
            or observation.get('project') != opening['project']
            or type(observation.get('project_revision')) is not int
            or observation['project_revision'] != opening['project_revision']
            or observation.get('registration_sha256') != opening['registration']['sha256']
            or observation.get('locator') != locator):
        raise ValueError(error)
    if release:
        if not _training_gpu_release_matches(observation, locator):
            raise ValueError(error)
        return identity(observation), {'status': 'succeeded', 'local_gpu_lease': observation['local_gpu_lease']}
    digests = TRAINING_SCREEN_DIGESTS if screen else TRAINING_RESULT_DIGESTS
    if (not all(sha256(observation.get(key)) for key in digests)
            or (not _screen_decision_matches(observation, locator) if screen else observation.get('native_result_state') != 'SUCCEEDED')
            or not _training_lease_matches(observation, locator['attempt_sha256'])):
        raise ValueError(error)
    fields = (*digests, *TRAINING_SCREEN_PROOF) if screen else digests
    proof = {key: observation[key] for key in (*fields, 'local_gpu_lease')}
    return identity(observation), {'status': 'succeeded', **proof}


def readback_proof(evidence, job, result):
    return {'observation_sha256': evidence, 'reader_cleanup_sha256': result['reader_cleanup_sha256'],
            **{key: value for key, value in job.items() if key != 'status'}}


def checked_readback(opening, run_id, waits, observation):
    task = readback_task(opening)
    if not isinstance(observation, dict):
        raise ValueError('Campaign readback is missing its original state')
    status = observation.get('status')
    if observation == {'status': 'not_armed'}:
        return observation
    if task is None:
        raise ValueError('Campaign readback requires its declared task')
    waiting = None if waits is None else waits.get(task['task_id'])
    training = training_readback_task(task)
    screen = training_screen_task(task)
    release = training_gpu_release_task(task)
    grant = readback_grant(opening, run_id, task, waiting)
    reference = readback_reference(grant)
    fields = {'status', 'activity_id', *reference}
    if ((waiting is None and not training) or any(observation.get(key) != value for key, value in reference.items())
            or observation.get('activity_id') != readback_id(grant)):
        raise ValueError('Campaign readback differs from its original training grant and window' if training else
                         'Campaign readback differs from its original wait and window')
    if status == 'available':
        source_digests = (() if release else TRAINING_SCREEN_DIGESTS if screen else
                          TRAINING_RESULT_DIGESTS if training else FIXED_CHECK_TERMINAL)
        digests = {*source_digests, 'observation_sha256', 'reader_cleanup_sha256'}
        proof = digests | {'local_gpu_lease'} if training else digests
        if screen:
            proof = proof.union(TRAINING_SCREEN_PROOF)
        if 'recovery_activity_id' in observation:
            if (receipt_recovery_activity(task) is None
                    or observation['recovery_activity_id'] != receipt_recovery_id(grant)):
                raise ValueError('Campaign receipt recovery differs from the original read grant')
            fields.add('recovery_activity_id')
            digests.add('recovery_receipt_sha256')
            proof.add('recovery_receipt_sha256')
        if 'reobservation_activity_id' in observation:
            if (not reobservation_task(task) or observation['reobservation_activity_id'] != reobservation_id(grant)):
                raise ValueError('Campaign re-observation differs from the original read grant')
            fields.add('reobservation_activity_id')
            digests.add('reobservation_interruption_sha256')
            proof.add('reobservation_interruption_sha256')
        if (observation.keys() == fields | proof and all(sha256(observation[key]) for key in digests)
                and (not screen or _screen_decision_matches(observation, task['source']['locator']))
                and (not release or _training_gpu_release_matches(observation, task['source']['locator']))
                and (not training or release or _training_lease_matches(observation, task['source']['locator']['attempt_sha256']))):
            return observation
    elif status == 'unknown':
        if observation.keys() == fields | {'reason'} and observation['reason'] in (
                'campaign_closed', 'read_window_expired', 'original_read_unavailable', 'original_still_pending',
                'task_already_observed', 'contradictory_evidence'):
            return observation
    elif status in ('armed', 'scheduled') and observation.keys() == fields:
        return observation
    raise ValueError('Campaign readback state differs from its original evidence')


def original_check_evidence(opening, task, observation):
    source = task['source']
    if (not isinstance(observation, dict) or observation.get('project') != opening['project']
            or observation.get('stop_requested') is not False or type(observation.get('project_revision')) is not int
            or any(observation.get(key) != value for key, value in source.items() if key != 'pending')):
        raise ValueError('Task requires the exact successful original fixed check with confirmed cleanup')
    status = observation.get('status')
    if (source.get('pending') is True and status in PENDING_JOB_STATES
            and observation.get('cleanup_confirmed') is None
            and all(observation.get(key) is None for key in FIXED_CHECK_TERMINAL)):
        return identity(observation), {'status': status}
    if (status == 'succeeded' and observation.get('cleanup_confirmed') is True
            and all(sha256(observation.get(key)) for key in FIXED_CHECK_TERMINAL)):
        job = {'status': status, **{key: observation[key] for key in FIXED_CHECK_TERMINAL}}
        return identity(observation), job if source.get('pending') is True else None
    raise ValueError('Task requires the exact successful original fixed check with confirmed cleanup')


def operator():
    if not hasattr(os, 'geteuid'):
        raise ValueError('Campaign operations require Unix effective UID and local owner permissions')
    return {'assurance': 'local-process-only', 'euid': os.geteuid()}


def _require_owned_stat(info: os.stat_result, path: Path, *, kind: str, private: bool = False) -> None:
    expected = stat.S_ISDIR if kind == 'directory' else stat.S_ISREG
    mask = 0o077 if private else 0o022
    if not expected(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & mask:
        raise ValueError(f'Campaign requires an owned {kind} with protected permissions: {path}')


def _owned(path: Path, *, kind: str, private: bool = False):
    _require_owned_stat(path.lstat(), path, kind=kind, private=private)


def _bytes(path: Path, size: int, *, owned_private: bool = False):
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as error:
        if error.errno == errno.ELOOP:
            raise ValueError('Campaign input and records require ordinary files') from error
        raise
    with os.fdopen(descriptor, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if owned_private:
            _require_owned_stat(info, path, kind='file', private=True)
        elif not stat.S_ISREG(info.st_mode):
            raise ValueError('Campaign input and records require ordinary files')
        raw = stream.read(size + 1)
    if len(raw) > size:
        raise ValueError(f'Campaign file exceeds {size} bytes: {path.name}')
    return raw


def read_plan(path: Path, expected_sha: str):
    raw = _bytes(path, MAX_PLAN_BYTES)
    if hashlib.sha256(raw).hexdigest() != expected_sha:
        raise ValueError('Campaign plan file does not match --plan-sha256')
    plan = parse_json(raw.decode('utf-8'), 'campaign plan', finite=True, bounded=True)
    validate_plan(plan)
    return plan


def _sync_directory(path: Path):
    fsync_directory(path)


class CampaignFiles:
    def __init__(self, home: Path, project: str, campaign: str):
        if not safe_id(project) or not safe_id(campaign):
            raise ValueError('Campaign and project IDs require 1–64 letters, digits, underscores or hyphens')
        self.actor = operator()
        _owned(home, kind='directory')
        _owned(home / 'ergora.sqlite3', kind='file')
        self.home = home
        self.project = project
        self.campaign = campaign
        top = home / 'campaigns'
        self.directories = (top, top / project, top / project / campaign)
        self.directory = self.directories[-1]
        self.lock = self.directory / '.start.lock'

    def ensure_directory(self):
        for directory in self.directories:
            directory.mkdir(mode=0o700, exist_ok=True)
            _owned(directory, kind='directory', private=True)
            _sync_directory(directory.parent)
        try:
            descriptor = os.open(self.lock, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        except OSError as error:
            if error.errno == errno.ELOOP:
                raise ValueError(f'Campaign requires an owned file with protected permissions: {self.lock}') from error
            raise
        try:
            _require_owned_stat(os.fstat(descriptor), self.lock, kind='file', private=True)
        finally:
            os.close(descriptor)
        _sync_directory(self.directory)

    def _read(self, name):
        path = self.directory / f'{name}.json'
        try:
            raw = _bytes(path, MAX_RECORD_BYTES, owned_private=True)
        except FileNotFoundError:
            return None
        try:
            value = parse_json(raw.decode('utf-8'), path.name, finite=True, bounded=True)
        except RecursionError as error:
            raise ValueError(f'Campaign {name} exceeds the JSON nesting limit') from error
        if not isinstance(value, dict):
            raise ValueError(f'Campaign {name} is not a JSON object')
        return value

    def write(self, name, value, *, before_publish=None):
        raw = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')
        if len(raw) > MAX_RECORD_BYTES:
            raise ValueError('Campaign dispatch record exceeds its byte limit')
        descriptor, temporary = tempfile.mkstemp(dir=self.directory, prefix='.pending-')
        try:
            with os.fdopen(descriptor, 'wb') as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            if before_publish is not None:
                before_publish()
            os.link(temporary, self.directory / f'{name}.json')
        finally:
            Path(temporary).unlink(missing_ok=True)
        _sync_directory(self.directory)

    def load(self):
        for directory in self.directories:
            try:
                _owned(directory, kind='directory', private=True)
            except FileNotFoundError:
                return None, None, None
        opening = self._read('start-intent')
        # Read completion before attempt so later publications can only make the snapshot incomplete.
        result = self._read('start-result')
        attempt = self._read('start-attempt')
        if opening is None and (attempt is not None or result is not None):
            opening = self._read('start-intent')
            if opening is None:
                raise ValueError('Campaign has dispatch evidence without its original intent')
        if opening is not None:
            self._validate_opening(opening)
        if attempt is not None and (not uuid_text(attempt.get('attempt_id'))
                or identity(attempt) != identity(attempt_document(opening, attempt['attempt_id']))):
            raise ValueError('Campaign attempt differs from its original intent')
        if result is not None and (attempt is None or not uuid_text(result.get('run_id'))
                or identity(result) != identity(result_document(opening, attempt, result['run_id']))):
            raise ValueError('Campaign result differs from its original intent or attempt')
        return opening, attempt, result

    def require_screen_owner_notice(self, opening, run_id, task, notice):
        require_screen_owner_notice(opening, run_id, task, notice)
        if self._read(SCREEN_OWNER_NOTICE_RECORD) != notice:
            raise ValueError('Campaign screen notice differs from its saved original attempt')

    def load_external_notice(self, opening, run_id, task):
        record = self._read(EXTERNAL_NOTICE_RECORD)
        if record is None:
            return None
        scope = external_notice_scope(opening, run_id, task)
        if (record.keys() != {*scope, 'delivery_id', 'body_sha256', 'received_at_ns'}
                or any(record[key] != value for key, value in scope.items())
                or not uuid_text(record['delivery_id']) or not sha256(record['body_sha256'])
                or type(record['received_at_ns']) is not int
                or not 0 < record['received_at_ns'] < task['readback']['due_at'] * 10**9):
            raise ValueError('Campaign external notice differs from its saved original scope')
        return record

    def load_stop(self, opening, start_attempt, start_result):
        intent = self._read('stop-intent')
        result = self._read('stop-result')
        attempt = self._read('stop-attempt')
        if intent is None and (attempt is not None or result is not None):
            intent = self._read('stop-intent')
            if intent is None:
                raise ValueError('Campaign stop evidence lacks its original intent')
        if intent is None:
            return None, None, None
        run_id = intent.get('run_id')
        if (opening is None or start_attempt is None or not uuid_text(run_id)
                or (start_result is not None and start_result['run_id'] != run_id and rollover_task(opening) is None)
                or identity(intent) != identity(stop_intent(opening, identity(start_attempt), run_id))):
            raise ValueError('Campaign stop intent differs from the original start or first Run')
        if attempt is not None:
            validate_stop_attempt(intent, attempt)
        if result is not None:
            if attempt is None or result.keys() != {'receipt'}:
                raise ValueError('Campaign stop result lacks its original attempt or receipt')
            require_stop_receipt(intent, attempt, result['receipt'])
        return intent, attempt, result

    def load_check(self, opening, start_attempt, run_id, task, *, waiting=False):
        command = self._read(check_record_name(task['task_id'], waiting=waiting))
        if command is not None:
            if run_id is None:
                intent = command.get('intent')
                run_id = intent.get('run_id') if isinstance(intent, dict) else None
                if not uuid_text(run_id):
                    raise ValueError('Saved original check attempt has no valid first Run ID')
            validate_check_command(opening, identity(start_attempt), run_id, command)
            if (command['intent']['task_id'] != task['task_id']
                    or (command['intent']['operation'] == 'wait_check') != waiting):
                raise ValueError('Saved original check attempt names another campaign task or stage')
        return command

    def load_checks(self, opening, start_attempt, run_id):
        """Read saved attempts locally. The online owner verifies any successor authority."""
        commands = []
        update_ids = set()
        for task in tasks_by_id(opening).values():
            stages = (False, True) if task['source'].get('pending') is True else (False,)
            for waiting in stages:
                selected_run = run_id if waiting or rollover_task(opening) is None else None
                command = self.load_check(opening, start_attempt, selected_run, task, waiting=waiting)
                if command is None:
                    continue
                update_id = command['attempt']['update_id']
                if update_id in update_ids:
                    raise ValueError('Saved campaign task attempts share an original Update ID')
                update_ids.add(update_id)
                if run_id is None or rollover_task(opening) is None:
                    run_id = command['intent']['run_id']
                commands.append(command)
        return run_id, commands

    def load_rollover(self, opening, start_attempt, first_run_id):
        command = self._read('rollover-command')
        if command is not None:
            validate_rollover_command(opening, identity(start_attempt), first_run_id, command)
        return command

    def load_acceptance(self, opening, start_attempt, run_id, command_id: str) -> dict[str, Any] | None:
        if not safe_id(command_id):
            raise ValueError('Campaign acceptance command_id requires a safe identifier')
        command = self._read(acceptance_record_name(command_id))
        if command is not None:
            if run_id is None:
                intent = command.get('intent')
                run_id = intent.get('run_id') if isinstance(intent, dict) else None
                if not uuid_text(run_id):
                    raise ValueError('Saved original acceptance attempt has no valid Run ID')
            assert isinstance(run_id, str)
            validate_acceptance_command(opening, identity(start_attempt), run_id, command)
            if command['attempt']['update_id'] != ACCEPTANCE_UPDATE_PREFIX + command_id:
                raise ValueError('Saved original acceptance attempt names another command_id')
        return command

    def load_acceptances(self, opening, start_attempt, run_id) -> tuple[str | None, list[dict[str, Any]]]:
        """Read saved local acceptance attempts deterministically without claiming remote admission."""
        if not acceptance_contracts_by_id(opening) or not self.directory.is_dir():
            return run_id, []
        commands: list[dict[str, Any]] = []
        update_ids: set[str] = set()
        for path in sorted(self.directory.glob('acceptance-*.json')):
            command_id = path.stem.removeprefix('acceptance-')
            command = self.load_acceptance(opening, start_attempt, run_id, command_id)
            if command is None:
                continue
            update_id = command['attempt']['update_id']
            if update_id in update_ids:
                raise ValueError('Saved campaign acceptance attempts share an original Update ID')
            update_ids.add(update_id)
            if run_id is None:
                run_id = command['intent']['run_id']
            commands.append(command)
        return run_id, commands

    def load_claim(self, opening, start_attempt, run_id, command_id: str) -> dict[str, Any] | None:
        if not safe_id(command_id):
            raise ValueError('Campaign claim command_id requires a safe identifier')
        command = self._read(claim_record_name(command_id))
        if command is not None:
            if run_id is None:
                intent = command.get('intent')
                run_id = intent.get('run_id') if isinstance(intent, dict) else None
                if not uuid_text(run_id):
                    raise ValueError('Saved original claim attempt has no valid Run ID')
            assert isinstance(run_id, str)
            validate_claim_command(opening, identity(start_attempt), run_id, command)
            if command['attempt']['update_id'] != CLAIM_UPDATE_PREFIX + command_id:
                raise ValueError('Saved original claim attempt names another command_id')
        return command

    def load_claims(self, opening, start_attempt, run_id) -> tuple[str | None, list[dict[str, Any]]]:
        """Read saved local successor claim attempts deterministically without claiming remote admission."""
        if not acceptance_contracts_by_id(opening) or not self.directory.is_dir():
            return run_id, []
        commands: list[dict[str, Any]] = []
        update_ids: set[str] = set()
        for path in sorted(self.directory.glob('claim-*.json')):
            command_id = path.stem.removeprefix('claim-')
            command = self.load_claim(opening, start_attempt, run_id, command_id)
            if command is None:
                continue
            update_id = command['attempt']['update_id']
            if update_id in update_ids:
                raise ValueError('Saved campaign claim attempts share an original Update ID')
            update_ids.add(update_id)
            if run_id is None:
                run_id = command['intent']['run_id']
            commands.append(command)
        return run_id, commands

    def _validate_opening(self, opening):
        fields = {'schema_version', 'mode', 'control_home', 'project', 'project_revision', 'registration',
                  'configuration_sha256', 'campaign', 'actor', 'scheduler', 'creation_id', 'plan', 'plan_sha256',
                  'plan_document_sha256', 'task_queue', 'workflow_id', 'workflow_type'}
        if (set(opening) - {'recipient_binding', 'assignment_binding', 'training_wait'} != fields
                or type(opening['schema_version']) is not int or opening['schema_version'] != 1
                or opening['control_home'] != str(self.home)
                or opening['project'] != self.project or opening['campaign'] != self.campaign
                or identity(opening['actor']) != identity(self.actor)
                or type(opening['project_revision']) is not int or opening['project_revision'] < 1
                or not uuid_text(opening['creation_id']) or not sha256(opening['plan_sha256'])
                or not sha256(opening['configuration_sha256'])
                or opening['workflow_type'] != WORKFLOW_TYPE
                or opening['workflow_id'] != workflow_id(self.project, self.campaign)):
            raise ValueError('Campaign intent differs from its original project, control home or operator')
        validate_plan(opening['plan'])
        recipient = recipient_task(opening)
        if recipient is None:
            if opening['mode'] != 'record_only' or 'recipient_binding' in opening:
                raise ValueError('Record-only Campaign cannot contain recipient execution authority')
        else:
            if opening['mode'] != 'codex_recipient':
                raise ValueError('Campaign opening does not authorize its frozen Codex recipient')
            require_recipient_binding(opening.get('recipient_binding'))
        if assignment_task(opening) is not None:
            role = opening['plan']['assignment']['assignee']['role']
            require_assignment_bindings(opening['recipient_binding'], opening.get('assignment_binding'), role)
        elif 'assignment_binding' in opening:
            raise ValueError('Campaign lacks an original assignment for the frozen independent recipient')
        if opening['plan_document_sha256'] != identity(opening['plan']):
            raise ValueError('Campaign intent does not bind its saved plan document')
        scheduler = opening['scheduler']
        if (not isinstance(scheduler, dict) or set(scheduler) != {'tool', 'address', 'namespace', 'task_queue'}
                or scheduler['tool'] != 'temporal'
                or any(not isinstance(value, str) or not value.strip() for value in scheduler.values())
                or opening['task_queue'] != worker_queue(self.project, self.campaign, scheduler, opening['creation_id'])):
            raise ValueError('Campaign intent differs from its original scheduler or dedicated queue')
        registration = opening['registration']
        if (not isinstance(registration, dict) or set(registration) != {'sha256', 'operation_id', 'intent_sha256'}
                or not sha256(registration['sha256']) or not sha256(registration['intent_sha256'])
                or not isinstance(registration['operation_id'], str)
                or re.fullmatch('[0-9a-f]{32}', registration['operation_id']) is None):
            raise ValueError('Campaign intent lacks its original published registration identity')
        if training_assignment_task(opening) is not None:
            require_training_assignment_wait(opening, opening.get('training_wait'))
        elif 'training_wait' in opening:
            raise ValueError('Campaign intent cannot carry an unselected managed training assignment wait')


def attempt_document(opening, attempt_id):
    return {'schema_version': 1, 'attempt_id': attempt_id, 'opening_sha256': identity(opening),
            'workflow_id': opening['workflow_id']}


def result_document(opening, attempt, run_id):
    return {'schema_version': 1, 'workflow_id': opening['workflow_id'], 'run_id': run_id,
            'opening_sha256': identity(opening), 'attempt_sha256': identity(attempt)}


def _update_intent(opening, start_attempt_sha256, run_id, operation):
    return {'schema_version': 1, 'operation': operation, 'workflow_id': opening['workflow_id'], 'run_id': run_id,
            'opening_sha256': identity(opening), 'start_attempt_sha256': start_attempt_sha256}


def stop_intent(opening, start_attempt_sha256, run_id):
    return _update_intent(opening, start_attempt_sha256, run_id, 'stop')


def update_attempt(intent, update_id):
    return {'schema_version': 1, 'intent_sha256': identity(intent), 'update_id': update_id}


def validate_stop_attempt(intent, attempt):
    update_id = attempt.get('update_id')
    prefix = 'ergora-campaign-stop:'
    if (not isinstance(update_id, str) or not update_id.startswith(prefix) or not uuid_text(update_id[len(prefix):])
            or identity(attempt) != identity(update_attempt(intent, update_id))):
        raise ValueError('Campaign stop attempt differs from the original intent or Update ID')


def update_receipt(intent, attempt, decision):
    return {'schema_version': 1, 'decision': decision, 'intent_sha256': identity(intent),
            'attempt_sha256': identity(attempt), 'update_id': attempt['update_id'], 'run_id': intent['run_id']}


def require_stop_receipt(intent, attempt, receipt):
    if (not isinstance(receipt, dict) or receipt.get('decision') not in ('accepted', 'expired')
            or identity(receipt) != identity(update_receipt(intent, attempt, receipt['decision']))):
        raise ValueError('Campaign stop receipt differs from its exact original Update')
    return receipt


def rollover_intent(opening, start_attempt_sha256, run_id, waiting_sha256):
    return {**_update_intent(opening, start_attempt_sha256, run_id, 'rollover'),
            'waiting_receipt_sha256': waiting_sha256}


def validate_rollover_command(opening, start_attempt_sha256, run_id, command):
    if (rollover_task(opening) is None or not uuid_text(run_id) or not isinstance(command, dict)
            or command.keys() != {'intent', 'attempt'}):
        raise ValueError('Campaign rollover requires the saved original first Run and waiting task')
    intent, attempt = command['intent'], command['attempt']
    if not isinstance(intent, dict) or not isinstance(attempt, dict):
        raise ValueError('Campaign rollover requires the complete original command')
    waiting_sha = intent.get('waiting_receipt_sha256')
    update_id = attempt.get('update_id')
    if (not sha256(waiting_sha)
            or identity(intent) != identity(rollover_intent(opening, start_attempt_sha256, run_id, waiting_sha))
            or not isinstance(update_id, str) or not update_id.startswith(ROLLOVER_UPDATE_PREFIX)
            or not uuid_text(update_id[len(ROLLOVER_UPDATE_PREFIX):])
            or identity(attempt) != identity(update_attempt(intent, update_id))):
        raise ValueError('Campaign rollover command differs from its original Run, wait or Update attempt')


def require_rollover_receipt(intent, attempt, receipt):
    if identity(receipt) != identity(update_receipt(intent, attempt, 'committed')):
        raise ValueError('Campaign rollover receipt differs from its exact original Update')
    return receipt


def rollover_checkpoint(opening, start_attempt_sha256, first_run_id, waiting, command):
    return {'schema_version': 1, 'opening_sha256': identity(opening), 'start_attempt_sha256': start_attempt_sha256,
            'predecessor_run_id': first_run_id, 'waiting_receipt': waiting, 'rollover_command': command}


def restore_rollover(opening, start_attempt_sha256, first_run_id, checkpoint):
    task = rollover_task(opening)
    if (task is None or not isinstance(checkpoint, dict)
            or checkpoint.keys() != {'schema_version', 'opening_sha256', 'start_attempt_sha256',
                                     'predecessor_run_id', 'waiting_receipt', 'rollover_command'}):
        raise ValueError('Campaign successor lacks its original rollover checkpoint')
    waiting, command = checkpoint['waiting_receipt'], checkpoint['rollover_command']
    validate_rollover_command(opening, start_attempt_sha256, first_run_id, command)
    fixed_task_state(opening, start_attempt_sha256, first_run_id, {}, {task['task_id']: waiting})
    exact = rollover_checkpoint(opening, start_attempt_sha256, first_run_id, waiting, command)
    if (identity(checkpoint) != identity(exact)
            or identity(waiting) != command['intent']['waiting_receipt_sha256']):
        raise ValueError('Campaign rollover checkpoint differs from its original grant or waiting receipt')
    return {task['task_id']: waiting}


def check_record_name(task_id, *, waiting):
    return ('wait-check-' if waiting else 'check-') + task_id


def check_intent(opening, start_attempt_sha256, run_id, task_id, evidence_sha256, *, job=None):
    operation = 'wait_check' if job is not None and job['status'] in PENDING_JOB_STATES else 'observe_check'
    intent = {**_update_intent(opening, start_attempt_sha256, run_id, operation),
              'task_id': task_id, 'observation_sha256': evidence_sha256}
    return {**intent, 'job': job} if job is not None else intent


def fixed_owner_update_id(intent):
    return FIXED_OWNER_UPDATE_PREFIX + str(uuid5(NAMESPACE_URL, 'ergora:fixed-check-owner:' + identity(intent)))


def _validate_check_job(task, job):
    if task['source'].get('pending') is not True:
        if job is not None:
            raise ValueError('Completed-pin task does not admit staged evidence')
        return
    if isinstance(job, dict):
        if job.keys() == {'status'} and job['status'] in PENDING_JOB_STATES:
            return
        if (job.keys() - {'waiting_receipt_sha256'} == {'status', *FIXED_CHECK_TERMINAL}
                and job['status'] == 'succeeded' and all(sha256(job[key]) for key in FIXED_CHECK_TERMINAL)
                and ('waiting_receipt_sha256' not in job or sha256(job['waiting_receipt_sha256']))):
            return
    raise ValueError('Pending-source task requires exact queued, attempted or passing terminal evidence')


def validate_check_command(opening, start_attempt_sha256, run_id, command):
    if not isinstance(command, dict) or command.keys() != {'intent', 'attempt'}:
        raise ValueError('Campaign check command requires its complete intent and attempt')
    intent, attempt = command['intent'], command['attempt']
    if not isinstance(intent, dict) or not isinstance(attempt, dict):
        raise ValueError('Campaign check requires its structured intent and attempt')
    task_id, evidence, job = intent.get('task_id'), intent.get('observation_sha256'), intent.get('job')
    if not safe_id(task_id) or task_id not in tasks_by_id(opening) or not sha256(evidence):
        raise ValueError('Campaign check intent does not bind the original opening, task and first Run')
    task = tasks_by_id(opening)[task_id]
    if training_readback_task(task):
        raise ValueError('Campaign training result admits only its guarded readback')
    _validate_check_job(task, job)
    if identity(intent) != identity(check_intent(opening, start_attempt_sha256, run_id, task_id, evidence, job=job)):
        raise ValueError('Campaign check intent does not bind the original opening, task and first Run')
    update_id = attempt.get('update_id')
    owner = isinstance(update_id, str) and update_id.startswith(FIXED_OWNER_UPDATE_PREFIX)
    if owner:
        if (task.get('wake_on_owner_notice') is not True or job is None or update_id != fixed_owner_update_id(intent)):
            raise ValueError('Campaign original owner notice differs from its authorized Job and wait')
        if intent['operation'] == 'wait_check':
            if task.get('arm_wait_on_worker') is not True or task['depends_on']:
                raise ValueError('Campaign Worker has no authority to arm the original wait')
        elif 'waiting_receipt_sha256' not in job and not is_completed_first_owner_notice(task, update_id, job):
            raise ValueError('Campaign original owner notice differs from its authorized Job and wait')
    if ((not owner and (not isinstance(update_id, str) or not update_id.startswith(FIXED_TASK_UPDATE_PREFIX)
                        or not uuid_text(update_id[len(FIXED_TASK_UPDATE_PREFIX):])))
            or identity(attempt) != identity(update_attempt(intent, update_id))):
        raise ValueError('Campaign check attempt differs from its original intent or Update ID')


def check_receipt(command):
    intent, attempt = command['intent'], command['attempt']
    decision = 'waiting_job' if intent['operation'] == 'wait_check' else 'observed'
    receipt = {**update_receipt(intent, attempt, decision), 'task_id': intent['task_id'],
               'observation_sha256': intent['observation_sha256']}
    return {**receipt, 'job': intent['job']} if 'job' in intent else receipt


def require_check_receipt(intent, attempt, receipt):
    if identity(receipt) != identity(check_receipt({'intent': intent, 'attempt': attempt})):
        raise ValueError('Campaign check receipt differs from its exact original Update')
    return receipt


def fixed_task_state(opening, start_attempt_sha256, run_id, observations, waits=None, *, waiting_run=None,
                     readback=None):
    tasks = tasks_by_id(opening)
    waits = {} if waits is None else waits
    if not isinstance(observations, dict) or set(observations) - set(tasks):
        raise ValueError('Campaign task state differs from the original plan task set')
    selected = readback_task(opening)
    automatic = readback_ready_tasks(selected, readback or {})
    ready = observations.keys() | automatic
    for task_id in automatic:
        if (not set(tasks[task_id]['depends_on']) <= ready
                or (task_id not in waits and not training_readback_task(tasks[task_id]))):
            raise ValueError('Campaign guarded result lacks its original wait or ready dependencies')
    for expected, receipts in (('observed', observations), ('waiting_job', waits)):
        if not isinstance(receipts, dict) or set(receipts) - set(tasks):
            raise ValueError('Campaign task state differs from the original plan task set')
        for task_id, receipt in receipts.items():
            if (not isinstance(receipt, dict) or receipt.get('decision') != expected
                    or not set(tasks[task_id]['depends_on']) <= ready):
                raise ValueError('Campaign task receipt differs from its original stage or dependencies')
            job = receipt.get('job')
            _validate_check_job(tasks[task_id], job)
            if expected == 'observed' and job is not None:
                wait = waits.get(task_id)
                if job.get('waiting_receipt_sha256') != (identity(wait) if wait is not None else None):
                    raise ValueError('Campaign terminal check differs from its original waiting receipt')
                if task_id in automatic and not same_check_observation(
                        readback, {'observation_sha256': receipt.get('observation_sha256'), **job}):
                    raise ValueError('Campaign original fixed-check observations contradict each other')
            receipt_run = waiting_run if waiting_run is not None and expected == 'waiting_job' else run_id
            intent = check_intent(opening, start_attempt_sha256, receipt_run, task_id,
                                  receipt.get('observation_sha256'), job=job)
            attempt = update_attempt(intent, receipt.get('update_id'))
            validate_check_command(opening, start_attempt_sha256, receipt_run, {'intent': intent, 'attempt': attempt})
            require_check_receipt(intent, attempt, receipt)
    views = {}
    for task_id, task in tasks.items():
        status = ('observed' if task_id in ready else 'waiting_job'
                  if task_id in waits or training_readback_task(task) else
                  'ready' if set(task['depends_on']) <= ready else 'waiting_dependencies')
        view = {**task, 'status': status, 'receipt': observations.get(task_id)}
        if task['source'].get('pending') is True:
            view['waiting_receipt'] = waits.get(task_id)
        views[task_id] = view
    return views


def _nonblank_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip()) and '\0' not in value


def _git_oid(value: Any) -> bool:
    return isinstance(value, str) and re.fullmatch(r'[0-9a-f]{40}(?:[0-9a-f]{24})?', value) is not None


def _validate_human_approval_requirement(value: Any) -> None:
    if (not isinstance(value, dict) or value.keys() != {'approver', 'plan_sha256', 'candidate_sha'}
            or not _nonblank_text(value['approver']) or not sha256(value['plan_sha256'])
            or not _git_oid(value['candidate_sha'])):
        raise ValueError('Acceptance human approval binding requires approver, plan_sha256 and candidate_sha')


def validate_acceptance_contracts(contracts: Any, tasks: Any = ()) -> None:
    if not isinstance(contracts, list) or not 1 <= len(contracts) <= MAX_ACCEPTANCE_CONTRACTS:
        raise ValueError(f'Campaign acceptance_contracts requires 1–{MAX_ACCEPTANCE_CONTRACTS} frozen contracts')
    declared_tasks = {task['task_id']: task for task in tasks if isinstance(task, dict) and 'task_id' in task}
    required = {
        'parent_task_id',
        'contract_revision',
        'authority_version',
        'authorized_deciders',
        'declared_obligations',
        'allow_negative_work_unit_closure',
        'allow_legitimate_negative_closure',
    }
    optional = {'owner', 'paused', 'task_ids', 'required_work_units', 'target_head_sha', 'required_human_approval',
                'fixed_check_publisher'}
    seen: set[str] = set()
    for contract in contracts:
        if not isinstance(contract, dict) or contract.keys() - optional != required:
            raise ValueError('Campaign acceptance contract requires exact frozen fields')
        parent_id = contract['parent_task_id']
        if not safe_id(parent_id) or parent_id in seen:
            raise ValueError('Campaign acceptance contract requires a unique safe parent_task_id')
        seen.add(parent_id)
        if type(contract['contract_revision']) is not int or contract['contract_revision'] < 1:
            raise ValueError('Campaign acceptance contract_revision must be a positive integer')
        if type(contract['authority_version']) is not int or contract['authority_version'] < 1:
            raise ValueError('Campaign acceptance authority_version must be a positive integer')
        deciders = contract['authorized_deciders']
        if (not isinstance(deciders, list) or not deciders
                or not all(_nonblank_text(item) for item in deciders) or len(set(deciders)) != len(deciders)):
            raise ValueError('Campaign acceptance authorized_deciders must be unique nonblank identifiers')
        if any(item.startswith('publisher:') for item in deciders):
            raise ValueError('Fixed-check publishers use their dedicated authority, outside authorized_deciders')
        obligations = contract['declared_obligations']
        if (not isinstance(obligations, list)
                or not all(safe_id(item) for item in obligations) or len(set(obligations)) != len(obligations)):
            raise ValueError('Campaign acceptance declared_obligations must be distinct safe IDs')
        if (type(contract['allow_negative_work_unit_closure']) is not bool
                or type(contract['allow_legitimate_negative_closure']) is not bool):
            raise ValueError('Campaign acceptance negative-closure permissions must be Booleans')
        if 'owner' in contract and not _nonblank_text(contract['owner']):
            raise ValueError('Campaign acceptance owner must be nonblank text')
        if 'paused' in contract and type(contract['paused']) is not bool:
            raise ValueError('Campaign acceptance paused flag must be a Boolean')
        if 'task_ids' in contract:
            task_ids = contract['task_ids']
            if (not isinstance(task_ids, list) or not task_ids
                    or not all(safe_id(item) and item in declared_tasks for item in task_ids)
                    or len(set(task_ids)) != len(task_ids)):
                raise ValueError('Campaign acceptance task_ids must reference distinct declared plan tasks')
        if 'required_work_units' in contract:
            units = contract['required_work_units']
            if not isinstance(units, list) or not all(safe_id(item) for item in units) or len(set(units)) != len(units):
                raise ValueError('Campaign acceptance required_work_units must be distinct safe IDs')
        if 'target_head_sha' in contract and not _git_oid(contract['target_head_sha']):
            raise ValueError('Campaign acceptance target_head_sha requires a full lowercase Git object ID')
        if 'required_human_approval' in contract:
            _validate_human_approval_requirement(contract['required_human_approval'])
        if 'fixed_check_publisher' in contract:
            _validate_fixed_check_publisher(contract, declared_tasks)


def _validate_fixed_check_publisher(contract: dict, tasks: dict) -> None:
    publisher = contract['fixed_check_publisher']
    if (not isinstance(publisher, dict) or publisher.keys() != {'name', 'secret_env', 'task_id'}
            or not safe_id(publisher['name']) or not safe_id(publisher['task_id'])
            or not isinstance(publisher['secret_env'], str)
            or re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,63}', publisher['secret_env']) is None):
        raise ValueError('Campaign fixed-check publisher requires a name, secret environment reference and task ID')
    task_id = publisher['task_id']
    task = tasks.get(task_id)
    if (task is None or training_readback_task(task) or 'readback' in task
            or task_id not in contract.get('task_ids', ())
            or contract.get('required_work_units') != [task_id] or contract['declared_obligations']
            or 'required_human_approval' in contract or 'target_head_sha' in contract):
        raise ValueError('Campaign fixed-check publisher requires a standalone manually observed fixed-check contract')


def fixed_check_publisher_actor(publisher: dict) -> str:
    return 'publisher:' + publisher['name']


def fixed_check_acceptance_decision(contract: dict, task: dict, *, update_id: str, receipt_sha256: str) -> dict:
    parent_id, task_id = contract['parent_task_id'], task['task_id']
    source = task['source']
    return {
        'parent_task_id': parent_id, 'contract_revision': contract['contract_revision'],
        'authority_version': contract['authority_version'], 'work_unit_id': task_id,
        'work_unit_disposition': 'accepted_work_unit', 'parent_outcome': 'accepted',
        'decided_by': fixed_check_publisher_actor(contract['fixed_check_publisher']),
        'evidence_refs': [{
            'producer': source['operation_id'], 'producer_role': 'fixed_check_owner',
            'task_id': parent_id, 'work_unit_id': task_id, 'attempt_id': update_id,
            'receipt_sha256': receipt_sha256, 'scope': 'fixed_check',
            'candidate_sha': source['candidate_sha'],
        }],
        'successor_intents': [], 'explicit_wait': None,
    }


def _require_fixed_check_publisher_decision(contract: dict, tasks: dict, decision: dict, observed_receipts) -> None:
    task_id = contract['fixed_check_publisher']['task_id']
    evidence = decision['evidence_refs'][0]
    expected = fixed_check_acceptance_decision(
        contract, tasks[task_id], update_id=evidence['attempt_id'], receipt_sha256=evidence['receipt_sha256'],
    )
    if decision != expected:
        raise ValueError('Campaign fixed-check publisher can only accept its selected original fixed check')
    if observed_receipts is not None:
        receipt = observed_receipts.get(task_id)
        if (receipt is None or receipt.get('decision') != 'observed' or receipt.get('task_id') != task_id
                or receipt.get('update_id') != evidence['attempt_id']):
            raise ValueError('Campaign fixed-check publication requires its verified original terminal Update')


def acceptance_contracts_by_id(opening: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {item['parent_task_id']: item for item in opening['plan'].get('acceptance_contracts', ())}


def evidence_ref_id(ref: dict[str, Any]) -> str:
    """Canonical SHA-256 identity of one original acceptance evidence reference."""
    core = {field: ref[field] for field in ACCEPTANCE_EVIDENCE_IDENTITY_FIELDS if field in ref}
    return identity(core)


def validate_evidence_ref(ref: Any, *, parent_task_id: str) -> None:
    required = {'producer', 'producer_role', 'task_id', 'work_unit_id', 'attempt_id', 'receipt_sha256', 'scope'}
    optional = {'head_sha', 'candidate_sha', 'plan_sha256', 'decision_id'}
    if not isinstance(ref, dict) or ref.keys() - optional != required:
        raise ValueError('Acceptance evidence reference requires exact identity fields')
    if (not _nonblank_text(ref['producer']) or ref['producer_role'] not in ACCEPTANCE_PRODUCER_ROLES
            or ref['task_id'] != parent_task_id or not safe_id(ref['work_unit_id'])
            or not _nonblank_text(ref['attempt_id']) or not sha256(ref['receipt_sha256'])
            or not _nonblank_text(ref['scope'])):
        raise ValueError('Acceptance evidence reference has invalid producer, task, attempt, receipt or scope')
    if 'head_sha' in ref and not _git_oid(ref['head_sha']):
        raise ValueError('Acceptance evidence head_sha requires a lowercase Git object ID')
    if 'candidate_sha' in ref and not _git_oid(ref['candidate_sha']):
        raise ValueError('Acceptance evidence candidate_sha requires a lowercase Git object ID')
    if 'plan_sha256' in ref and not sha256(ref['plan_sha256']):
        raise ValueError('Acceptance evidence plan_sha256 requires a lowercase SHA-256 digest')
    if 'decision_id' in ref and not _nonblank_text(ref['decision_id']):
        raise ValueError('Acceptance evidence decision_id must be nonblank text')


def successor_dedup_key(key: dict[str, Any]) -> str:
    """Canonical deduplication digest bound to project, parent Task, contract revision and obligation."""
    payload = {
        'project': key['project'],
        'parent_task_id': key['parent_task_id'],
        'contract_revision': key['contract_revision'],
        'obligation_id': key['obligation_id'],
    }
    return identity(payload)


def require_same_successor(original: dict[str, Any], proposed: dict[str, Any]) -> None:
    """Keep an existing successor's authority and execution limits fixed."""
    fields = ('successor_key', 'owner', 'scope', 'verifiable_endpoint', 'budget')
    if (any(original.get(field) != proposed.get(field) for field in fields)
            or original.get('required_resource_releases', []) != proposed.get('required_resource_releases', [])):
        raise ValueError('Conflicting successor owner, scope or endpoint, budget or resource dependencies for existing successor_key')


def require_assignment_successor(opening, successor):
    assigned = assignment_task(opening)
    if assigned is None or 'successor' not in assigned:
        return
    bound = assigned['successor']
    key = successor['successor_key']
    if key['parent_task_id'] != bound['parent_task_id'] or key['obligation_id'] != bound['obligation_id']:
        return
    role = opening['plan']['assignment']['assignee']['role']
    recipient = assigned['recipient']
    if (successor['owner'] != role or successor['scope'] != bound['scope']
            or successor['verifiable_endpoint'] != 'native-turn://' + recipient['intent_id']
            or successor.get('budget', {}) not in ({}, {'timeout_seconds': recipient['timeout_seconds']})):
        raise ValueError('Campaign assignment requires the frozen successor owner, scope, endpoint and budget')


def has_work_unit_evidence(refs, work_unit_id, *, attempt_id=None):
    return any(ref['work_unit_id'] == work_unit_id and (attempt_id is None or ref['attempt_id'] == attempt_id)
               for ref in refs)


def require_passed_work_units(required, prior, work_unit_id, current_has_evidence):
    passed = {unit for unit, saved in (prior or {}).items() if saved.get('accepted_evidence') is True}
    if current_has_evidence:
        passed.add(work_unit_id)
    missing = [unit for unit in required if unit not in passed]
    if missing:
        raise ValueError(f'Parent task acceptance is missing required work unit evidence: {missing}')


def _validate_required_resource_releases(requirements: Any) -> None:
    if not isinstance(requirements, list):
        raise ValueError('Acceptance successor required_resource_releases must be a list')
    seen: set[tuple[str, str]] = set()
    for item in requirements:
        if (not isinstance(item, dict) or item.keys() != {'resource_kind', 'resource_id'}
                or not _nonblank_text(item['resource_kind']) or not _nonblank_text(item['resource_id'])):
            raise ValueError('Acceptance required_resource_releases requires resource_kind and resource_id')
        pair = (item['resource_kind'], item['resource_id'])
        if pair in seen:
            raise ValueError('Duplicate resource requirement in required_resource_releases')
        seen.add(pair)


def validate_successor_intent(intent: Any, *, project: str, contract: dict[str, Any]) -> str:
    required = {'successor_key', 'owner', 'scope', 'verifiable_endpoint'}
    optional = {'title', 'budget', 'required_resource_releases'}
    if not isinstance(intent, dict) or intent.keys() - optional != required:
        raise ValueError('Acceptance successor intent requires successor_key, owner, scope and verifiable_endpoint')
    key = intent['successor_key']
    if (not isinstance(key, dict)
            or key.keys() != {'project', 'parent_task_id', 'contract_revision', 'obligation_id'}
            or key['project'] != project
            or key['parent_task_id'] != contract['parent_task_id']
            or key['contract_revision'] != contract['contract_revision']
            or not safe_id(key['obligation_id'])):
        raise ValueError('Acceptance successor_key differs from the frozen project, parent task or contract revision')
    declared = set(contract['declared_obligations'])
    if declared and key['obligation_id'] not in declared:
        raise ValueError(f"Undeclared acceptance successor obligation: {key['obligation_id']}")
    for field in ('owner', 'scope', 'verifiable_endpoint'):
        if not _nonblank_text(intent[field]):
            raise ValueError(f'Acceptance successor {field} must be nonblank text')
    if 'title' in intent and not _nonblank_text(intent['title']):
        raise ValueError('Acceptance successor title must be nonblank text')
    if 'budget' in intent and not isinstance(intent['budget'], dict):
        raise ValueError('Acceptance successor budget must be a JSON object')
    if 'required_resource_releases' in intent:
        _validate_required_resource_releases(intent['required_resource_releases'])
    return successor_dedup_key(key)


def validate_explicit_wait(wait: Any, *, contract: dict[str, Any]) -> None:
    required = {'owner', 'unblock_condition', 'reason'}
    optional = {'required_human_approval'}
    if not isinstance(wait, dict) or wait.keys() - optional != required:
        raise ValueError('Acceptance explicit_wait requires owner, unblock_condition and reason')
    for field in ('owner', 'unblock_condition', 'reason'):
        if not _nonblank_text(wait[field]):
            raise ValueError(f'Acceptance explicit_wait {field} must be nonblank text')
    if 'required_human_approval' in wait:
        _validate_human_approval_requirement(wait['required_human_approval'])
        expected = contract.get('required_human_approval')
        if expected is not None and wait['required_human_approval'] != expected:
            raise ValueError('Acceptance explicit_wait human approval binding differs from the frozen contract')


def validate_resource_release(release: Any) -> None:
    required = {'resource_kind', 'resource_id', 'receipt_sha256'}
    optional = {'owner', 'status'}
    if not isinstance(release, dict) or release.keys() - optional != required:
        raise ValueError('Acceptance resource_release requires resource_kind, resource_id and receipt_sha256')
    if (not _nonblank_text(release['resource_kind']) or not _nonblank_text(release['resource_id'])
            or not sha256(release['receipt_sha256'])):
        raise ValueError('Acceptance resource_release has invalid kind, id or receipt digest')
    if 'owner' in release and not _nonblank_text(release['owner']):
        raise ValueError('Acceptance resource_release owner must be nonblank text')
    if 'status' in release and not _nonblank_text(release['status']):
        raise ValueError('Acceptance resource_release status must be nonblank text')


def acceptance_record_name(command_id: str) -> str:
    return 'acceptance-' + command_id


def acceptance_intent(opening: dict[str, Any], start_attempt_sha256: str, run_id: str,
                      decision: dict[str, Any]) -> dict[str, Any]:
    return {**_update_intent(opening, start_attempt_sha256, run_id, 'record_acceptance'), 'decision': decision}


def _matches_human_approval(ref: dict[str, Any], required: dict[str, Any]) -> bool:
    return (
        ref['producer_role'] == 'human_approver'
        and ref['producer'] == required['approver']
        and ref.get('plan_sha256') == required['plan_sha256']
        and ref.get('candidate_sha') == required['candidate_sha']
        and _nonblank_text(ref.get('decision_id'))
    )


def _validate_acceptance_decision(
    opening: dict[str, Any],
    decision: Any,
    *,
    prior_evidence_refs: list[dict[str, Any]] | None = None,
    prior_work_units: dict[str, Any] | None = None,
    observed_receipts: dict[str, dict[str, Any]] | None = None,
    authenticated_actor: str | None = None,
) -> dict[str, Any]:
    required = {
        'parent_task_id',
        'contract_revision',
        'authority_version',
        'work_unit_id',
        'work_unit_disposition',
        'parent_outcome',
        'decided_by',
        'evidence_refs',
        'successor_intents',
        'explicit_wait',
    }
    optional = {'resource_releases'}
    if not isinstance(decision, dict) or decision.keys() - optional != required:
        raise ValueError('Campaign acceptance decision requires exact structured fields')
    contracts = acceptance_contracts_by_id(opening)
    parent_id = decision['parent_task_id']
    if not safe_id(parent_id) or parent_id not in contracts:
        raise ValueError('Campaign acceptance decision references an undeclared parent_task_id')
    contract = contracts[parent_id]
    if decision['contract_revision'] != contract['contract_revision']:
        raise ValueError('Campaign acceptance contract_revision differs from the frozen contract')
    if decision['authority_version'] != contract['authority_version']:
        raise ValueError('Campaign acceptance authority_version differs from the frozen contract')
    publisher = contract.get('fixed_check_publisher')
    is_publisher = publisher is not None and decision['decided_by'] == fixed_check_publisher_actor(publisher)
    authorized = is_publisher or decision['decided_by'] in contract['authorized_deciders']
    if authenticated_actor is not None and (
        not _nonblank_text(authenticated_actor)
        or decision['decided_by'] != authenticated_actor
        or not authorized
    ):
        raise ValueError('Authenticated caller identity does not match authorized acceptance decider')
    if not authorized:
        raise ValueError('Campaign acceptance decider is not authorized by the frozen contract')
    work_unit_id = decision['work_unit_id']
    disposition = decision['work_unit_disposition']
    outcome = decision['parent_outcome']
    if (not safe_id(work_unit_id) or disposition not in ACCEPTANCE_WORK_UNIT_DISPOSITIONS
            or outcome not in ACCEPTANCE_PARENT_OUTCOMES):
        raise ValueError('Campaign acceptance has an invalid work_unit_id, disposition or parent_outcome')
    evidence_refs = decision['evidence_refs']
    if not isinstance(evidence_refs, list) or not evidence_refs:
        raise ValueError('Campaign acceptance decision requires at least one original evidence reference')
    declared_tasks = tasks_by_id(opening)
    bound_task_ids = set(contract.get('task_ids', ()))
    for ref in evidence_refs:
        validate_evidence_ref(ref, parent_task_id=parent_id)
        if observed_receipts is not None and (ref['work_unit_id'] in bound_task_ids or ref['work_unit_id'] in declared_tasks):
            observed = observed_receipts.get(ref['work_unit_id'])
            if observed is None:
                raise ValueError('Campaign acceptance references a declared task without an original observed receipt')
            if ref['receipt_sha256'] != identity(observed):
                raise ValueError('Campaign acceptance receipt_sha256 differs from the original observed task receipt')
    if is_publisher:
        if prior_evidence_refs:
            raise ValueError('Campaign fixed-check publisher requires a parent with no prior decisions')
        _require_fixed_check_publisher_decision(contract, declared_tasks, decision, observed_receipts)
    if disposition == 'rejected_variant_closed' and not contract['allow_negative_work_unit_closure']:
        raise ValueError('Campaign acceptance contract forbids negative Work Unit closure')
    if outcome == 'closed_legitimately' and not contract['allow_legitimate_negative_closure']:
        raise ValueError('Campaign acceptance contract forbids legitimate negative parent closure')
    if outcome == 'accepted' and disposition in ACCEPTANCE_NON_ACCEPTING_DISPOSITIONS:
        raise ValueError('Negative or non-accepting Work Unit disposition cannot mark the parent task accepted')
    if 'target_head_sha' in contract:
        target_sha = contract['target_head_sha']
        ci_refs = [ref for ref in evidence_refs if ref['producer_role'] == 'ci_provider']
        for ref in ci_refs:
            if ref.get('head_sha') != target_sha:
                raise ValueError('CI evidence head_sha differs from the frozen contract target_head_sha')
    for ref in evidence_refs:
        if ref['scope'] == 'human_plan_approval' and ref['producer_role'] != 'human_approver':
            raise ValueError('Non-human producer cannot supply human_plan_approval evidence')
    # Saved commands and the Update validator can inspect one packet at a time.
    # The live admission and History projection supply the original prior decisions.
    if outcome == 'accepted' and prior_evidence_refs is not None:
        accumulated = [*prior_evidence_refs, *evidence_refs]
        if 'target_head_sha' in contract and not any(
            ref['producer_role'] == 'ci_provider' and ref.get('head_sha') == contract['target_head_sha']
            for ref in accumulated
        ):
            raise ValueError('CI acceptance requires a verified ci_provider receipt bound to target_head_sha')
        if 'required_human_approval' in contract and not any(
            _matches_human_approval(ref, contract['required_human_approval']) for ref in accumulated
        ):
            raise ValueError('Parent task acceptance requires authorized human approval bound to plan and candidate')
        require_passed_work_units(
            contract.get('required_work_units', ()), prior_work_units, work_unit_id,
            has_work_unit_evidence(evidence_refs, work_unit_id),
        )
    successors = decision['successor_intents']
    explicit_wait = decision['explicit_wait']
    if not isinstance(successors, list):
        raise ValueError('Campaign acceptance successor_intents must be a list')
    if outcome == 'open_with_successors':
        if not successors or explicit_wait is not None:
            raise ValueError('open_with_successors requires at least one named successor and no explicit_wait')
        seen_keys: set[str] = set()
        for item in successors:
            dedup_id = validate_successor_intent(item, project=opening['project'], contract=contract)
            require_assignment_successor(opening, item)
            if dedup_id in seen_keys:
                raise ValueError('Duplicate successor_key inside a single acceptance decision command')
            seen_keys.add(dedup_id)
    elif outcome == 'open_waiting':
        if explicit_wait is None or successors:
            raise ValueError('open_waiting requires an explicit_wait and no successor_intents')
        validate_explicit_wait(explicit_wait, contract=contract)
    elif successors or explicit_wait is not None:
        raise ValueError('Terminal parent acceptance outcome cannot emit successors or explicit_wait')
    releases = decision.get('resource_releases', [])
    if not isinstance(releases, list):
        raise ValueError('Campaign acceptance resource_releases must be a list')
    for release in releases:
        validate_resource_release(release)
    return contract


def validate_acceptance_command(
    opening: dict[str, Any],
    start_attempt_sha256: str,
    run_id: str,
    command: Any,
    *,
    prior_evidence_refs: list[dict[str, Any]] | None = None,
    prior_work_units: dict[str, Any] | None = None,
    observed_receipts: dict[str, dict[str, Any]] | None = None,
    authenticated_actor: str | None = None,
) -> dict[str, Any]:
    if not isinstance(command, dict) or command.keys() != {'intent', 'attempt'}:
        raise ValueError('Campaign acceptance command requires its complete intent and attempt')
    intent, attempt = command['intent'], command['attempt']
    if not isinstance(intent, dict) or not isinstance(attempt, dict):
        raise ValueError('Campaign acceptance requires structured intent and attempt')
    decision = intent.get('decision')
    contract = _validate_acceptance_decision(
        opening,
        decision,
        prior_evidence_refs=prior_evidence_refs,
        prior_work_units=prior_work_units,
        observed_receipts=observed_receipts,
        authenticated_actor=authenticated_actor,
    )
    assert isinstance(decision, dict)
    if identity(intent) != identity(acceptance_intent(opening, start_attempt_sha256, run_id, decision)):
        raise ValueError('Campaign acceptance intent does not bind the original opening, Run and decision')
    update_id = attempt.get('update_id')
    if (not isinstance(update_id, str) or not update_id.startswith(ACCEPTANCE_UPDATE_PREFIX)
            or not safe_id(update_id[len(ACCEPTANCE_UPDATE_PREFIX):])
            or identity(attempt) != identity(update_attempt(intent, update_id))):
        raise ValueError('Campaign acceptance attempt differs from its original intent or Update ID')
    return contract


def acceptance_receipt(command: dict[str, Any]) -> dict[str, Any]:
    intent, attempt = command['intent'], command['attempt']
    decision = intent['decision']
    return {
        **update_receipt(intent, attempt, 'recorded'),
        'parent_task_id': decision['parent_task_id'],
        'contract_revision': decision['contract_revision'],
        'authority_version': decision['authority_version'],
        'work_unit_id': decision['work_unit_id'],
        'work_unit_disposition': decision['work_unit_disposition'],
        'parent_outcome': decision['parent_outcome'],
        'evidence_ref_ids': sorted({evidence_ref_id(ref) for ref in decision['evidence_refs']}),
        'successor_keys': [successor_dedup_key(item['successor_key']) for item in decision['successor_intents']],
        'explicit_wait_sha256': (
            identity(decision['explicit_wait']) if decision['explicit_wait'] is not None else None
        ),
    }


def require_acceptance_receipt(intent: dict[str, Any], attempt: dict[str, Any], receipt: Any) -> dict[str, Any]:
    if not isinstance(receipt, dict) or identity(receipt) != identity(acceptance_receipt({'intent': intent, 'attempt': attempt})):
        raise ValueError('Campaign acceptance receipt differs from its exact original Update')
    return receipt


def claim_record_name(command_id: str) -> str:
    return 'claim-' + command_id


def claim_intent(
    opening: dict[str, Any],
    start_attempt_sha256: str,
    run_id: str,
    claim: dict[str, Any],
) -> dict[str, Any]:
    return {**_update_intent(opening, start_attempt_sha256, run_id, 'claim_successor'), 'claim': claim}


def validate_claim_command(
    opening: dict[str, Any],
    start_attempt_sha256: str,
    run_id: str,
    command: Any,
    *,
    authenticated_actor: str | None = None,
) -> dict[str, Any]:
    if not isinstance(command, dict) or command.keys() != {'intent', 'attempt'}:
        raise ValueError('Campaign claim command requires its complete intent and attempt')
    intent, attempt = command['intent'], command['attempt']
    if not isinstance(intent, dict) or not isinstance(attempt, dict):
        raise ValueError('Campaign claim requires structured intent and attempt')
    claim = intent.get('claim')
    required = {'parent_task_id', 'contract_revision', 'authority_version', 'successor_key', 'executor_id', 'attempt_id'}
    if not isinstance(claim, dict) or claim.keys() != required:
        raise ValueError('Campaign claim requires parent_task_id, contract_revision, authority_version, successor_key, executor_id and attempt_id')
    contracts = acceptance_contracts_by_id(opening)
    parent_id = claim['parent_task_id']
    if not safe_id(parent_id) or parent_id not in contracts:
        raise ValueError('Campaign claim references an undeclared parent_task_id')
    contract = contracts[parent_id]
    if claim['contract_revision'] != contract['contract_revision']:
        raise ValueError('Campaign claim contract_revision differs from the frozen contract')
    if claim['authority_version'] != contract['authority_version']:
        raise ValueError('Campaign claim authority_version differs from the frozen contract')
    key = claim['successor_key']
    if (not isinstance(key, dict)
            or key.keys() != {'project', 'parent_task_id', 'contract_revision', 'obligation_id'}
            or key['project'] != opening['project']
            or key['parent_task_id'] != parent_id
            or key['contract_revision'] != contract['contract_revision']
            or not safe_id(key['obligation_id'])):
        raise ValueError('Campaign claim successor_key differs from the frozen project, parent task or contract revision')
    declared = set(contract['declared_obligations'])
    if declared and key['obligation_id'] not in declared:
        raise ValueError(f"Undeclared claim successor obligation: {key['obligation_id']}")
    if not _nonblank_text(claim['executor_id']) or not _nonblank_text(claim['attempt_id']):
        raise ValueError('Campaign claim requires nonblank executor_id and attempt_id')
    if authenticated_actor is not None and (
        not _nonblank_text(authenticated_actor) or claim['executor_id'] != authenticated_actor
    ):
        raise ValueError('Authenticated caller identity does not match claim executor_id')
    if identity(intent) != identity(claim_intent(opening, start_attempt_sha256, run_id, claim)):
        raise ValueError('Campaign claim intent does not bind the original opening, Run and claim')
    update_id = attempt.get('update_id')
    if (not isinstance(update_id, str) or not update_id.startswith(CLAIM_UPDATE_PREFIX)
            or not safe_id(update_id[len(CLAIM_UPDATE_PREFIX):])
            or identity(attempt) != identity(update_attempt(intent, update_id))):
        raise ValueError('Campaign claim attempt differs from its original intent or Update ID')
    return contract


def claim_receipt(
    command: dict[str, Any],
    decision: str,
    *,
    winner: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if decision not in ('claimed', 'already_claimed'):
        raise ValueError('Campaign claim decision must be claimed or already_claimed')
    intent, attempt = command['intent'], command['attempt']
    claim = intent['claim']
    base = {
        **update_receipt(intent, attempt, decision),
        'parent_task_id': claim['parent_task_id'],
        'contract_revision': claim['contract_revision'],
        'authority_version': claim['authority_version'],
        'dedup_id': successor_dedup_key(claim['successor_key']),
        'successor_key': deepcopy(claim['successor_key']),
        'executor_id': claim['executor_id'],
        'attempt_id': claim['attempt_id'],
    }
    if decision == 'already_claimed':
        if not isinstance(winner, dict) or winner.get('decision') != 'claimed':
            raise ValueError('already_claimed receipt requires the original winning claim receipt')
        return {
            **base,
            'winner_update_id': winner['update_id'],
            'winner_executor_id': winner['executor_id'],
            'winner_attempt_id': winner['attempt_id'],
            'winner_claim_receipt_sha256': identity(winner),
        }
    return base


def require_claim_receipt(intent: dict[str, Any], attempt: dict[str, Any], receipt: Any) -> dict[str, Any]:
    if not isinstance(receipt, dict):
        raise ValueError('Campaign claim receipt differs from its exact original Update')
    decision = receipt.get('decision')
    if decision == 'claimed':
        expected = claim_receipt({'intent': intent, 'attempt': attempt}, 'claimed')
        if identity(receipt) != identity(expected):
            raise ValueError('Campaign claim receipt differs from its exact original Update')
        return receipt
    if decision == 'already_claimed':
        winner_uid = receipt.get('winner_update_id')
        winner_exec = receipt.get('winner_executor_id')
        winner_att = receipt.get('winner_attempt_id')
        winner_sha = receipt.get('winner_claim_receipt_sha256')
        if (not isinstance(winner_uid, str) or not winner_uid.startswith(CLAIM_UPDATE_PREFIX)
                or not _nonblank_text(winner_exec) or not _nonblank_text(winner_att) or not sha256(winner_sha)):
            raise ValueError('Campaign already_claimed receipt lacks verified winner metadata')
        expected = {
            **claim_receipt({'intent': intent, 'attempt': attempt}, 'claimed'),
            'decision': 'already_claimed',
            'winner_update_id': winner_uid,
            'winner_executor_id': winner_exec,
            'winner_attempt_id': winner_att,
            'winner_claim_receipt_sha256': winner_sha,
        }
        if identity(receipt) != identity(expected):
            raise ValueError('Campaign claim receipt differs from its exact original Update')
        return receipt
    raise ValueError('Campaign claim receipt differs from its exact original Update')


def verified_readback_resource_releases(task: Any, readback: Any) -> dict[tuple[str, str], str]:
    """Extract owner-verified resource releases strictly from verified Campaign readback observations."""
    if not training_gpu_release_task(task) or not isinstance(readback, dict) or readback.get('status') != 'available':
        return {}
    lease = readback.get('local_gpu_lease')
    if not isinstance(lease, dict) or lease.get('status') != 'released':
        return {}
    lease_id = lease.get('lease_id')
    proof = lease.get('release_ref', {}).get('proof_ref', {}) if isinstance(lease.get('release_ref'), dict) else {}
    raw_sha = proof.get('raw_sha256') if isinstance(proof, dict) else None
    if isinstance(lease_id, str) and lease_id and isinstance(raw_sha, str) and sha256(raw_sha):
        return {('local_gpu_lease', lease_id): raw_sha}
    return {}


def _apply_resource_fences(
    views: dict[str, dict[str, Any]],
    verified_resource_releases: dict[tuple[str, str], str] | None = None,
) -> None:
    """Derive resource-release readiness strictly from original-owner verified releases (never self-reported)."""
    released: dict[tuple[str, str], str] = dict(verified_resource_releases or {})
    for view in views.values():
        parent_ok = view['launch_permitted']
        parent_reason = view['launch_block_reason']
        for successor in view['successors_by_key'].values():
            reqs = successor.get('required_resource_releases', [])
            missing = [
                deepcopy(req) for req in reqs if (req['resource_kind'], req['resource_id']) not in released
            ]
            if missing:
                successor['missing_resource_releases'] = missing
            else:
                successor.pop('missing_resource_releases', None)
            if not parent_ok:
                successor['launch_permitted'] = False
                successor['launch_block_reason'] = parent_reason
                if successor.get('claim') is None:
                    successor['claim_state'] = 'fenced_no_launch'
            elif missing:
                successor['launch_permitted'] = False
                successor['launch_block_reason'] = 'awaiting_resource_release'
                if successor.get('claim') is None:
                    successor['claim_state'] = 'waiting_resource_release'
            else:
                successor['launch_permitted'] = True
                successor['launch_block_reason'] = None
                if successor.get('claim') is None:
                    successor['claim_state'] = 'pending_claim'


def _apply_claim_commands(
    opening: dict[str, Any],
    start_attempt_sha256: str,
    run_id: str,
    contracts: dict[str, dict[str, Any]],
    views: dict[str, dict[str, Any]],
    claim_commands: list[dict[str, Any]] | tuple[dict[str, Any], ...],
) -> None:
    """Replay successor claim commands deterministically in History order."""
    seen_claims: dict[str, str] = {}
    for command in claim_commands:
        if not isinstance(command, dict) or not isinstance(command.get('attempt'), dict):
            raise ValueError('Campaign claim command requires its complete intent and attempt')
        update_id = command['attempt'].get('update_id')
        command_sha = identity(command)
        if isinstance(update_id, str) and update_id in seen_claims:
            if seen_claims[update_id] != command_sha:
                raise ValueError('Campaign claim command conflicts with its original recorded claim')
            continue
        validate_claim_command(opening, start_attempt_sha256, run_id, command)
        assert isinstance(update_id, str)
        claim = command['intent']['claim']
        parent_id = claim['parent_task_id']
        contract = contracts[parent_id]
        view = views[parent_id]
        dedup_id = successor_dedup_key(claim['successor_key'])
        successor = view['successors_by_key'].get(dedup_id)
        if successor is None:
            raise ValueError('Campaign claim references a successor_key absent from recorded acceptance decisions')
        if claim['executor_id'] != successor['owner'] and claim['executor_id'] not in contract['authorized_deciders']:
            raise ValueError('Campaign claim executor is not authorized for the target successor')
        seen_claims[update_id] = command_sha
        existing_claim = successor.get('claim')
        if existing_claim is None:
            receipt = claim_receipt(command, 'claimed')
            claim_view = {
                'update_id': update_id,
                'command_sha256': command_sha,
                'executor_id': claim['executor_id'],
                'attempt_id': claim['attempt_id'],
                'claim_receipt_sha256': identity(receipt),
                'receipt': receipt,
            }
            successor['claim'] = claim_view
            successor['claim_state'] = 'claimed'
            view['claims_by_successor_key'][dedup_id] = claim_view
            view['claim_attempts_by_update_id'][update_id] = {
                'update_id': update_id,
                'command_sha256': command_sha,
                'dedup_id': dedup_id,
                'decision': 'claimed',
                'receipt': receipt,
            }
        else:
            receipt = claim_receipt(command, 'already_claimed', winner=existing_claim['receipt'])
            view['claim_attempts_by_update_id'][update_id] = {
                'update_id': update_id,
                'command_sha256': command_sha,
                'dedup_id': dedup_id,
                'decision': 'already_claimed',
                'winner_update_id': existing_claim['update_id'],
                'winner_executor_id': existing_claim['executor_id'],
                'winner_claim_receipt_sha256': existing_claim['claim_receipt_sha256'],
                'receipt': receipt,
            }


def acceptance_projection(
    opening: dict[str, Any],
    start_attempt_sha256: str,
    run_id: str,
    commands: list[dict[str, Any]] | tuple[dict[str, Any], ...],
    *,
    claim_commands: list[dict[str, Any]] | tuple[dict[str, Any], ...] = (),
    observed_receipts: dict[str, dict[str, Any]] | None = None,
    verified_resource_releases: dict[tuple[str, str], str] | None = None,
    stop_requested: bool = False,
    expired: bool = False,
    authority_revoked: bool = False,
    state_source: str = 'workflow',
) -> dict[str, dict[str, Any]]:
    """Build the deterministic per-parent-task acceptance view without rewriting historical decisions."""
    contracts = acceptance_contracts_by_id(opening)
    if not contracts:
        if commands or claim_commands:
            raise ValueError('Campaign acceptance decisions lack frozen acceptance_contracts')
        return {}
    views: dict[str, dict[str, Any]] = {}
    for parent_id, contract in contracts.items():
        block_reason = (
            'stop_requested' if stop_requested
            else 'authority_revoked' if authority_revoked
            else 'deadline_expired' if expired
            else 'business_paused' if contract.get('paused') is True
            else None
        )
        launch_ok = block_reason is None
        views[parent_id] = {
            'parent_task_id': parent_id,
            'contract_revision': contract['contract_revision'],
            'authority_version': contract['authority_version'],
            'owner': contract.get('owner'),
            'parent_outcome': 'open',
            'decisions_by_update_id': {},
            'evidence_by_id': {},
            'work_units': {},
            'successors_by_key': {},
            'claims_by_successor_key': {},
            'claim_attempts_by_update_id': {},
            'explicit_wait': None,
            'resource_releases': [],
            'launch_permitted': launch_ok,
            'launch_block_reason': block_reason,
            'state_source': state_source,
        }
    seen_commands: dict[str, str] = {}
    seen_release_digests: dict[str, set[str]] = {parent_id: set() for parent_id in contracts}
    for command in commands:
        if not isinstance(command, dict) or not isinstance(command.get('attempt'), dict):
            raise ValueError('Campaign acceptance command requires its complete intent and attempt')
        update_id = command['attempt'].get('update_id')
        command_sha = identity(command)
        if isinstance(update_id, str) and update_id in seen_commands:
            if seen_commands[update_id] != command_sha:
                raise ValueError('Campaign acceptance command conflicts with its original recorded decision')
            continue
        intent = command.get('intent')
        parent_id = intent['decision']['parent_task_id'] if isinstance(intent, dict) and isinstance(intent.get('decision'), dict) else None
        prior_refs = list(views[parent_id]['evidence_by_id'].values()) if isinstance(parent_id, str) and parent_id in views else []
        prior_work_units = views[parent_id]['work_units'] if isinstance(parent_id, str) and parent_id in views else None
        validate_acceptance_command(
            opening,
            start_attempt_sha256,
            run_id,
            command,
            prior_evidence_refs=prior_refs,
            prior_work_units=prior_work_units,
            observed_receipts=observed_receipts,
        )
        assert isinstance(update_id, str) and isinstance(parent_id, str)
        view = views[parent_id]
        if view['parent_outcome'] in ACCEPTANCE_TERMINAL_OUTCOMES:
            raise ValueError('Terminal parent task acceptance decision cannot be overwritten by another command')
        seen_commands[update_id] = command_sha
        receipt = acceptance_receipt(command)
        decision = command['intent']['decision']
        launch_ok = view['launch_permitted']
        block_reason = view['launch_block_reason']
        ref_ids: list[str] = []
        for ref in decision['evidence_refs']:
            ref_id = evidence_ref_id(ref)
            ref_ids.append(ref_id)
            view['evidence_by_id'][ref_id] = deepcopy(ref)
        view['decisions_by_update_id'][update_id] = {
            'update_id': update_id,
            'command_sha256': command_sha,
            'decided_by': decision['decided_by'],
            'work_unit_id': decision['work_unit_id'],
            'work_unit_disposition': decision['work_unit_disposition'],
            'parent_outcome': decision['parent_outcome'],
            'evidence_ref_ids': sorted(set(ref_ids)),
            'receipt': receipt,
        }
        unit_id = decision['work_unit_id']
        unit = view['work_units'].setdefault(
            unit_id,
            {'work_unit_id': unit_id, 'dispositions': [], 'latest_disposition': None, 'evidence_ref_ids': []},
        )
        unit['dispositions'].append({'update_id': update_id, 'disposition': decision['work_unit_disposition']})
        unit['latest_disposition'] = decision['work_unit_disposition']
        unit['accepted_evidence'] = (
            decision['work_unit_disposition'] == 'accepted_work_unit'
            and has_work_unit_evidence(decision['evidence_refs'], unit_id)
        )
        unit['evidence_ref_ids'] = sorted(set(unit['evidence_ref_ids']) | set(ref_ids))
        for release in decision.get('resource_releases', ()):
            release_sha = identity(release)
            if release_sha not in seen_release_digests[parent_id]:
                seen_release_digests[parent_id].add(release_sha)
                view['resource_releases'].append(deepcopy(release))
        for successor in decision['successor_intents']:
            dedup_id = successor_dedup_key(successor['successor_key'])
            existing = view['successors_by_key'].get(dedup_id)
            req_releases = successor.get('required_resource_releases', [])
            if existing is not None:
                require_same_successor(existing, successor)
                existing['depends_on_evidence_ref_ids'] = sorted(
                    set(existing['depends_on_evidence_ref_ids']) | set(ref_ids)
                )
            else:
                view['successors_by_key'][dedup_id] = {
                    'dedup_id': dedup_id,
                    'successor_key': deepcopy(successor['successor_key']),
                    'owner': successor['owner'],
                    'scope': successor['scope'],
                    'verifiable_endpoint': successor['verifiable_endpoint'],
                    **({'title': successor['title']} if 'title' in successor else {}),
                    **({'budget': deepcopy(successor['budget'])} if 'budget' in successor else {}),
                    **(
                        {'required_resource_releases': deepcopy(req_releases)}
                        if 'required_resource_releases' in successor
                        else {}
                    ),
                    'depends_on_evidence_ref_ids': sorted(set(ref_ids)),
                    'claim': None,
                    'claim_state': 'pending_claim' if launch_ok else 'fenced_no_launch',
                    'launch_permitted': launch_ok,
                    'launch_block_reason': block_reason,
                }
        outcome = decision['parent_outcome']
        view['parent_outcome'] = outcome
        if outcome == 'open_waiting':
            wait_copy = deepcopy(decision['explicit_wait'])
            wait_copy['bound_evidence_ref_ids'] = sorted(view['evidence_by_id'].keys())
            view['explicit_wait'] = wait_copy
        else:
            view['explicit_wait'] = None
    _apply_claim_commands(opening, start_attempt_sha256, run_id, contracts, views, claim_commands)
    for view in views.values():
        outcome = view['parent_outcome']
        if view['launch_permitted'] and outcome != 'open_with_successors':
            view['launch_permitted'] = False
            view['launch_block_reason'] = (
                'acceptance_terminal' if outcome in ACCEPTANCE_TERMINAL_OUTCOMES
                else 'acceptance_waiting' if outcome == 'open_waiting'
                else 'acceptance_not_recorded'
            )
    _apply_resource_fences(views, verified_resource_releases)
    return views
