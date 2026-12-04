"""Execution-candidate, trial, and round measurement activity operations."""

import asyncio
import hashlib
import json
import logging
from contextlib import contextmanager, suppress
from dataclasses import asdict
from pathlib import Path

import ergora.training.cycles as training_cycles
import ergora.training.execution_protocol as protocol
import ergora.training.runtime.evidence as execution_evidence
from ergora.runtime import budget_clock
from ergora.storage.assets import decode_record
from ergora.storage.state import State, file_lock, now
from ergora.training.cycles import _CycleCapacityError
from ergora.training.runtime.budget import TASK_QUEUE, BudgetedStart
from ergora.training.runtime.execution import Execution

from .common import (
    _cycle_target,
    _retain_round_reader,
    _round_previous,
    _round_read_evidence,
    _round_sync_file,
    resolve,
)


def _execution_candidate_operation(payload: dict, plan: dict, admission, active) -> dict:
    """Project original candidate facts in H; only its first request may publish."""
    identity, authorization = payload['identity'], admission.authorization
    ordinal = identity['ordinal'] if identity['ordinal'] is not None else 0
    operation, intent, owner = resolve('_cycle_target', _cycle_target)(plan, admission, ordinal)
    submitted = operation.status(intent)
    facts = {'source_operation_id': identity['operation_id'], 'budget': None,
        'candidate': {'ordinal': ordinal, 'experiment_id': operation.ident,
            'manifest_sha256': plan['definition']['candidates'][ordinal]['manifest_sha256'],
            'project_revision': authorization['project_revision'], 'current_project_matches': None,
            'parent_stop_visible': None},
        'submission': {'state': submitted['status'], 'intent_sha256': submitted.get('intent_sha256'),
            'workflow_id': submitted['workflow_id'], 'run_id': submitted['run_id'],
            'attempt_saved': submitted.get('attempt_saved', False), 'result_saved': submitted.get('result_saved', False)},
        'execution': {'state': 'unknown', 'request_sha256': None, 'record_sha256': {},
            'reap_record_observed': None, 'durable_stop_confirmed': None, 'executor_stop_confirmed': None},
        'runtime': {'state': 'not_queried', 'workflow_id': None, 'run_id': None, 'temporal_status': None,
            'terminal': None, 'phase': None, 'binding': None, 'job_id': None},
        'native': {'state': 'not_queried', 'job_id': None}, 'request_outcome': 'not_attempted'}
    result = {'status': 'observed', 'submission': submitted, 'execution': None,
              'runtime': None, 'native': None, 'problems': {}, 'facts': facts}

    def problem(part, error):
        result['status'] = 'unknown'
        result['problems'][part] = str(error)
        _retain_round_reader(payload, part, {'error': str(error)})

    def execution_observation():
        chain = protocol.ExecutionRecords(plan['project'], operation.ident, identity['control_home']).load()
        if operation.sha(chain.intent) != operation.sha(intent) or operation.sha(chain.owner) != operation.sha(owner):
            raise ValueError('Candidate execution observation lost its complete original intent or owner')
        if identity['mode'] in protocol.CYCLE_MEASUREMENT_MODES:
            expected = chain.request_record(authorization['controller']['actor_id'])
            if chain.records['request'] is not None and chain.records['request'] != expected:
                raise ValueError('Original execution request differs from its complete controller source')
        observed = chain.observe(durable=True)
        result['execution'] = observed
        _retain_round_reader(payload, 'execution', observed)
        state = next((name for record, name in (('stopped', 'stop_observed'), ('ack', 'acknowledged'),
            ('attempt', 'attempted'), ('launch', 'launch_consumed'), ('request', 'requested'))
            if chain.records[record] is not None), 'not_requested')
        facts['execution'] = {'state': 'stopped' if observed['durable_stop_confirmed'] is True else state,
            'request_sha256': observed['record_sha256'].get('request'), 'record_sha256': observed['record_sha256'],
            **{key: observed[key] for key in
               ('reap_record_observed', 'durable_stop_confirmed', 'executor_stop_confirmed')}}
        return chain

    skipped = (execution_evidence.read_skip_decision(authorization['execution'], operation.ident,
        plan=plan, authorization=authorization, ordinal=ordinal)
        if plan['definition']['execution_scope'] == protocol.D_SCOPE else None)
    chain = None
    try:
        if skipped is None:
            chain = execution_observation()
        else:
            facts['execution']['state'] = 'not_requested'
    except (OSError, ValueError, KeyError, TypeError) as error:
        problem('execution', error)
    try:
        facts['candidate']['current_project_matches'] = (resolve('State', State)(Path(identity['control_home'])).project(
            identity['project'])['revision'] == authorization['project_revision'])
    except (OSError, ValueError, KeyError, TypeError) as error:
        problem('project', error)
    parent = admission.observe()
    facts['candidate']['parent_stop_visible'] = parent['stop_visible']
    if parent['reason'] is not None:
        problem('parent', parent['reason'])

    if identity['mode'] in (*protocol.CYCLE_EXECUTION_MODES, *protocol.CYCLE_MEASUREMENT_MODES) and submitted['status'] == 'submitted':
        from agent_platform.core import Blocked
        from agent_platform.training import LocalTrainingAdapter
        from perf_temporal.connection import connect
        from perf_temporal.models import Binding, Job
        from temporalio.service import RPCError

        from ergora.training.runtime.status import observe_submission

        assert intent is not None
        binding = Binding(**intent['observation']['experiment']['spec']['binding'])

        def remaining():
            active()
            return protocol.cycle_operation_remaining(payload)

        async def runtime():
            async with asyncio.timeout(remaining()):
                client = await connect()
                if client.namespace != payload['activity_context']['service_namespace']:
                    raise ValueError('Candidate runtime namespace differs from its authenticated SDK activity service')
                observed = await observe_submission(client, intent, run_id=submitted['run_id'], timeout=remaining())
                if observed is None:
                    facts['runtime'].update(state='not_found', workflow_id=submitted['workflow_id'],
                                            run_id=submitted['run_id'])
                    return
                result['runtime'] = observed
                _retain_round_reader(payload, 'runtime', observed)
                detail = observed.get('status', observed.get('outcome', {}))
                facts['runtime'] = {'state': 'queried', **{key: observed.get(key) for key in
                    ('workflow_id', 'run_id', 'temporal_status', 'terminal', 'phase')},
                    'binding': detail.get('binding'), 'job_id': detail.get('job_id')}

        try:
            asyncio.run(runtime())
        except (OSError, ValueError, KeyError, TypeError, TimeoutError, RPCError) as error:
            facts['runtime']['state'] = 'unconfirmed'
            problem('runtime', error)
        request = None
        try:
            active()
            if chain is None or owner is None or owner.get('execution_capability') is None:
                raise ValueError('Original native observation has no complete capable execution owner')
            request = chain.request_record(authorization['controller']['actor_id'])
            if (identity['mode'] in protocol.CYCLE_MEASUREMENT_MODES and chain.records['request'] is not None
                    and chain.records['request'] != request):
                raise ValueError('Original execution request differs from its controller actor or complete native request')

            async def native():
                adapter = LocalTrainingAdapter()
                try:
                    async with asyncio.timeout(remaining()):
                        return await adapter.poll_job(Job(binding, request['job_id']), timeout=min(20, remaining()))
                finally:
                    await adapter.close()

            observed = asyncio.run(native())
            result['native'] = asdict(observed)
            _retain_round_reader(payload, 'native', result['native'])
            if observed.state not in ('QUEUED', 'RUNNING', 'SUCCEEDED', 'FAILED', 'CANCELLED',
                    *(('SCREEN_COMPLETED', 'SCREEN_REJECTED') if plan['definition']['execution_scope'] == protocol.D_SCOPE else ())):
                raise ValueError('Original native observation has an unsupported state')
            facts['native'] = {'state': observed.state, 'job_id': observed.job.job_id}
        except (OSError, ValueError, KeyError, TypeError, TimeoutError, Blocked) as error:
            facts['native']['state'] = 'unconfirmed'
            problem('native', error)
        if (request is not None and facts['runtime']['state'] == 'queried'
                and facts['runtime']['job_id'] is not None and facts['runtime']['job_id'] != request['job_id']):
            facts['runtime']['state'] = 'unconfirmed'
            problem('runtime', 'Original candidate runtime job differs from its complete native request')
        if chain is not None and any(value is not None for value in chain.records.values()):
            facts['request_outcome'] = 'existing_only'
        elif (identity['mode'] == 'request-execution-candidate'
                and payload['activity_context']['activity_source']['attempt'] == 1
                and result['status'] == 'observed' and chain is not None and request is not None
                and facts['candidate']['current_project_matches'] is True
                and facts['candidate']['parent_stop_visible'] is False
                and facts['runtime']['state'] == 'queried' and facts['runtime']['terminal'] is False
                and facts['runtime']['phase'] == 'QUEUED' and facts['runtime']['job_id'] == request['job_id']
                and facts['native'] == {'state': 'QUEUED', 'job_id': request['job_id']}
                and not any(path.exists() or path.is_symlink() for path in (
                    chain.folder.parent / 'started.json', chain.folder.parent / 'result.json',
                    chain.root / ('training/fences/' + operation.ident + '.json')))):
            operation.payload.update(expected_revision=request['project_revision'],
                intent_sha256=request['start_intent_sha256'], run_id=request['run_id'],
                request_sha256=request['native_request_sha256'], confirm=True,
                timeout=remaining(), cycle_operation=payload)

            async def publish():
                async with asyncio.timeout(remaining()):
                    return await Execution(operation, BudgetedStart(operation, intent)).request()

            try:
                asyncio.run(publish())
                facts['request_outcome'] = 'requested'
            except (OSError, ValueError, KeyError, TypeError, TimeoutError, RPCError) as error:
                facts['request_outcome'] = 'unconfirmed'
                problem('request', error)
            try:
                execution_observation()
            except (OSError, ValueError, KeyError, TypeError) as error:
                facts['execution'].update(state='unknown', durable_stop_confirmed=None, executor_stop_confirmed=None)
                problem('execution', error)
    elif identity['mode'] in protocol.CYCLE_EXECUTION_MODES and chain is not None and any(
            value is not None for value in chain.records.values()):
        facts['request_outcome'] = 'existing_only'

    policy = plan['definition']['budget']
    budget = {'state': 'unknown', 'work_remaining_seconds': None, 'total_remaining_seconds': None,
              'control_timeout_seconds': policy['control_timeout_seconds'],
              'boot_id': authorization['clock']['boot_id'], 'boottime_ns': authorization['clock']['boottime_ns'],
              'observed_at': now()}
    try:
        boot, ticks = budget_clock.read_clock()
        budget.update(boot_id=boot, boottime_ns=ticks, observed_at=now())
        work = budget_clock.remaining(authorization['clock'], policy['wall_seconds'], policy['cleanup_seconds'])
        total = budget_clock.remaining(authorization['clock'], policy['wall_seconds'])
        boot, ticks = budget_clock.read_clock()
        budget.update(state='valid' if work > 0 else 'exhausted', work_remaining_seconds=work,
                      total_remaining_seconds=total, boot_id=boot, boottime_ns=ticks, observed_at=now())
    except (OSError, ValueError) as error:
        problem('budget', error)
    facts['budget'] = budget
    if authorization['schema_version'] == 5 and identity['mode'] not in protocol.CYCLE_MEASUREMENT_MODES:
        facts.update(selection=protocol.round_selection(plan, authorization), measurement={
            'measurement_state': 'skipped' if skipped is not None else 'pending', 'index_state': 'absent', 'continuation_ready': False,
            'prefix': None, 'acceptance': None, **({'trial': None} if plan['definition']['execution_scope'] == protocol.D_SCOPE else {})})
    return result


