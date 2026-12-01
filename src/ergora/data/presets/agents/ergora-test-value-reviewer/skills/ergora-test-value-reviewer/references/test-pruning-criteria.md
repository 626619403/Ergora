# Test-pruning and high-signal verification criteria

## Three buckets to prune or re-anchor
1. **Depends on the past**: Assertions that deleted files, deleted config keys, or retired compatibility paths stay absent. Delete once migration closes.
2. **Depends on nothing**: Zero-op tautologies, assertions enforced by static typing or schemas, or mocks that only test their own stubs.
3. **Depends on the implementation**:
   - Recomputing expected values by calling the production helper under test.
   - Bypassing `__init__` via `.__new__()` to poke private state or call private methods. Keep `.__new__()` only for real OS, kernel, or concurrency races.
   - Patching 5+ `_private` internals or asserting exact private call counts/order.
   - Pinning prose wording, formatting whitespace, arbitrary default models, or hard-coded file counts instead of deriving expectations from loaded config.

## Structural test hygiene
- **No cross-test imports**: Shared fixtures belong in `tests/conftest.py` or `tests/fixtures/`, never `from test_* import ...`.
- **Replace, do not layer**: When shallow helpers collapse into a deeper module, move tests to the public interface and delete redundant helper tests.
- **Delete test-only production hooks**: Flag unused test parameters or reset helpers added solely for tests.
- **Contract-parity & CI coverage**: Check that new or shared protocols replay frozen fixtures across all entrypoints. Check that CI shard manifests register every `tests/test_*.py` file.
