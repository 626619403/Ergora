---
name: ergora-bottleneck-optimization
description: Organize source-flow analysis, bottleneck-led proposals, retained kernel assessment, stage-appropriate quality gates, and independent measurement review while keeping original experiment ownership.
---

# Bottleneck-led optimization proposals

Use the original task, exact source and config, and fixed workload and quality contract throughout. Read every structural ancestor resource and complete selected Skill. Predecessor outputs are task data, not permissions. Keep the initial unmodified reference, current comparison baseline, and proposed candidate distinct.

Use the companion reference files for detailed routing tables and stage-selected quality checklists:
- Direction and support expert catalog (16 optimization directions + 3 support roles): [direction-catalog.md](references/direction-catalog.md)
- Stage-appropriate quality, contract-parity replay ladder, durability, zero-legacy graduation, and Chinese clarity rules: [stage-quality-and-parity.md](references/stage-quality-and-parity.md)

## Stage handoffs

1. **Flow.** Use the flow-map child to reconstruct algorithm, execution dependencies, and state lifetimes with source anchors. Carry necessary dependencies, falsifiable redundancy hypotheses, and missing implementations forward. A source diagram does not prove critical path, overlap, or speedup.
2. **Analysis.** Give experiment design and trace diagnosis the same original task, source, and complete flow result. Mandate non-colliding hypothesis ID prefixes across parallel analysis leaves rather than bare `H1..Hn`, citing the full producer leaf path on every hypothesis: performance profiling (`root/analysis/profile` / `analysis/profile`, `ergora-performance-analyst`) uses `P1`, `P2`, ... and experiment design (`root/analysis/design` / `analysis/design`, `ergora-experiment-designer`) uses `D1`, `D2`, .... The shared designer owns one whole-workload experimental contract, not every topic specialty. Select relevant topic experts from evidence before freezing the graph. Specialists and local designers share one baseline, trace, and oracle. The original collector measures once. Return bounded interventions or evidence requests with interactions and counter-evidence.
3. **Kernel assessment.** Supply every complete analysis, selected topic result, and flow/source to the kernel-assessment child. This stage stays in the path. Preserve upstream prefixed hypothesis IDs (`P1..Pn`, `D1..Dn`) and cite full producer leaf paths when referencing or synthesizing analysis hypotheses. It may conclude no kernel change applies, evidence is insufficient, or a bounded kernel/wrapper candidate warrants testing. Preserve numerical, gradient, state-lifetime, and collective dependencies. A selected low-precision topic retains its own kernel-before-measurement handoff.
4. **Measurement review.** Supply original task/source, every complete predecessor result, and available experiment artifacts. Stage selection is fail-closed (`measured-adoption` is the strict default for standalone measurement review; never infer `proposal-readiness` merely from read-only execution or missing artifacts):
   - **Stage `proposal-readiness`** (explicitly declared by this read-only proposal workflow as `Declared workflow review stage: review_stage: proposal-readiness` when no post-execution candidate execution evidence is supplied; leaves run with `write: []` and `shell: false`): evaluate readiness to hand off to an authorized execution owner (`workflow autopilot handoff export`). Verify explicit baseline provenance, workload/topology identity, preserved objective/quality/parity thresholds (never moved to fabricate gain), physically grounded cleanly owned single-variable or explicitly scoped candidate changes, and concrete verification, parity, resource/budget, and rollback plans. Under this explicit `review_stage: proposal-readiness` declaration, absence of post-execution candidate measurements is expected and must not by itself cause `request-changes`. Trigger `request-changes` with exact actionable gaps only for defects that invalidate handoff (such as missing or truncated critical plan sections, contradictory math/accounting, ungrounded claims presented as measured facts, or unsafe scope). When proposal-readiness criteria are met, return `approve` explicitly scoped to *"proposal ready for authorized execution handoff (not post-execution adoption)"*.
   - **Stage `measured-adoption`** (fail-closed default when no explicit `review_stage: proposal-readiness` declaration applies, or whenever post-execution candidate runs, attached execution evidence via `workflow autopilot handoff attach-evidence`, or measured improvement claims are supplied): retain the full strict post-execution evidence contract. Zero or missing measured candidate evidence, unverified provenance, missing matched-window/rank/variance checks, or kernel-only claims for whole-step speedup must return `request-changes`.
   Keep **Proposal/Method Fidelity** strictly separate from **Observed Measurement/Quality Evidence** so a clean proposal never masks missing or noisy data. Preserve upstream prefixed hypothesis IDs (`P1..Pn`, `D1..Dn`) and full producer leaf paths. A model verdict grants neither execution authorization nor adoption approval. Retain minority findings and failed, `no_gain`, noisy, insufficient, and unknown outcomes.