def _round_local_gate(payload, plan, admission, ready, active):
    """Recheck complete original local authority after any blocking observation."""
    from ergora.training.runtime.context import _TrainingProject

    active()
    authorization = admission.authorization
    current_plan, current_authorization, current_ready = training_cycles._load(
        Path(authorization['control_home']), authorization['project'], authorization['cycle_id'], admission.directory)
    if (current_plan != plan or current_authorization != authorization or current_ready != ready
            or resolve('State', State)(Path(authorization['control_home'])).project(authorization['project']) != plan['project']):
        raise ValueError('Round collection lost its original plan, ready or registered project')
    admission.check()
    ordinal = payload['identity']['ordinal']
    operation, intent, owner = resolve('_cycle_target', _cycle_target)(plan, admission, ordinal)
    if (intent is None or owner is None or owner.get('execution_capability') is None
            or intent['budget']['controller'] != payload['start_context']['controller']
            or intent['execution'] != authorization['execution']
            or intent['registration_sha256'] != plan['project']['registration']['sha256']
            or intent['repo'] != plan['project']['repo']):
        raise ValueError('Round collection has no complete original capable candidate source')
    capability = owner['execution_capability']
    if (capability['cycle_ready_sha256'] != operation.sha(ready)
            or capability['installation'] != authorization['execution']['installation']):
        raise ValueError('Round collection differs from its original ready or selected installation')
    protocol.validate_sources(capability)
    if training_cycles._measurement_sources() != authorization['measurement_sources']:
        raise ValueError('Original round measurement source bytes changed')
    _TrainingProject({'project': plan['project'], 'control_home': authorization['control_home']}).registration()
    # Source and registration checks perform local I/O. Stop and both original
    # allowances must still hold after those reads have actually returned.
    if budget_clock.remaining(authorization['clock'], plan['definition']['budget']['wall_seconds'],
                              plan['definition']['budget']['cleanup_seconds']) <= 0:
        raise ValueError('Original round collection work allowance is exhausted')
    active()
    admission.check()
    return operation, intent, owner


