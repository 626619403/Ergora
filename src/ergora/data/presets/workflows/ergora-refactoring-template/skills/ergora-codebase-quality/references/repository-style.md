# Repository conventions, deterministic gates, and domain modeling

Resolve rules by path: repository guidance, contribution policy, `GLOSSARY.md`, active ADRs, tool configs, and neighboring maintained code. Identify the actual formatter, linter, type checker, and project commands from their configuration. Record conflicting or missing evidence instead of importing rules from another framework.

## Deterministic static gates first

Let configured machine gates enforce formatting, lint, complexity, types, and import topology. Reserve review findings for semantics, domain boundaries, misleading names, or duplication that tools do not catch. When a repository enforces structural fitness gates, check and preserve every applicable ratchet without weakening limits:

- **Lint and complexity ratchets**: Static lint and complexity caps (for example Ruff deep rules plus `C901`, `PLR0911`, `PLR0912`, `PLR0913`, and `PLR0915`) must stay clean or tighten monotonically. Simplify genuine duplication and branching rather than splitting code mechanically into single-use wrappers.
- **Static typing**: Keep declared type-check targets (for example Pyright `basic` and `standard` across supported environments) at zero errors, especially `reportPossiblyUnboundVariable` and method-override mismatches.
- **Topology and acyclicity**: Prevent module cycles, top-level package cycles (2-cycles and 3+-package SCCs), reverse imports from foundation layers, dynamic `importlib.import_module` boundary smuggling, and cross-package `_private` symbol imports.
- **Authoritative write-ownership gates**: Guard single-owner write entrypoints with AST boundary tests covering direct imports, relative imports, aliases, `getattr`, dynamic imports, and wildcard imports.
- **Parity and registration gates**: Keep CLI parser tables aligned with handlers, keep `tests/conftest.py` free of cross-test `from test_* import` edges, and register every test file in CI shard configs.

## Domain glossary and sparing ADRs

Keep `GLOSSARY.md` (and `.contextive/` or Vale glossaries) implementation-free. Define canonical domain nouns and an avoid list without leaking class names, filenames, or wire formats. Align new symbols and docs with the glossary.

Write an ADR (`docs/architecture/decisions/NNNN-*.md`) only when a decision passes three gates: hard to reverse, surprising without context, and a real trade-off. Skip ADRs when any gate is absent. Keep active plans and handoffs compact (two-tier docs: short human decision summary linked to archived raw evidence).

## Unambiguous prose and Chinese clarity pass

Write instructions, findings, and status reports in short, direct, unambiguous sentences. Avoid synonym rotation, vague hedging, and semicolon-chained paragraphs. For a Chinese technical or review report, draft the facts in plain English first. Filter for unambiguous structure and terms, then render direct natural Chinese.
