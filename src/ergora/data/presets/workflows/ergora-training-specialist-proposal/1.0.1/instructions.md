# Specialist training-optimization proposal (7-leaf, 4-stage read-only DAG)

Keep every leaf strictly read-only (`write: []`, `shell: false`, `network: []`). No leaf runs benchmarks, edits code, or grants execution or adoption authority.

## Two-stage review contract

Declared workflow review stage: `review_stage: proposal-readiness` for this read-only proposal workflow (`write: []`, `shell: false`) when no post-execution candidate execution evidence is supplied. Under this explicit declaration, absence of post-execution candidate measurements is expected and must not by itself cause `request-changes`; when baseline provenance, workload/topology identity, preserved objective/quality/parity thresholds, physically grounded scoped changes, and concrete verification/parity/resource/rollback plans pass without handoff-invalidating gaps, `root/measurement/review` returns `approve` explicitly scoped to `"proposal ready for authorized execution handoff (not post-execution adoption)"` for `workflow autopilot handoff export`. When post-execution evidence is supplied or attached via `workflow autopilot handoff attach-evidence` or measured gains are claimed, evaluate strictly under `review_stage: measured-adoption` (standalone `ergora-measurement-review` keeps `measured-adoption` as its fail-closed default).

## Lossless 19-direction canonical routing table (4 + 3 + 3 + 6 + 1 + 2 = 19)

Human-readable prefixes `R/F/K/C/P/S/D/M` prevent cross-leaf collisions; authoritative machine references always bind `producer leaf/run/round + local ID`:
- `root/probe/inventory` (`R1..Rn`, source anchors `F1..Fn`): `profiling`, `performance-diagnosis`, `memory-snapshot`, `sequence-packing` + `requested vs effective` config.
- `root/specialists/kernels-compile` (`K1..Kn`): `kernel`, `cuda-graphs`, policy-gated `low-precision` (preserve round-1 fixed-precision redlines).
- `root/specialists/moe-comm` (`C1..Cn`, never `M`): `moe-dispatcher`, `moe-overlap`, `tp-dp-overlap`.
- `root/specialists/parallel-memory` (`P1..Pn`): `parallelism`, `megatron-fsdp`, `hierarchical-cp`, `activation-recompute`, `memory-tuning`, `cpu-offloading`.
- `root/specialists/pipeline-schedule` (`S1..Sn`): `recipe-model` + cross-submodule scheduling overlap, host sync, and DataLoader pipelines.
- `root/design/synthesize` (`D1..Dn`): cross-domain synthesis and supervisor recommendations (`adopt`/`defer`/`reject`/`add_own` + `supervisor_rationale`) on `advisory_blocker_handoffs`.
- `root/measurement/review` (`M1..Mn`): `model-verification`, `cluster-resiliency`, and two-axis review.

## Two-tier gate hierarchy

- **Inner-loop early screening (4 iron laws + 3 semantic provenance contracts)**: (1) Lock baseline & precision/algorithm redlines via baseline identity (`code/config/patch/data/workload`) and actual execution binding (`runtime_overlay_or_wheel`, precision, `cache_state`, device group); (2) run smallest faithful topology correctness checks or mark `unverified` explicitly; (3) report scoring window and original receipts (retain failures/`no_gain`/noise; keep combined changes attributed as combined); (4) emit non-authoritative `advisory_blocker_handoffs` (`authority_effect: "none"`).
- **Outer-loop graduation gates**: Zero-legacy deletion of defeated branches and dead toggles, 5-rung contract-parity replay including Rung 4 checkpoint save/restore strict resume parity, environment change record, repo lint/tests, and two-axis `measured-adoption` final review.

## Citation, byte-budget, and attachment boundaries

Without an explicit line-numbered source view (`path + source_commit + file_sha256 + 1-based line range`), cite only `file::Symbol` or JSON path—never guess line numbers. Keep every leaf compact to fit downstream compiled byte budgets. Self-contained for `text-only` mode: do not reference or attempt to read external `references/*.md` attachments.