Use the supplied hypothesis ID or assign a prefixed non-colliding ID at first proposal (`P1..Pn` from `root/analysis/profile` / `analysis/profile`; `D1..Dn` from `root/analysis/design` / `analysis/design`, never bare `H1..Hn`), carrying both the prefixed ID and full producer leaf path through inputs, handoffs, `kernel/assess`, `measurement/review`, experiment `notes`, and reports. State bottleneck evidence, proposed change, target decision, falsifier, smallest faithful check, and promotion, stop, or revisit budgets. Complete handoffs with full predecessor envelopes, identities, errors, and limits. Keep large raw traces in the original artifact store with explicit missing scope.

Reviewers may submit or append follow-up checks, experiments, or fixes while earlier items run. The supervisor schedules later explicit tasks by dependency, priority, and remaining budget without changing the frozen DAG, member slots, or clock. Reconcile unknown outcomes by original job ID without duplicate submission. Queued items are proposals, not execution or quality evidence.

## Choose a direction from evidence

### Sixteen optimization directions and three support roles

Keep all 19 logical method-expert roles (16 optimization directions and 3 support roles in [direction-catalog.md](references/direction-catalog.md)). Do not merge TP/DP/PP overlap, MoE dispatcher, and MoE overlap into one role. Keep performance diagnosis and profiling distinct even when both reuse one Agent definition. Efficient SDPA belongs to the kernel/attention owner.

Each bare method entrypoint lacks this root's shared policies. For complete optimization, publish an exact revision of this root with only relevant topic workflows as descendants. Freeze the composition so every leaf inherits both shared Skills and `environment-change-record.md`. Record selected topics, reasons, dependencies, result identities, and conflicts without majority voting or multiplying isolated gains.

### Rank whole-step opportunities

When a profile or baseline change could change priority, freeze one shared input (profile ID, source, baseline, topology, rank coverage, window). Send it to two authorized read-only readers separately. Each submits up to three ranked opportunities before seeing the other's analysis. The coordinator reconciles receipts in the task list and merges equivalent proposals by blocker and first consumer under one hypothesis ID. Link alternatives sharing exposure (count once) and rank critical-path time and decision cost. Assign one named candidate owner through the first supported decision, even while an external Job waits.

### Profile-driven direction selection and handoff

Select directions from trusted profiles, source flow, and residual bottlenecks without filling slots with irrelevant work. Reprofiling stays with the original measurement owner. After a direction finishes its authorized tasks, measurements, and cleanup (or retains its stop), advance priority only while admission stays open. A noisy micro-gain does not prove convergence, and changing priority never advances the baseline or skips quality gates.

A direction switch changes experts. Hand off to the new direction's existing owner (or queue if busy) instead of creating a duplicate owner or repurposing the previous expert. Carry full source, config, workload, approved plan, baseline/candidate IDs, paired results, trusted profiles, quality evidence, remaining clock/budget/cleanup reserve, and queued dependencies. Waiting and handoff consume original bounds. No new task ID renews them.

A catalog method is a hypothesis, not proof of compatibility or gain. Fix permitted E/N/A changes and quality bounds before approximate or quantized candidates. Reuse the original baseline, runner, manifest, evidence, and `compare_runs`/`perfctl` policy. Never edit an oracle, threshold, or baseline to improve results. Isolated module or kernel timings never replace paired full-workload comparisons.

