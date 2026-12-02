"""Historical failure matching, skip decisions, and training cycle candidate authentication."""

import hashlib
from pathlib import Path

import ergora.training.execution_protocol as protocol
from ergora.runtime import budget_clock
from ergora.storage.assets import decode_record

from .baseline import _baseline_reference
from .common import (
    build_analysis_packet,
    read_cpu_preparation_admission,
    resolve,
    validate_cpu_applicability,
    validate_trial_diagnostics,
)
from .profiles import cpu_reuse_identity, profile_bundle
from .screen import _screen_result


def _failure_actual_identities(actual, plan, ordinal, *, current_context=None, authorization=None):
    """Compare original execution proofs with a separately observed current CPU.

    Original timings/window data establish the old negative's applicability;
    they are never presented as observations of the new unexecuted choice.
    """
    import ergora.training.materials as materials
    from ergora.training.runtime.context import _TrainingProject

    admitted = plan['admissions'][ordinal]['observation']['experiment']
    selector = admitted['manifest']['baseline_reference']
    project = _TrainingProject({'project': plan['project'], 'control_home': plan['control_home']})
    baseline = resolve('_baseline_reference', _baseline_reference)(project, plan['control_home'], selector)
    validate_cpu_applicability(baseline, screen=actual)
    # This reader consumes only the original, source-owned raw window proofs.
    # Generic old CPU labels cannot be backfilled by a successful current read.
    original_cpu = resolve('cpu_reuse_identity', cpu_reuse_identity)(baseline, actual)
    original_typed = baseline.get('cpu_contract')
    if original_typed is None:
        raise ValueError('unsupported: original baseline has no admitted CPU operation contract')
    state_root = Path(plan['project']['registration']['definition']['execution']['state_directory'])
    current_typed = resolve('read_cpu_preparation_admission', read_cpu_preparation_admission)(state_root, admitted['manifest']['experiment_id'],
        admitted['manifest'], admitted['current_runner'])
    if current_typed is None or current_context is None:
        raise ValueError('unsupported: current CPU admission lacks its original C/A and P/S/H observations')
    current_cpu = protocol.read_cycle_cpu_context(current_context, contract=current_typed['contract'])
    current_material = protocol.read_trial_reference(current_context)
    context_identity = current_material['operation']
    context_plan = decode_record(protocol.read_raw(Path(context_identity['control_home']) / 'training-cycles'
        / context_identity['project'] / context_identity['cycle_id'] / 'cycle.json', protocol.ARTIFACT_LIMIT))
    if (context_plan != plan or context_identity['ordinal'] != ordinal
            or (authorization is not None and any(context_identity[key] != authorization[key]
                for key in ('control_home', 'project', 'cycle_id', 'input_sha256', 'authorization_sha256') if key in authorization))):
        raise ValueError('Current CPU context differs from this exact selected birth/ordinal')
    if authorization is not None and context_identity['authorization_sha256'] != authorization['sha256']:
        raise ValueError('Current CPU context differs from its original normal authorization')
    current_environment = current_material['environment']
    original_environment = baseline['reference']['receipt']['environment']['observed']
    protocol._match(actual['result']['workload']['scope']['environment'], original_environment,
        'Original screen and baseline environment')
    if original_environment.get('dependencies') != 'Python standard library':
        raise ValueError('unsupported: historical CPU dependency scope is not the supported stdlib execution')
    output = Path(actual['output'])
    configuration = decode_record(protocol.read_raw(output / 'configuration-receipt.json', protocol.ARTIFACT_LIMIT))
    original_request = decode_record(protocol.read_raw(output.parent / 'configuration-request.json', 16 * protocol.LIMIT))
    reference_read = decode_record(protocol.read_raw(output / 'baseline-reference-read.json', protocol.ARTIFACT_LIMIT))
    observations = configuration['observations']
    validate_cpu_applicability(baseline, observations=observations, screen=actual)
    original_sources = {arm: observations[arm]['source_sha256'] for arm in ('baseline', 'candidate')}
    inputs = materials.require_driver(admitted['manifest'], admitted['current_runner'])
    if inputs is None or inputs['kind'] != 'prepared-json':
        raise ValueError('unsupported: current reuse needs its original complete prepared configuration bytes')
    current_sources = {}
    for arm in ('baseline', 'candidate'):
        raw = protocol.read_raw(state_root / materials.relative(inputs[arm]['path']), protocol.LIMIT)
        materials.json_configuration(raw)
        current_sources[arm] = hashlib.sha256(raw).hexdigest()
        if len(raw) != inputs[arm]['bytes'] or current_sources[arm] != inputs[arm]['sha256']:
            raise ValueError('Current original configuration input changed before known-negative reuse')
    projection = reference_read['projection']
    allowed = set(projection['allowed_deltas'])
    if any(item['relation'] not in ('matched', 'not_applicable') and not (
            item['relation'] == 'different' and item['field'] in allowed) for item in projection['relations']):
        raise ValueError('Historical input/initialization/effective projection is not comparable')
    original = baseline['reference']['receipt']
    if (not original['measurement'] or any(item['measurement_mode'] != 'unprofiled' or
            item['elapsed_seconds'] <= 0 or item['source_samples'] <= 0 for item in original['measurement'])):
        raise ValueError('Historical noise/range lacks actual original unprofiled reference windows')
    if actual['diagnostics']['status'] != 'complete':
        raise ValueError('unsupported: historical reuse has no actual capture/readback window proof')
    original_contract = {key: value for key, value in original_request['execution']['plan'].items()
        if key != 'verification_experiment_id'}
    current_contract = {key: value for key, value in admitted['manifest']['execution']['plan'].items()
        if key != 'verification_experiment_id'}
    # Each side has its own source: original measured request/configuration and
    # window proofs versus current frozen inputs plus fresh physical placement.
    historical = {'cpu_execution': original_cpu, 'environment': original_environment,
        'cpu_contract_sha256': original_typed['contract_sha256'],
        'configuration_sources': original_sources, 'execution_contract': original_contract,
        'baseline_reference_sha256': actual['result']['reference']['reference_sha256']}
    current = {'cpu_execution': current_cpu, 'environment': current_environment,
        'cpu_contract_sha256': current_typed['contract_sha256'],
        'configuration_sources': current_sources, 'execution_contract': current_contract,
        'baseline_reference_sha256': selector['reference_sha256']}
    return current, historical


