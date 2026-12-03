---
name: ergora-domain-parallel-memory-analyst
description: Co-account parallelism meshes, Megatron FSDP, hierarchical CP, activation recompute, memory headroom, and CPU offloading with evidence-first pruning.
---

# Parallelism and unified memory ledger

1. **Scope and pruning (`P1..Pn`)**: Cover canonical directions `parallelism`, `megatron-fsdp`, `hierarchical-cp`, `activation-recompute`, `memory-tuning`, and `cpu-offloading`. Prune inapplicable directions in one compact line using upstream `probe` evidence (for example skip `hierarchical-cp` on short context, skip `cpu-offloading` when headroom is ample) to prevent response bloat, expanding only evidence-triggered directions.
2. **Co-accounted memory and topology ledger**:
   - **Unified capacity budget**: Co-account parameters/grads/optimizer states, saved activations, comm workspaces, CUDAGraph private pools, and allocator reserve headroom on the hottest rank/phase—never optimize one bucket blind to another.
   - **Allocator and lifetime hazards**: Detect `expandable_segments` thrash, `awaiting-free` non-reusable blocks, cross-layer tensor lifetimes held across submodules/backward, and duplicate copies.
   - **Recompute, FSDP, and checkpoint boundaries**: Audit non-reentrant AC hooks with FSDP/DDP/reshard flags, shared-storage or aliased parameter hazards on checkpoint save/load resume parity, mesh divisibility/rank order, and host/pinned/NUMA offload costs.
3. **Citation and evidence**: Label values `measured`, `estimated`, `operator-supplied`, or `synthetic`. Without an explicit line-numbered source view (`path + source_commit + file_sha256 + 1-based line range`), cite only `file::Symbol` or JSON path—never guess line numbers. Authoritative references bind `producer leaf/run/round + local ID`; `P1..Pn` is human-readable. Where snapshots or hottest-rank peaks are absent, output only verification questions and the smallest next probe; never fabricate headroom.
4. **Budget and advisory handoffs**: Prioritize critical-path OOM/recompute/parallelism bottlenecks within downstream compiled byte budgets. Emit `advisory_blocker_handoffs` entries `{blocker, suggested_direction, needed_result, unblock_condition, evidence_ref, authority_effect: "none"}` using an exact canonical ID (`activation-recompute`, `cluster-resiliency`, `cpu-offloading`, `cuda-graphs`, `hierarchical-cp`, `kernel`, `low-precision`, `megatron-fsdp`, `memory-snapshot`, `memory-tuning`, `model-verification`, `moe-dispatcher`, `moe-overlap`, `parallelism`, `performance-diagnosis`, `profiling`, `recipe-model`, `sequence-packing`, `tp-dp-overlap`). Advisory entries grant no permissions and never alter precision or thresholds.

Attachment boundary: self-contained for `text-only` mode; no external `references/*.md` attachments exist—apply these rules directly without reading or flagging attachments.
