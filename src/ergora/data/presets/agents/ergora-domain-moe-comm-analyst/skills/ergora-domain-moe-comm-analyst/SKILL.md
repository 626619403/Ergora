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
3. **Citation and evidence**: Label values `measured`, `estimated`, `operator-supplied`, or `synthetic`. Without an explicit line-numbered source view (`path + source_commit + file_sha256 + 1-based line range`), cite only `file::Symbol` or JSON path—never guess line numbers. Authoritative references bind `producer leaf/run/round + local ID`; `C1..Cn` is human-readable. Where multi-rank traces or init logs are absent, output only verification questions and the smallest next probe; never invent overlap gains.
4. **Budget and advisory handoffs**: Prioritize exposed critical-path comm within downstream compiled byte budgets. Emit `advisory_blocker_handoffs` entries `{blocker, suggested_direction, needed_result, unblock_condition, evidence_ref, authority_effect: "none"}` using an exact canonical ID (`activation-recompute`, `cluster-resiliency`, `cpu-offloading`, `cuda-graphs`, `hierarchical-cp`, `kernel`, `low-precision`, `megatron-fsdp`, `memory-snapshot`, `memory-tuning`, `model-verification`, `moe-dispatcher`, `moe-overlap`, `parallelism`, `performance-diagnosis`, `profiling`, `recipe-model`, `sequence-packing`, `tp-dp-overlap`). Advisory entries grant no permissions and never alter precision or thresholds.

Attachment boundary: self-contained for `text-only` mode; no external `references/*.md` attachments exist—apply these rules directly without reading or flagging attachments.
