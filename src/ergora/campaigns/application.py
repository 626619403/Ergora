"""Local operator entry points for one immutable campaign plan and original start."""

import asyncio
import sys
import time
from typing import Any

from ergora.campaigns.application_impl.acceptance import (
    _acceptance_response,
    _claim_response,
    _reconcile_live_acceptance,
    _reconcile_live_claim,
    _reserve_campaign_command,
    _submit_campaign_update,
    claim_successor,
    publish_fixed_check_acceptance,
    record_acceptance,
)
from ergora.campaigns.application_impl.checks import (
    _check_attempt_response,
    _check_response,
    _check_run,
    _observe_check,
    _observe_first_fixed_owner_check,
    _read_check,
    _read_original_check,
    _readback_admitted,
    _readback_check_response,
    _readback_response,
    _require_check_window,
    _require_ready_check,
    _reserve_owner_notice,
    _submit_fixed_owner_check,
    observe_check,
    observe_fixed_owner_notice,
    observe_screen_owner_notice,
    receive_notice,
)
from ergora.campaigns.application_impl.lifecycle import (
    _check_new_plan,
    _freeze_recipients,
    _future,
    _opening,
    _read_training_assignment_wait,
    _require_original_plan,
    _run_worker,
    create,
    manage_worker,
    preview,
    rollover,
    stop,
    worker,
)
from ergora.campaigns.application_impl.observation import (
    _authority_revoked,
    _CheckReadUnavailable,
    _command_handle,
    _first_wait_unrecorded,
    _include_unobserved_tasks,
    _local_stop_fences_check,
    _observe,
    _project_stop_admission,
    _read_original,
    _read_rollover_task_history,
    _require_no_pending_rollover,
    _run_original_reader,
    _snapshot,
    _stop_snapshot,
    _task_evidence,
    _task_observation_history,
)
from ergora.campaigns.application_impl.observation import bind_facade as _bind_facade
from ergora.campaigns.application_impl.status import (
    _assignment_release_unobserved,
    _assignment_status,
    _assignment_without_release,
    _goal_proof,
    _goal_status,
    _recipient_status,
    status,
)
from ergora.campaigns.records import (
    CampaignFiles,
    original_check_evidence,
    require_check_project,
    screen_owner_reap_digest,
    verify_registration,
)


def _temporal():
    try:
        from ergora.campaigns import workflow
    except ModuleNotFoundError as error:
        if error.name != 'temporalio':
            raise
        raise ValueError('Online campaign operations require the existing ergora[temporal] extra') from error
    return workflow


async def _gw_start(runtime: Any, client: Any, opening: dict[str, Any], attempt: dict[str, Any]) -> Any:
    return await runtime.start(client, opening, attempt)


async def _gw_rollover(runtime: Any, client: Any, command: dict[str, Any], *, expires_at: int) -> Any:
    return await runtime.send_rollover(client, command, expires_at=expires_at)


async def _gw_stop(runtime: Any, client: Any, command: dict[str, Any], **scope: Any) -> Any:
    return await runtime.send_stop(client, command, **scope)


async def _gw_check(runtime: Any, client: Any, command: dict[str, Any], *, expires_at: Any, **scope: Any) -> Any:
    return await runtime.send_check(client, command, expires_at=expires_at, **scope)


async def _gw_acceptance(runtime: Any, client: Any, command: dict[str, Any], **kwargs: Any) -> Any:
    return await runtime.send_acceptance(client, command, **kwargs)


async def _gw_claim(runtime: Any, client: Any, command: dict[str, Any], **kwargs: Any) -> Any:
    return await runtime.send_claim(client, command, **kwargs)


async def _gw_screen_owner_notice(
    runtime: Any, client: Any, opening: dict[str, Any], notice: dict[str, Any], window: Any,
) -> Any:
    return await runtime.send_screen_owner_notice(client, opening, notice, window)


__all__ = [
    'CampaignFiles',
    '_CheckReadUnavailable',
    '_acceptance_response',
    '_assignment_release_unobserved',
    '_assignment_status',
    '_assignment_without_release',
    '_authority_revoked',
    '_check_attempt_response',
    '_check_new_plan',
    '_check_response',
    '_check_run',
    '_claim_response',
    '_command_handle',
    '_first_wait_unrecorded',
    '_freeze_recipients',
    '_future',
    '_goal_proof',
    '_goal_status',
    '_include_unobserved_tasks',
    '_local_stop_fences_check',
    '_observe',
    '_observe_check',
    '_observe_first_fixed_owner_check',
    '_opening',
    '_project_stop_admission',
    '_read_check',
    '_read_original',
    '_read_original_check',
    '_read_rollover_task_history',
    '_read_training_assignment_wait',
    '_readback_admitted',
    '_readback_check_response',
    '_readback_response',
    '_recipient_status',
    '_reconcile_live_acceptance',
    '_reconcile_live_claim',
    '_require_check_window',
    '_require_no_pending_rollover',
    '_require_original_plan',
    '_require_ready_check',
    '_reserve_campaign_command',
    '_reserve_owner_notice',
    '_run_original_reader',
    '_run_worker',
    '_snapshot',
    '_stop_snapshot',
    '_submit_campaign_update',
    '_submit_fixed_owner_check',
    '_task_evidence',
    '_task_observation_history',
    '_temporal',
    'asyncio',
    'claim_successor',
    'create',
    'manage_worker',
    'observe_check',
    'observe_fixed_owner_notice',
    'observe_screen_owner_notice',
    'original_check_evidence',
    'preview',
    'publish_fixed_check_acceptance',
    'receive_notice',
    'record_acceptance',
    'require_check_project',
    'rollover',
    'screen_owner_reap_digest',
    'status',
    'stop',
    'time',
    'verify_registration',
    'worker',
]

_bind_facade(sys.modules[__name__])
