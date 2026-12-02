"""Optional application SDK worker for the versioned, budget-aware training queue."""

import asyncio
import json
import sys
from contextlib import nullcontext

try:
    from temporalio import workflow
except ModuleNotFoundError as error:
    if error.name != 'temporalio':
        raise
    workflow = None

# Import worker_impl.workflow BEFORE imports_passed_through() so Temporal's
# SandboxedWorkflowRunner isolates both the worker_impl package handle and
# worker_impl.workflow itself without leaking sandbox modules onto outer
# sys.modules['ergora.training.runtime.worker_impl'].workflow.
from ergora.training.runtime.worker_impl.workflow import (
    _CycleWorkflowBase,
    _FiniteCycleWorkflow,
)

with workflow.unsafe.imports_passed_through() if workflow is not None else nullcontext():
    import ergora.native.resources as native_resources
    import ergora.training.cycles as training_cycles
    import ergora.training.execution_protocol as protocol
    import ergora.training.runtime.evidence as execution_evidence
    from ergora._paths import IMPORT_ROOT
    from ergora.runtime import budget_clock, processes
    from ergora.storage.assets import decode_record
    from ergora.storage.state import State, file_lock, now
    from ergora.training.runtime.budget import (
        TASK_QUEUE,
        BudgetedStart,
        _controller_owner,
        check_cycle_predecessors,
        validate_binding,
    )
    from ergora.training.runtime.context import _select_cycle_project
    from ergora.training.runtime.execution import Execution
    from ergora.training.runtime.submission import _Submission
    from ergora.training.runtime.worker_impl.common import (
        _CYCLE_LIMIT,
        _REQUEST_RETENTION_PROTOCOL,
        ActivityError,
        ApplicationError,
        DefaultFailureConverter,
        FailureConverter,
        RetryPolicy,
        _activity_active,
        _activity_binding,
        _activity_operation_result,
        _cycle_capacity,
        _cycle_snapshot,
        _cycle_submission,
        _cycle_target,
        _CycleFailureConverter,
        _CycleOperation,
        _request_retention_envelope,
        _retain_round_reader,
        _round_previous,
        _round_read_evidence,
        _round_sync_file,
        _RoundRetentionError,
        bind_facade,
    )
    from ergora.training.runtime.worker_impl.dispatch import (
        _candidate_operation,
        _cycle_operation,
        _dispatch_controller,
        cycle_operation_main,
    )
    from ergora.training.runtime.worker_impl.retention import (
        _ROOT_OBSERVERS,
        _CycleCandidate,
        _request_retention_remaining,
        cycle_request_retention_main,
        start_cycle_candidate,
        stop_live_controller,
    )
    from ergora.training.runtime.worker_impl.rounds import (
        _execution_candidate_operation,
        _round_gate,
        _round_local_gate,
        _round_operation,
        _trial_analysis,
        _trial_gate,
        _trial_operation,
        _trial_ref,
        _trial_save,
    )
    from ergora.training.runtime.worker_impl.service import (
        _CREATING,
        _cleanup,
        _serve,
        _serve_cycle,
        budget_main,
        create_adapter,
        create_cycle_activities,
        cycle_main,
        execution_main,
        main,
    )

if workflow is not None:
    @workflow.defn(name='TrainingCycleWorkflow')
    class TrainingCycleWorkflow(_FiniteCycleWorkflow):
        @workflow.init
        def __init__(self, original: dict):
            super().__init__(original)

        @workflow.query
        def status(self) -> dict:
            return super().status()

        @workflow.signal
        def request_stop(self, request):
            super().request_stop(request)

        @workflow.run
        async def run(self, original: dict) -> dict:
            return await super().run(original)
else:
    TrainingCycleWorkflow = None  # type: ignore[assignment]


def create_cycle_workflow():
    """Return the single current SDK class; saved histories are data only."""
    if workflow is None:
        raise RuntimeError('Training cycle Workflow requires ergora[temporal]')
    return TrainingCycleWorkflow

if workflow is None or not workflow.unsafe.in_sandbox():
    bind_facade(sys.modules[__name__])

__all__ = [
    'IMPORT_ROOT',
    'TASK_QUEUE',
    '_CREATING',
    '_CYCLE_LIMIT',
    '_REQUEST_RETENTION_PROTOCOL',
    '_ROOT_OBSERVERS',
    'ActivityError',
    'ApplicationError',
    'BudgetedStart',
    'DefaultFailureConverter',
    'Execution',
    'FailureConverter',
    'RetryPolicy',
    'State',
    'TrainingCycleWorkflow',
    '_CycleCandidate',
    '_CycleFailureConverter',
    '_CycleOperation',
    '_CycleWorkflowBase',
    '_FiniteCycleWorkflow',
    '_RoundRetentionError',
    '_Submission',
    '_activity_active',
    '_activity_binding',
    '_activity_operation_result',
    '_candidate_operation',
    '_cleanup',
    '_controller_owner',
    '_cycle_capacity',
    '_cycle_operation',
    '_cycle_snapshot',
    '_cycle_submission',
    '_cycle_target',
    '_dispatch_controller',
    '_execution_candidate_operation',
    '_request_retention_envelope',
    '_request_retention_remaining',
    '_retain_round_reader',
    '_round_gate',
    '_round_local_gate',
    '_round_operation',
    '_round_previous',
    '_round_read_evidence',
    '_round_sync_file',
    '_select_cycle_project',
    '_serve',
    '_serve_cycle',
    '_trial_analysis',
    '_trial_gate',
    '_trial_operation',
    '_trial_ref',
    '_trial_save',
    'asyncio',
    'budget_clock',
    'budget_main',
    'check_cycle_predecessors',
    'create_adapter',
    'create_cycle_activities',
    'create_cycle_workflow',
    'cycle_main',
    'cycle_operation_main',
    'cycle_request_retention_main',
    'decode_record',
    'execution_evidence',
    'execution_main',
    'file_lock',
    'json',
    'main',
    'native_resources',
    'now',
    'processes',
    'protocol',
    'start_cycle_candidate',
    'stop_live_controller',
    'training_cycles',
    'validate_binding',
    'workflow',
]
