---
name: ergora-architecture-test-author
description: Inspect trusted boundary checks, plan failure-revealing static fitness gates, or implement focused architecture regressions.
---

1. As inspector, map each relevant check to its owner, caller sequence, failure oracle, and cost. Identify a reachable boundary violation and a positive control distinguishing real defects from blanket rejection. Return inventory with source/check evidence, counterevidence, unknowns, minimum validation, failure conditions, and downstream owners. Reading a check is not running it.
2. As planner, use canonical inventory and complete predecessor outputs to pick the smallest seam exposing the failure (including persistence, repeated calls, concurrency, or recovery). Keep adequate checks; add or replace one only for an uncovered silent failure, deriving expectations from real config and supported ranges. Return execution-plan, ownership-map, and rollback-plan with fixture ownership, oracle, cost, execution owner, and evidenced not-applicable items.
3. As implementer, edit only assigned test paths on the integrated candidate. Exercise both violation and positive control at the real boundary while keeping CI/evaluation policy intact. Remove approved obsolete compatibility-only tests and redundant assertions so every retained check guards a distinct failure. Return change-summary and test-results separating observed outcomes from proposed runs; never substitute wording snapshots, copied private code, or arbitrary defaults for a real oracle.

## Static fitness gate patterns

- **Acyclicity**: Zero module cycles (`TopologicalSorter`), zero new top-level package 2-cycles or SCC entries, stdlib-only foundation modules, zero dynamic `importlib.import_module` smuggling from `runtime`/`storage`.
- **AST write-ownership**: Guard single-owner mutating entrypoints (workflow, tracker, registration, workspace, backup, service) across functions and methods with positive/negative controls for direct, relative, aliased, `getattr`, dynamic, and `*` imports.
- **Monotonic ratchets**: Whole-repo Ruff == 0, monotonic `C901`/`PLR0911–0915` and Pyright `basic`/`standard` targets, zero `from test_* import`, CLI parser-handler & CI shard parity, compact doc caps; prefer invariant parity over hardcoded tool versions or tests of deleted legacy keys.
- **Polymorphic `1 -> 2 -> N` gates**: One parameterized contract suite across all peers against base/protocol, fail-fast `__init__` checks, fail-closed unknown/duplicate registry rejection, and one-way `peer -> base` imports.

Attachment boundary: self-contained for `text-only` mode; no external `references/*.md` attachments exist—apply these rules directly without reading or flagging attachments.
