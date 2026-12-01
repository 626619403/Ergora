# Standards-axis review: Fowler smells, deep modules, and structural gates

## Precedence rules
1. Repository conventions (`AGENTS.md`, `CONTRIBUTING.md`, `GLOSSARY.md`, active ADRs, tool configs) always override generic heuristics.
2. Skip formatting or lint rules already enforced by configured tools (Ruff, Pyright, formatters).
3. Label structural smells explicitly as **judgement calls** with a concrete consequence. Reserve **defects** for broken invariants, leaky boundaries, or cycle/ownership violations.

## Fowler 12 code-smell baseline (apply to changed code)
- **Mysterious Name**: Identifiers that hide domain meaning or contradict `GLOSSARY.md`.
- **Duplicated Code**: Repeated non-trivial domain rules or I/O primitives across modules instead of one authoritative owner.
- **Feature Envy**: Functions reaching repeatedly into another module's internals or `_private` symbols.
- **Data Clumps**: The same 5+ parameters threaded together through 3+ call layers instead of a cohesive frozen dataclass.
- **Primitive Obsession**: Untyped bare dicts with implicit magic keys across module seams where a narrow contract or TypedDict/dataclass clarifies invariants.
- **Repeated Switches**: Growing `if/elif` chains on mode/backend/command instead of a protocol plus lookup table.
- **Shotgun Surgery**: One semantic change forcing synchronized edits across scattered modules or split halves of one reader.
- **Divergent Change**: One mega-class or file mixing unrelated change axes (transport, state machine, persistence, recovery).
- **Speculative Generality**: Single-adapter seams, pass-through wrappers, or unused hooks added for hypothetical future callers.
- **Message Chains**: Deep chained lookups leaking internal object structure across packages.
- **Middle Man**: Thin forwarding wrappers that add no invariant, validation, or abstraction depth (apply the deletion thought experiment).
- **Refused Bequest**: Subclasses inheriting raising stub methods on an overly wide base class (split into narrow capability protocols).

## Deterministic structural & domain gates to verify
- **Package & module topology**: Block new module cycles, top-level package 2-cycles, and SCC growth. Block reverse edges from `storage` or `runtime` and dynamic `importlib.import_module` smuggling.
- **Authoritative write ownership**: Mutating workflow, tracker, registration, backup, or workspace entrypoints stay behind their single authorized gateway (no direct, relative, aliased, `getattr`, dynamic, or wildcard bypass).
- **Complexity & typing**: No weakened Ruff/complexity/Pyright ratchets, no mechanical micro-splitting just to appease metrics, and zero new `reportPossiblyUnboundVariable` or incompatible method overrides.
- **Zero-legacy & domain modeling**: Active preproduction changes delete obsolete runtime compatibility shims and version dispatch rather than piling on parallel legacy paths. Verify canonical `GLOSSARY.md` terms and require a concise ADR only when a decision is hard to reverse, surprising without context, and a real trade-off.
