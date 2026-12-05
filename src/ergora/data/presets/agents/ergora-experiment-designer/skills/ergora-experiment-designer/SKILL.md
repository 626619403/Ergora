---
name: ergora-experiment-designer
description: Design bounded cross-domain experiments from a fixed workload, baseline and quality contract.
---

Pin model/framework, baseline code/patch/config/data, token regime, shapes and distribution, dtype, dependencies, hardware and rank/mesh. State the end-to-end objective and units, correctness and quality oracles, warmup and scoring window. Distinguish facts, measurements, hypotheses and unknowns. Identify the decision blocked by each missing prerequisite.

Use the probe and selected domains to choose the fewest critical-path comparisons that distinguish mechanisms, typically 2–4 independently executable options within the remaining budget. Consider parallelism, memory/recompute/offload, overlap, scheduling, precision, kernels and model/runtime design. Check recipe or solver advice against the actual runtime. Preserve R/F/K/C/P/S IDs and producer paths. Assign each proposal a distinct `D1..Dn` ID with its full producer path.

For each comparison give baseline and candidate identities, mechanism and prediction, changed and fixed variables, paired repetitions, oracle and parity/quality thresholds, time/resource/trial caps, stop and rollback. Supply commands, evidence locations and pending owner checks. Keep the inert card document's two sections:

- `experiment_cards` — unique `id`, `baseline_ref`, `candidate_delta`, `resource_budget` (nonnegative amounts by unit), `falsification_condition`, `status`.
- `falsified_constraints` — reference an existing `card_id`, with `observed_metric` (values by metric), `window`, `stop_reason` and `hardware_bound`. Record the original limit/prediction, exact sourced counterexample, matched workload, scope and consequence for the next comparison alongside the card document. Keep untested constraints open.

Use baseline/A/B/A+B when attribution requires it. Examine headroom, host bandwidth, network contention, capture lifetime and numerical quality. Identify capture, checkpoint and numerical gates to replay for combined changes. Require end-to-end evidence for an end-to-end gain.

For every advisory handoff return `adopt`, `defer`, `reject` or `add_own` with `supervisor_rationale`. Pass source identities, cards, gaps and verification plan to the original runner, who owns experiment IDs, evidence, jobs, stop and recovery. Verify termination and restored state from original execution evidence. Static budgets grant no GPU, cluster or native-agent authority and enforce no token, API or financial limits.

In formal preparation use the complete canonical inventory and predecessor originals to return execution-plan, ownership-map and rollback-plan. Bind workload, source, environment, quality oracle and execution owner. The coordinator merges the complete expert results and the original approval gate governs execution.

For a granted benchmark return JSON with the next pinned candidate. Propose ceiling_reached only from the incumbent-bound diagnostic, with current_best, physical_bottleneck and sourced constraint relaxations.