def _historical_failure(historical: dict, plan: dict, ordinal: int, *, current_context=None, authorization=None) -> str:
    """Authenticate old typed evidence and durable cleanup through their original owners."""
    protocol._exact(historical, ('observation', 'diagnostics', 'cleanup'), 'Historical failure sources')
    observed = protocol.read_trial_reference(historical['observation'])
    diagnostics = protocol.read_trial_reference(historical['diagnostics'])
    protocol._exact(diagnostics, ('profile', 'packet', 'analysis', 'baseline_analysis'), 'Historical complete trial diagnostics')
    cleanup = protocol.read_trial_reference(historical['cleanup'])
    if observed.get('kind') != 'training-cycle-trial-observation':
        raise ValueError('Historical failure requires its complete original typed trial observation')
    experiment = observed['experiment']
    ident = experiment['experiment_id']
    chain = protocol.ExecutionRecords(plan['project'], ident, plan['control_home']).load()
    actual_cleanup = chain.observe(durable=True)
    protocol._match({key: actual_cleanup[key] for key in ('owner', 'records', 'record_sha256', 'raw_sha256')},
        {key: cleanup[key] for key in ('owner', 'records', 'record_sha256', 'raw_sha256')}, 'Historical actual managed cleanup')
    if not all(cleanup.get(key) is True for key in
            ('durable_stop_confirmed', 'executor_stop_confirmed', 'reap_record_observed')):
        raise ValueError('Historical failure cleanup is unknown')
    from ergora.training.runtime.context import _TrainingProject

    project = _TrainingProject({'project': plan['project'], 'control_home': plan['control_home']})
    assert (
        chain.records['request'] is not None
        and chain.native is not None
        and chain.intent is not None
    )
    job = {'job_id': chain.records['request']['job_id'], 'binding': chain.native['experiment']['binding']}
    actual = _screen_result(project, ident, plan['control_home'], job)
    if (not actual['complete'] or actual['result'] != observed['screen'] or
            actual['state'] not in ('SCREEN_COMPLETED', 'SCREEN_REJECTED')):
        raise ValueError('Historical typed screen evidence changed or is incomplete')
    screen = actual['result']
    if actual['state'] == 'SCREEN_COMPLETED' and screen['performance_state'] not in ('no_gain', 'below_noise'):
        raise ValueError('Historical result is not a reusable known negative')
    policy = plan['definition']['profile_policy']
    bundle = profile_bundle(Path(actual['output']), policy)
    checked = validate_trial_diagnostics(bundle, policy)
    protocol._match(checked, protocol.read_trial_reference(diagnostics['profile']), 'Historical actual diagnostic receipt')
    original_cycle = Path(chain.intent['control_home']) / 'training-cycles' / chain.intent['project'] / chain.intent['budget']['cycle_id']
    original_authorization = decode_record(protocol.read_raw(original_cycle / 'authorization.json'))
    original_raw = protocol.read_raw(original_cycle / 'cycle.json', protocol.ARTIFACT_LIMIT)
    original_plan = decode_record(original_raw)
    original_ordinal = chain.intent['budget']['controller']['ordinal']
    if (original_authorization['schema_version'] != 5 or original_plan['definition']['execution_scope'] != protocol.D_SCOPE or
            hashlib.sha256(original_raw).hexdigest() != original_authorization['input_sha256'] or
            protocol.CycleAdmission._sha({key: item for key, item in original_authorization.items() if key != 'sha256'}) != original_authorization['sha256'] or
            chain.intent['budget']['authorization_sha256'] != original_authorization['sha256']):
        raise ValueError('Historical failure lacks its original bounded trial birth and immutable plan')
    protocol._frozen_cycle_materials(original_plan, original_cycle)
    protocol._analysis_receipt(diagnostics['analysis'], original_plan, original_authorization, original_ordinal, 'screen',
        protocol.CycleAdmission._sha(protocol.read_trial_reference(diagnostics['packet'])))
    baseline_diagnostics = diagnostics['baseline_analysis']
    protocol._exact(baseline_diagnostics, ('packet', 'analysis'), 'Historical baseline diagnostics')
    protocol._analysis_receipt(baseline_diagnostics['analysis'], original_plan, original_authorization, -1, 'baseline',
        protocol.CycleAdmission._sha(protocol.read_trial_reference(baseline_diagnostics['packet'])))
    original_report = decode_record(protocol.read_raw(original_cycle / 'controller/trials' / str(original_ordinal) / 'trials.json', protocol.ARTIFACT_LIMIT))
    old_trial = original_report['trials'][original_ordinal]
    protocol.validate_trial_entry(old_trial)
    if (old_trial['kind'] != 'executed' or old_trial['observation'] != historical['observation'] or
            old_trial['sources']['cleanup'] != historical['cleanup'] or old_trial['diagnostics'] != diagnostics or
            old_trial['sources']['intent_sha256'] != protocol.CycleAdmission._sha(chain.intent)):
        raise ValueError('Historical negative diagnostics differ from the original completed trial and fixed slot')
    admitted = plan['admissions'][ordinal]['observation']['experiment']
    current_identity, original_identity = _failure_actual_identities(actual, plan, ordinal,
        current_context=current_context, authorization=authorization)
    current = protocol.trial_failure_fingerprint(admitted['manifest'], admitted['current_runner'],
        plan['search']['plan']['request']['screen_policy'], actual_identity=current_identity)
    previous = protocol.trial_failure_fingerprint(experiment['manifest'], experiment['current_runner'],
        observed['screen_policy'], actual_identity=original_identity)
    if current != previous:
        raise ValueError('Historical failure fingerprint differs from the current effective contract')
    return current


