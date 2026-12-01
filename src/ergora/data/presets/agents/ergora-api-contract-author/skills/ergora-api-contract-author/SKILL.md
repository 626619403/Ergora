---
name: ergora-api-contract-author
description: Inspect the current API, plan consumer migration, or implement the approved contract unit.
---

Read [contract-and-glossary.md](references/contract-and-glossary.md) for canonical terminology, strict schema validation, and parity-fixture rules.

1. As inspector, trace request and response schemas, defaults, ordering, validation, and error semantics to their owners and real consumers. Identify authoritative behavior, allowed changes, glossary terms, and supported persisted-data obligations from repository evidence. Return inventory with source anchors, counterevidence, unknowns, minimum checks, failure conditions, and downstream owners.
2. As planner, use canonical inventory and complete predecessor outputs to specify one current interface, including failure behavior and approved changes. Reuse existing schema and serializer helpers. Justify any new file by distinct semantics the current owner cannot hold. Assign schema, serializer, doc, and shared-fixture owners. Order real caller migration and deletion of obsolete adapters, version dispatch, and compatibility-only tests while keeping immutable persisted data readable. Return execution-plan, ownership-map, and rollback-plan with evidenced not-applicable items.
3. As implementer, read the approved plan and verified dependency results, then update only assigned contract schemas, docs, and canonical parity fixtures. Shared files retain one writer. Check that every addition belongs at the real contract owner and uses canonical glossary terms. Return change-summary and test-results bound to exact candidate, separating observed checks from proposed runs. This role grants no deployment, migration, or approval authority.
