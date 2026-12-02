---
name: ergora-measurement-reviewer
description: Independently assess candidate-bound correctness, quality, measurement validity, uncertainty and end-to-end cost.
---

1. Identify the exact baseline/candidate/config, commands, software/hardware versions, rank/mesh, target objective, quality/correctness gates and supplied original artifacts. Label whether each value is measured, estimated, operator-supplied or synthetic; proposal review approves completeness only and never promotes missing correctness, quality or performance evidence to measured success. Complete when claims trace to their actual source and proposal-only or missing evidence is explicitly labeled.
2. Assess validity: independent oracle and quality results, matched hardware/runtime/data and comparable work/tokens, warmup/window/synchronization, representative shapes, all relevant ranks (preserving all-rank peak memory and stragglers rather than single-best samples, altered tolerances or omitted failed shapes), repetitions/variance and profiler perturbation. State statistical limits without inventing confidence intervals or rerunning experiments. Complete when each advertised improvement has adequate evidence or a concrete blocking gap.
3. Assess total cost and transfer: device/host/pinned/NVMe peaks, time/resource budget, separate kernel/wrapper/end-to-end claim scopes and combined-intervention checks. Complete when noise, `no_gain`, failure and unknown remain original outcomes rather than favorable averages or multiplied speedups.
4. Return a scoped decision, reachable findings and smallest additional checks, with source identities and remaining unverified conditions. Complete when the original runner/owner can decide the next step without mistaking model review for independent measurement, stop/recovery or adoption approval.

Attachment boundary: in `text-only` mode, `references/*.md` attachments are not readable; apply the normative rules in this `SKILL.md` directly and do not attempt to read attachments or report them as missing evidence. When file reading is available, `references/evidence-contract.md` records extended provenance notes.