def validate_skip_decision(value: dict, *, plan=None, authorization=None, ordinal=None) -> dict:
    protocol._exact(value, ('schema_version', 'kind', 'protocol', 'control_home', 'project', 'cycle_id',
        'authorization_sha256', 'input_sha256', 'ordinal', 'variant_id', 'stage_map_sha256',
        'experiment_id', 'manifest_sha256', 'current_sources_sha256', 'fingerprint_sha256',
        'historical', 'absence_sha256', 'sha256', *(('current_context',) if 'current_context' in value else ())),
        'Known failure skip decision')
    if (value['schema_version'] != 1 or type(value['schema_version']) is not int or
            value['kind'] != 'training-known-failure-skip' or value['protocol'] != protocol.TRIAL_PROTOCOL
            or type(value['ordinal']) is not int or not 0 <= value['ordinal'] < 32):
        raise ValueError('Unsupported known failure skip decision')
    for key in ('authorization_sha256', 'input_sha256', 'stage_map_sha256', 'manifest_sha256',
                'current_sources_sha256', 'fingerprint_sha256', 'absence_sha256', 'sha256'):
        protocol._digest(value[key])
    if value['sha256'] != protocol.CycleAdmission._sha({key: item for key, item in value.items() if key != 'sha256'}):
        raise ValueError('Skip decision differs from its complete canonical SHA256')
    protocol._exact(value['historical'], ('observation', 'diagnostics', 'cleanup'), 'Historical failure sources')
    if plan is None or authorization is None:
        directory = Path(value['control_home']) / 'training-cycles' / value['project'] / value['cycle_id']
        authorization = decode_record(protocol.read_raw(directory / 'authorization.json'))
        raw = protocol.read_raw(directory / 'cycle.json', protocol.ARTIFACT_LIMIT)
        if hashlib.sha256(raw).hexdigest() != value['input_sha256']:
            raise ValueError('Skip decision lost its original complete cycle input')
        plan = decode_record(raw)
    ordinal = value['ordinal'] if ordinal is None else ordinal
    if (authorization['schema_version'] != 5 or authorization['sha256'] != value['authorization_sha256']
            or plan['definition']['execution_scope'] != protocol.D_SCOPE or ordinal != value['ordinal']):
        raise ValueError('Skip decision requires its current bounded screen birth')
    selected = plan['admissions'][ordinal]
    stage = plan['stage_map'][ordinal]
    expected = {'control_home': authorization['control_home'], 'project': authorization['project'],
        'cycle_id': authorization['cycle_id'], 'input_sha256': authorization['input_sha256'],
        'variant_id': stage['variant_id'], 'stage_map_sha256': protocol.CycleAdmission._sha(plan['stage_map']),
        'experiment_id': selected['experiment_id'], 'manifest_sha256': selected['manifest_sha256'],
        'current_sources_sha256': protocol.CycleAdmission._sha(authorization['measurement_sources'])}
    if any(value[name] != item for name, item in expected.items()):
        raise ValueError('Skip decision changed its original stage, source, parent or selection')
    if value['fingerprint_sha256'] != _historical_failure(value['historical'], plan, ordinal,
            current_context=value.get('current_context'), authorization=authorization):
        raise ValueError('Known failure fingerprint was not recomputed from original raw evidence')
    return value