def _round_gate(payload, plan, admission, ready, active, *, history=False):
    """Recheck original authority, source bytes, parent and clock without granting execution."""
    from perf_temporal.connection import connect
    from temporalio.client import WorkflowExecutionStatus

    from ergora.training.runtime.status import authenticate_round_collection, lookup_controller_submission

    operation, intent, owner = _round_local_gate(payload, plan, admission, ready, active)
    ordinal = payload['identity']['ordinal']
    saved = admission.submission()
    controller = payload['start_context']['controller']
    request = {'workflow_input': payload['activity_context']['workflow_input'], 'ordinal': ordinal,
               'predecessor': controller['predecessor']}

    async def parent():
        active()
        async with asyncio.timeout(protocol.cycle_operation_remaining(payload)):
            client = await connect()
            if client.namespace != payload['activity_context']['service_namespace']:
                raise ValueError('Original controller service namespace changed')
            timeout = protocol.cycle_operation_remaining(payload)
            if history:
                await authenticate_round_collection(client, saved['intent'], controller, request,
                                                     payload['activity_context'], timeout=timeout)
            else:
                found = await lookup_controller_submission(client, saved['intent'], run_id=controller['run_id'], timeout=timeout)
                if found is None or found[1].status != WorkflowExecutionStatus.RUNNING:
                    raise ValueError('Original controller is not authenticated RUNNING')
    asyncio.run(parent())
    active()
    admission.check()
    return operation, intent, owner


