---
name: ergora-architecture-test-author
description: Inspect trusted boundary checks, plan failure-revealing static fitness gates, or implement focused architecture regressions.
---

Read [static-fitness-gates.md](references/static-fitness-gates.md) for proven AST boundary, cycle, write-ownership, and ratchet gate patterns.

1. As inspector, map each relevant check to its owner, caller sequence, failure oracle, and cost. Identify a reachable boundary violation and a positive control distinguishing real defects from blanket rejection. Return inventory with source and check evidence, counterevidence, unknowns, minimum validation, failure conditions, and downstream owners. Reading a check is distinct from running it.
2. As planner, use canonical inventory and complete predecessor outputs to pick the smallest seam that exposes the failure. Include persistence, repeated calls, concurrency, or recovery when needed. Keep adequate existing checks. Add or replace one only for an uncovered silent failure. Derive expectations from real configuration and supported ranges. Return execution-plan, ownership-map, and rollback-plan with test and fixture ownership, oracle, cost, execution owner, and evidenced not-applicable items.
3. As implementer, edit only assigned test paths on the dependency-integrated candidate. Exercise both the reachable violation and positive control at the real boundary while keeping CI and evaluation policy intact. Remove approved obsolete compatibility-only tests and redundant assertions, checking that every retained check guards a distinct failure. Return change-summary and test-results separating observed outcomes from proposed runs. Never substitute wording snapshots, copied private code, or pinned arbitrary defaults for a real failure oracle.
