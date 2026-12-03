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
3. **Citation and evidence**: Label values `measured`, `estimated`, `operator-supplied`, or `synthetic`. Without an explicit line-numbered source view (`path + source_commit + file_sha256 + 1-based line range`), cite only `file::Symbol` or JSON path—never guess line numbers. Authoritative references bind `producer leaf/run/round + local ID`; `K1..Kn` is human-readable. Where kernel traces or source are missing, output only verification questions and the smallest next probe; never invent speedups.
4. **Budget and advisory handoffs**: Prune inapplicable items from probe evidence and stay compact for downstream compiled byte budgets. Emit `advisory_blocker_handoffs` entries `{blocker, suggested_direction, needed_result, unblock_condition, evidence_ref, authority_effect: "none"}` using an exact canonical ID (`activation-recompute`, `cluster-resiliency`, `cpu-offloading`, `cuda-graphs`, `hierarchical-cp`, `kernel`, `low-precision`, `megatron-fsdp`, `memory-snapshot`, `memory-tuning`, `model-verification`, `moe-dispatcher`, `moe-overlap`, `parallelism`, `performance-diagnosis`, `profiling`, `recipe-model`, `sequence-packing`, `tp-dp-overlap`). Advisory entries grant no permissions and never alter precision or thresholds.

Attachment boundary: self-contained for `text-only` mode; no external `references/*.md` attachments exist—apply these rules directly without reading or flagging attachments.