def make_skip_decision(plan, authorization, ordinal, historical, *, absence_sha256, current_context=None):
    selected, stage = plan['admissions'][ordinal], plan['stage_map'][ordinal]
    value = {'schema_version': 1, 'kind': 'training-known-failure-skip', 'protocol': protocol.TRIAL_PROTOCOL,
        **{key: authorization[key] for key in ('control_home', 'project', 'cycle_id',
            'input_sha256')}, 'authorization_sha256': authorization['sha256'], 'ordinal': ordinal,
        'variant_id': stage['variant_id'], 'stage_map_sha256': protocol.CycleAdmission._sha(plan['stage_map']),
        'experiment_id': selected['experiment_id'], 'manifest_sha256': selected['manifest_sha256'],
        'current_sources_sha256': protocol.CycleAdmission._sha(authorization['measurement_sources']),
        'fingerprint_sha256': _historical_failure(historical, plan, ordinal,
            current_context=current_context, authorization=authorization),
        'historical': historical, 'absence_sha256': absence_sha256}
    if current_context is not None:
        value['current_context'] = current_context
    return resolve('validate_skip_decision', validate_skip_decision)({**value, 'sha256': protocol.CycleAdmission._sha(value)},
        plan=plan, authorization=authorization, ordinal=ordinal)


