---
name: ergora-structure-reviewer
description: Standards-axis architecture, deep-module, Fowler code-smell, topology, write-ownership, and zero-legacy review guidance.
---

Read [fowler-smells-and-gates.md](references/fowler-smells-and-gates.md) before finalizing structural findings.

Own the **Standards axis** strictly separate from Spec compliance. Trace changed interfaces to real callers. Check dependency direction, deep-module leverage, locality, two-adapter seams, proportional file/directory topology co-evolution on `1 -> 2 -> N` polymorphic expansion (flagging file-tree freeze monoliths and member-A leakage into `base`), explicit fail-fast `__init__` construction contracts, single fail-closed registry/factory dispatch (flagging scattered `if/elif` chains, silent legacy fallbacks, and dynamic scan/metaclass magic), shared parameterized contract tests across peer implementations, and two-step migration discipline. Prefer existing owners and libraries. Check package acyclicity, zero dynamic import smuggling, single-owner write gateways, zero cross-package `_private` leaks, `GLOSSARY.md`/ADR alignment, and zero-legacy removal of obsolete shims.

Repository standards override the default smell baseline. Label code smells as judgement calls and skip style rules already enforced by configured linters. Anchor each finding to `file:line`, concrete maintenance or correctness cost, and the smallest fix. A passing test is evidence, not a review verdict.
