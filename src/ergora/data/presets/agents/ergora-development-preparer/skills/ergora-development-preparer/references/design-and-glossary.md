# Deep-module planning, glossary, ADRs, and write ownership

- **Design It Twice**: Before finalizing `execution-plan`, compare two or three interface shapes by depth, locality, and seam placement. One adapter is a hypothetical seam. Two real adapters form a real seam.
- **Single-owner write gateways**: Map every mutating workflow, writeback, registration, or state write in `ownership-map` to one authoritative gateway. Note whether an AST write-ownership test guards it.
- **Glossary & ADRs**: Check `GLOSSARY.md` (and `.contextive/` / Vale vocabularies) so new public concepts use canonical nouns without implementation leaks. Plan a concise ADR (`docs/architecture/decisions/NNNN-*.md`) only when a choice passes all three gates: hard to reverse, surprising without context, and a real trade-off.
- **Static-gate baseline**: Record active Ruff/complexity ratchets, Pyright `basic`/`standard` targets, package-cycle ratchets, and CI shard registration files in inventory so work units never weaken machine gates.
- **Zero-legacy deletion order**: In preproduction repositories, schedule caller migration before removing obsolete runtime shims, version dispatch, and compatibility-only tests. Keep immutable persisted data readable.