def read_skip_decision(execution, experiment_id, *, plan=None, authorization=None, ordinal=None):
    try:
        raw = protocol.read_raw(protocol.skip_decision_path(execution, experiment_id), protocol.ARTIFACT_LIMIT)
    except FileNotFoundError:
        return None
    value = resolve('validate_skip_decision', validate_skip_decision)(decode_record(raw), plan=plan,
        authorization=authorization, ordinal=ordinal)
    if value['experiment_id'] != experiment_id:
        raise ValueError('Skip decision belongs to a different original experiment')
    if authorization is not None and execution != authorization['execution']:
        raise ValueError('Skip decision belongs to a different original native execution root')
    from ergora.training.materials import confirm_file
    confirm_file(protocol.skip_decision_path(execution, experiment_id), raw, Path(execution['state_directory']))
    if protocol.read_raw(protocol.skip_decision_path(execution, experiment_id), protocol.ARTIFACT_LIMIT) != raw:
        raise ValueError('Original skip decision changed after durable readback')
    return value


def _trial_entry_sources(value, plan, admission, ready, active, *, provisional_operation_id=None):
    authorization, sha = admission.authorization, protocol.CycleAdmission._sha
    ordinal = value['ordinal']
    stage = plan['stage_map'][ordinal]
    if value['variant_id'] != stage['variant_id'] or value['stage_map_sha256'] != sha(plan['stage_map']):
        raise ValueError('Bounded trial changed the complete original stage map')
    if value['kind'] == 'skipped_known_failure':
        decision = protocol.read_trial_reference(value['sources']['decision'])
        resolve('validate_skip_decision', validate_skip_decision)(decision, plan=plan, authorization=authorization, ordinal=ordinal)
        if value['sources']['historical'] != decision['historical']:
            raise ValueError('Skipped trial changed its historical raw sources')
        actual = read_skip_decision(authorization['execution'], decision['experiment_id'],
            plan=plan, authorization=authorization, ordinal=ordinal)
        protocol._match(actual, decision, 'Original authoritative skip decision')
        active()
        return None
    from ergora.training.runtime.context import _TrainingProject
    observation = protocol.read_trial_reference(value['observation'])
    source = protocol.read_trial_reference(value['sources']['operation'])
    protocol.validate_cycle_operation(source)
    original_plan, original_authorization = protocol.resolve_cycle_snapshot(source)
    selected = plan['admissions'][ordinal]
    chain = protocol.ExecutionRecords(plan['project'], selected['experiment_id'], authorization['control_home']).load()
    intent = chain.intent
    protocol._round_candidate_intent(intent, plan, admission, ordinal)
    protocol._round_sources(authorization, ready, chain.owner)
    assert (
        intent is not None
        and chain.records['request'] is not None
        and chain.native is not None
    )
    execution = chain.observe(durable=True)
    cleanup = protocol.read_trial_reference(value['sources']['cleanup'])
    if (any(execution[key] != cleanup[key] for key in ('owner', 'records', 'record_sha256', 'raw_sha256')) or not all(execution.get(key) is True for key in
            ('durable_stop_confirmed', 'executor_stop_confirmed', 'reap_record_observed'))
            or value['sources']['managed'] != execution['record_sha256'] or
            value['sources']['intent_sha256'] != sha(intent) or
            value['sources']['workflow_id'] != chain.records['request']['workflow_id'] or
            value['sources']['run_id'] != chain.records['request']['run_id'] or
            value['sources']['job_id'] != chain.records['request']['job_id'] or
            value['sources']['native_binding'] != chain.native['experiment']['binding'] or
            source['identity']['ordinal'] != ordinal or original_authorization != authorization or original_plan != plan or
            source['start_context']['controller'] != intent['budget']['controller']):
        raise ValueError('Executed trial lost its fixed source, run, native job or complete real cleanup')
    project = _TrainingProject({'project': plan['project'], 'control_home': authorization['control_home']})
    bundle = _screen_result(project, chain.ident, authorization['control_home'],
        {'job_id': chain.records['request']['job_id'], 'binding': chain.native['experiment']['binding']})
    if (not bundle['complete'] or bundle['state'] not in ('SCREEN_COMPLETED', 'SCREEN_REJECTED') or
            observation['screen'] != bundle['result'] or observation['experiment'] != intent['observation']['experiment']):
        raise ValueError('Executed trial typed result or original input is partial or changed')
    if bundle['state'] == 'SCREEN_COMPLETED' and bundle['result']['performance_state'] not in (
            'promising', 'no_gain', 'below_noise', 'unavailable'):
        raise ValueError('Executed screen is outside the complete continuation allowlist')
    profile = protocol.read_trial_reference(value['diagnostics']['profile'])
    checked = validate_trial_diagnostics(bundle['diagnostics'], plan['definition']['profile_policy'])
    protocol._match(profile, checked, 'Original actual profile/readback receipt')
    packet = protocol.read_trial_reference(value['diagnostics']['packet'])
    original_baseline = resolve('_baseline_reference', _baseline_reference)(project, plan['control_home'],
        selected['observation']['experiment']['manifest']['baseline_reference'])
    validate_cpu_applicability(original_baseline, screen=bundle)
    expected_packet = build_analysis_packet(baseline=original_baseline, screen=bundle,
        source_materials=plan['search']['preparation_materials'], policy=plan['definition']['profile_policy'])['packet']
    protocol._match(packet, expected_packet, 'Complete original current screen analysis packet')
    protocol._analysis_receipt(value['diagnostics']['analysis'], plan, authorization, ordinal, 'screen', sha(packet),
        provisional_operation_id=provisional_operation_id)
    baseline = value['diagnostics']['baseline_analysis']
    protocol._exact(baseline, ('packet', 'analysis'), 'Original baseline analyst links')
    protocol._analysis_receipt(baseline['analysis'], plan, authorization, -1, 'baseline',
        sha(protocol.read_trial_reference(baseline['packet'])), provisional_operation_id=provisional_operation_id)
    active()
    return observation, intent, execution


