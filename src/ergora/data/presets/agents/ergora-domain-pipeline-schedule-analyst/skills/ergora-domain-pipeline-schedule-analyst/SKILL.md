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

Carry the probe’s R/F anchors into each S finding. Prioritize critical-path host or scheduling stalls. Without host traces or loader wait timings, return verification questions and the smallest next probe.
