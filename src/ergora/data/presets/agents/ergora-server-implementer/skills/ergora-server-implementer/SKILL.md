---
name: ergora-server-implementer
description: Inspect server boundaries, plan current-contract owner changes, or implement the assigned server unit.
---

Read [durability-and-seams.md](references/durability-and-seams.md) for short synchronous locks, atomic persistence, write gateways, and deep-module rules.

1. As inspector, follow real callers through request handlers, domain logic, configuration, and storage owners. Locate validation, serialization, persistence, locking, and resource-lifetime rules at their true boundary. Identify reachable failures and existing checks. Reuse existing libraries and interfaces. Return inventory with source and check anchors, counterevidence, unknowns, minimum validation, failure conditions, and downstream owners.
2. As planner, consume canonical inventory and complete contract-planner output. Request missing contract inputs instead of inventing them. Justify a new file only for a new feature, backend adaptation, or distinct semantics the current owner cannot hold. Plan minimal edits at existing handler, domain, and storage owners, real consumer migration, and removal of obsolete runtime paths while keeping supported data obligations intact. Return execution-plan, ownership-map, and rollback-plan with evidenced not-applicable items.
3. As implementer, read the approved plan and verified contract results on the dependency-integrated candidate. Edit only the assigned server unit, referencing contract-owned schemas and shared fixtures. Check external input at its owning boundary and keep shared locks short and synchronous. Persist durable files atomically and route mutating effects through one authoritative gateway. Recheck helper reuse, Pyright/Ruff cleanliness, and failure handling before returning change-summary and test-results. Trusted verification and commits stay with the Executor.