def _trial_predecessors(plan, admission, ready, controller, active, *, provisional_operation_id=None):
    ordinal, predecessor = controller['ordinal'], controller['predecessor']
    if ordinal == 0:
        if predecessor is not None:
            raise ValueError('First bounded trial has no predecessor')
        return []
    protocol.validate_round_predecessor(predecessor, ordinal)
    pin = predecessor['prefix']
    protocol.validate_trial_prefix(pin)
    expected_path = admission.folder / 'trials' / str(ordinal - 1) / 'trials.json'
    if pin['path'] != str(expected_path):
        raise ValueError('Bounded prefix moved outside its original logical ordinal')
    report = protocol.read_trial_reference({key: pin[key] for key in ('path', 'sha256', 'bytes')})
    protocol._exact(report, ('schema_version', 'kind', 'authorization_sha256', 'stage_map_sha256', 'source_operation_id', 'baseline_analysis', 'trials'), 'Bounded trial report')
    if (type(report['schema_version']) is not int or report['schema_version'] != 1 or report['kind'] != 'training-cycle-trial-prefix' or
            report['authorization_sha256'] != admission.authorization['sha256'] or
            report['stage_map_sha256'] != protocol.CycleAdmission._sha(plan['stage_map']) or len(report['trials']) != ordinal):
        raise ValueError('Bounded prefix lost its complete birth, package or logical count')
    raw = protocol.read_raw(expected_path, protocol.ARTIFACT_LIMIT)
    if protocol.trial_pin(expected_path, raw, report) != pin or report['trials'][-1] != predecessor['acceptance']:
        raise ValueError('Bounded prefix differs from its complete raw pin and final trial')
    baseline = report['baseline_analysis']
    protocol._exact(baseline, ('packet', 'analysis'), 'Original baseline analyst links')
    from ergora.training.runtime.context import _TrainingProject
    project = _TrainingProject({'project': plan['project'], 'control_home': plan['control_home']})
    selector = plan['admissions'][0]['observation']['experiment']['manifest']['baseline_reference']
    original_baseline = resolve('_baseline_reference', _baseline_reference)(project, plan['control_home'], selector)
    validate_cpu_applicability(original_baseline)
    expected_packet = build_analysis_packet(baseline=original_baseline, screen=None,
        source_materials=plan['search']['preparation_materials'], policy=plan['definition']['profile_policy'])['packet']
    protocol._match(protocol.read_trial_reference(baseline['packet']), expected_packet, 'Complete original baseline analysis packet')
    protocol._analysis_receipt(baseline['analysis'], plan, admission.authorization, -1, 'baseline',
        protocol.CycleAdmission._sha(protocol.read_trial_reference(baseline['packet'])), provisional_operation_id=provisional_operation_id)
    prior, result = None, []
    for index, item in enumerate(report['trials']):
        protocol.validate_trial_entry(item)
        if item['ordinal'] != index or item['predecessor_sha256'] != prior:
            raise ValueError('Bounded prefix omits or changes a logical predecessor')
        snapshot_path = admission.folder / 'trials' / str(index) / 'trials.json'
        snapshot_raw = protocol.read_raw(snapshot_path, protocol.ARTIFACT_LIMIT)
        snapshot = decode_record(snapshot_raw)
        protocol._match(snapshot['trials'], report['trials'][:index + 1], 'Original complete trial snapshot prefix')
        if snapshot['source_operation_id'] != provisional_operation_id:
            proof = protocol.validate_cycle_operation_completion(snapshot['source_operation_id'], admission.authorization)
            protocol._match(proof['prefix'], protocol.trial_pin(snapshot_path, snapshot_raw, snapshot), 'Original S-bound trial snapshot')
        result.append(_trial_entry_sources(item, plan, admission, ready, active, provisional_operation_id=provisional_operation_id))
        prior = item['sha256']
    if protocol.read_raw(expected_path, protocol.ARTIFACT_LIMIT) != raw:
        raise ValueError('Bounded prefix changed during its complete source authentication')
    return result


