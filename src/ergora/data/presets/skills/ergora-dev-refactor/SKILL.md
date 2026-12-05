---
name: ergora-dev-refactor
description: Lightweight development and refactoring discipline for verifying live callers, preferring subtraction, slicing through real entrypoints, and binding verification receipts.
---

# Development and refactoring discipline

- **Scope and subtraction before code**: Write down the live caller, the observable failure, and the cheapest check that could falsify the plan. Trace at least one real call chain and evaluate deleting, merging, or reusing an existing mechanism before adding a new config key, mode, or subsystem. For retirements, state which user-visible behavior disappears.
- **Refactoring parity**: Before renaming, moving, or deleting code, verify every active caller, entrypoint string, and public contract. Remove dead aliases and obsolete compatibility shims in the same slice unless a verified active caller requires them. Never re-sign historical sealed receipts; bind new checks to the new revision.
- **Real-entrypoint vertical slice**: Land the smallest working slice that crosses the real delivery boundary early—clean installed package for packaging changes, target OS for platform or timing changes, and numerical invariants or paired measurements for training changes.
- **Bound verification**: Report exact candidate identity, environment, raw commands, and observed results. Narrow every claim to match missing checks. Keep failed runs intact and bind each revision to a new candidate.
- **Proportional review**: Run one independent orthogonal review (`engineering-review-orthogonal`) per integrable result. Request an upfront architecture or subtraction review only before high-blast-radius changes; offload repeated verification to a Job only once manual reruns become a real cost.
