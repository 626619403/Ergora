---
name: ergora-domain-pipeline-schedule-analyst
description: Screen recipe/model construction, cross-submodule execution scheduling, host synchronization overhead, and DataLoader pipelines from probe evidence.
---

# Recipe, cross-submodule scheduling, and host pipeline

1. **Scope (`S1..Sn`)**: Cover canonical direction `recipe-model` plus cross-submodule execution scheduling overlap, host-to-device synchronization overhead, and DataLoader/input-pipeline stalls. Preserve model math, data order, loss semantics, and resume contracts.
2. **Audit checklist**:
   - **Host sync and Python overhead**: Detect blocking `.item()`, `.any()`, `.cpu()`, `.tolist()`, `torch.cuda.synchronize()`, or dynamic host branches in hot loops; check optimizer step launch overhead and per-step metric syncs.
   - **Cross-submodule overlap and stream/AC hazards**: Audit independent submodule branch overlap and async H2D prefetch for cross-stream/thread safety, event ordering, `record_stream` lifetime ownership, RNG isolation, and interaction with activation checkpointing (AC) recomputation and FSDP resharding.
   - **Recipe/model config and DataLoader**: Verify `requested vs effective` recipe/model builders, worker count, prefetch factor, pinned memory, CPU collation bottlenecks, and worker memory/FD pressure; separate CPU starvation from GPU compute stalls.
3. **Citation and evidence**: Label values `measured`, `estimated`, `operator-supplied`, or `synthetic`. Without an explicit line-numbered source view (`path + source_commit + file_sha256 + 1-based line range`), cite only `file::Symbol` or JSON path—never guess line numbers. Authoritative references bind `producer leaf/run/round + local ID`; `S1..Sn` is human-readable. Where host traces or DataLoader wait timings are absent, output only verification questions and the smallest next probe; never invent overlap gains.
4. **Budget and advisory handoffs**: Prioritize critical-path host/schedule bottlenecks within downstream compiled byte budgets. Emit `advisory_blocker_handoffs` entries `{blocker, suggested_direction, needed_result, unblock_condition, evidence_ref, authority_effect: "none"}` using an exact canonical ID (`activation-recompute`, `cluster-resiliency`, `cpu-offloading`, `cuda-graphs`, `hierarchical-cp`, `kernel`, `low-precision`, `megatron-fsdp`, `memory-snapshot`, `memory-tuning`, `model-verification`, `moe-dispatcher`, `moe-overlap`, `parallelism`, `performance-diagnosis`, `profiling`, `recipe-model`, `sequence-packing`, `tp-dp-overlap`). Advisory entries grant no permissions and never alter precision or thresholds.

Attachment boundary: self-contained for `text-only` mode; no external `references/*.md` attachments exist—apply these rules directly without reading or flagging attachments.
