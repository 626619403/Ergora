"""Versioned original inputs and their shared native transport/file contract.

Reading an input or a local journal requires only the standard library. SDK and
native implementation imports stay at the operations that actually use them.
"""

import json
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, ClassVar

from ergora.development import envelopes as task_envelopes


class WorkflowInput(ABC):
    """Keep the original document and its compatible six-stage projection."""

    version: ClassVar[int] = 1
    composed: ClassVar[bool] = False
    queue_suffix = ''
    requests_suffix = ''
    submit_activity = 'dev_submit'
    artifact_protocol = None
    complete_resources = False

    def __init__(self, document: dict, spec: dict):
        self.document, self.spec = document, spec

    @classmethod
    @abstractmethod
    def workflow_type(cls) -> type[Any]:
        """Return this version's registered SDK workflow class."""

    @property
    def entrypoint(self):
        return self.workflow_type().run

    @classmethod
    def task_queue(cls, original: str) -> str:
        return original + cls.queue_suffix

    @classmethod
    def request_root(cls, original: Path) -> Path:
        return original.with_name(original.name + cls.requests_suffix)

    @classmethod
    def adapter(cls, config: dict):
        from dev_platform.adapter import FileAdapter

        return FileAdapter(config)

    @classmethod
    def activities(cls, config: dict):
        from dev_platform.activities import Activities

        return Activities(cls.adapter(config))

    @classmethod
    def worker(cls, client, queue: str, config: dict):
        from temporalio.worker import Worker

        return Worker(client, task_queue=cls.task_queue(queue), workflows=[cls.workflow_type()],
                      activities=cls.activities(config).registered(), max_concurrent_activities=16)

    async def start(self, client, **options):
        options['task_queue'] = self.task_queue(options['task_queue'])
        return await client.start_workflow(self.entrypoint, self.document, **options)

    def matches_context(self, context: dict) -> bool:
        return task_envelopes.matches_context(self.spec, context)

    def admission_spec(self, legacy_reader, task_id: str) -> dict:
        """Preserve native v1 reads and their validation/compatibility behavior."""
        return legacy_reader(task_id)

    def admission_report(self, original_report, selection: dict) -> dict:
        """Keep the original installation-wide prerequisites for existing inputs."""
        return original_report()

    def require_submission(self) -> None:  # noqa: B027
        """Refuse unsupported formal execution before dispatch or journal writes."""

    def require_dispatch(self) -> None:  # noqa: B027
        """Validate a new send; observing an existing attempt is a separate operation."""

    def job(self, path: Path, home: Path, body) -> Any:
        from ergora.development.runtime.jobs import DirectJob

        return DirectJob(path, home, self.document, body)

    def require_job_owner(self, envelope: dict) -> None:  # noqa: B027
        """Existing inputs keep their original executor construction contract."""

    def claim_model(self, stage: str, member: str | None) -> None:  # noqa: B027
        """Existing inputs keep their original native invocation checkpoints."""

    def stage_material(self) -> dict:
        """Additional frozen task data outside the structural resource tree."""
        return {}

    def evidence_contract(self) -> dict:
        """Additional original input bytes needed by the offline evidence reader."""
        return {}


class NativeInput(WorkflowInput):
    version = 1

    @classmethod
    def workflow_type(cls):
        from dev_platform.workflow import DevelopmentWorkflow

        return DevelopmentWorkflow


def _selected_prerequisites(selected_input, selection: dict, preparation: list) -> dict:
    """Probe the actual frozen programs, for source and complete preparation inputs."""
    from agent_platform.core import CONFIG, PYTHON, Blocked, settings
    from agent_platform.sandbox import Sandbox

    import ergora.agents.backends as agent_backends
    import ergora.agents.invocation as agents
    import ergora.agents.mcp as task_mcp
    from ergora.runtime import processes

    config = settings()
    boundary = Sandbox().probe()
    checks = {
        'automatic-executor': {'status': 'ready' if config.get('execution_enabled') is True else 'disabled'},
        'execution-boundary': {**boundary, 'status': 'ready' if boundary['available'] else 'blocked'},
    }
    cwd = Path(selection['configuration']['project']['repo'])
    for name, program in (('git', '/usr/bin/git'), ('timeout', '/usr/bin/timeout'), ('python', str(PYTHON))):
        try:
            checks[name] = {'status': 'ready', 'executable': processes.resolve_program(program, cwd)}
        except (OSError, ValueError) as error:
            checks[name] = {'status': 'missing', 'detail': str(error)}

    selected = list(preparation)
    composition = selected_input.document['composition']
    selected.extend(('work:' + path, member) for path, member in composition['execution']['members'].items())
    selected.extend(('review:' + path, member) for path, member in composition['members'].items())
    for name, member in selected:
        binding, mode = member['binding'], member['mode']
        try:
            agents.validate_binding(member['role'], binding, formal=True)
            backend = agent_backends.for_binding(binding, {'codex': {
                'config': CONFIG / 'codex.toml', 'executable': config.get('codex_bin') or 'codex'}})
            backend.check_invocation()
            backend.check_mode(mode)
            if mode != 'native' and backend.composition_policy(mode) != member['policy']:
                raise ValueError('Frozen composition policy differs from the current backend contract')
            if not backend.available(cwd):
                raise ValueError('Selected executable is unavailable: ' + backend.executable())
            checks[name] = {'status': 'ready', 'tool': binding['tool'], 'mode': mode,
                            'executable': backend.executable()}
        except (OSError, ValueError, ImportError) as error:
            checks[name] = {'status': 'blocked', 'tool': binding['tool'], 'mode': mode, 'detail': str(error)}
    if any(member['mode'] in ('task-mcp', 'workspace-task-mcp') for _, member in selected):
        try:
            task_mcp.check_available()
            checks['task-mcp'] = {'status': 'ready'}
        except (OSError, ValueError, ImportError) as error:
            checks['task-mcp'] = {'status': 'blocked', 'detail': str(error)}
    failed = {name: check for name, check in checks.items() if check['status'] != 'ready'}
    if failed:
        raise Blocked('Selected task prerequisites incomplete: ' + json.dumps(failed, ensure_ascii=False))
    return {'checks': checks, 'ready_for_real_tasks': True,
            'scope': 'Selected local programs/configuration and acknowledged current container; '
                     'authentication, capacity and worker liveness are not checked'}