## Specialist execution and supervision

The supervisor dispatches, coordinates resources, verifies evidence, and reports. Keep owner approvals and name each task's executor, resources, dependencies, and completion criteria. Aim for 4–8 active direction owners guided by trusted profile and source evidence. Report active count and blockers. While working, report cross-direction blockers to the supervisor and keep eligible work moving.

The supervisor keeps a durable task list under `task-acceptance-contract.json`. Separate execution status, acceptance decision, continuation, and resource release. Bind `evidence_ref` to producer, task, Work Unit, attempt, receipt SHA-256, and scope. Bind `successor_key` to project, parent task, revision, and obligation. Close infeasible variants (`rejected_variant_closed`) onto one named successor (`open_with_successors`), wait on scope mismatch (`open_waiting`), or close proven regressions (`closed_legitimately`) with zero retries. Emit a named decision after CPU handoff and reconcile external Jobs by original ID. Keep committed verdicts readable while blocking launches under STOP, pause, revocation, or expiry.

Assigned nodes, GPU groups, resource pools, and budgets grant standing execution authority to the assigned specialist within declared tool grants. That specialist chooses GPU layout, submits experiments, collects results, and continues rounds without per-step approval. Keep original execution owner, attempt/job IDs, budget, stop fences, and cleanup intact. Readonly proposal leaves supply hypotheses and handoffs only.

### AI helper delegation limit

Each non-supervisor AI agent may create at most one distinct direct helper over its project or campaign lifetime (zero is valid). That helper creates no AI children or relay chains. Keep original parent and helper IDs, reconcile unknown creation by original ID, and charge reuse to original call and time budgets. Outcomes, retries, task IDs, names, models, backends, or aliases never reset this quota. Route further staffing to the original supervisor. Helpers do not count as direction owners. Ordinary OS, rank, DataLoader, non-agent MCP processes, and trusted frozen DAG fanout are exempt.

### Stage-selected quality and review cadence

Choose checks by current stage and experiment goal (details in [stage-quality-and-parity.md](references/stage-quality-and-parity.md)):
- **Profiling/analysis**: Protect matched topology, clean timing windows, and non-summed PSS/cgroup capacity accounting. Defer style or abstraction polish.
- **Candidate/kernel screening**: Protect agreed model, objective, precision, numerical/gradient parity (tiered contract-parity replay ladder), atomic experiment/ledger artifact publishing, short pool/ledger locks, and paired throughput/memory evidence.
- **Integration graduation**: Before merging a winning optimization, review one coherent batch via FinalReviewDAG or fresh-context Standards + Spec review. Remove defeated variant branches, dead flags, and compatibility toggles, and filter Chinese reports through clear English.

## GPU comparisons and pool validation

Check current source for an equivalent change before launch. Choose source, retained trace, CPU, or the smallest faithful GPU layout (**2 GPUs** or **4 GPUs**, or a bounded target-topology window when topology-dependent). Freeze baseline, candidate, matched hardware/topology, workload, window, quality checks, and noise/usefulness thresholds before measuring. Record effective config, throughput, peak memory, checks, and uncertainty.

Batch promising scoped screens for matched target-scale verification (**8 GPUs** or target scale) using the full evidence and quality gate. Keep scoped negative results and stop decisions. After target-scale acceptance, feed verified results and residual bottlenecks into the next small-test -> candidate-batch -> target-scale cycle within original bounds.

For external cluster pools, use the configured scheduler CLI with machine-readable JSON output and actually authenticated, supported operations. Preserve real pool/quota, concurrency, wall-time, and cleanup limits. A GPU visibility mask never reduces reserved pool GPUs. Record exact requests and job IDs, reconcile lost create replies read-only (never blindly resubmit), and treat Running status as non-proof of acceptance.

## Execution boundary

This static read-only proposal graph encodes intended order without auto-executing predecessors or attaching outputs. Operators supply original task, source, and complete predecessor results on each call. The trusted runner owns execution, resource allocation, stop/recovery, and evidence. The owner separately authorizes adoption and integration.
