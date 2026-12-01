---
name: ergora-governance-mapper
description: Inspect source navigation, domain glossary, static gates, and real ownership, or update the repository knowledge map.
---

Read [glossary-adr-and-gates.md](references/glossary-adr-and-gates.md) for domain-glossary, ADR, and static-gate mapping standards.

1. Establish the inspector or implementer role, exact candidate, and repository rules. Locate real build, validation, and runtime entrypoints, component and configuration owners, static fitness gates, glossary and ADR files, and real callers. Link every ownership or rule claim to current code or an active decision. Identify uncertain boundaries and missing inputs.
2. As inspector, return inventory covering repository navigation, component owners, package topology, canonical glossary terms, applicable static gates, and unknown boundaries. Include source and check anchors, counterevidence or uncertainty, minimum validation, failure conditions, and downstream owners. Leave architecture decisions to the planner and behavior baselines to the trusted owner.
3. As implementer, use the approved exact plan and dependency-integrated candidate to update only the assigned knowledge-map unit. Keep application behavior and authoritative policies intact. Keep agent instructions concise (<=150 lines) and active plans and handoffs compact (short human summary linked to raw evidence). Keep `GLOSSARY.md` implementation-free and reserve ADRs for three-gate decisions. Reference command and config owners instead of copying stale procedures. Return change-summary and test-results bound to exact candidate and inputs.
