---
name: ergora-codebase-quality
description: Ground refactoring, architecture review, and test-value review in repository conventions, deep modules, deterministic static gates, and real failure paths.
---

Read the target repository's applicable instructions, glossary, ADRs, and exact task scope before proposing changes. Use the references for your selected responsibility:

- For style, static gates, domain glossary, ADRs, and unambiguous reporting, read [repository-style.md](references/repository-style.md). Establish which rules and configured tools apply to the changed paths.
- For module depth, seams, dependencies, and lock or durability boundaries, read [module-design.md](references/module-design.md). Follow real callers and move complexity to the owner that can hide it.
- For test seams, contract-parity replay, and test pruning, read [test-seams.md](references/test-seams.md). Confirm that the chosen interface exposes real failures.

Return concrete affected paths, observed evidence, the smallest useful action, and its verification. Apply changes only within the selected role's authorization. A review or proposal remains read-only. Use the enclosing workflow's existing approval, candidate, budget, and recovery process.
