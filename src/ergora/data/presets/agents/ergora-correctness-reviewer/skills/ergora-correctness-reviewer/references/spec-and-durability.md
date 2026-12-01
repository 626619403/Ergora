# Spec-axis correctness, durability, and parity checklist

## Spec-axis structure (never merge with Standards)
Quote the exact requirement or acceptance criterion from the task, plan, or contract, then separate:
1. **Missing or partial requirement**: Promised behavior, edge case, or refusal path absent or incomplete.
2. **Scope creep**: Unrequested behavior, new config knobs, or unrelated refactors outside approved scope.
3. **Wrong implementation**: Behavior contradicts the quoted requirement under a reachable input or state sequence.

## Core behavioral invariants to trace
- **Contract-parity across entrypoints**: When direct and managed paths share one contract, check identity hashing, dedup keys, and conflict refusal (`verifiable_endpoint`, resource dependencies). Check that STOP, revocation, and expiry match identically.
- **Four-fact separation**: Never conflate execution status, acceptance decision, successor continuation, and owner-verified resource release. Keep committed verdicts and `claimed` records readable under STOP, pause, revocation, or expiry while blocking new launches.
- **Short synchronous locks & crash durability**: Flag shared locks held across `await`, RPCs, or subprocesses. Flag non-atomic durable writes (missing temp+`fsync`+atomic link/replace+parent dir `fsync`). Flag swallowed broad exceptions (`except Exception: pass`) that leave records stuck in an intermediate state. Flag `reportPossiblyUnboundVariable` paths that can raise `UnboundLocalError`.
- **Idempotency & reconciliation**: Check that same-command retries are idempotent, conflicting payloads fail cleanly, and unknown remote outcomes reconcile by original ID rather than resubmitting.
