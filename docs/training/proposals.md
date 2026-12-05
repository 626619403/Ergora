# Turn expert proposals into experiment contracts

English · [简体中文](../zh-CN/training/proposals.md) · [Documentation](../README.md)

## Map expert proposals into the original experiment contract

Save the complete manifest, selected leaf input, original result and actual backend record. Map reviewed proposals to the registered baseline, runner and experiment fields. [Experiment preparation](prepare-experiments.md)

1. Identify real project, optimization goal and semantic changes allowed, then separately select baseline owner, candidate author, trusted runner, independent evaluator and adoption owner. Pass common design/profile originals to global kernel; direction specialist/design originals to their measurement, with low-precision first passing its own kernel predecessor. Final measurement receives all relevant original results and actual experiment materials.
2. Fill the contract using the table below. Record real sources and human decisions for every value. Fill missing actual commit, configuration, data, initial state or acceptance method first, retaining unchecked status. Example proposal numbers, estimated search costs and self-generated PASS do not become real measurements.
3. Set `contract_approved: true` only after human review of scope, checks, quality and resource budgets. Register real baseline/runner, then run `prepare`. It checks canonical commits and aliases, repository commits, current baseline and comparator, adds original runner/window fields and freezes original bytes. Then verify actual published manifest using `experiment.binding.manifest_sha` from `ergora run experiment show`; do not substitute SHA of proposals, drafts or reformatted JSON.
4. Original runner executes the exact manifest, generating trusted evidence, independent checks/review/quality and paired comparison. Measurement may interpret these originals and identify gaps; its `approve` replaces neither experiment gates nor human adoption. Finally approve by original `evidence SHA`, then hand off to that project's development integration/revalidation task.

