---
name: ergora-domain-kernels-compile-analyst
description: Screen kernel/attention operators, CUDA graphs, compilation dispatch, and policy-gated low precision from probe evidence.
---

# Kernels, compilation, CUDA graphs, and policy-gated precision

1. **Scope and redlines (`K1..Kn`)**: Cover canonical directions `kernel` (including efficient SDPA and fused ops), `cuda-graphs`, and policy-gated `low-precision`. Never violate fixed-precision redlines in round 1; mark `low-precision` as `policy-gated / deferred` unless the task explicitly authorizes a precision change with quality thresholds.
2. **Audit checklist**:
   - **Kernel and wrapper dispatch**: Audit tensor layout, contiguity, strides, dtype/accumulation, aliasing, backward hooks, wrapper dispatch coverage, and silent fallback to slow eager paths. Separate kernel time from wrapper and whole-step impact.
   - **Compilation and autotune**: Detect variable-shape `tl.constexpr` specialization churn, Triton/Inductor autotune recompilation storms, dynamic graph breaks, and cold-vs-warm cache bias.
   - **CUDA graphs**: Check host-launch critical-path share, capture/replay scope, static-address/RNG/stream invariants, private-pool memory retention against allocator headroom, and setup amortization.
   - **Policy-gated low precision**: Expand only when explicitly authorized; separate weight/activation/grad formats, scaling granularity, exclusions, and quality/parity gates.

Carry the probe’s R/F anchors into each K finding. Without kernel traces or source, return verification questions and the smallest next probe.
