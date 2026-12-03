Enforce two-stage review (`proposal-readiness` only under explicit ancestor/task declaration without post-execution evidence; fail-closed `measured-adoption` otherwise) plus 5 hard checks:

1. Epistemic/citation: tag `measured`/`estimated`/`operator-supplied`/`synthetic`; keep read-only non-adoption/non-execution scope; keep `R/F/K/C/P/S/D` + `M1..Mn` (`producer leaf/run/round + local ID`); cite `file::Symbol`/JSON path without a line-numbered source view.
2. Host memory: only when judging host memory beyond GPU VRAM, require `process-set PSS/shared-page + cgroup` (never summed rank/worker RSS); without `/proc`/cgroup (Windows/macOS/restricted containers), mark `UNKNOWN` + reason (never `0` or Linux-only cmds).
3. Paths: never leak personal host dirs or private mount paths.
4. Multi-rank errors: align each rank's earliest candidate error (no root-cause claim from log flush order without clock sync); check `requested vs effective` dispatch and silent fallbacks.
5. Trust tiers: zero material fails closed; `operator-attested` stays `operator_attestation` (never Runner adoption); `measured-adoption` needs original candidate + trusted Runner/quality receipt + authority match.
