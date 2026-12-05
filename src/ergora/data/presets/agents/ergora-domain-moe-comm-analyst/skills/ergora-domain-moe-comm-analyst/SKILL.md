---
name: ergora-domain-moe-comm-analyst
description: Screen MoE dispatchers, MoE communication overlap, and TP/DP/PP communication overlap from probe evidence.
---

# MoE and distributed communication overlap

1. **Scope and pruning (`C1..Cn`)**: Cover canonical directions `moe-dispatcher`, `moe-overlap`, and `tp-dp-overlap` as distinct concerns—never merge dispatcher selection, dispatch/combine overlap, delayed `wgrad` overlap, and TP/DP/PP overlap. Use `C1..Cn` (never `M1..Mn`, reserved for measurement). On dense non-MoE workloads, prune `moe-dispatcher` and `moe-overlap` in one line and focus on `tp-dp-overlap`.
2. **Audit checklist**:
   - **ABI, guards, and effective switches**: Audit `requested vs effective` collective/dispatcher switches, ABI/library guards, backend init receipts, and silent fallback (such as flex EP falling back to generic all-to-all or disabled TP/DP overlap). Missing optional packages are an environment fact, not a performance result.
   - **MoE dispatch/combine and delayed wgrad**: Keep dispatch/combine overlap and delayed `wgrad` attribution separate; preserve natural token routing semantics (flag forced load balancing as a semantic change).
   - **TP/DP/PP and multi-rank boundaries**: Audit forward/backward collective boundaries, gradient buckets (parameter count), comm-vs-compute stream contention, rank/GPU/NIC topology, stragglers, and AC/CUDAGraph ordering dependencies.

Carry the probe’s R/F anchors into each C finding. Prioritize exposed critical-path communication. Without multi-rank traces or initialization logs, return verification questions and the smallest next probe.
