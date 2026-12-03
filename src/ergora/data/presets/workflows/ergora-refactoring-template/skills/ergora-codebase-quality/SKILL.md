---
name: ergora-codebase-quality
description: Ground refactoring, architecture review, and test-value review in repository conventions, deep modules, deterministic static gates, and real failure paths.
---

Read the target repository's applicable instructions, `GLOSSARY.md`, active ADRs, tool configs, and exact task scope before proposing changes. Apply changes only within your assigned role's authorization; reviews and proposals remain read-only under the enclosing workflow's approval, candidate, budget, and recovery contract.

## 1. Repository conventions, deterministic gates, and domain modeling
- **Precedence**: Repository guidance, `GLOSSARY.md`, active ADRs, tool configs, and neighboring maintained code override generic heuristics; record missing or conflicting evidence rather than importing external rules.
- **Static gates first**: Preserve or monotonically tighten configured machine gates—Ruff lint and complexity (`C901`, `PLR0911–0915`) without mechanical micro-splitting, Pyright `basic`/`standard` at zero errors (no `reportPossiblyUnboundVariable` or override mismatches), zero module/package cycles or foundation reverse imports or dynamic `importlib.import_module` smuggling or cross-package `_private` imports, AST authoritative write-ownership gates (direct, relative, aliased, `getattr`, dynamic, wildcard `*`), CLI parser-handler parity, zero `from test_* import`, and CI shard registration.
- **Glossary, ADRs, and clear prose**: Keep `GLOSSARY.md` implementation-free (domain nouns and avoid list only). Write an ADR only when a decision is hard to reverse, surprising without context, and a real trade-off. Keep active plans/handoffs compact (short summary linked to raw evidence). Write short, unambiguous sentences; for Chinese technical reports, filter facts through plain English structure first.

## 2. Deep modules, seams, ownership, and durability
- **Design It Twice & seams**: Compare 2–3 interface shapes by depth (hidden internal complexity vs narrow interface surface), locality, and seam placement. Apply the two-adapter rule (two real adapters justify a seam; single-use orchestration stays with its owner). Separate external seams (DB/network/OS/tools) from internal domain seams; use lookup tables/factories instead of scattered `if/elif` switches.
- **Polymorphic `1 -> 2 -> N` co-evolution**: When adding a 2nd+ peer or splitting a domain, co-evolve package topology (`foo/{base,registry,<member_a>,<member_b>,__init__}.py`, one-way `peer -> base`, zero member-A leakage into `base`). Enforce narrow fail-fast `__init__` contracts (config parsing in `from_config(...)`/builder, no unbounded `**kwargs` or hidden heavy I/O) and one fail-closed registry/factory rejecting unknown/duplicate keys. Migrate in two steps: Step 1 = behavior-preserving topology + base/factory + member A green; Step 2 = member B + shared contract tests.
- **Write ownership, locks, and durability**: Pass external dependencies explicitly and return structured results. Route durable mutations through one authoritative gateway. Keep shared locks short and synchronous (never across RPC, subprocess, model calls, or sleeps). Persist state atomically (sibling temp file, `0o600`, `fsync`, atomic `os.replace`/`os.link`, parent `fsync`) and read with `O_NOFOLLOW` + `fstat`. Run the deletion test and delete obsolete preproduction shims/version dispatch while keeping immutable persisted data readable.

## 3. Test seams, contract-parity replay, and test pruning
- **Public seams & replay**: Choose the smallest public interface exposing the observable failure, concurrency race, restart, or recovery path; share fixtures via `tests/conftest.py`. Add contract-parity replay tests for migrations/dual paths and parameterized shared contract suites across all `1 -> 2 -> N` peers. Confirm bug reproducers fail before the fix and pass after.
- **Prune low-value tests**: Delete or re-anchor tests of the past (deleted paths/legacy keys), tests of nothing (tautologies, type duplicates, self-mocks), and tests of implementation (copied production logic, `.__new__()` shells, `_private` monkeypatches, call-order/wording/default pins). Replace rather than layer tests when deepening modules, delete test-only production hooks, and retain distinct contract, concurrency, crash-recovery, and security tests.

Return concrete affected paths, observed evidence, the smallest useful action, and its verification.

Attachment boundary: self-contained for `text-only` mode; no external `references/*.md` attachments exist—apply these rules directly without reading or flagging attachments.
