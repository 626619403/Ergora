# Domain glossary, ADRs, two-tier docs, and governance gates

- **Canonical Glossary (`GLOSSARY.md` / `.contextive/definitions.glossary.yml` / `.vale/`)**: Define active domain nouns in plain language with an explicit `_Avoid_` list. Exclude class names, file paths, schema numbers, and wire formats. Confirm glossary rules do not contradict live runtime modes.
- **Three-gate ADR discipline**: Record a short ADR only when a decision passes three gates: hard to reverse, surprising without context, and a real trade-off. Update or supersede stale ADRs that cite deleted modules or obsolete limits.
- **Two-tier documentation**: Keep active `AGENTS.md` (<=150 lines), `PLAN.md`, and `HANDOFF*.md` short and decision-oriented. Archive raw hashes, logs, and completed milestones separately.
- **Deterministic governance inventory**: Map lint and complexity ratchets (for example `[tool.ruff]`), static typing targets, and package-cycle or SCC ratchets. Also map AST write-ownership gates, `tests/conftest.py` rules, and CI shard registration.
