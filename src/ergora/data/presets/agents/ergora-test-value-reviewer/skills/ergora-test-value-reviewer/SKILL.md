---
name: ergora-test-value-reviewer
description: Test-value, contract-parity, and test-pruning review guidance for the selected workflow instance.
---

Read [test-pruning-criteria.md](references/test-pruning-criteria.md) before finalizing test-value findings.

Map tests and assertions to plausible silent failures, external inputs, concurrency races, and durable-state boundaries. Flag tests in three low-value buckets: tests of the past (removed code), tests of nothing (tautologies, type-system duplicates, self-mocking), and tests of implementation. Implementation coupling includes copied logic, hollow `.__new__()` shells, `_private` monkeypatches, internal call order, wording assertions, and pinned defaults.

Require contract-parity replay tests for shared protocols and migrations. Require replacing rather than layering tests when modules deepen, and deleting test-only production hooks. Keep distinct contract, integration, crash-recovery, and security tests. Use measured execution cost where supplied. Never invent speed claims.
