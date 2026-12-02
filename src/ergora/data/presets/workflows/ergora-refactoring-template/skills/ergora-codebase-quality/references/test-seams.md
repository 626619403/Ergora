# Test seams, contract-parity replay, and test pruning

Start from observable behavior or a reported symptom. Identify the calls and state transitions needed to expose it: concurrent callers, repeated execution, partial failure, restart, cancellation, or recovery may matter. Choose the smallest public interface that contains that sequence. A passing isolated helper test does not guard a failure that occurs only across the full caller or recovery path.

## Contract-parity replay and public seams

Use existing shared fixtures from `tests/conftest.py` instead of cross-importing `test_*` modules. Substitute only dependencies irrelevant to the defect while keeping the calls, state transitions, and failures that make the defect observable. Test real adapters separately when their external protocol is itself the risk. State which checks are local, simulated, or backed by a live runtime.

For migrations, protocol changes, or dual execution paths, add contract-parity replay tests. Replay frozen canonical inputs through both interfaces and assert identical outcomes, refusals, and persisted artifacts. For polymorphic `1 -> 2 -> N` expansions, add a parameterized shared contract suite against the narrow base/protocol exercised across both existing member A and new member B, verifying fail-fast `__init__` invariants and fail-closed rejection of unknown or duplicate registry keys. For bug fixes, check that the reproducer fails before the fix and passes after.

## Prune tests that guard no behavior

After refactoring or deepening modules, audit touched tests and delete or re-anchor tests that fall into three low-value buckets:

1. **Depends on the past**: Tests that only assert deleted code paths, deleted config keys, or obsolete shims remain absent.
2. **Depends on nothing**: Tautologies, tests of language or type-system guarantees, or mocks that assert only what the test stubbed itself to return.
3. **Depends on the implementation**: Tests that recompute expected outputs with production helpers, use `.__new__()` to poke private state, or monkeypatch `_private` helpers. Also prune tests pinning call order, prose wording, or arbitrary defaults instead of loaded config.

When deepening shallow modules, replace old unit tests with tests at the new deeper interface instead of layering duplicate tests on top. Delete test-only production hooks (such as `_reset_for_tests` or unused test parameters) whenever tests can use public seams. Keep distinct contract, concurrency, crash-recovery, and security boundary tests intact.
