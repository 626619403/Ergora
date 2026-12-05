# ADR 0010: Durable Campaign Orchestration, Readback Recovery, and Task Acceptance Contracts

English · [简体中文](../../zh-CN/architecture/decisions/0010-durable-campaign-orchestration-and-task-acceptance.md) · [Documentation](../../README.md)

- **Status**: Accepted
- **Date**: 2026-12-01

The package paths and write gateways below describe the implementation on the decision date. For current STOP, successor, acceptance and release ownership, see the [graph guide](../../improvement/campaigns.md).

## Context

Multi-round optimization Campaigns span long-running external Jobs, worker restarts, and concurrent specialist follow-ups. Early record-only tracking lacked durable concurrency control for accepting work units, claiming named successors, and verifying owner-issued resource releases without head-of-line blocking or duplicate launches.

## Decision

1. **Single authoritative write gateway (`campaigns/application.py` → `campaigns/workflow.py`)**:
   - All mutating Campaign operations (`start`, `send_check`, `send_stop`, `send_rollover`, `send_screen_owner_notice`, `send_acceptance`, `send_claim`) route exclusively through `campaigns/application.py` (enforced by `_AUTHORITATIVE_WRITE_GATES`).
   - Shared file locks (`files.lock`) are strictly synchronous local reservation critical sections (zero `await` or network RPCs inside the lock); concurrency conflict resolution happens deterministically inside Temporal Workflow Updates.
2. **Four-fact task acceptance and successor claim separation (`task-acceptance-contract.json`)**:
   - Execution status, acceptance decision, successor continuation, and owner-verified resource release are separate facts.
   - Canonical evidence identity (`evidence_ref_id`), successor dedup keys (`successor_dedup_key`), conflict refusal (`require_same_successor`, including `verifiable_endpoint` and `required_resource_releases`), and terminal outcome sets live in one single owner (`campaigns/records.py`) reused by both the Temporal workflow and offline replay (`campaigns/task_acceptance.py`).
   - Self-reported resource releases never unlock conflicting work; only owner-verified release receipts do. Under STOP, pause, revocation, or expiry, committed verdicts and `claimed` successor records remain readable while new launches are blocked.
3. **History cold recovery and Continue-As-New rollover**:
   - Lost acknowledgements reconcile by reading original Temporal History (`read_acceptance_history`) rather than blind resubmission, preserving exact lineage across worker restarts and rollovers.

## Consequences

- Concurrent acceptance and claim requests execute with zero shared-lock head-of-line blocking and deterministic Temporal replay parity.
- Direct offline contract replay and managed Temporal execution share identical invariants without dual-implementation drift.
