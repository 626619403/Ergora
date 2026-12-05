# Goal Mode and Recovery

English · [简体中文](../zh-CN/concepts/goal-mode-and-recovery.md) · [Documentation](../README.md)

Long-running multi-agent tasks need two safeguards: explicit confirmation before locking a goal, and deterministic recovery when a process or network link fails.

## Two-step lock contracts

Across Ergora, state-changing actions follow one pattern: **preview first, confirm by exact digest second**.

- Static manifests lock on `--preview-sha256`.
- Leaf admission and runs lock on `--input-digest`.
- Formal development plans lock on exact plan SHA before implementation starts.
- Training baselines, runners, and experiments lock on `baseline_sha256`, `runner_sha256`, and `manifest_sha256`.

```mermaid
flowchart LR
  Preview["1. Preview (compute exact SHA-256)"] --> Confirm["2. Explicit Confirm (pass exact digest)"]
  Confirm --> Run["3. Execute under Original ID + Budget"]
  Run -->|"Success"| Inspect["Read Original Receipt (run graph leaf / archive)"]
  Run -->|"Timeout / Interrupt / Failure"| Recover["Reconcile by Original ID or intent_sha256"]
```

## Honest scope of Goal Mode

Goal Mode extends the same two-step lock contract to top-level goal supervision. Separate the live Campaign `fixed-check` contract from TUI session locks and remaining backend work:

- **Campaign `fixed-check` Goal Mode and the Obsidian Web Console**:
  - Operators create, lock, observe, and accept one `fixed-check` goal through `campaign preview`, `campaign create --confirm`, `campaign observe-check --confirm`, `campaign record-acceptance --confirm`, and `campaign status --online`. See [Campaign goals](https://github.com/inferiorMouse/Ergora/blob/24188dbd/docs/improvement/campaigns.md#record-a-goal-with-a-fixed-check).
  - In the Web Console Goal drawer, enter the original Campaign ID to read `GET /api/projects/{project_id}/campaigns/{campaign_id}/goal?online=true`. The backend returns the saved goal and the visible original run and Workflow status (`status`, `parent_task_id`, `task_id`, `receipt_sha256`, `state_source`).
- **TUI local session scope and remaining backend work**:
  - `ergora ui terminal` `/goal <objective>` and `/goal confirm` keep a **local session** draft and lock contract (`scope: local_session`, `enforcement: local_session_only`) with an `/exit` guard while locked.
  - Broader template goal propagation and an external authenticated acceptance publisher remain tracked in [Active Plan](../PLAN.md). Neither the TUI nor the browser fabricates backend Goal Mode state.

## Original-identity recovery

When a run times out, crashes, or returns an uncertain external status, Ergora preserves the original task ID, run ID, `intent_sha256`, and saved `runs/` files in `$ERGORA_HOME`.

- **Leaf runs**: Run `ergora run graph leaf PROJECT RUN_ID` offline. Even when `run.status` is `failed`, `run graph leaf` returns exit `0` so you can read `input.available`, `prompt.available`, and `result.available`.
- **Development Tasks and training runs**: Reconcile external status and recover using the original recorded ID or `intent_sha256` instead of starting a duplicate run.
- **Unsuccessful training experiments**: Inspect the retained local archive through the read-only archive reader before changing code or budgets.

## Offline stack backups

Stop all writers first. Back up `$ERGORA_HOME` with `ergora ops state backup "$BACKUP/control" --offline` and inspect the backup with `ergora ops state verify-backup "$BACKUP/control"`. For full task recovery, archive external `STATE`, the Temporal database, and business Git repositories during the same offline window.

## Next reading

- [Submit and observe the original run](../development/run-and-recover.md)
- [Submit, execute and recover a training experiment](../training/execution.md)
- [Authorize and supervise a finite training controller](../training/controllers.md)
- [Back up and restore the local task stack](../operations/backup-recovery.md)