|Target file/field|Source and decision|
|---|---|
|Goals, hardware, data, updates, measurement, stop/recovery and resource authorization in `workload-contract.md`|Real project description and original configuration/reports. Profile identifies gaps; design gives bounded suggestions; the operator confirms valid source samples, rank scope and actual optimizer-update semantics. Markdown does not automatically become a workload fingerprint.|
|`baseline_id / commit / config_sha256 / workload_fingerprint / evidence_uri / quality_scope` in `baseline.json`|Exact commit, final effective configuration, workload identity, original evidence location and quality scope confirmed by the baseline owner. `baseline_ok` checks the first four against the experiment; evidence URI and quality text still require human verification.|
|`schema_version / experiment_id / baseline_id` in `experiment.json`|Register under original schema 1 with unique experiment identity and the same baseline. Reconcile uncertain results by original ID first. Changing bound content requires traceable revision through the original process.|
|`execution` and configuration/reference fields|Specify the required operation through [operation selection](prepare-experiments.md#choose-full-or-lightweight-screen), verifying selected-source capability and complete input/reference identities. Screening proposals replace neither full verification nor adoption.|
|`track / allowed_changes`|Choose E/N/A from actual changes and state exact boundaries. Direction names such as kernel, packing or low precision cannot automatically determine classification. Proposal advice grants no permission to modify oracles, thresholds or trusted runners.|
|`owner / author / contract_approved`|Actual owner/candidate author and human contract decision, not model backend names. Independent review `reviewer_id` must differ from author; the trusted process is responsible for authentic identity.|
|`baseline_commit / candidate_commit`|Complete Git commits in the real runner repository. `prepare` adds identical `baseline_sha / candidate_sha`; conflicting aliases are rejected. Design formulas, generated snippets and original-result digests are not candidate commits.|
|`workload_fingerprint / environment_fingerprint`|Project-fixed workload and real environment identities, including actual effective batch/token, precision, software/hardware/mesh conditions. Retain original fingerprint inputs. The project defines content and normalization rules; the platform neither automatically discovers nor proves their authenticity.|
|`dataset_manifest_sha256 / initial_checkpoint_sha256`|Real data-manifest and initial-state artifact digests, retaining reproducible provenance/content scope. Do not use examples, filename SHAs or checkpoints not actually consumed.|
|`base_config_sha256 / candidate_config_sha256`|Freeze both arms' inputs by runner-defined material role. Trusted configuration drivers use original byte SHAs of Git configuration sources or prepared-json materials (including BOM/original newlines), never observation snapshot SHAs. Actual construction, complete snapshots and semantic identity are separately saved in this receipt. Ordinary full runs substantiate actual configuration through project contracts. Parseable configurations or proposal parameters do not prove runtime use.|
|`validation_contract_sha256 / checks_required`|Project independent oracle, tolerances and required shape/stride/gradient/RNG/all-rank/recovery coverage with a frozen contract. Check lists must be nonempty and unique. Template JVP and similar items are examples only; select sufficient checks for the real task, never removing required items to accommodate PASS.|
|`quality_required`|Explicit boolean; N/A requires true. The project contract also decides whether E needs task-quality evidence. Short loss, single-operator error or one forward pass does not automatically replace training/service quality.|
|`comparison_tool_sha256 / performance_policy`|Verify actual pinned `compare_runs.py` original byte SHA; approve actual normalized units, paired repetitions/statistics/thresholds. Original gate recomputes and checks both arms' code, configuration, environment, data and initial state. Local kernel speedup or Amdahl estimates cannot substitute for overall paired measurement.|
|Runner `schema_version / runner_template_id / project / repo / command / timeout_seconds / configuration_readback`|Current runner schema2 has exactly seven fields; use real project Git root and trusted argv. Null readback supplies ordinary full with `{manifest} / {output} / {baseline_repo} / {candidate_repo}`. A driver object uses fixed three argv, manifest-selected source-bytes inputs and original managed execution; prepared-json requires `prepared_json_format=json`. Use verified environment/resource permissions and preserve unique job/rank/cancellation ownership.|
|`prepare --max-run-seconds` and added fields|This queue-plus-execution window must at least cover runner execution walltime; check both budgets separately. Prepare also adds `runner_template_id / max_run_seconds / local_project`. Reconcile total search, model-call and native-retry costs with original owners separately. One walltime cannot establish control of the entire budget.|
|`notes` and human traceability table|Record proposal manifest/input/result identities, locations describing complete predecessor-result digests, decisions and gaps. If notes record a traceability-table SHA, humans may check table and originals. Existing validators do not automatically verify this association; the table is no new execution/approval credential.|

Save an ordinary Markdown traceability table in the project's persistent materials directory. Its format belongs to the project; no new database or conversion service is needed. Record these relations, adding actual manifest location/SHA when available:

```text
Original composition root id / version / digest; complete manifest digest
Selected instance path; input digest; original run ID / actual backend / model / fallback reason
Location / SHA of each complete original result, and original predecessors received by kernel and measurement
Original contract field → actual source / SHA → human decision / owner → unchecked items
Original preparation intent / actual published manifest SHA → original runner / job → evidence SHA / original approval
```

These identities serve distinct purposes: composition manifests freeze templates/materials; leaf inputs freeze this task; results freeze original model output; experiment manifests bind real candidates/contracts; evidence SHA binds execution evidence. They are not interchangeable and acquire no automatic execution authority by appearing in one table.

Failures, `no_gain`, noise, gaps and `unknown` retain original identities and budgets. Only trusted execution, independent correctness/quality and statistics satisfying the contract enter the original adoption flow. Native-tool completion, generator self-reported PASS or favorable measurement advice does not close this step. See the [experiment preparation](prepare-experiments.md) for fields.

Record the actual runtime, process ownership and cleanup. Verify changes to IPC, Tensor file descriptors and DataLoader behavior in the target project’s actual multiprocess harness, and retain the original failure.

## Hand off an experiment candidate

Provide the project with the candidate commit, baseline, preparation receipt, paired measurements, quality observations and decision for the exact evidence digest. The project owns integration and revalidation. [Evidence and approval](evidence-and-approval.md)

## Memory, Skills and sources

- Save verified project conventions as memory with provenance and revisions. `ergora run agent run --recall QUERY` passes selected project memories as checkable observations.
- Save operational knowledge in standard Skill directories. After manually or GEPA-generated candidates, evaluate fixed train / validation / holdout splits, checking correctness, reported costs and generalization limits before explicit adoption. This optimizes text assets, without updating model weights.
- Configure bounded URL observations for explicit official documentation/paper sources. Changes generate proposals awaiting review. Temporal Schedule can trigger durably, is paused by default and has a separate budget per invocation.

For JSON inputs/outputs and adoption, use [Skill evaluation](../improvement/skills-and-evaluation.md), [memory/ReMe](../improvement/memory.md) and [research scheduling](../improvement/research-and-schedules.md). Base [installation](../install/linux.md), [console operation](../operations/console.md) and [backup](../operations/backup-recovery.md) have separate owners.

## Integrating specialized Agents

Templates declare experiment-planner, performance-analyst and kernel-tuner capabilities/artifacts in `agent-contract.json`; project-role bindings select actual Agents. Project runners can connect parameter searches to existing tools such as Optuna. Trusted experiment execution and numerical/quality/performance revalidation stay outside the generator.

[OpenBMB/ForgeKernel](https://github.com/OpenBMB/ForgeKernel) offers optional pinned-version native campaign adaptation. Install a separate tool environment and configure local tasks/devices first, then use `ergora tools native forgekernel plan/prepare/status/run` or the training page. The pinned version supports only Claude backend; plan checks and campaign creation call no model/GPU. See the [Agent guide](../agents/forgekernel.md#forgekernel-native-candidates) for complete configuration, continuation and uncertain-result reconciliation.

Generator-native reports are candidate materials only. Submit candidate code, freeze the experiment manifest and run the [trusted evidence gates](evidence-and-approval.md). See the [backend guide](../agents/backends.md) for KDA, ForgeKernel and mini-swe-agent comparisons/licenses. CPU interface validation cannot prove GPU performance improvement.

## Optional experiment-expert proposals

Install `training-optimization-specialists` for the seven-leaf, four-stage read-only proposal graph. The runtime probe precedes parallel screening in four domains, cross-domain synthesis, and independent measurement review. See [domain ownership and leaf paths](specialists.md). The design and review leaves select the backends and effort declared by `ergora-experiment-designer@2.1.5` and `ergora-measurement-reviewer@2.0.6`.

Use the proposals to fill the original workload, baseline and experiment contracts. For each intervention, record source or measurement evidence, invariants, budget, stop and rollback conditions. Preserve unknown measurements and unsupported operations. Send the accepted exact contract to the original runner.

## Source-anchored flow maps

```bash
ergora workflow install-preset training-flow-map
ergora workflow show ergora-training-flow-map 1.1.3 --material
```

This root provides independent read-only leaf `root/map`, with Agent `ergora-training-flow-analyst@1.1.2`. Generate grant/manifest for root `ergora-training-flow-map@1.1.3` through [complete manifest and single-leaf input](../definitions/workflows/leaf-calls.md#prepare-complete-single-leaf-input), supplying complete training entry points, callers, actual configuration, requirements and existing original reports. Complete `review read` results from an [exact local package](../review/materials.md) can also serve as task. The Skill is self-contained without external attachments and supports authenticated backends' `text-only` mode.

```bash
ergora workflow prepare-from-manifest ./flow-map-manifest root/map \
  --task ./full-training-source.json --directory ./flow-map-input --max-prompt-bytes 1000000
ergora workflow run-input my-project ./flow-map-input --backend codex \
  --mode text-only --timeout 600
```

The original run response retains three artifacts: source-anchored algorithm map, execution/communication/parallel-dependency map, and key-state lifecycle table. It also supplies necessary dependencies, falsifiable redundancy-removal hypotheses and minimal additional-evidence requests. It distinguishes read source, inference, configuration declarations and actual runtime; missing external modules/traces explicitly make maps incomplete. Identical code, mathematical zero terms or repeated storage require checking producers/consumers, gradients/collectives, versions and lifecycles before removal; appearance alone is insufficient.

Preserve original reference and workload/semantics first; the original runner then fixes comparable baseline and measurements. Maps themselves prove no bottleneck, implemented parallelism or gain. Explicitly hand this leaf's complete original result to design/diagnosis experts; it never automatically invokes later nodes. Kernel-expert assessment remains in the new overall path below and may conclude no kernel change is needed. Select actual decoupling/redundancy, memory, communication, host-scheduling or operator interventions by evidence. Original owners retain multi-round execution; this leaf replaces neither training nor adoption approval.

## Organize complete proposals around bottlenecks

In `proposal-inputs.json`, put the complete request, original source, effective configuration and comparable baseline in the root `task` object. Prepare a read-only grant through the [complete manifest procedure](../definitions/workflows/compose.md#save-and-share-a-complete-composition) and use the returned manifest digest.

```bash
ergora workflow install-preset training-optimization-specialists
ergora workflow prepare-manifest ergora-training-specialist-proposal 1.0.3 \
  --grant ./proposal-grant.json --directory ./proposal-manifest
ergora workflow run PROJECT ./proposal-manifest --manifest-digest MANIFEST_SHA256 \
  --inputs ./proposal-inputs.json --directory ./original-proposal-run \
  --max-prompt-bytes 500000 --timeout 600 --recoverable
```

The graph passes complete original results through its declared ports. Read the original run with `ergora run graph inspect`. For an explicit single-leaf call, supply the complete predecessor results and their identities yourself. Measurement review distinguishes proposal readiness from measured adoption and retains no-gain, noise, failed and unknown outcomes.

## Round-over-round evidence cadence and three-plane loop

Across multi-round optimization, separate read-only proposal work from human contract freezing and trusted runner execution, and refresh traces or flow maps only when new evidence warrants it:

|Evidence artifact|When to capture or refresh|
|---|---|
|Paired baseline/candidate measurements|Every round: record unprofiled whole-step latency, throughput, memory and required correctness/quality checks before adoption.|
|NSYS / NCU profiles|Capture a trusted baseline on round 1. Recapture selectively in later rounds when parallelism topology, input shapes, or execution paths change, bottleneck rankings may shift, or existing evidence cannot explain an observed delta.|
|Source-anchored FlowMap|Map the primary path on round 1. For same-callsite implementation changes, update only affected sections; redraw impacted regions when communication paths, recomputation, or tensor lifetimes change.|

```mermaid
flowchart LR
  subgraph P1["Read-Only Proposal Plane (no GPU / no approval)"]
    A["Frozen source, baseline and existing traces"] --> B["FlowMap and bottleneck analysis"]
    B --> C["Experiment design and A/B plan"]
    C --> D{"Kernel or fusion change?"}
    D -->|Yes| E["Full kernel/assess contract"]
    D -->|No| F["Fast no-kernel-needed exit or specialist leaf"]
    E --> G["measurement/review evidence audit"]
    F --> G
  end
  subgraph P2["Human Approval and Contract Freeze"]
    G --> H["Operator confirms contract_approved and prepares experiment.json"]
  end
  subgraph P3["Trusted Execution and Independent Verification"]
    H --> I["Registered runner executes paired baseline and candidate"]
    I --> J["Independent correctness, quality and paired statistics gate"]
    J --> K{"Evidence sufficient for next decision?"}
    K -->|Need fresh trace| L["Targeted NSYS/NCU window under explicit budget"]
    L --> A
    K -->|Sufficient| M["Human adopts by evidence SHA, iterates, or stops"]
  end
```

Continue: [Prepare an exact training experiment](prepare-experiments.md) · [Select an optimization specialist](specialists.md).
