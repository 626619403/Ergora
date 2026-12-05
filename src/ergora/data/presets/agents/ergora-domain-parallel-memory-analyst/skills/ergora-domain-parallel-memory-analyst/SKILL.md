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

Carry the probe’s R/F anchors into each P finding. Prioritize critical-path memory and parallelism bottlenecks. Without snapshots or hottest-rank peaks, return verification questions and the smallest next probe.
