# ADR 0011: Finite Training Cycle Controller and Exclusive Flock Stop-Veto Boundary

English · [简体中文](../../zh-CN/architecture/decisions/0011-finite-training-cycle-controller-and-flock-veto.md) · [Documentation](../../README.md)

- **Status**: Accepted
- **Date**: 2026-12-01

## Context

Automated multi-trial training cycles must never exceed operator-approved wall-time, attempt, or hardware budgets, even when Temporal workers restart, processes race with operator STOP requests, or system wall clocks jump.

## Decision

1. **Birth-time finite admission and non-renewable budgets**:
   - Every Training Cycle binds an immutable admission contract at birth with monotonic + boot-ID clocks and finite attempt/wall/cleanup budgets (`training/execution_protocol.py`, `runtime/budget_clock.py`). New task IDs, retries, or handoffs never renew expired or exhausted budgets.
2. **Irreversible shared/exclusive `flock` stop-veto boundary (`CycleAdmission`)**:
   - Launching any trial acquires a shared `flock` and checks for durable `stop.json` before spawning; operator STOP acquires an exclusive `flock` and atomically persists `stop.json` before returning.
   - Once stopped, no racing trial submission can start new GPU work, while existing attempts retain their original identity for bounded cleanup and readback.
3. **Single source-hash manifest (`GATE_SOURCES`)**:
   - Training execution verification pins first-party control-plane source files in one literal `GATE_SOURCES` tuple (with `MEASUREMENT_SOURCES` derived directly from it) to prevent silent drift between gate checks and archived evidence.

## Consequences

- Stop and budget limits hold deterministically across crashes and concurrent launches without requiring distributed locks.
- Adding a new first-party module on the training control path requires registering it in `GATE_SOURCES`.