def _trial_local_gate(payload, plan, admission, ready, active):
    active()
    state = resolve('State', State)(Path(admission.authorization['control_home']))
    if state.project(plan['project']['id']) != plan['project']:
        raise ValueError('Bounded trial lost its complete original project revision')
    training_cycles._require_current(plan, admission.authorization)
    training_cycles._live_materials(state, plan, admission.directory)
    controller = payload['start_context']['controller']
    binding = {'cycle_id': admission.authorization['cycle_id'],
        'authorization_sha256': admission.authorization['sha256'], 'task_queue': TASK_QUEUE, 'controller': controller}
    execution_evidence.authenticate_cycle_binding(binding, plan, admission, ready)
    admission.check()
    active()
    return admission.controller_intent()


def _trial_gate(payload, plan, admission, ready, active):
    """Authenticate the fixed parent even for a trial that creates no child intent."""
    from perf_temporal.connection import connect

    from ergora.training.runtime.status import authenticate_round_collection

    intent = _trial_local_gate(payload, plan, admission, ready, active)
    controller = payload['start_context']['controller']
    request = {'workflow_input': payload['activity_context']['workflow_input'],
        'ordinal': payload['identity']['ordinal'], 'predecessor': controller['predecessor']}

    async def parent():
        async with asyncio.timeout(protocol.cycle_operation_remaining(payload)):
            client = await connect()
            await authenticate_round_collection(client, intent, controller, request,
                payload['activity_context'], timeout=protocol.cycle_operation_remaining(payload))
    asyncio.run(parent())
    admission.check()
    active()
    return intent


@contextmanager
def _trial_publication(payload, plan, admission, ready, active):
    authenticated = _trial_gate(payload, plan, admission, ready, active)
    lock = admission.directory.parent / ('.' + admission.authorization['cycle_id'] + '.lock')
    with file_lock(lock, blocking=False):
        protocol._match(_trial_local_gate(payload, plan, admission, ready, active), authenticated,
                        'Original authenticated controller intent')
        yield


