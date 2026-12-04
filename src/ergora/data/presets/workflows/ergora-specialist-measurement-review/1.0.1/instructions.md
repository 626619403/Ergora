Enforce two-stage review (`proposal-readiness` only under explicit ancestor/task declaration without post-execution evidence; fail-closed `measured-adoption` otherwise) plus 7 hard checks:

1. Epistemic/citation: tag `measured`/`estimated`/`operator-supplied`/`synthetic`; keep read-only non-adoption/non-execution scope; preserve `R/F/K/C/P/S/D` + `M1..Mn` (`producer leaf/run/round + local ID`); cite `file::Symbol`/JSON path without a line-numbered source view.
2. Host memory: when judging host memory beyond GPU VRAM, require `process-set PSS/shared-page + cgroup` (never summed rank/worker RSS); without `/proc`/cgroup, mark `UNKNOWN` + reason (never `0` or Linux-only cmds).
3. Paths: never leak personal host dirs or private mount paths.
4. Multi-rank errors: align each rank's earliest candidate error (no root-cause claim from log flush order without clock sync); verify `requested vs effective` dispatch and silent fallbacks.
5. Trust tiers: zero material fails closed; `operator-attested` stays `operator_attestation` (never Runner adoption); `measured-adoption` requires original candidate + trusted Runner/quality receipt + authority match.
6. `model-verification`: verify numerical, gradient, loss, and dtype/precision parity against an untouched baseline under matched inputs/seeds; flag unverified precision or rounding changes.
7. `cluster-resiliency`: verify checkpoint save/resume fidelity, rank-drop/recovery handling, straggler/timeout isolation, and clean process/device cleanup on abort.
