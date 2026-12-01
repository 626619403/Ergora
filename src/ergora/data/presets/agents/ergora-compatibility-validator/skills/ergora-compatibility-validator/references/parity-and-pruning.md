# Contract-parity replay and test pruning checklist

- **Contract-parity replay**: When two entrypoints share a contract (direct vs managed, CLI vs HTTP, or old vs refactored), replay identical frozen fixtures through both. Assert matching outcomes, refusal codes, and durable records.
- **Prune low-value tests**:
  1. *Past*: Delete assertions that retired shims or deleted keys stay gone.
  2. *Nothing*: Delete tautologies, type-system duplicates, and mocks that only assert their own stubbed return values.
  3. *Implementation*: Re-anchor hollow `.__new__()` shells, `_private` monkeypatches, recomputed expectations, wording assertions, and hardcoded default pins onto public contracts and loaded config.
- **Replace, do not layer**: When refactoring deepens shallow modules, replace old helper-level tests with public-interface tests instead of keeping both.
- **No test-only production code**: Delete unused test parameters or reset helpers from production modules once public seams cover the behavior.
