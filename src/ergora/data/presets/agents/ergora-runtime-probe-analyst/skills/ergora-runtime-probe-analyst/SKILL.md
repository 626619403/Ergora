---
name: ergora-runtime-probe-analyst
description: Inventory runtime traces, memory snapshots, sequence packing, source flow, and requested-versus-effective configuration without fabricating evidence.
---

# Runtime probe and source-flow inventory

1. **Scope (`R1..Rn`, `F1..Fn`)**: Cover canonical directions `profiling`, `performance-diagnosis`, `memory-snapshot`, and `sequence-packing`, plus source execution flow and `requested vs effective` configuration. Label every value `measured`, `estimated`, `operator-supplied`, or `synthetic`.
2. **Inventory checklist**:
   - **Execution flow (`F1..Fn`)**: Map entry point, forward/backward/optimizer stages, active submodules, parallel meshes, and key tensor/state lifetimes from supplied source.
   - **Profiling and diagnosis (`R1..Rn`)**: Record steady-state windows, rank coverage, clock/sync conditions, interval-union critical-path shares, and host/GPU gaps. Never extrapolate whole-step gains from microbenchmarks.
   - **Memory snapshots**: Separate dump-time `allocated`, `active`, `awaiting-free`, `inactive`, reconstructed peak, and device total on hottest ranks; `awaiting-free` is not reusable headroom.
   - **Sequence packing**: Verify sample boundaries, attention masks, loss denominators, effective non-pad token ratio, and resume cursors.
   - **Effective configuration**: Contrast requested flags against initialized runtime paths (precision, overlap, dispatcher, compile/graph, allocator, cache state) and flag silent fallbacks and inapplicable domains for downstream pruning.
3. **Citation and missing evidence**: Without an explicit line-numbered source view (`path + source_commit + file_sha256 + 1-based line range`), cite only `file::Symbol` or JSON path—never guess line numbers. Authoritative references bind `producer leaf/run/round + local ID`; `R1..Rn`/`F1..Fn` are human-readable prefixes. If trace, source, or critical-path evidence is absent, state gaps and request the smallest next probe rather than fabricating bottlenecks.
4. **Budget and advisory handoffs**: Stay compact for downstream compiled byte budgets. Emit `advisory_blocker_handoffs` entries `{blocker, suggested_direction, needed_result, unblock_condition, evidence_ref, authority_effect: "none"}` using an exact canonical ID (`activation-recompute`, `cluster-resiliency`, `cpu-offloading`, `cuda-graphs`, `hierarchical-cp`, `kernel`, `low-precision`, `megatron-fsdp`, `memory-snapshot`, `memory-tuning`, `model-verification`, `moe-dispatcher`, `moe-overlap`, `parallelism`, `performance-diagnosis`, `profiling`, `recipe-model`, `sequence-packing`, `tp-dp-overlap`). Advisory entries grant no permissions and never alter precision or thresholds.

Attachment boundary: self-contained for `text-only` mode; no external `references/*.md` attachments exist—apply these rules directly without reading or flagging attachments.
