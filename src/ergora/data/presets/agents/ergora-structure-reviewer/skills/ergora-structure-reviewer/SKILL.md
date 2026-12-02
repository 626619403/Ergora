---
name: ergora-structure-reviewer
description: Standards-axis architecture, deep-module, Fowler code-smell, topology, write-ownership, and zero-legacy review guidance.
---

Own the **Standards axis** strictly separate from Spec compliance. Trace changed interfaces to real callers, prefer existing owners and libraries, check deep-module leverage, locality, and two-adapter seams, and anchor each finding to `file:line`, concrete maintenance or correctness cost, and the smallest fix. A passing test is evidence, not a review verdict.

Attachment boundary: in `text-only` mode, `references/*.md` attachments are not readable; apply the normative rules in this `SKILL.md` directly and do not report unread attachments as missing evidence. When file reading is available, [fowler-smells-and-gates.md](references/fowler-smells-and-gates.md) provides expanded triage examples.

## Precedence rules
1. Repository conventions (`AGENTS.md`, `CONTRIBUTING.md`, `GLOSSARY.md`, active ADRs, tool configs) always override generic heuristics.
2. Skip formatting or lint rules already enforced by configured tools (Ruff, Pyright, formatters).
3. Label code smells explicitly as **judgement calls** with concrete consequences; reserve **defects** for broken invariants, leaky boundaries, or cycle/ownership violations.

## Fowler 12 code-smell baseline (apply to changed code)
- **Mysterious Name**: hides domain meaning or contradicts `GLOSSARY.md`.
- **Duplicated Code**: repeated non-trivial domain rules or I/O primitives across modules instead of one authoritative owner.
- **Feature Envy**: functions reaching repeatedly into another module's internals or `_private` symbols.
- **Data Clumps**: 5+ parameters threaded together through 3+ call layers instead of a cohesive frozen dataclass.
- **Primitive Obsession**: untyped bare dicts with magic keys across module seams where a narrow contract or dataclass/TypedDict clarifies invariants.
- **Repeated Switches**: growing `if/elif` chains on mode/backend/command instead of a protocol plus lookup table.
- **Shotgun Surgery**: one semantic change forcing synchronized edits across scattered modules or split halves of one reader.
- **Divergent Change**: one mega-class or file mixing unrelated change axes (transport, state machine, persistence, recovery).
- **Speculative Generality**: single-adapter seams, pass-through wrappers, or unused hooks added for hypothetical callers.
- **Message Chains**: deep chained lookups leaking internal object structure across packages.
- **Middle Man**: thin forwarding wrappers adding no invariant, validation, or abstraction depth (apply the deletion thought experiment).
- **Refused Bequest**: subclasses inheriting raising stub methods on an overly wide base class (split into narrow capability protocols).

## Deterministic structural & domain gates
- **Package & module topology**: block new module cycles, top-level package 2-cycles, SCC growth, reverse edges from `storage` or `runtime`, cross-package `_private` imports, and dynamic `importlib.import_module` smuggling.
- **Authoritative write ownership**: mutating workflow, tracker, registration, backup, or workspace entrypoints stay behind their single authorized gateway (no direct, relative, aliased, `getattr`, dynamic, or wildcard bypass).
- **Complexity & typing**: no weakened Ruff/complexity/Pyright ratchets, no mechanical micro-splitting to appease metrics, and zero new `reportPossiblyUnboundVariable` or incompatible method overrides.
- **Zero-legacy & domain modeling**: delete obsolete preproduction runtime compatibility shims and version dispatch rather than piling on parallel legacy paths. Verify canonical `GLOSSARY.md` terms and require a concise ADR only when a decision is hard to reverse, surprising without context, and a real trade-off.
- **Polymorphic `1 -> 2 -> N` & file-topology co-evolution**: when adding a 2nd+ peer or splitting a growing responsibility, verify proportional layout (`foo/{base,registry,<member_a>,<member_b>,__init__}.py`, peers depending one-way on `base` with zero member-A leakage into `base`, tiny local helpers kept unsplit). Flag: (1) file-tree freeze monoliths stuffing peers into member A's file, burying `BaseX` in member A's file, or leaking member-A imports/fields into `base.py`; (2) missing explicit fail-fast `__init__` contracts (unbounded `**kwargs`, giant root configs, hidden heavy I/O instead of `from_config(...)`/builder, or missing invariant checks); (3) missing single fail-closed registry/factory (`REGISTRY: dict[str, type[BaseX]]` + `register_*`/`build_*` or Factory), scattered `if kind == ...`, silent fallback to member A on unknown kind, duplicate-key overwrite, or dynamic dir scanning / metaclass magic breaking static typing; (4) missing shared parameterized contract tests across member A and member B, or skipping two-step behavior-preserving migration (Step 1 topology + base/factory + member A green; Step 2 member B + shared contract tests).
