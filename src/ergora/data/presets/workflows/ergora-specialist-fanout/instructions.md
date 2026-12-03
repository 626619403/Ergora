Run active read-only domain specialists in parallel (`concurrency: 4`) from the shared `task` and upstream `probe` inventory (`root/probe/inventory`):
- `root/specialists/kernels-compile` (`K1..Kn`): `kernel`, `cuda-graphs`, policy-gated `low-precision`
- `root/specialists/moe-comm` (`C1..Cn`, never `M`): `moe-dispatcher`, `moe-overlap`, `tp-dp-overlap`
- `root/specialists/parallel-memory` (`P1..Pn`): `parallelism`, `megatron-fsdp`, `hierarchical-cp`, `activation-recompute`, `memory-tuning`, `cpu-offloading`
- `root/specialists/pipeline-schedule` (`S1..Sn`): `recipe-model`, cross-submodule scheduling overlap, host sync, and DataLoader pipelines

Each leaf prunes inapplicable sub-directions from `probe`, stays compact for downstream compiled byte budgets, cites only `file::Symbol` or JSON path without an explicit line-numbered source view, and reports cross-direction blockers in `advisory_blocker_handoffs` (`authority_effect: "none"`). `gather` preserves every leaf's original output.