def authenticate_cycle_binding(binding: dict, plan: dict, admission: protocol.CycleAdmission, ready: dict) -> list:
    """Authenticate a real selected binding without inventing a future intent."""
    authorization, project = admission.authorization, plan['project']
    raw_plan, active = protocol._round_authority(plan, admission, ready)
    _, selected = admission._bound_selection(binding, plan)
    current = protocol.ExecutionRecords(project, selected['experiment_id'], authorization['control_home'])
    for name, expected in project['registration']['files'].items():
        protocol._match(current.document(current.adapter.safe_file(current.config, name)), expected, 'Original registered document')
    protocol._round_sources(authorization, ready, None)
    result = (_trial_predecessors(plan, admission, ready, binding['controller'], active)
        if plan['definition']['execution_scope'] == protocol.D_SCOPE else
        protocol._round_predecessors(plan, admission, ready, binding['controller'], active))
    admission._bound_selection(binding, plan)
    protocol._match(decode_record(protocol.read_raw(admission.directory / 'ready.json')), ready, 'Original cycle ready')
    if protocol.read_raw(admission.directory / 'cycle.json', protocol.ARTIFACT_LIMIT) != raw_plan:
        raise ValueError('Original complete cycle input changed during authentication')
    protocol._round_sources(authorization, ready, None)
    active()
    return result


def authenticate_cycle_candidate(intent: dict, plan: dict, admission: protocol.CycleAdmission, ready: dict) -> list:
    """Authenticate the complete current intent, owner and all predecessors.

    The H additionally checks live archive and runtime eligibility. This pure
    boundary remains independent of State, schemas and the SDK.
    """
    authorization, sha, project = admission.authorization, admission._sha, plan['project']
    raw_plan, active = protocol._round_authority(plan, admission, ready)
    protocol.validate_budget_binding(intent['budget'])
    admission.bind(intent, plan)
    controller = intent['budget']['controller']
    ordinal = controller['ordinal']
    protocol._round_candidate_intent(intent, plan, admission, ordinal)
    current = protocol.ExecutionRecords(project, intent['experiment_id'], authorization['control_home'])
    current_owner = current.document(current.budget / 'owner.json', optional=True)
    intent_path = current.budget.parent / (current.ident + '.intent.json')
    actual_intent = current.document(intent_path, optional=current_owner is None, limit=16 * protocol.LIMIT)
    if actual_intent is not None:
        protocol._match(actual_intent, intent, 'Complete original current candidate intent')
    if current_owner is not None:
        protocol.owner_record(current_owner)
        if (current_owner['intent_sha256'] != sha(intent)
                or current_owner['authorization_sha256'] != authorization['sha256']):
            raise ValueError('Round candidate owner differs from its original intent or authorization')
    for name, expected in project['registration']['files'].items():
        protocol._match(current.document(current.adapter.safe_file(current.config, name)), expected, 'Original registered document')

    active()
    protocol._round_sources(authorization, ready, current_owner)
    result = (_trial_predecessors(plan, admission, ready, controller, active)
        if plan['definition']['execution_scope'] == protocol.D_SCOPE else
        protocol._round_predecessors(plan, admission, ready, controller, active))
    protocol._match(current.document(current.budget / 'owner.json', optional=True), current_owner, 'Original round candidate owner')
    protocol._match(decode_record(protocol.read_raw(admission.directory / 'ready.json')), ready, 'Original cycle ready')
    if protocol.read_raw(admission.directory / 'cycle.json', protocol.ARTIFACT_LIMIT) != raw_plan:
        raise ValueError('Original complete cycle input changed during authentication')
    protocol._round_sources(authorization, ready, current_owner)
    protocol._match(current.document(intent_path, optional=actual_intent is None, limit=16 * protocol.LIMIT), actual_intent,
           'Complete original current candidate intent')
    active()
    return result


