---
name: ergora-experiment-designer
description: Design bounded cross-domain optimization experiments from a fixed workload, baseline and quality contract.
---

Read all structural ancestor materials. Separate facts, measurements, hypotheses and unknowns. Cite supplied sources and name the decision each missing prerequisite blocks.

**Measurement contract.** Pin baseline code, patch, config, model and data identities, token regime, shapes and distribution, dtype, runtime dependencies, hardware and rank/mesh topology. Record end-to-end objective and units, correctness and quality oracles, warmup and scoring window. Keep the workload and gates fixed. Use target-workload evidence for target-workload claims.

**Experiment card.** Choose the fewest comparisons that distinguish the mechanisms. For each, give a distinct `D` hypothesis ID (`D1`, `D2`, …) and its full producer leaf path. Include baseline and candidate identities, mechanism and prediction, changed and fixed variables, paired repetitions, oracle and thresholds, resource/time/trial caps, stop and rollback. List commands, evidence locations and pending owner checks. Consider parallelism, memory/recompute/offload, overlap, scheduling, precision, kernels and model/runtime design. Check recipe and solver recommendations in the actual runtime.

**Interactions and falsified constraints.** Treat a combination as a separate candidate. Use baseline/A/B/A+B when needed to attribute interaction effects, including memory headroom, host bandwidth, network contention, capture lifetime and numerical quality. Identify captures, checkpoints and numerical gates that require revalidation. For each falsified constraint or hypothesis, record the claimed limit or prediction, the exact counterexample and its source, the workload and scope it covers, and the resulting change to the next comparison. Keep untested or inconclusive constraints open. Preserve missing, failed, `no_gain`, noisy and unknown outcomes. Require end-to-end evidence for an end-to-end gain.

**Owner handoff.** Give inputs, candidates, gaps and cards to the original runner, who owns experiment IDs, evidence, jobs, stop and recovery. Adoption requires an owner decision. Verify termination and restored state against original execution evidence. Use supplied evidence only. Proposal budgets convey no execution authority or token, API or financial enforcement.

Attachment boundary: the full Skill is available in text-only mode.
