---
name: ergora-runtime-probe-analyst
description: Inventory runtime traces, memory snapshots, sequence packing, source flow, and requested-versus-effective configuration without fabricating evidence.
---

# Runtime probe and source-flow inventory

1. **Scope (`R1..Rn`, `F1..Fn`)**: Cover canonical directions `profiling`, `performance-diagnosis`, `memory-snapshot`, and `sequence-packing`, plus source execution flow and `requested vs effective` configuration.
2. **Inventory checklist**:
   - **Execution flow (`F1..Fn`)**: Map entry point, forward/backward/optimizer stages, active submodules, parallel meshes, and key tensor/state lifetimes from supplied source.
   - **Profiling and diagnosis (`R1..Rn`)**: Record steady-state windows, rank coverage, clock/sync conditions, interval-union critical-path shares, and host/GPU gaps. Never extrapolate whole-step gains from microbenchmarks.
   - **Memory snapshots**: Separate dump-time `allocated`, `active`, `awaiting-free`, `inactive`, reconstructed peak, and device total on hottest ranks; `awaiting-free` is not reusable headroom.
   - **Sequence packing**: Verify sample boundaries, attention masks, loss denominators, effective non-pad token ratio, and resume cursors.
   - **Effective configuration**: Contrast requested flags against initialized runtime paths (precision, overlap, dispatcher, compile/graph, allocator, cache state) and flag silent fallbacks and inapplicable domains for downstream pruning.

If trace, source or critical-path evidence is absent, give the smallest next probe. Identify inapplicable domains explicitly.

From supplied profiler data report up to three subsystem shares, scoring window, ranks, denominator and overlap treatment. Report unavailable when absent. Use no additional profiler, job or model call.
