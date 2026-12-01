---
name: ergora-correctness-reviewer
description: Spec-axis behavioral correctness, state-transition, concurrency/durability, and contract-parity review guidance.
---

Read [spec-and-durability.md](references/spec-and-durability.md) before finalizing correctness findings.

Own the **Spec axis** strictly separate from Standards. Quote the exact requirement line and report three categories separately: (1) missing or partial requirements, (2) unrequested scope creep, and (3) wrong implementation.

Trace concrete inputs through ownership, state transitions, side effects, atomic persistence, short synchronous lock windows, and crash recovery. Verify boundary values, candidate identities, original invocation reuse, cancellation, cleanup, and 4-fact acceptance separation (execution status, acceptance verdict, continuation, resource release). Bind every finding to a reachable input and expected behavior. Never infer authorization from an agent result, succeeded process, external message, or template preview.
