"""Checkpoint original training starts; uncertain delivery only looks up the same run."""

import asyncio
import hashlib
import io
import json
import os
import re
import sys
import uuid
from contextlib import nullcontext, redirect_stdout
from dataclasses import asdict
from pathlib import Path

import ergora.training.cycles as training_cycles
import ergora.training.execution_protocol as protocol
import ergora.training.runtime.budget as budgets
import ergora.training.runtime.evidence as execution_evidence
from ergora.native.history import DispatchJournal, DispatchRecorded
from ergora.storage.assets import decode_record
from ergora.storage.state import file_lock
from ergora.training.configuration import validate_runner
from ergora.training.native import _training_records
from ergora.training.runtime.context import _TrainingProject
from ergora.training.runtime.status import MEMO_KEY as _MEMO_KEY

_INTENT_LIMIT = 16 * 1_048_576


class _TrainingStartClient:
    def __init__(self, client, operation, intent, budget):
        self.client, self.operation = client, operation
        self.intent, self.budget = intent, budget

    def __getattr__(self, name):
        return getattr(self.client, name)

    async def start_workflow(self, run, experiment, **options):
        operation, intent, budget = self.operation, self.intent, self.budget
        spec = intent['observation']['experiment']['spec']
        with budget.permission() if budget is not None else nullcontext() as parent:
            if operation.sha(asdict(experiment)) != operation.sha(spec) or options['id'] != intent['workflow_id']:
                raise ValueError('Native start input differs from the frozen training experiment')
            await operation._reserve_start(self.client, intent, budget)
            operation.preflight(intent)
            if budget is not None:
                if 'controller' in budget.binding:
                    await budget.check_controller_history(self.client)
                budget.require_active(owner=True)
                options['task_queue'] = budget.binding['task_queue']
            if parent is not None:
                parent.check()
            async with asyncio.timeout(budget.dispatch_remaining() if budget is not None else None):
                return await self.client.start_workflow(run, experiment,
                    memo={_MEMO_KEY: operation.sha(intent)}, **options)


