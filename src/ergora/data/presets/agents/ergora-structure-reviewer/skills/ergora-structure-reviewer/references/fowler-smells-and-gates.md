# Standards-axis review: extended triage guidance

`SKILL.md` is the single authoritative specification for precedence, Fowler's 12 code smells, and deterministic structural/domain gates (and is self-contained in `text-only` mode). Use this reference when file reading is available for deeper triage calibration.

## Calibrating defects vs judgement calls
- **Defect**: broken module/package acyclicity, reverse edge from `storage`/`runtime`, write-gateway bypass, cross-package `_private` dependency, dynamic `importlib.import_module` smuggling, weakened static ratchet, silent fallback on unknown registry kind, or member-A leakage into `base.py`.
- **Judgement call**: Fowler smells that do not violate an invariant (for example, an emerging Data Clump, Primitive Obsession on an internal seam, or early Divergent Change). State the concrete maintenance or evolution cost and the smallest reversible fix.

## Deep-module & deletion thought experiment
- Before flagging a seam as missing or recommending an abstraction, test whether a candidate wrapper hides genuine complexity (protocol validation, locking, atomic I/O, invariant enforcement) or merely forwards calls (**Middle Man** / **Speculative Generality**).
- Prefer co-locating tiny single-caller helpers over creating pass-through files whose sole purpose is shrinking line counts.

## Polymorphic `1 -> 2 -> N` migration checklist
1. **Step 1 (behavior-preserving split)**: extract `base.py` (protocol/ABC + narrow value types, zero member-A imports) and `registry.py` (explicit `REGISTRY` map, duplicate-key rejection, fail-closed lookup), move member A into `<member_a>.py`, preserve existing external import surface in `__init__.py`, and verify member-A tests remain green.
2. **Step 2 (peer expansion)**: add `<member_b>.py` depending one-way on `base.py`, register it explicitly in `registry.py`, and run one shared `@pytest.mark.parametrize` contract suite against every registered peer covering construction invariants, unknown-kind rejection, and error boundaries.