def validate_context(context: dict, chain: protocol.ExecutionRecords, *, live=True) -> protocol.CycleAdmission | None:
    """Rebind the complete birth context and its original sources, without State."""
    protocol._exact(context, ('intent', 'authorization', 'policy', 'project', 'published_project',
        *(('cpu_context',) if 'cpu_context' in context else ())), 'Cached execution context')
    owner = chain.owner
    protocol._match(context['intent'], chain.intent, 'Complete cached intent')
    protocol.validate_owner_context(context, owner)
    assert owner is not None
    authorization, policy, intent = (context[name] for name in ('authorization', 'policy', 'intent'))
    if (authorization['sha256'] != chain.sha({key: value for key, value in authorization.items() if key != 'sha256'})
            or authorization['sha256'] != owner['authorization_sha256']):
        raise ValueError('Execution authorization differs from its original complete SHA256')
    cycle = Path(intent['control_home']) / 'training-cycles' / intent['project'] / intent['budget']['cycle_id']
    protocol._match(decode_record(protocol.read_raw(cycle / 'authorization.json')), authorization, 'Original cycle authorization')
    raw = protocol.read_raw(cycle / 'cycle.json', protocol.ARTIFACT_LIMIT)
    if hashlib.sha256(raw).hexdigest() != authorization['input_sha256']:
        raise ValueError('Original complete cycle input changed')
    plan = decode_record(raw)
    protocol.validate_cpu_contract_authority(plan, authorization, intent['experiment_id'])
    protocol.validate_cpu_budget_context(context, expected_budget={name: owner[name] for name in ('pid', 'start_ticks', 'boot_id')})
    protocol.validate_budget_binding(intent['budget'])
    if type(authorization['schema_version']) is not int or authorization['schema_version'] not in (1, 5):
        raise ValueError('Unsupported original execution authorization schema')
    parent = None
    if authorization['schema_version'] == 5:
        parent = protocol.CycleAdmission(cycle, authorization)
        authenticate_cycle_candidate(intent, plan, parent, decode_record(protocol.read_raw(cycle / 'ready.json')))
    elif 'controller' in intent['budget']:
        raise ValueError('Manual authorization cannot acquire a controller binding')
    protocol._match(plan['definition']['budget'], policy, 'Original complete computation policy')
    protocol._match(plan['project'], context['project'], 'Original cycle project')
    ready = decode_record(protocol.read_raw(cycle / 'ready.json'))
    if (chain.sha(ready) != owner['execution_capability']['cycle_ready_sha256']
            or ready['authorization_sha256'] != authorization['sha256']):
        raise ValueError('Original cycle ready record changed')
    budget_clock.validate(authorization['clock'], policy['wall_seconds'])
    registration = context['published_project']['registration']
    for name, expected in registration['files'].items():
        protocol._match(chain.document(chain.adapter.safe_file(chain.config, name)), expected, 'Original registered document')
    observed = intent['observation']
    for name, expected in {**observed['baseline_files'], **observed['experiment']['files']}.items():
        prefix, relative = name.split('/', 1)
        root = chain.root if prefix == 'state' else chain.config if prefix == 'config' else None
        if root is None or hashlib.sha256(protocol.read_raw(chain.adapter.safe_file(root, relative))).hexdigest() != expected:
            raise ValueError('Original experiment source changed: ' + name)
    protocol.validate_sources(owner['execution_capability'])
    if live and (not protocol.owner_active(chain.budget / 'owner.json', owner)
            or budget_clock.remaining(authorization['clock'], policy['wall_seconds'], policy['cleanup_seconds']) <= 0):
        raise ValueError('Original execution owner or computation budget is no longer active')
    if live and parent is not None:
        parent.check()
    return parent
