---
name: ergora-task-acceptance
description: Bind Work Unit acceptance verdicts, named successors, explicit waits, and resource releases to the parent Task Contract across Ergora templates.
---

# Bind task acceptance and durable continuation

Use this Skill whenever you complete, review, or triage a Work Unit under an Ergora Task Contract.
The contract schema is `src/ergora/data/schemas/task-acceptance-contract-v1.json`.
The shared validator and replay adapter is `src/ergora/campaigns/task_acceptance.py`.

## Follow the four-step sequence

1. Read the frozen Task Contract and all original evidence receipts.
   Verify the parent task ID, contract revision, authority version, budget, deadline, and active STOP or pause state.
2. Execute or evaluate the assigned Work Unit within its granted scope.
   Do not reuse a summary when an original receipt or digest is available.
3. Write an exact scoped acceptance verdict.
   Record execution status, acceptance decision, continuation, and resource release as four separate facts.
4. Choose one closed continuation state for the parent task:
   - `accepted` when all required acceptance evidence and approvals satisfy the contract.
   - `closed_legitimately` when the contract permits closing the parent task on sufficient negative evidence.
   - `open_with_successors` when the parent task remains open and emits at least one named successor with an owner, scope, budget, and verifiable endpoint.
   - `open_waiting` when the parent task waits on an explicit owner, missing acceptance item, and unblock condition.

## Keep the two identities separate

- Bind each `evidence_ref` to its producer, role, parent task, Work Unit, attempt ID, receipt SHA-256, and scope.
- Bind each `successor_key` to the project, parent task ID, contract revision, and declared obligation ID.
- Keep Work Unit disposition (`accepted_work_unit` vs negative/inconclusive values) separate from parent task outcome (`accepted`).
- Attach multiple independent proofs to the same `successor_key` without creating duplicate successors.
- Reuse the same `command_id` for idempotent retries.
  Reject any conflicting payload under an existing `command_id` and keep the saved decision unchanged.

## Apply template acceptance rules

### Optimization

- Close an infeasible variant inside its narrow scope without closing an unresolved parent bottleneck.
- Keep single-card and multi-card measurements in separate scopes.
  Do not launch a long run or claim a root cause when short-window results remain inconclusive.
- Close a candidate legitimately with zero successors when matched evidence proves slowdown or regression under the contract.
- Emit a named, claimable decision successor when CPU preparation finishes before executor assignment.
  Keep historical `POPEN` records read-only during offline replay.

### CI fix

- Bind every CI provider receipt to its exact `head_sha`.
- Keep failed attempts and same-SHA retries in one task history.
- Refuse any green CI result from a different `head_sha`.

### Formal delivery

- Keep implementation, trusted verification, read-only review, human approval, and export separate.
- Never treat an implementer self-report or a read-only reviewer verdict as human approval.
- Bind human waits and human approvals to the exact `plan_sha256`, `candidate_sha`, authorized approver, and `decision_id`.
- Keep independent sibling tasks unblocked while one task waits for human approval.

### Fixed graph and research

- Complete a fixed graph without extra manual steps when all required Work Units pass.
- Preserve optional or advisory branch receipts without blocking normal completion.
- Allow a research task to close legitimately when the contract accepts a verified negative or insufficient-evidence result.

## Respect STOP, pause, revocation, and expiry

- Keep committed decisions and late factual evidence readable after `STOP`, pause, authority revocation, or deadline expiry.
- Set `launch_permitted` to `false` with an explicit block reason on every successor when any fence is active.
- Refuse new decisions submitted after authority revocation or by an unauthorized actor.