class _Submission(_TrainingProject):
    def __init__(self, payload: dict):
        super().__init__(payload)
        self.ident = self.core.slug(payload['experiment_id'])
        self.prefix = 'ergora/training-submissions/' + self.ident
        self.identity = {'schema_version': 1, 'operation': 'start',
                         'control_home': payload['control_home'], 'project': self.project['id'],
                         'repo': self.project['repo'], 'execution': self.execution,
                         'registration_sha256': self.project['registration']['sha256'],
                         'experiment_id': self.ident, 'workflow_id': 'perf-experiment/' + self.ident}

        self.journal = DispatchJournal(self.path('.lock'), self.load, self.checkpoint_status)

    def require_run(self, operation: dict) -> None:
        start = self.load()
        if (start is None or self.sha(start) != operation['submission_sha256']
                or self.checkpoint_status(start).get('run_id') != operation['run_id']):
            raise ValueError('Operation no longer matches the original submitted training Run')

    def path(self, suffix: str) -> Path:
        path = self.adapter.safe_file(self.root, self.prefix + suffix)
        if os.name == 'nt' and any(parent.exists() and parent.lstat().st_file_attributes & 0x400
                                    for parent in (path, *path.parents)):
            raise ValueError('Symlinked or reparsed training submission path is forbidden')
        return path

    def optional(self, suffix: str) -> dict | None:
        try:
            return self.document(self.root, self.prefix + suffix, _INTENT_LIMIT if suffix == '.intent.json' else 1_048_576)
        except FileNotFoundError:
            return None

    def records(self) -> dict:
        return _training_records({'project': self.project['id'], 'repo': self.project['repo'],
                                  'experiment_id': self.ident})

    def skipped(self, decision: dict) -> dict:
        path = protocol.skip_decision_path(self.execution, self.ident)
        raw = protocol.read_raw(path, protocol.ARTIFACT_LIMIT)
        protocol._match(decode_record(raw), decision, 'Original skip decision raw bytes')
        return {'status': 'skipped_known_failure', 'decision': decision,
                'decision_ref': {'path': str(path), 'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw)}}

    def skip_absence(self, authorization: dict, ordinal: int) -> dict:
        """Inspect the original effect namespaces while submission and registry are locked."""
        from ergora.agents.runs import cycle_analysis_path
        from ergora.storage.assets import is_link

        paths = [self.path('.' + suffix) for suffix in
                 ('attempt.json', 'result.json', 'rejection.json', 'budget')]
        paths.extend(self.adapter.safe_file(self.root, relative) for relative in
                     ('training/jobs/' + self.ident, 'training/fences/' + self.ident + '.json',
                      'training/negative-results/' + self.ident + '.json'))
        paths.append(cycle_analysis_path(self.payload['control_home'], authorization['sha256'], ordinal, phase='screen'))
        allowed = {self.ident + suffix for suffix in ('.lock', '.intent.json', '.skip.json')}
        # A partial or unrecognized same-ID record cannot certify absence. A
        # pending publication has no trustworthy identity until it completes.
        for path in self.path('.lock').parent.iterdir():
            if ((path.name.startswith(self.ident + '.') and path.name not in allowed)
                    or path.name.startswith('.pending-')):
                paths.append(path)
        absent = []
        for path in sorted(set(paths)):
            for parent in path.parents:
                try:
                    linked = is_link(parent)
                except FileNotFoundError:
                    continue
                if linked or not parent.is_dir():
                    raise ValueError('Known failure skip requires original ordinary effect directories')
            try:
                path.lstat()
            except FileNotFoundError:
                absent.append(str(path))
            else:
                raise ValueError('Known failure skip requires no prior or unresolved effect opportunity: ' + str(path))
        return {'experiment_id': self.ident, 'absent': absent}

    def skip_origin(self, authorization, ordinal):
        source = self.payload.get('cycle_operation')
        if source is None:
            raise ValueError('Known failure skip requires its authenticated original controller operation')
        origin = protocol.cycle_start_source(source)
        if (origin['identity']['ordinal'] != ordinal
                or origin['identity']['input_sha256'] != authorization['input_sha256']):
            raise ValueError('Known failure skip differs from its original controller operation')
        return origin

    def skip(self, plan: dict, authorization: dict, ordinal: int, historical: dict) -> dict:
        """Permanently consume an unborn screen without starting a native or model run."""
        from agent_platform.training import TRAINING, registry_lock

        from ergora.storage.state import State

        if self.root / 'training' != TRAINING:
            raise ValueError('Skip registry differs from the registered native state directory')
        directory = Path(authorization['control_home']) / 'training-cycles' / authorization['project'] / authorization['cycle_id']
        admission = protocol.CycleAdmission(directory, authorization)
        origin = self.skip_origin(authorization, ordinal)
        binding = {'cycle_id': authorization['cycle_id'], 'authorization_sha256': authorization['sha256'],
                   'task_queue': protocol.BUDGET_TASK_QUEUE, 'controller': origin['start_context']['controller']}
        lock = self.path('.lock')
        lock.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.adapter.safe_file(self.root, 'training/registry.lock')
        with file_lock(lock, blocking=False), registry_lock():
            existing = execution_evidence.read_skip_decision(self.execution, self.ident,
                plan=plan, authorization=authorization, ordinal=ordinal)
            if existing is not None:
                protocol._match(existing['historical'], historical, 'Original skip historical sources')
                return self.skipped(existing)
            with admission.permission() as parent:
                original_plan, original_authorization = protocol.resolve_cycle_snapshot(origin)
                if original_plan != plan or original_authorization != authorization:
                    raise ValueError('Known failure skip changed its original complete controller records')
                state = State(Path(authorization['control_home']))
                def active():
                    expected_parent = origin['identity']['parent']
                    protocol._match(protocol.processes.identity(expected_parent['pid']), expected_parent,
                                    'Original skip operation parent')
                    self.registration()
                    training_cycles._controller_ready(state, admission)
                    original_plan, original_authorization, ready = training_cycles._load(
                        state.root, authorization['project'], authorization['cycle_id'], directory)
                    protocol._match(original_plan, plan, 'Original skip cycle input')
                    protocol._match(original_authorization, authorization, 'Original skip authorization')
                    assert ready is not None
                    execution_evidence.authenticate_cycle_binding(binding, plan, admission, ready)
                    if protocol.cycle_operation_remaining(origin) <= 0:
                        raise ValueError('Original skip operation window is exhausted')
                    parent.check()
                active()
                intent = self.load()
                observed = self.preflight(intent)
                protocol._match(observed, plan['admissions'][ordinal]['observation'], 'Current skip admission')
                absence = self.skip_absence(authorization, ordinal)
                if intent is not None:
                    protocol._round_candidate_intent(intent, plan, admission, ordinal)
                current_context = protocol.cycle_cpu_context(self.payload['cycle_operation'], capture=True)
                decision = execution_evidence.make_skip_decision(plan, authorization, ordinal, historical,
                    absence_sha256=self.sha(absence), current_context=current_context)
                if decision['experiment_id'] != self.ident:
                    raise ValueError('Known failure skip selected another experiment')
                active()
                protocol.publish(self.path('.skip.json'), decision, self.root)
                saved = execution_evidence.read_skip_decision(self.execution, self.ident,
                    plan=plan, authorization=authorization, ordinal=ordinal)
                protocol._match(saved, decision, 'Durable original skip decision')
                assert saved is not None
                if protocol.cycle_operation_remaining(origin) <= 0:
                    raise ValueError('Original skip operation window ended during durable publication')
                expected_parent = origin['identity']['parent']
                protocol._match(protocol.processes.identity(expected_parent['pid']), expected_parent,
                                'Original skip operation parent')
                parent.check()
                return self.skipped(saved)

    def preflight(self, intent: dict | None = None) -> dict:
        protocol.require_not_skipped(self.execution, self.ident)
        self.registration()
        observed = self.records()
        item = observed['experiment']
        if not item['baseline_matches']:
            raise ValueError('Training submission requires the current matching baseline: ' + item['baseline_error'])
        if item['current_runner'] is None:
            raise ValueError('Training submission requires its current trusted runner')
        native_job = self.adapter.safe_file(self.root, 'training/jobs/' + self.ident)
        if (native_job.exists() or native_job.is_symlink()
                or any(item[name] is not None for name in ('job_request', 'started', 'result', 'fence', 'negative_result'))):
            raise ValueError('Native job, execution or fence records already exist; do not resubmit this experiment')
        runner = item['current_runner']
        validate_runner(runner)
        from ergora.training.configuration import validate_execution_sources
        from ergora.training.materials import cpu_preparation_observation
        if 'cpu_contract' in item['manifest'].get('execution', {}):
            validate_execution_sources(item['manifest'], runner)
            accepted = execution_evidence.read_cpu_preparation_admission(self.root, self.ident, item['manifest'], runner)
            envelope = cpu_preparation_observation(accepted, self.ident)
            assert envelope is not None
            item['cpu_contract_preparation'] = envelope
            for name in ('intent_ref', 'admission_ref'):
                ref = envelope[name]
                item['files'][ref['path']] = ref['sha256']
        if runner['timeout_seconds'] > item['max_run_seconds']:
            raise ValueError('Trusted runner command or execution walltime is invalid')
        repo = Path(self.project['repo'])
        if Path(self.core.git(repo, 'rev-parse', '--show-toplevel').stdout.strip()).resolve() != repo:
            raise ValueError('Training submission must retain the registered Git repository root')
        for name in ('candidate_sha', 'baseline_sha'):
            self.core.git(repo, 'cat-file', '-e', item['binding'][name] + '^{commit}')
        if item['manifest']['comparison_tool_sha256'] != self.core.digest(self.core.UPSTREAM / 'compare_runs.py'):
            raise ValueError('Comparator version differs from the reviewed training contract')
        if intent is not None and self.sha(observed) != self.sha(intent['observation']):
            raise ValueError('Prepared training sources changed after intent; restore the original sources before dispatch')
        return observed

    def load(self) -> dict | None:
        intent = self.optional('.intent.json')
        if intent is None:
            if any(self.path(suffix).exists() for suffix in ('.attempt.json', '.result.json', '.rejection.json')):
                # A writer may have published the immutable intent after our
                # first read, before publishing one of its dependent records.
                intent = self.optional('.intent.json')
                if intent is None:
                    raise ValueError('Training submission checkpoints have no original intent; reconcile before starting')
            else:
                return None
        expected = {**self.identity, 'project_revision': intent.get('project_revision'),
                    'operation_id': intent.get('operation_id'), 'observation': intent.get('observation')}
        if 'budget' in intent:
            budgets.validate_binding(intent['budget'])
            expected['budget'] = intent['budget']
        if (self.sha(intent) != self.sha(expected) or type(intent['project_revision']) is not int
                or intent['project_revision'] < 1 or not isinstance(intent['operation_id'], str)
                or re.fullmatch('[a-f0-9]{32}', intent['operation_id']) is None):
            raise ValueError('Training submission intent conflicts with its original project or control directory')
        item = intent['observation']['experiment']
        if (item['experiment_id'] != self.ident or item['binding'] != item['spec']['binding']
                or item['binding']['experiment_id'] != self.ident):
            raise ValueError('Training submission intent conflicts with its original experiment')
        return intent

    def attempt(self, intent: dict) -> dict:
        return {'schema_version': 1, 'intent_sha256': self.sha(intent),
                'workflow_id': intent['workflow_id'],
                'spec_sha256': self.sha(intent['observation']['experiment']['spec'])}

    def receipt(self, intent: dict, run_id: str | None) -> dict:
        if not isinstance(run_id, str) or not 1 <= len(run_id) <= 128 or run_id.strip() != run_id:
            raise ValueError('Native training start returned no valid run ID; reconcile the original workflow')
        return {**self.attempt(intent), 'run_id': run_id}

    def rejection(self, intent: dict, reason: str | None, run_id: str | None) -> dict:
        if reason in ('preexisting_run', 'start_conflict') and run_id is not None:
            return {**self.receipt(intent, run_id), 'reason': reason}
        if reason in ('lookup_rejected', 'start_conflict') and run_id is None:
            return {**self.attempt(intent), 'reason': reason, 'run_id': None}
        raise ValueError('Invalid training submission rejection')

    def status(self, intent: dict | None, *, skip_decision: bool = True) -> dict:
        return self.with_budget(intent, self.checkpoint_status(intent, skip_decision=skip_decision))

    def with_budget(self, intent: dict | None, status: dict) -> dict:
        if intent is not None and 'budget' in intent and status['status'] not in ('rejected', 'skipped_known_failure'):
            return {**status, 'budget': budgets.BudgetedStart(self, intent).observe()}
        return status

    def checkpoint_status(self, intent: dict | None, *, skip_decision: bool = True) -> dict:
        result = {**self.recovery_context, 'project': self.project['id'], 'project_revision': self.project_revision,
                  'experiment_id': self.ident, 'workflow_id': self.identity['workflow_id'],
                  'run_id': None, 'runtime_status': 'not_queried', 'execution_success': None}
        decision = execution_evidence.read_skip_decision(self.execution, self.ident) if skip_decision else None
        if decision is not None:
            return {**result, **self.skipped(decision)}
        if intent is None:
            if self.recovery is not None:
                raise ValueError('Original registration recovery requires an existing matching start intent')
            self.records()
            return {**result, 'status': 'not_recorded'}
        result['submitted_revision'] = intent['project_revision']
        # Read completion before the checkpoint: a concurrent writer only adds
        # immutable records, and cannot make an observed result lose its attempt.
        receipt = self.optional('.result.json')
        rejection = self.optional('.rejection.json')
        attempt = self.optional('.attempt.json')
        if attempt is not None and self.sha(attempt) != self.sha(self.attempt(intent)):
            raise ValueError('Training submission attempt conflicts with its original intent')
        if receipt is not None:
            if attempt is None or self.sha(receipt) != self.sha(self.receipt(intent, receipt.get('run_id'))):
                raise ValueError('Training submission receipt has no matching original checkpoint')
            result['run_id'] = receipt['run_id']
        if rejection is not None:
            reason = rejection.get('reason')
            if (receipt is not None or (attempt is not None) != (reason == 'start_conflict')
                    or self.sha(rejection) != self.sha(self.rejection(intent, reason, rejection.get('run_id')))):
                raise ValueError('Training ownership rejection conflicts with its original checkpoint')
            return {**result, 'status': 'rejected', 'intent_sha256': self.sha(intent),
                    'reason': reason, 'conflicting_run_id': rejection['run_id'],
                    'attempt_saved': attempt is not None, 'result_saved': False}
        return {**result, 'status': 'submitted' if receipt else 'unknown' if attempt else 'prepared',
                'intent_sha256': self.sha(intent),
                'manifest_sha256': intent['observation']['experiment']['binding']['manifest_sha'],
                'confirmation': {'binding': intent['observation']['experiment']['binding'],
                                 'max_run_seconds': intent['observation']['experiment']['max_run_seconds'],
                                 'runner': intent['observation']['experiment']['current_runner']},
                'attempt_saved': attempt is not None, 'result_saved': receipt is not None}

    def native_request(self) -> dict | None:
        """Validate the original request path and the job ID trusted by native lookup."""
        try:
            request = self.document(self.root, 'training/jobs/' + self.ident + '/request.json')
        except FileNotFoundError:
            return None
        if request.get('job_id') != 'local-perf-' + self.ident:
            raise ValueError('Native job request differs from the original experiment job ID')
        return request

    async def fence(self) -> dict:
        from agent_platform.training import create_adapter
        from perf_temporal.models import Binding, Experiment

        intent = self.load()
        if self.recovery is not None and intent is None:
            raise ValueError('Original registration fencing requires an existing matching start intent')
        # A damaged later veto cannot suppress cleanup of an original attempt.
        submitted = self.status(intent, skip_decision=False) if intent is not None else None
        observed = intent['observation'] if intent is not None else self.records()
        spec = observed['experiment']['spec']
        if self.payload['manifest_sha256'] != spec['binding']['manifest_sha']:
            raise ValueError('Confirm the exact original manifest SHA before applying a local fence')
        fence_relative = 'training/fences/' + self.ident + '.json'
        for relative in ('training/registry.lock', 'training/jobs/' + self.ident + '/request.json', fence_relative):
            self.adapter.safe_file(self.root, relative)
        if intent is not None:
            # Native lookup validates Experiment, but trusts the saved job ID.
            self.native_request()
        try:
            existing = self.document(self.root, fence_relative)
        except FileNotFoundError:
            existing = None
        if existing is not None and existing != {'binding': spec['binding']}:
            raise ValueError('Existing training fence differs from the confirmed original binding')
        if existing is None and submitted is not None and submitted['status'] not in ('prepared', 'unknown'):
            raise ValueError('Original submission is already submitted or rejected; use exact-run cancellation or reconcile ownership')
        # Native fence/create share their own registry lock and immutable binding.
        experiment = Experiment(**{**spec, 'binding': Binding(**spec['binding'])})
        adapter = create_adapter()
        try:
            job = await adapter.fence_and_lookup(experiment)
        finally:
            await adapter.close()
        fence_path = self.adapter.safe_file(self.root, fence_relative)
        return {**self.recovery_context, 'project': self.project['id'], 'project_revision': self.project_revision,
                'experiment_id': self.ident, 'binding': spec['binding'], 'status': 'fenced',
                'submission_status_observed': submitted['status'] if submitted else 'not_recorded',
                'intent_sha256': self.sha(intent) if intent else None,
                'intent_project_revision': intent['project_revision'] if intent else None,
                'fence': {'path': str(fence_path), 'sha256': self.core.digest(fence_path)},
                'existing_job': asdict(job) if job is not None else None,
                'runtime_status': 'not_queried', 'executor_stop_confirmed': None, 'execution_success': None,
                'scope': 'Exact local experiment fence; may suppress runner/archive and future release; no run ownership, stop or ticket rollback proof'}

    async def _reserve_start(self, client, intent, budget):
        from ergora.training.runtime.status import lookup

        if budget is not None:
            await budget.check_controller_history(client)
        try:
            spec = intent['observation']['experiment']['spec']
            found = await lookup(client, spec, run_id=None, timeout=self.payload['timeout'])
        except ValueError:
            self.journal.start_rejection(intent, self.path('.rejection.json'), self.rejection(intent, 'lookup_rejected', None))
            raise
        if found is not None:
            self.journal.start_rejection(intent, self.path('.rejection.json'),
                                         self.rejection(intent, 'preexisting_run', found[1].run_id))
            raise ValueError('Training workflow already exists without this submission attempt; reconcile its owner')
        with self.journal.locked(intent) as current:
            self.journal.require_prepared(current)
            self.preflight(intent)
            if budget is not None:
                budget.require_active(owner=True)
            if budget is None:
                self.journal.write(self.path('.attempt.json'), self.attempt(intent))
            else:
                self.core.write(self.path('.attempt.json'), self.attempt(intent))
                training_cycles._sync_directory(self.path('.attempt.json').parent)

    async def dispatch(self, intent: dict) -> dict:
        from perf_temporal import client as native
        from temporalio.exceptions import WorkflowAlreadyStartedError

        original_connect, original_load, original_argv = native.connect, native.load_experiment, sys.argv
        spec = intent['observation']['experiment']['spec']
        budget = budgets.BudgetedStart(self, intent) if 'budget' in intent else None
        if budget is not None:
            with self.journal.locked(intent) as current:
                if current['status'] != 'prepared':
                    return current
                protocol.require_not_skipped(self.execution, self.ident)
                budget.ensure_owner()

        async def connect():
            return _TrainingStartClient(await original_connect(), self, intent, budget)

        def load(path):
            experiment = original_load(path)
            if self.sha(asdict(experiment)) != self.sha(spec):
                raise ValueError('Original experiment spec changed before native submission')
            return experiment

        native.connect, native.load_experiment = connect, load
        sys.argv = ['perf_temporal.client', 'start', str(self.adapter.safe_file(self.root, 'training/specs/' + self.ident + '.json'))]
        output = io.StringIO()
        try:
            with self.journal.prefer_receipt(intent), redirect_stdout(output):
                await native.main()
        except DispatchRecorded as peer:
            return peer.status
        except WorkflowAlreadyStartedError as error:
            self.journal.start_rejection(intent, self.path('.rejection.json'), self.rejection(intent, 'start_conflict', error.run_id))
            return self.status(intent)
        finally:
            native.connect, native.load_experiment, sys.argv = original_connect, original_load, original_argv
        reply = json.loads(output.getvalue())
        if reply['workflow_id'] != intent['workflow_id']:
            raise ValueError('Native start returned another workflow; reconcile the original training ID')
        return self.journal.start_receipt(intent, self.path('.result.json'), self.receipt(intent, reply['run_id']))

    async def reconcile(self, intent: dict, *, before_commit=None) -> dict:
        return self.with_budget(intent, await self._recover_receipt(intent, before_commit))

    async def _recover_receipt(self, intent: dict, before_commit) -> dict:
        from perf_temporal.connection import connect

        from ergora.training.runtime.status import lookup

        try:
            with self.journal.prefer_receipt(intent):
                client = await connect()
                found = await lookup(client, intent['observation']['experiment']['spec'], run_id=None, timeout=self.payload['timeout'])
                if found is not None and (await found[1].memo()).get(_MEMO_KEY) != self.sha(intent):
                    raise ValueError('Original training run has no matching intent memo; ownership remains unconfirmed')
        except DispatchRecorded as peer:
            return peer.status
        if found is None:
            with self.journal.locked(intent) as current:
                if current['status'] != 'unknown':
                    return current
            return {**current, 'reconciliation': 'not_found',
                    'instruction': 'Dispatch remains uncertain; do not resubmit or change the experiment ID to bypass it'}
        _, description = found
        return self.journal.start_receipt(intent, self.path('.result.json'), self.receipt(intent, description.run_id),
                                          before_commit=before_commit)

    def check_start(self) -> dict:
        protocol.require_not_skipped(self.execution, self.ident)
        intent = self.load()
        if intent is None:
            observed = self.preflight()
            original = observed
        else:
            observed = None
            original = intent['observation']
        digest = original['experiment']['binding']['manifest_sha']
        if self.payload['manifest_sha256'] != digest:
            raise ValueError('Confirm the exact original manifest SHA before training start check')
        return {'project': self.project['id'], 'project_revision': self.project['revision'],
                'experiment_id': self.ident, 'manifest_sha256': digest,
                'ready_for_new_start': intent is None, 'read_only': True, 'execution_authorized': False,
                'runtime_status': 'not_queried', 'observation': observed,
                'submission': self.status(intent) if intent is not None else None}

    def skip_selected(self) -> dict:
        selector = self.payload['skip_decision']
        cycle_id = self.core.slug(selector['cycle_id'])
        directory = Path(self.payload['control_home']) / 'training-cycles' / self.project['id'] / cycle_id
        plan, authorization, _ = training_cycles._load(Path(self.payload['control_home']),
            self.project['id'], cycle_id, directory)
        if selector['authorization_sha256'] != authorization['sha256']:
            raise ValueError('Skip selector differs from the original authorization')
        return self.skip(plan, authorization, selector['ordinal'], selector['historical'])

    def prepare_intent(self, intent: dict | None) -> dict:
        if intent is not None:
            selector = self.payload.get('budget')
            if selector is not None and selector != {key: value for key, value in intent.get('budget', {}).items()
                                                   if key != 'task_queue'}:
                raise ValueError('Original training start cannot switch or adopt another budget')
            if self.payload['manifest_sha256'] != intent['observation']['experiment']['binding']['manifest_sha']:
                raise ValueError('Confirm the exact original manifest SHA before training submission')
            return {'created': False, 'submission': self.status(intent)}
        observed = self.preflight()
        if self.payload['manifest_sha256'] != observed['experiment']['binding']['manifest_sha']:
            raise ValueError('Confirm the exact original manifest SHA before training submission')
        intent = {**self.identity, 'project_revision': self.project['revision'],
                  'operation_id': uuid.uuid4().hex, 'observation': observed}
        if self.payload.get('budget') is not None:
            intent['budget'] = budgets.prepare_binding(self, intent, self.payload['budget'])
        # The aggregate freezes several individually bounded sources.
        # Match core.write's actual serialization before publication.
        raw = (json.dumps(intent, ensure_ascii=False, indent=2, allow_nan=False) + '\n').encode('utf-8')
        if len(raw) > _INTENT_LIMIT:
            raise ValueError('Training submission intent exceeds its 16 MiB aggregate read capacity; nothing was dispatched')
        self.journal.write(self.path('.intent.json'), intent)
        if 'budget' in intent:
            budgets.BudgetedStart(self, intent).require_active()
        return self.prepare_offer(intent)

    def prepare_offer(self, intent: dict) -> dict:
        prepared = {'created': True, 'submission': self.status(intent)}
        source = self.payload.get('cycle_operation')
        if source is not None:
            # Only this creator can consume the root offer, while the
            # original submission lock and DB reservation are still held.
            try:
                prepared['launch'] = budgets.BudgetedStart(self, intent).launch_context(source)
            except training_cycles._CycleCapacityError as error:
                prepared['offer_failure'] = {'status': 'capacity_exceeded', 'reason': str(error)}
            except (OSError, ValueError, KeyError, TypeError) as error:
                prepared['offer_failure'] = {'status': 'unknown', 'reason': str(error)}
        return prepared

    async def run(self) -> dict:
        self.registration()
        operation = self.payload['operation']
        if self.recovery is not None and operation not in ('status', 'fence', 'prepare-resume', 'resume'):
            raise ValueError('Original registration recovery permits only original start reconciliation or fencing')
        if operation == 'status':
            return self.status(self.load())
        if operation == 'fence':
            return await self.fence()
        if operation == 'check':
            return self.check_start()
        if operation == 'skip-known-failure':
            return self.skip_selected()
        return await self.submit(operation)

    async def submit(self, operation: str) -> dict:
        if operation not in ('prepare', 'prepare-resume', 'dispatch', 'resume'):
            raise ValueError('Unsupported training submission operation')
        lock = self.path('.lock')
        lock.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        # A short local prepare may run under a DB reservation. Never wait for
        # another operation's remote I/O while holding that reservation.
        with file_lock(lock, blocking=False):
            protocol.require_not_skipped(self.execution, self.ident)
            intent = self.load()
            if operation == 'prepare':
                return self.prepare_intent(intent)
            if intent is None or self.payload['intent_sha256'] != self.sha(intent):
                raise ValueError('Training resume requires the exact original intent SHA')
            status = self.checkpoint_status(intent)
            if self.recovery is not None and not status['attempt_saved']:
                raise ValueError('Original registration recovery cannot resume a start without its original attempt')
            dispatch = operation != 'prepare-resume' and status['status'] == 'prepared'
            if dispatch:
                self.preflight(intent)
        if not dispatch and (operation != 'resume' or status['status'] != 'unknown'):
            return self.with_budget(intent, status)
        from temporalio.service import RPCError

        try:
            if dispatch:
                return self.with_budget(intent, await self.dispatch(intent))
            return await self.reconcile(intent)
        except RPCError as error:
            raise ValueError('Training submission RPC failed: ' + error.status.name) from error


def main() -> None:
    from agent_platform.core import Blocked, environment

    payload: dict = {}
    try:
        payload = json.load(sys.stdin)
        if payload['operation'] in ('dispatch', 'resume'):
            os.environ.update(environment())
        result = asyncio.run(asyncio.wait_for(_Submission(payload).run(), payload['timeout']))
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    except TimeoutError as error:
        if payload.get('operation') == 'fence':
            raise SystemExit('BLOCKED: Local training fence timed out and may already exist; repeat the same binding confirmation, do not infer that execution stopped') from error
        raise SystemExit('BLOCKED: Training submission timed out; inspect its original intent and reconcile, do not resubmit') from error
    except (OSError, ValueError, KeyError, TypeError, ImportError, Blocked) as error:
        raise SystemExit('BLOCKED: ' + str(error)) from error


def cycle_root_main() -> None:
    """Enter the current controller owner without loading the SDK worker."""
    request = json.load(sys.stdin)
    if len(json.dumps(request, ensure_ascii=False, allow_nan=False).encode('utf-8')) > 32_768:
        raise ValueError('Complete controller root request exceeds 32 KiB')
    result = budgets._controller_owner(request, operation_factory=_Submission, required_schema_versions=(5,))
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
