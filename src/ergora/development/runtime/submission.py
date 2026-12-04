"""Submit once through native admission; reconcile uncertain delivery by original ID."""

import asyncio
import json
import os
import sys

from ergora.development.inputs import execution_input
from ergora.development.runtime.creation import _Creation, bounded_native_readers
from ergora.development.runtime.status import VerifiedSpecClient
from ergora.native.history import DispatchJournal, DispatchRecorded
from ergora.storage.state import file_lock

_MEMO_KEY = 'ergora.submission_sha256'


class _Submission:
    def __init__(self, payload: dict):
        self.payload = payload
        self.creation = _Creation(payload)
        self.core = self.creation.core
        self.sha = self.creation.sha
        prefix = 'ergora/task-submissions/' + self.creation.task_id
        self.intent_path = self.creation.path(prefix + '.intent.json')
        self.attempt_path = self.creation.path(prefix + '.attempt.json')
        self.result_path = self.creation.path(prefix + '.result.json')
        self.rejection_path = self.creation.path(prefix + '.rejection.json')
        self.journal = DispatchJournal(self.creation.lock_path, self.load, self.status)

    def ingress_claim(self) -> dict:
        return {'tracker': self.spec['request']['tracker'], 'owner': 'local-cli',
                'task_id': self.creation.task_id, 'spec_sha256': self.sha(self.spec)}

    def require_run(self, operation: dict) -> None:
        start = self.load()
        if (start is None or self.sha(start) != operation['submission_sha256']
                or self.status(start)['run_id'] != operation['run_id']):
            raise ValueError('Operation no longer matches the original submitted Run')

    def prepare(self, *, submitting: bool = False) -> None:
        record = self.creation.published()
        self.creation_record = record
        self.input = execution_input(record['files']['task.spec.json'])
        if submitting:
            self.input.require_submission()
        from dev_platform.workflow import workflow_id

        self.spec = self.input.spec
        self.expected = {'schema_version': 1, 'operation': 'start',
                         'control_home': record['control_home'], 'project': record['project'],
                         'project_revision': self.creation.project['revision'],
                         'registration_sha256': record['registration_sha256'], 'execution': record['execution'],
                         'task_id': self.creation.task_id, 'creation_sha256': self.sha(record),
                         'spec_sha256': self.sha(self.input.document), 'workflow_id': workflow_id(self.spec)}

    def load(self) -> dict | None:
        record = self.creation.optional(self.intent_path)
        if record is None and any(path.exists() for path in (self.attempt_path, self.result_path, self.rejection_path)):
            # A concurrent writer may have published the intent since the first read.
            record = self.creation.optional(self.intent_path)
            if record is None:
                raise ValueError('Submission records have no original intent; reconcile before starting')
        if record is not None and (
            type(record.get('project_revision')) is not int or record['project_revision'] < 1
            or self.sha(record) != self.sha({**self.expected, 'project_revision': record['project_revision']})
        ):
            raise ValueError('Submission intent conflicts with its original task, project or control directory')
        return record

    def submitted(self) -> tuple[dict, str]:
        """Load the immutable original submission required for run-bound decisions."""
        self.prepare()
        intent = self.load()
        status = self.status(intent)
        if intent is None or status['status'] != 'submitted':
            raise ValueError('Operation requires the original recorded submission; inspect task submission first')
        return intent, status['run_id']

    def attempt(self, intent: dict) -> dict:
        return {'schema_version': 1, 'intent_sha256': self.sha(intent),
                'workflow_id': intent['workflow_id'], 'spec_sha256': intent['spec_sha256']}

    def receipt(self, intent: dict, run_id: str | None) -> dict:
        if not isinstance(run_id, str) or not 1 <= len(run_id) <= 128 or run_id.strip() != run_id:
            raise ValueError('Native start did not return a valid run ID; reconcile the original workflow')
        return {**self.attempt(intent), 'run_id': run_id}

    def rejection(self, intent: dict, reason: str | None, run_id: str | None) -> dict:
        if reason in ('preexisting_run', 'start_conflict') and run_id is not None:
            return {**self.receipt(intent, run_id), 'reason': reason}
        if reason in ('lookup_rejected', 'start_conflict') and run_id is None:
            return {**self.attempt(intent), 'run_id': None, 'reason': reason}
        raise ValueError('Invalid submission ownership rejection')

    def status(self, intent: dict | None) -> dict:
        result = {'project': self.creation.project['id'], 'project_revision': self.creation.project['revision'],
                  'task_id': self.creation.task_id, 'workflow_id': self.expected['workflow_id'],
                  'run_id': None, 'runtime_status': 'not_queried', 'execution_success': None,
                  'creation_sha256': self.expected['creation_sha256']}
        records = {'intent_sha256': None, 'attempt_sha256': None, 'result_sha256': None, 'rejection_sha256': None}
        if intent is None:
            return {**result, **records, 'status': 'not_recorded', 'next_action': 'start'}
        # Read both completion records before the attempt. A concurrent writer
        # can only make the snapshot less complete, never invert that order.
        receipt = self.creation.optional(self.result_path)
        rejection = self.creation.optional(self.rejection_path)
        attempt = self.creation.optional(self.attempt_path)
        intent_sha = self.sha(intent)
        attempt_sha = self.sha(attempt) if attempt is not None else None
        if attempt_sha is not None and attempt_sha != self.sha(self.attempt(intent)):
            raise ValueError('Submission attempt conflicts with its saved intent')
        common = {**result, **records, 'intent_sha256': intent_sha, 'attempt_sha256': attempt_sha,
                  'submitted_revision': intent['project_revision'], 'attempt_saved': attempt is not None,
                  'result_saved': receipt is not None}
        if rejection is not None:
            rejection_sha = self.sha(rejection)
            if (receipt is not None or (attempt is not None) != (rejection.get('reason') == 'start_conflict') or
                    rejection_sha != self.sha(self.rejection(intent, rejection.get('reason'), rejection.get('run_id')))):
                raise ValueError('Submission ownership rejection conflicts with its saved intent')
            return {**common, 'status': 'rejected', 'next_action': 'inspect_ownership_conflict',
                    'rejection_sha256': rejection_sha, 'reason': rejection['reason'],
                    'conflicting_run_id': rejection['run_id']}
        if receipt is not None:
            result_sha = self.sha(receipt)
            if attempt is None or result_sha != self.sha(self.receipt(intent, receipt.get('run_id'))):
                raise ValueError('Submission result conflicts with its saved intent or dispatch checkpoint')
            return {**common, 'status': 'submitted', 'next_action': 'read_original_run',
                    'run_id': receipt['run_id'], 'result_sha256': result_sha}
        if attempt is not None:
            return {**common, 'status': 'unknown', 'next_action': 'lookup_original_workflow'}
        return {**common, 'status': 'prepared', 'next_action': 'resume_start'}

    async def dispatch(self, intent: dict) -> dict:
        with bounded_native_readers(self.creation):
            return await self._dispatch(intent)

    async def reserve_start(self, runtime, intent, frozen):
        from dev_platform.runtime import RuntimeNotFound

        try:
            _, description = await runtime.lookup(frozen)
        except RuntimeNotFound:
            pass
        except ValueError:
            self.journal.start_rejection(intent, self.rejection_path, self.rejection(intent, 'lookup_rejected', None))
            raise
        else:
            self.journal.start_rejection(intent, self.rejection_path, self.rejection(intent, 'preexisting_run', description.run_id))
            raise ValueError('Workflow already exists without this submission attempt; reconcile its owner')
        with self.journal.locked(intent) as current:
            self.journal.require_prepared(current)
            self.input.require_dispatch()
            self.journal.write(self.attempt_path, self.attempt(intent))

    async def _dispatch(self, intent: dict) -> dict:
        from agent_platform.cli import start_task
        from agent_platform.core import task_spec
        from agent_platform.doctor import report
        from dev_platform.runtime import DevelopmentTransport
        from temporalio.exceptions import WorkflowAlreadyStartedError

        task_id = self.creation.task_id
        document = self.creation.document(self.creation.target / 'task.spec.json')
        if self.sha(document) != intent['spec_sha256']:
            raise ValueError('Task spec changed after submission preflight; restore the original creation')
        spec = self.input.admission_spec(task_spec, task_id)
        if self.sha(spec) != self.sha(self.spec):
            raise ValueError('Task spec changed after submission preflight; restore the original creation')

        def selected_report():
            return self.input.admission_report(report, self.creation_record['files']['agent-bindings.json'])

        async def checkpointed_start(client, queue, frozen):
            runtime = DevelopmentTransport(VerifiedSpecClient(client, self.input.document), queue)
            await self.reserve_start(runtime, intent, frozen)
            self.input.require_dispatch()
            try:
                return await runtime.start_once(frozen, memo={_MEMO_KEY: self.sha(intent)})
            except WorkflowAlreadyStartedError as error:
                self.journal.start_rejection(intent, self.rejection_path, self.rejection(intent, 'start_conflict', error.run_id))
                raise ValueError('Workflow was already started during submission; reconcile its owner') from error

        try:
            with self.journal.prefer_receipt(intent):
                observed = await start_task(task_id, spec, readiness=selected_report, start=checkpointed_start)
        except DispatchRecorded as peer:
            return peer.status
        if observed['workflow_id'] != intent['workflow_id']:
            raise ValueError('Native start returned a different workflow; reconcile the original ID')
        return self.journal.start_receipt(intent, self.result_path, self.receipt(intent, observed['run_id']))

    async def lookup_run(self, intent: dict, run_id: str | None = None):
        """Return the verified original run and its actual SDK payload converter."""
        from dev_platform.connection import connect, task_queue
        from dev_platform.runtime import DevelopmentTransport

        client = await connect()
        transport = DevelopmentTransport(VerifiedSpecClient(client, self.input.document), task_queue())
        handle, description = await transport.lookup(self.spec, run_id)
        await self.verify_run_owner(intent, description)
        return handle, description, client.data_converter

    async def verify_run_owner(self, intent: dict, description) -> None:
        # Memo is decoded from the describe response, with no extra RPC. The
        # fixed native workflow never upserts it. This associates recovery with
        # our original start even if saving a known conflict's rejection failed.
        if (await description.memo()).get(_MEMO_KEY) != self.sha(intent):
            raise ValueError('Workflow has no matching submission memo; its ownership remains unconfirmed')

    async def reconcile(self, intent: dict) -> dict:
        with bounded_native_readers(self.creation):
            return await self._reconcile(intent)

    async def _reconcile(self, intent: dict) -> dict:
        from dev_platform.runtime import RuntimeNotFound
        from temporalio.service import RPCError

        try:
            with self.journal.prefer_receipt(intent):
                _, description, _ = await self.lookup_run(intent)
        except DispatchRecorded as peer:
            return peer.status
        except RuntimeNotFound:
            with self.journal.locked(intent) as current:
                if current['status'] != 'unknown':
                    return current
            return {**current, 'reconciliation': 'not_found',
                    'instruction': 'Dispatch remains uncertain; do not resubmit or change the task ID to bypass it'}
        except RPCError as error:
            raise ValueError(f'Original workflow lookup RPC failed: {error.status.name}; submission remains unknown') from error
        return self.journal.start_receipt(intent, self.result_path, self.receipt(intent, description.run_id))

    def prepare_intent(self, intent: dict | None) -> dict:
        if self.payload['creation_sha256'] != self.expected['creation_sha256']:
            raise ValueError('Creation intent digest changed; inspect creation before starting')
        if intent is not None:
            return {'created': False, 'submission': self.status(intent)}
        for path in (self.creation.target / 'cli-ingress.json',
                     self.input.request_root(self.creation.path('requests')) / self.creation.task_id,
                     self.creation.path('receipts/' + self.creation.task_id)):
            if path.exists():
                raise ValueError('Native admission or stage records already exist; legacy runs cannot be adopted')
        intent = self.expected
        self.journal.write(self.intent_path, intent)
        return {'created': True, 'submission': self.status(intent)}

    async def run(self) -> dict:
        with bounded_native_readers(self.creation):
            return await self._run()

    async def _run(self) -> dict:
        operation = self.payload['operation']
        if operation == 'status':
            self.prepare(submitting=True)
            return self.status(self.load())
        preparing = operation in ('prepare', 'prepare-resume')
        # Never wait for a remote task lock while the parent reserves the DB.
        with file_lock(self.creation.lock_path, blocking=not preparing):
            self.prepare(submitting=True)
            intent = self.load()
            if operation == 'prepare':
                return self.prepare_intent(intent)
            if intent is None or self.payload['intent_sha256'] != self.sha(intent):
                raise ValueError('Resume requires the exact original submission intent digest')
            status = self.status(intent)
            if operation == 'prepare-resume':
                return status
            if operation not in ('dispatch', 'resume'):
                raise ValueError('Unsupported task submission operation')
            if status['status'] in ('submitted', 'rejected'):
                return status
        if status['attempt_saved']:
            return await self.reconcile(intent) if operation == 'resume' else status
        self.input.require_dispatch()
        return await self.dispatch(intent)


def main() -> None:
    """Load full native dependencies only for explicit Linux submission/recovery."""
    from agent_platform.core import Blocked, environment

    try:
        payload = json.load(sys.stdin)
        if payload['operation'] not in ('status', 'prepare', 'prepare-resume'):
            os.environ.update(environment())
        result = asyncio.run(asyncio.wait_for(_Submission(payload).run(), payload['timeout']))
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    except TimeoutError as error:
        raise SystemExit('BLOCKED: Submission timed out; inspect task submission and resume its original intent') from error
    except (OSError, ValueError, KeyError, TypeError, ImportError, Blocked) as error:
        raise SystemExit('BLOCKED: ' + str(error)) from error