class PreparationDAGInput(WorkflowInput):
    """One native six-stage admission schedules its frozen preparation groups."""

    version = 1
    composed = True
    queue_suffix = '.composition'
    requests_suffix = '-composition'
    complete_resources = True
    artifact_protocol = 'stage-artifacts'
    submit_activity = task_envelopes.WORK_SUBMIT

    @classmethod
    def workflow_type(cls):
        from ergora.development.runtime.workflows import PreparationDAGWorkflow

        return PreparationDAGWorkflow

    @classmethod
    def adapter(cls, config: dict):
        from ergora.development.runtime.workflows import PreparationDAGAdapter

        return PreparationDAGAdapter({**config, 'requests': str(cls.request_root(Path(config['requests'])))})

    @classmethod
    def activities(cls, config: dict):
        from ergora.development.runtime.workflows import PreparationDAGActivities

        return PreparationDAGActivities(cls.adapter(config))

    def matches_context(self, context: dict) -> bool:
        return task_envelopes.matches_context(self.spec, context, self.document)

    def admission_spec(self, legacy_reader, task_id: str) -> dict:
        from dev_platform.contracts import validate_spec

        return validate_spec(self.spec)

    def require_submission(self) -> None:
        composition = self.document['composition']
        task_envelopes.review_members(composition)
        task_envelopes.work_delivery(composition, self.spec)

    def admission_report(self, original_report, selection: dict) -> dict:
        from ergora.development.dags import preparation_stages

        preparation = self.document['composition']['preparation']
        return _selected_prerequisites(self, selection,
            [(stage, preparation['members'][path]) for stage, path in preparation_stages(preparation).items()])

    def stage_material(self) -> dict:
        context = self.document.get('context')
        return {**({'issue_source': self.document['issue_source']} if 'issue_source' in self.document else {}),
                **({'selected_context': {key: value for key, value in context.items() if key != 'shared_case'}}
                   if context is not None else {}),
                **({'verification': self.document['verification']} if 'verification' in self.document else {})}

    def evidence_contract(self) -> dict:
        return {'original_input': self.document, 'original_input_sha256': task_envelopes.identity(self.document)}

    def require_dispatch(self) -> None:
        from ergora.development import budget as reference_budget

        reference_budget.require_remaining(self.document['budget']['instance'])

    async def start(self, client, **options):
        from datetime import timedelta

        from ergora.development import budget as reference_budget

        remaining = reference_budget.require_remaining(self.document['budget']['instance'])
        options['rpc_timeout'] = min(options.get('rpc_timeout', timedelta(seconds=20)), timedelta(seconds=remaining))
        return await super().start(client, **options)

    def job(self, path: Path, home: Path, body):
        from ergora.development.runtime.jobs import BudgetedJob

        self.require_submission()
        return BudgetedJob(path, home, self.document)

    def require_job_owner(self, envelope: dict) -> None:
        from ergora.development.runtime.jobs import require_owner

        require_owner(self.document, envelope)

    def claim_model(self, stage: str, member: str | None) -> None:
        from ergora.development.runtime.jobs import claim_model

        claim_model(self.document, stage, member)


_ROUTES = (NativeInput, PreparationDAGInput)


def workers(client, queue: str, config: dict) -> list:
    """Register the direct native and current composition routes."""
    return [implementation.worker(client, queue, config) for implementation in _ROUTES]


def request_roots(original: Path) -> tuple[Path, ...]:
    """The registered input versions own the executor's request namespaces."""
    return tuple(implementation.request_root(original) for implementation in _ROUTES)


def execution_input(document: dict) -> WorkflowInput:
    """Select here; transport and file readers use the same original-input interface."""
    spec, composition = task_envelopes.unwrap(document)
    route = NativeInput if composition is None else PreparationDAGInput
    return route(document, spec)
