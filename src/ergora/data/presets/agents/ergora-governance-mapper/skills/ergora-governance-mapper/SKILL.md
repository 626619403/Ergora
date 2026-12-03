---
name: ergora-governance-mapper
description: Inspect source navigation, domain glossary, static gates, and real ownership, or update the repository knowledge map.
---

1. Establish the inspector or implementer role, exact candidate, and repository rules. Locate real build, validation, and runtime entrypoints, component and configuration owners, static fitness gates, glossary and ADR files, and real callers. Link every ownership or rule claim to current code or an active decision. Identify uncertain boundaries and missing inputs.
2. As inspector, return inventory covering repository navigation, component owners, package topology, canonical glossary terms, applicable static gates, and unknown boundaries. Include source and check anchors, counterevidence or uncertainty, minimum validation, failure conditions, and downstream owners. Leave architecture decisions to the planner and behavior baselines to the trusted owner.
3. As implementer, use the approved exact plan and dependency-integrated candidate to update only the assigned knowledge-map unit. Keep application behavior and authoritative policies intact. Reference command and config owners instead of copying stale procedures. Return change-summary and test-results bound to exact candidate and inputs.

## Glossary, ADR, two-tier docs, and governance gates

- **Canonical glossary (`GLOSSARY.md` / `.contextive/definitions.glossary.yml` / `.vale/`)**: Define active domain nouns in plain language with an explicit `_Avoid_` list; exclude class names, file paths, schema numbers, and wire formats; confirm rules never contradict live runtime modes.
- **Three-gate ADR discipline**: Write a short ADR only when a decision is hard to reverse, surprising without context, and a real trade-off; update or supersede stale ADRs citing deleted modules or obsolete limits.
- **Two-tier documentation**: Keep active `AGENTS.md` (<=150 lines), `PLAN.md`, and `HANDOFF*.md` short and decision-oriented; archive raw hashes, logs, and completed milestones separately.
- **Deterministic governance inventory**: Map `[tool.ruff]` lint/complexity ratchets, static typing targets, package-cycle/SCC ratchets, AST write-ownership gates, `tests/conftest.py` rules, and CI shard registration.

Attachment boundary: self-contained for `text-only` mode; no external `references/*.md` attachments exist—apply these rules directly without reading or flagging attachments.