def _trial_ref(path, raw):
    return {'path': str(path), 'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw)}


def _trial_save(path, value, root, active):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')
    if len(raw) > protocol.ARTIFACT_LIMIT:
        raise _CycleCapacityError('Complete original trial artifact exceeds 10 MB')
    try:
        _round_sync_file(path, root, active, raw=raw)
    except FileExistsError:
        if _round_sync_file(path, root, active) != raw:
            raise ValueError('Saved trial artifact differs from the original publication') from None
    ref = _trial_ref(path, raw)
    if protocol.read_trial_reference(ref) != value:
        raise ValueError('Original trial artifact changed after durable synchronization')
    return ref


def _trial_sample(path, value, fields, root, active):
    if path.exists():
        original = decode_record(protocol.read_raw(path, protocol.ARTIFACT_LIMIT))
        if any(original[key] != value[key] for key in fields):
            raise ValueError('Original trial evidence changed during reconciliation')
        value = original
    return _trial_save(path, value, root, active), value


def _trial_analysis(payload, plan, admission, ready, active, packet_factory, phase, ordinal):
    import ergora.agents.runs as agent_runs
    import ergora.configuration.validation as contracts
    import ergora.definitions.workflows as workflow_definitions

    with admission.permission():
        state = resolve('State', State)(Path(admission.authorization['control_home']))
        analyst = plan['analyst']
        opportunity = agent_runs.cycle_analysis_path(state.root, admission.authorization['sha256'], ordinal, phase)
        folder = admission.folder / 'analysis' / (phase + '-' + str(ordinal))
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        if opportunity.exists() or opportunity.is_symlink():
            # A persisted attempt never grants another input/model opportunity.
            intent = decode_record(protocol.read_raw(opportunity / 'intent.json', protocol.ARTIFACT_LIMIT))
            authority = intent['authority']
            packet = authority['packet']
            observed = agent_runs.inspect_cycle_analysis(state, plan['project']['id'], intent['run_id'], authority=authority)
        else:
            preparation_path = folder / 'preparation.json'
            if preparation_path.exists() or preparation_path.is_symlink():
                preparation = decode_record(protocol.read_raw(preparation_path, protocol.ARTIFACT_LIMIT))
            else:
                if (payload['identity']['mode'] != 'collect-round' or
                        payload['activity_context']['activity_source']['attempt'] != 1):
                    raise ValueError('Reconciliation cannot consume a new analyst preparation opportunity')
                active()
                boot, ticks = budget_clock.read_clock()
                preparation = {'schema_version': 1, 'kind': 'training-cycle-analysis-preparation',
                    'authorization_sha256': admission.authorization['sha256'], 'ordinal': ordinal, 'phase': phase,
                    'operation_id': payload['identity']['operation_id'], 'boot_id': boot, 'started_ns': ticks}
                _trial_save(preparation_path, preparation, admission.directory, active)
            # Preserve the original phase start on partial input/lost publication.
            original_path = state.root / 'operations/training-cycles' / preparation['operation_id'] / 'request.json'
            original_payload = decode_record(protocol.read_raw(original_path, 32_768))
            preparation_ref = _trial_ref(preparation_path, protocol.read_raw(preparation_path, protocol.ARTIFACT_LIMIT))
            def preparing():
                active()
                boot, ticks = budget_clock.read_clock()
                if (boot != preparation['boot_id'] or ticks < preparation['started_ns'] or
                        ticks - preparation['started_ns'] >= analyst['maximum_seconds'] * 1_000_000_000 or
                        protocol.cycle_operation_remaining(original_payload) <= 0):
                    raise ValueError('Original analyst preparation/slot allowance ended')
                admission.check()
            preparing()
            packet = packet_factory()
            preparing()
            _trial_save(folder / 'packet.json', packet, admission.directory, preparing)
            slot = {'authorization_sha256': admission.authorization['sha256'], 'ordinal': ordinal, 'phase': phase,
                'packet_sha256': protocol.CycleAdmission._sha(packet), 'definition_digest': analyst['definition_digest'],
                'binding': analyst['binding']}
            run_id = protocol.CycleAdmission._sha(slot)[:32]
            source = folder / 'input'
            if source.exists() or source.is_symlink():
                prepared = workflow_definitions.inspect_input(source, material=True)
            else:
                task = json.dumps(packet, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')
                workflow_definitions.prepare_input_from_manifest(admission.directory / 'analyst', analyst['instance'], task, source, contracts.COMPOSITION_INPUT['properties']['max_prompt_bytes']['maximum'])
                prepared = workflow_definitions.inspect_input(source, material=True)
            preparing()
            authority = {'schema_version': 1, 'kind': 'training-cycle-analysis-authority', 'operation': original_payload,
                'preparation': preparation_ref, 'slot': slot, 'fixed_run_id': run_id, 'input_digest': prepared['digest'],
                'composition_preview_sha256': prepared['request']['preview_sha256'],
                'prompt_sha256': prepared['request']['prompt_sha256'], 'packet': packet,
                'maximum_seconds': analyst['maximum_seconds'], 'mode': analyst['mode']}
            def stopped():
                try:
                    active()
                    training_cycles.validate_analysis_authority(state, plan['project']['id'], authority, prepared=prepared)
                    return False
                except (OSError, ValueError):
                    return True
            try:
                observed = agent_runs.run_cycle_analysis(state, plan['project']['id'], source, authority, stop_requested=stopped)
            except (OSError, ValueError):
                logging.exception('Original analyst reply was unavailable; inspect the same occupied run only')
                observed = agent_runs.inspect_cycle_analysis(state, plan['project']['id'], run_id, authority=authority)
        if observed['outcome'] != 'provisional':
            raise ValueError('Original analyst opportunity needs reconciliation: ' + observed.get('error', observed['outcome']))
        ref = observed['receipt']
        raw = protocol.read_raw(Path(ref['path']), protocol.ARTIFACT_LIMIT)
        if hashlib.sha256(raw).hexdigest() != ref['sha256']:
            raise ValueError('Original analyst receipt changed after actual cleanup confirmation')
        packet_ref = _trial_ref(folder / 'packet.json', protocol.read_raw(folder / 'packet.json', protocol.ARTIFACT_LIMIT))
        if protocol.read_trial_reference(packet_ref) != packet:
            raise ValueError('Original analyst packet changed from its consumed input')
        active()
        if authority['operation']['identity']['operation_id'] == payload['identity']['operation_id']:
            training_cycles.analysis_authority_remaining(authority)
        else:
            protocol._analysis_receipt({'path': ref['path'], 'sha256': ref['sha256'], 'bytes': len(raw)},
                plan, admission.authorization, ordinal, phase, protocol.CycleAdmission._sha(packet))
        return {'packet': packet_ref, 'analysis': {'path': ref['path'], 'sha256': ref['sha256'], 'bytes': len(raw)}}


def _trial_operation(payload, plan, admission, ready, active):
    from ergora.training.runtime.context import _TrainingProject
    from ergora.training.runtime.evidence import (
        _baseline_reference,
        _screen_result,
        build_analysis_packet,
        validate_trial_diagnostics,
    )

    _trial_gate(payload, plan, admission, ready, active)
    ordinal = payload['identity']['ordinal']
    selected = plan['admissions'][ordinal]
    directory = admission.folder / 'trials' / str(ordinal)
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = directory / 'trials.json'
    controller = payload['start_context']['controller']
    predecessor = controller['predecessor']
    previous = [] if ordinal == 0 else protocol.read_trial_reference(
        {key: predecessor['prefix'][key] for key in ('path', 'sha256', 'bytes')})['trials']
    project = _TrainingProject({'project': plan['project'], 'control_home': plan['control_home']})
    selector = selected['observation']['experiment']['manifest']['baseline_reference']
    baseline = _baseline_reference(project, plan['control_home'], selector)
    source_materials = plan['search']['preparation_materials']
    baseline_analysis = _trial_analysis(payload, plan, admission, ready, active,
        lambda: build_analysis_packet(baseline=baseline, screen=None, source_materials=source_materials,
            policy=plan['definition']['profile_policy'])['packet'], 'baseline', -1)
    if path.exists() or path.is_symlink():
        raw = protocol.read_raw(path, protocol.ARTIFACT_LIMIT)
        report = decode_record(raw)
        if report['trials'][:-1] != previous or report['baseline_analysis'] != baseline_analysis:
            raise ValueError('Existing trial prefix changed its complete original predecessors')
        entry = report['trials'][-1]
        protocol.validate_trial_entry(entry)
        execution_evidence._trial_entry_sources(entry, plan, admission, ready, active)
    else:
        decision = execution_evidence.read_skip_decision(admission.authorization['execution'], selected['experiment_id'],
            plan=plan, authorization=admission.authorization, ordinal=ordinal)
        entry = {'ordinal': ordinal, 'variant_id': plan['stage_map'][ordinal]['variant_id'],
            'stage_map_sha256': protocol.CycleAdmission._sha(plan['stage_map']),
            'predecessor_sha256': previous[-1]['sha256'] if previous else None}
        if decision is not None:
            decision_path = protocol.skip_decision_path(admission.authorization['execution'], selected['experiment_id'])
            decision_ref = _trial_ref(decision_path, protocol.read_raw(decision_path, protocol.ARTIFACT_LIMIT))
            entry.update(kind='skipped_known_failure', sources={'decision': decision_ref, 'historical': decision['historical']},
                observation=None, diagnostics=None)
        else:
            _round_gate(payload, plan, admission, ready, active, history=True)
            observed = _execution_candidate_operation(payload, plan, admission, active)
            if observed['status'] != 'observed' or observed['submission']['status'] != 'submitted':
                raise ValueError('Executed trial lacks its fixed original submitted runtime')
            chain = protocol.ExecutionRecords(plan['project'], selected['experiment_id'], plan['control_home']).load()
            assert chain.records['request'] is not None and chain.native is not None and chain.intent is not None
            project = _TrainingProject({'project': plan['project'], 'control_home': plan['control_home']})
            screen = _screen_result(project, selected['experiment_id'], plan['control_home'],
                {'job_id': chain.records['request']['job_id'], 'binding': chain.native['experiment']['binding']})
            if (not screen['complete'] or screen['state'] not in ('SCREEN_COMPLETED', 'SCREEN_REJECTED')
                    or observed['native']['state'] != screen['state'] or observed['runtime']['terminal'] is not True
                    or observed['runtime']['phase'] != screen['state']):
                raise ValueError('Only complete typed screens with actual durable cleanup can continue')
            diagnostics = validate_trial_diagnostics(screen.get('diagnostics'), plan['definition']['profile_policy'])
            analysis = _trial_analysis(payload, plan, admission, ready, active,
                lambda: build_analysis_packet(baseline=baseline, screen=screen, source_materials=source_materials,
                    policy=plan['definition']['profile_policy'])['packet'], 'screen', ordinal)
            cleanup = chain.observe(durable=True)
            if not all(cleanup.get(key) is True for key in ('durable_stop_confirmed', 'executor_stop_confirmed', 'reap_record_observed')):
                raise ValueError('Original screen execution cleanup is unknown')
            original_observation = {'schema_version': 1, 'kind': 'training-cycle-trial-observation',
                'experiment': chain.intent['observation']['experiment'], 'screen': screen['result'],
                'screen_policy': plan['search']['plan']['request']['screen_policy'],
                'runtime': observed['runtime'], 'native': observed['native'], 'operation': payload['identity']['operation_id']}
            observation_ref, original_observation = _trial_sample(directory / 'observation.json', original_observation,
                ('experiment', 'screen'), admission.directory, active)
            cleanup_ref, cleanup = _trial_sample(directory / 'cleanup.json', cleanup,
                ('owner', 'records', 'record_sha256', 'raw_sha256'), admission.directory, active)
            profile_ref = _trial_save(directory / 'profile.json', diagnostics, admission.directory, active)
            operation_path = Path(plan['control_home']) / 'operations/training-cycles' / original_observation['operation'] / 'request.json'
            entry.update(kind='executed', observation=observation_ref,
                sources={'operation': _trial_ref(operation_path, protocol.read_raw(operation_path, 32_768)),
                    'intent_sha256': protocol.CycleAdmission._sha(chain.intent),
                    'workflow_id': chain.records['request']['workflow_id'], 'run_id': chain.records['request']['run_id'],
                    'native_binding': chain.native['experiment']['binding'], 'job_id': chain.records['request']['job_id'],
                    'managed': cleanup['record_sha256'], 'cleanup': cleanup_ref},
                diagnostics={'profile': profile_ref, **analysis, 'baseline_analysis': baseline_analysis})
        if entry['kind'] == 'executed':
            _trial_save(directory / 'diagnostics.json', entry['diagnostics'], admission.directory, active)
        entry['sha256'] = protocol.CycleAdmission._sha(entry)
        protocol.validate_trial_entry(entry)
        report = {'schema_version': 1, 'kind': 'training-cycle-trial-prefix',
            'authorization_sha256': admission.authorization['sha256'], 'stage_map_sha256': entry['stage_map_sha256'],
            'source_operation_id': payload['identity']['operation_id'], 'baseline_analysis': baseline_analysis, 'trials': [*previous, entry]}
        with _trial_publication(payload, plan, admission, ready, active):
            execution_evidence._trial_entry_sources(entry, plan, admission, ready, active,
                provisional_operation_id=payload['identity']['operation_id'])
            if path.exists():
                saved = decode_record(protocol.read_raw(path, protocol.ARTIFACT_LIMIT))
                # A peer can finish the same logical ordinal under its own observation operation.
                protocol._match(saved, {**report, 'source_operation_id': saved['source_operation_id']},
                                'Original trial prefix')
                report = saved
            _trial_save(path, report, admission.directory, active)
            raw = protocol.read_raw(path, protocol.ARTIFACT_LIMIT)
    pin = protocol.trial_pin(path, raw, report)
    # Inspect the entire newly published prefix before returning a continuation.
    next_controller = {**controller, 'ordinal': ordinal + 1, 'predecessor': {'prefix': pin, 'acceptance': entry}}
    execution_evidence._trial_predecessors(plan, admission, ready, next_controller, active, provisional_operation_id=payload['identity']['operation_id'])
    facts = _execution_candidate_operation(payload, plan, admission, active)['facts']
    return {'status': 'observed', 'facts': {**facts, 'selection': protocol.round_selection(plan, admission.authorization),
        'measurement': {'measurement_state': 'trial_completed', 'index_state': 'durable',
            'continuation_ready': True, 'prefix': pin, 'acceptance': entry, 'trial': protocol.trial_verdict(entry)}}}


def _round_operation(payload, plan, admission, ready, active):
    import ergora.training.rounds as training_rounds

    identity = payload['identity']
    ordinal = identity['ordinal']
    state = resolve('State', State)(Path(identity['control_home']))
    operation, intent, _ = _round_gate(payload, plan, admission, ready, active, history=True)
    selection = protocol.round_selection(plan, admission.authorization)
    previous = resolve('_round_previous', _round_previous)(payload, plan, admission, active)
    preflight = _execution_candidate_operation(payload, plan, admission, active)
    evidence = _round_read_evidence(payload, state, identity['project'], operation.ident, active)
    if preflight['status'] != 'observed' or not all(isinstance(preflight[key], dict) for key in ('runtime', 'native', 'execution')):
        raise ValueError('Round collection lacks complete authenticated original observations')
    destination = admission.folder / 'rounds' / str(ordinal)
    for parent in (destination, *destination.parents):
        if parent.is_symlink() or (parent.exists() and not parent.is_dir()):
            raise ValueError('Round publication requires its original ordinary directory chain')
    active()
    try:
        destination.lstat()
    except FileNotFoundError as error:
        if identity['mode'] != 'collect-round' or payload['activity_context']['activity_source']['attempt'] != 1:
            raise ValueError('Reconciliation only reads the existing original round index') from error
        _round_gate(payload, plan, admission, ready, active)
        selected = plan['definition']['candidates'][ordinal]
        with suppress(FileExistsError):
            # The sole deterministic destination won a race; never republish it.
            training_rounds.create(state, identity['project'], {'schema_version': 1, 'rounds': [
                {key: selected[key] for key in ('experiment_id', 'change', 'next_bottleneck')}]}, destination,
                previous=Path(previous['directory']) if previous else None,
                previous_sha256=previous['sha256'] if previous else None,
                on_reader_return=lambda name, value: _retain_round_reader(payload, 'index.' + name, value))
    active()
    saved = training_rounds.read(destination)
    protocol.round_report_binding(saved, plan, ordinal, previous)
    raw = protocol.read_raw(destination / 'rounds.json', protocol.ARTIFACT_LIMIT)
    if hashlib.sha256(raw).hexdigest() != saved['sha256']:
        raise ValueError('Round index changed between its original read and synchronization')
    # A complete preflight cannot bless the index's independently captured native values.
    measurement_state = protocol.round_state(preflight, evidence, saved['report']['rounds'][-1], intent)
    index_state = 'published_unconfirmed'
    try:
        def validate_index(current_raw):
            if current_raw != raw or training_rounds.read(destination, sha256=saved['sha256']) != saved:
                raise ValueError('Round index changed while its original fd was held')
        confirmed = _round_sync_file(destination / 'rounds.json', admission.directory, active, validate=validate_index)
        if confirmed != raw:
            raise ValueError('Round index changed before its same-fd synchronization')
        reread = training_rounds.read(destination, sha256=saved['sha256'])
        if reread != saved:
            raise ValueError('Round index complete prefix changed after synchronization')
        protocol.round_report_binding(reread, plan, ordinal, resolve('_round_previous', _round_previous)(payload, plan, admission, active))
        _round_gate(payload, plan, admission, ready, active)
        index_state = 'durable'
    except (OSError, ValueError) as error:
        return {'status': 'unknown', 'reason': str(error), 'facts': {**preflight['facts'], 'selection': selection,
            'measurement': {'measurement_state': measurement_state, 'index_state': index_state,
                'continuation_ready': False, 'prefix': None, 'acceptance': None}}}
    final = _execution_candidate_operation(payload, plan, admission, active)
    evidence = _round_read_evidence(payload, state, identity['project'], operation.ident, active)
    measurement_state = protocol.round_state(final, evidence, saved['report']['rounds'][-1], intent)
    prefix = protocol.round_pin(saved, raw)
    value = {'schema_version': 1, 'kind': 'training-cycle-round-observation', 'identity': identity,
        'activity_context': payload['activity_context'], 'predecessor': payload['start_context']['controller']['predecessor'],
        'selection': selection, 'facts': final['facts'], **{key: final[key] for key in ('runtime', 'native', 'execution')},
        'evidence': evidence, 'prefix': prefix}
    protocol.validate_round_observation(value)
    raw = (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False) + '\n').encode('utf-8')
    path = state.root / 'operations/training-cycles' / identity['operation_id'] / 'helper/observation.json'
    if len(raw) > protocol.ARTIFACT_LIMIT:
        # Preserve the entire oversized original in H's existing supervised output.
        _round_sync_file(path, state.root / 'operations/training-cycles', active, raw=raw)
        raise _CycleCapacityError('Complete round observation exceeds 10 MB; original raw was retained without acceptance')
    _round_sync_file(path, state.root / 'operations/training-cycles', active, raw=raw)
    ref = {'path': str(path), 'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw)}
    if protocol.read_round_observation(ref, home=state.root, operation_id=identity['operation_id']) != value:
        raise ValueError('Complete round observation changed after same-inode synchronization')
    protocol.round_report_binding(saved, plan, ordinal, resolve('_round_previous', _round_previous)(payload, plan, admission, active))
    _round_gate(payload, plan, admission, ready, active)
    # Recheck the exact durable index after the final observation and gate.
    if training_rounds.read(destination, sha256=saved['sha256']) != saved:
        raise ValueError('Round prefix changed before its final acceptance')
    _round_local_gate(payload, plan, admission, ready, active)
    # All blocking H readers have returned; bind the complete local chain last.
    originals = execution_evidence.authenticate_cycle_candidate(intent, plan, admission, ready)
    protocol.round_report_binding(saved, plan, ordinal, originals[0][0] if originals else None)
    acceptance = protocol.round_acceptance(value, ref, intent) if measurement_state == 'accepted' else None
    if acceptance is not None:
        protocol.validate_round_acceptance(acceptance)
    return {'status': 'observed' if final['status'] == 'observed' else 'unknown',
        'facts': {**final['facts'], 'selection': selection, 'measurement': {
            'measurement_state': measurement_state, 'index_state': index_state,
            'continuation_ready': acceptance is not None, 'prefix': prefix, 'acceptance': acceptance}}}
