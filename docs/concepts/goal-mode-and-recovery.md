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
  Run -->|"Success"| Inspect["Read Original Receipt (inspect-run / archive)"]
  Run -->|"Timeout / Interrupt / Failure"| Recover["Reconcile by Original ID or intent_sha256"]
```

## Honest scope of Goal Mode (`v0.1.0` vs `ERG-GOAL-01`)

Goal Mode extends the same two-step lock contract to top-level goal supervision. Understand what is live now versus what awaits backend delivery:

- **Available now in `ergora tui` and the Obsidian Web Console**:
  - `ergora tui` `/goal <objective>` and `/goal confirm` manage a **local session** draft and lock contract (`scope: local_session`, `enforcement: local_session_only`) with an `/exit` guard while locked.
  - The Web Console Goal Mode HUD probes `/api/goals` strictly within the active `(project, control_home, selection_generation)` scope and degrades honestly to a read-only status (`Goal Mode · unmounted`) when `/api/goals` returns `404`.
- **Planned backend delivery (`ERG-GOAL-01`)**:
  - Template `goal_policy` contracts and backend Supervisor `goal_mode` enforcement through `/api/goals` will bind backend execution, independent verification gates, and no-progress circuit breakers.
  - Neither the TUI nor the browser ever fabricates backend Goal Mode execution state.

## Original-identity recovery

When a run times out, crashes, or returns an uncertain external status, Ergora preserves the original task ID, run ID, `intent_sha256`, and saved `runs/` files in `$ERGORA_HOME`.

- **Leaf runs**: Run `ergora composition inspect-run PROJECT RUN_ID` offline. Even when `run.status` is `failed`, `inspect-run` returns exit `0` so you can read `input.available`, `prompt.available`, and `result.available`.
- **Formal tasks and training runs**: Reconcile external status and recover using the original recorded ID or `intent_sha256` instead of starting a duplicate run.
- **Unsuccessful training experiments**: Inspect the retained local archive through the read-only archive reader before changing code or budgets.

## Offline stack backups

Stop all writers first. Back up `$ERGORA_HOME` with `ergora state backup "$BACKUP/control" --offline` and inspect the backup with `ergora state verify-backup "$BACKUP/control"`. For full task recovery, archive external `STATE`, the Temporal database, and business Git repositories during the same offline window.

## Next reading

- [Submit and observe the original run](../development/run-and-recover.md)
- [Submit, execute and recover a training experiment](../training/execution.md)
- [Authorize and supervise a finite training controller](../training/controllers.md)
- [Back up and restore the local task stack](../operations/backup-recovery.md)
