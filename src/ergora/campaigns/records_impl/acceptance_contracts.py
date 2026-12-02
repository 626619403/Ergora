"""Acceptance contract validation, evidence references, successor intents, and decision commands."""

import re
from typing import Any

from ergora.campaigns.records_impl.primitives import (
    ACCEPTANCE_EVIDENCE_IDENTITY_FIELDS,
    ACCEPTANCE_NON_ACCEPTING_DISPOSITIONS,
    ACCEPTANCE_PARENT_OUTCOMES,
    ACCEPTANCE_PRODUCER_ROLES,
    ACCEPTANCE_UPDATE_PREFIX,
    ACCEPTANCE_WORK_UNIT_DISPOSITIONS,
    MAX_ACCEPTANCE_CONTRACTS,
    _git_oid,
    _nonblank_text,
    _update_intent,
    acceptance_contracts_by_id,
    assignment_task,
    safe_id,
    sha256,
    tasks_by_id,
    training_readback_task,
    update_attempt,
    update_receipt,
)
from ergora.development.envelopes import identity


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
