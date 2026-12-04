# Ergora framework tour

English · [简体中文](../zh-CN/architecture/framework-tour.md) · [Documentation](../README.md) · [Architecture contract](current.md)

Ergora `0.2.0` is a control plane for project-bound specialist Agents, composable workflows, formal delivery, training experiments, and checked improvements. Static definitions stay immutable. Each execution freezes its inputs, checks its authority, and writes evidence under its original identity.

This tour shows the `0.2.0` system spine, four execution routes, and one concrete CLI-to-protocol walkthrough. Read the [architecture contract](current.md) for CI and governance gates. Read the [source ownership map](module-map.md) for package boundaries and code owners.

## The whole system

Ergora separates static definition selection from live execution and offline checks. An operator selects from 36 bundled presets or saved definitions, freezes an immutable manifest, and chooses one explicit execution route. Workers and process owners record original attempts and receipts that offline tools can check without calling a model.

```mermaid
flowchart TB
  Templates["Bundled and saved templates\n36 presets · ergora workflow presets / lock / sync\ndefinitions.bundles · definitions.packages"]
  Freeze["Frozen selection\nergora workflow preview / freeze-manifest / prepare-from-manifest\ndefinitions.workflows · interfaces.composition_preview"]

  Templates --> Freeze

  subgraph Routes["Four explicit execution routes"]
    direction LR
    Graph["1. Standalone graph and leaf\nergora workflow run / check-input / run-input\nergora run graph inspect | leaf | recover\nagents.graphs · agents.runs"]
    Autopilot["2. Autopilot and console\nergora workflow autopilot start | advance | decide | handoff\nergora ui web · ergora ui terminal\nautopilot.engine · _scheduler · handoff"]
    Dev["3. Formal development and review\nergora run development prepare | create | start | approve\nergora run review prepare | hotspots\ndevelopment.application · runtime · Temporal DevelopmentWorkflow"]
    Train["4. Training and campaigns\nergora run training prepare | execute | evidence | cycle-*\nergora run campaign create | status | worker\ntraining.application · cycles · campaigns.workflow · Temporal ErgoraCampaign"]
  end

  Freeze --> Graph
  Freeze --> Autopilot
  Freeze --> Dev
  Freeze --> Train

  Exec["Tasks, original attempts, and workers\nProcess reaper · Budget clock · GPU pool · STOP fences\nruntime.processes · budget_clock · gpu_pool · gpu_guard"]

  Graph --> Exec
  Autopilot --> Exec
  Dev --> Exec
  Train --> Exec

  Evidence["Trusted evidence and offline checks\nergora workflow verify-manifest / verify-input\nergora run review hotspots · ergora ops reference verify\nergora ops state recovery-scope"]

  Exec --> Evidence

  Improve["Retrospectives and checked Skill adoption\nergora run retrospective · ergora run evaluation\nergora project skill adopt · improvement.*"]

  Evidence -. "selected evidence" .-> Improve
```

| Execution route | Primary CLI and UI entrypoints | Core modules | Authority and boundary |
|---|---|---|---|
| Standalone graph and leaf | `ergora workflow run`, `prepare-from-manifest`, `check-input`, `run-input`, `ergora run graph` | `agents.graphs`, `agents.runs`, `agents.invocation`, `agents.mcp` | Read-only leaves (`text-only`, `task-mcp`, `readonly-tools`). Records original attempts and leaf receipts. |
| Autopilot and console | `ergora workflow autopilot` (`start`, `advance`, `decide`, `stop`, `chat`, `handoff`), `ergora ui web`, `ergora ui terminal` | `autopilot.engine`, `autopilot._scheduler`, `autopilot.handoff`, `autopilot.supervisor` | Config-driven read-only DAG execution with sliding-window parallelism and human checkpoints. Exports non-authorizing handoffs (`execution_authorized: false`). |
| Formal development and review | `ergora run development` (`prepare`, `preview`, `create`, `start`, `approve`, `candidate-check`, `export`), `ergora run review` (`prepare`, `hotspots`, `report`) | `development.application`, `development.runtime`, `development.review`, Temporal `PreparationDAGWorkflow` / `DevelopmentWorkflow` | Six-stage delivery with owner plan approval, isolated worktrees, fixed checks, and candidate export. Standalone review packets stay read-only. |
| Training and campaigns | `ergora run training` (`prepare`, `execute`, `evidence`, `cycle-*`), `ergora run campaign` (`create`, `status`, `observe-check`, `worker`), `ergora ops gpu-pool` | `training.application`, `training.cycles`, `training.runtime`, `campaigns.application`, `campaigns.workflow` (`ErgoraCampaign`) | Separate baseline/runner registration, guarded local GPU leases, retained archives, and durable Temporal observation or wake records. |

## End-to-end example: from CLI to protocol

This walkthrough traces one small review preset from CLI commands to on-disk protocol files. It uses the bundled `engineering-review-orthogonal` preset (`ergora-orthogonal-review@1.0.1`, four read-only review leaves plus `root/gather`) against a local Git project `demo-app`. Every command runs locally with `execution_authorized: false` until you explicitly call `run-input` or `workflow run`.

```mermaid
sequenceDiagram
  autonumber
  participant Op as Operator CLI
  participant Pkg as definitions.packages
  participant Comp as definitions.workflows
  participant Runs as agents.runs and mcp
  participant Rev as development.review and ops

  Op->>Pkg: workflow lock --preset engineering-review-orthogonal
  Pkg-->>Op: workflow.lock.json (workflow-requirements v1)
  Op->>Comp: workflow install-preset + preview + freeze-manifest
  Comp-->>Op: manifest.json + composition.json + assets/ (composition-manifest v1)
  Op->>Pkg: workflow sync --source manifest-dir workflow.lock.json
  Pkg-->>Op: Cold library populated offline
  Op->>Comp: workflow prepare-from-manifest ... root/architecture
  Comp-->>Op: request.json + prompt.txt + assets/ (composition-input v1)
  Op->>Runs: workflow check-input demo-app ./leaf-input --mode text-only
  Runs-->>Op: composition-admission v1
  Op->>Runs: workflow run-input (or workflow run)
  Note over Runs: In task-mcp mode, execution saves runs/RUN_ID.scope.json before the MCP server starts
  Op->>Runs: run graph leaf
  Runs-->>Op: Original receipts under runs/RUN_ID/, runs/RUN_ID.input/, and runs/RUN_ID.protocol/
  Op->>Rev: verify-manifest, verify-input, run review hotspots, ops reference verify
  Rev-->>Op: Offline digest, AST hotspot, and reference checks
```

Follow these six steps in order:

1. Register a local Git repository, lock the preset dependencies, and install the preset into `$ERGORA_HOME`.

```bash
ergora project add demo-app --repo ./demo-repo
ergora workflow lock --preset engineering-review-orthogonal -o ./workflow.lock.json
ergora workflow install-preset engineering-review-orthogonal
```

`workflow lock` writes `workflow.lock.json` (`kind: "workflow-requirements"`, `schema_version: 1`). It records `root` (`ergora-orthogonal-review@1.0.1`), the root `grant`, `preview_sha256`, and all five exact package digests (four reviewer Agents plus the root workflow) with their embedded Skill digests.

2. Extract the preset’s exact grant and preview digest from the lock with `jq`. Use them to freeze a manifest that the same lock will accept during offline sync.

```bash
jq '.grant' ./workflow.lock.json > ./grant.json
preview_sha=$(jq -r '.preview_sha256' ./workflow.lock.json)
ergora workflow preview ergora-orthogonal-review 1.0.1 --grant ./grant.json
ergora workflow freeze-manifest ergora-orthogonal-review 1.0.1 \
  --grant ./grant.json --preview-sha256 "$preview_sha" > ./manifest-receipt.json
manifest_dir=$(jq -r '.path' ./manifest-receipt.json)
ergora workflow verify-manifest "$manifest_dir"
ERGORA_HOME=./cold-home ergora workflow sync --check \
  --source "$manifest_dir" ./workflow.lock.json
ERGORA_HOME=./cold-home ergora workflow sync \
  --source "$manifest_dir" ./workflow.lock.json
```

`workflow preview` expands six instances (`root`, `root/architecture`, `root/code-quality`, `root/correctness`, `root/test-quality`, and `root/gather`) and returns `preview_sha256`. `workflow freeze-manifest` writes `manifest.json` (`kind: "composition-manifest"`, `execution_authorized: false`), `composition.json`, and `assets/` under `$ERGORA_HOME/composition-manifests/PREVIEW_SHA256/`. `workflow sync` installs all five locked packages into a cold library directly from that local manifest directory.

3. Prepare one specialist leaf input bundle from the frozen manifest and check its digest offline.

```bash
ergora workflow prepare-from-manifest \
  "$manifest_dir" root/architecture \
  --task ./task.md --directory ./leaf-input --max-prompt-bytes 120000
ergora workflow verify-input ./leaf-input
```

`prepare-from-manifest` creates `request.json` (`kind: "composition-input"`, `execution_authorized: false`), `composition.json`, `prompt.txt`, `task.txt`, and `assets/`. `request.json` binds `preview_sha256`, `task_sha256`, `prompt_sha256`, and `prompt_bytes`. For standalone Antigravity reviewers (such as `ergora-measurement-review` in `readonly-tools` mode), repeat `--original-evidence RUN_ID INPUT_SHA256 RESULT_SHA256` to freeze exact upstream result references into `request.json`.

4. Check static admission and effective permissions for `demo-app` before calling any backend.

```bash
ergora workflow check-input demo-app ./leaf-input \
  --input-digest INPUT_DIGEST --mode text-only
```

`check-input` returns `kind: "composition-admission"` with `formal_execution_authorized: false`, `project_revision`, resolved `binding`, `context.resources` (every inherited instruction and Skill SHA-256), and `policy`. Three read-only leaf modes exist:

- `text-only`: inlines all ancestor instructions, Skills, and `task.txt` into `prompt.txt` with no file, shell, or network tools.
- `task-mcp`: on Linux/WSL2, the execution path saves a scope file before it starts the read-only MCP server. The model uses `list` and `read` to access the declared Skill attachments.
- `readonly-tools`: runs on Linux/WSL2 with Landlock for supported backends (such as `antigravity-cli` with whole-workspace read scope) so the backend inspects live checkout files read-only.

5. Execute the admitted leaf or full standalone graph, then inspect the immutable receipts under its original run ID.

```bash
ergora workflow run-input demo-app ./leaf-input \
  --input-digest INPUT_DIGEST --mode text-only
ergora run graph leaf demo-app RUN_ID
```

`run-input` reruns admission and records the run in SQLite. It copies the input bundle to `$ERGORA_HOME/runs/RUN_ID.input/`. It writes `prompt.txt`, `schema.json`, and `command.json` (`argv`) to `$ERGORA_HOME/runs/RUN_ID.protocol/`. It saves `stdout.txt`, `stderr.txt`, and structured `result.json` under `$ERGORA_HOME/runs/RUN_ID/`. To run all leaves of a supported read-only graph together, call `ergora workflow run` and read back with `ergora run graph inspect`.

6. Run offline code-review hotspot analysis and reference integrity checks without calling any model or service.

```bash
ergora run review prepare ./demo-repo --repository-id demo/router \
  --base BASE_SHA --head HEAD_SHA --requirements ./req.md --directory ./review-packet
ergora run review verify ./review-packet --sha256 PACKET_SHA256
ergora run review hotspots ./review-packet --sha256 PACKET_SHA256
ergora ops reference verify
```

`run review hotspots` inspects changed Python hunks inside the checked packet with pure-stdlib iterative AST analysis (`authority_effect: "none"`, `language_scope: "python-only"`). `ops reference verify` checks all 283 bundled v2.2 reference files offline (`runtime_started: false`).

### Protocol artifacts and schemas

| Artifact or file | Schema file | Key bound fields | Authority boundary |
|---|---|---|---|
| `workflow.lock.json` | [workflow-requirements.json](../../src/ergora/data/schemas/workflow-requirements.json) | `root`, `grant`, `preview_sha256`, `preset`, `packages[]` | Exact offline dependency lock. Grants no execution. |
| `manifest.json` | [composition-manifest.json](../../src/ergora/data/schemas/composition-manifest.json) | `root`, `grant`, `preview_sha256`, `execution_authorized: false` | Complete frozen graph and asset tree. Grants no execution. |
| `request.json` | [composition-input.json](../../src/ergora/data/schemas/composition-input.json) | `instance`, `preview_sha256`, `task_sha256`, `prompt_sha256`, optional `original_evidence[]` | Single-leaf frozen input bundle. Grants no formal approval. |
| Per-call MCP scope | [task-mcp-scope.json](../../src/ergora/data/schemas/task-mcp-scope.json) | `run_id`, `input_digest`, `instance`, `tools: ["list", "read"]`, `files` | `runs/RUN_ID.scope.json` stores the read-only attachment table for one call. The MCP server verifies the file digest and loads the table into memory. |
| Review packet (`packet.json`) and hotspots | [local-review-packet.json](../../src/ergora/data/schemas/local-review-packet.json) | `repository.{base,head,diff_base}`, `source.diff_sha256`, `changes[]`, `coverage.execution_authorized: false` | Complete local Git diff packet. `run review prepare` returns the whole-packet `packet_sha256` for `--sha256` checks. Hotspots carry `authority_effect: "none"`. |

## Definitions and execution routes

`DefinitionLibrary` stores immutable Agent and Workflow packages with complete ordinary-file asset trees. The [workflow compiler](../../src/ergora/definitions/workflows.py) resolves exact `id@version` and digest references, ancestor instructions and Skills, narrowing permissions, capacity limits, dependencies, and named ports. Structural ancestry supplies instructions and resources. Dependencies order work. Named ports pass outputs. Added resources never expand original grants.

Ergora ships 36 bundled presets (`ergora workflow presets`) covering governance, refactoring, large changes, orthogonal and domain reviews, evidence and optimization reports, retrospectives, and nineteen training-optimization directions. [Offline workflow packages](../../src/ergora/definitions/packages.py) (`workflow lock` and `workflow sync`) export and reinstall exact dependency closures without network access. `workflow plan-revisions` prepares dependency-ordered parent drafts before `workflow revise` publishes new versions. [Route preview](../../src/ergora/interfaces/composition_preview.py) (`workflow preview --admission`) checks static admission for a standalone graph, Development Task, or single leaf while keeping live readiness as `not_queried`. [Compose and freeze workflows](../definitions/workflows/compose.md) · [Workflow revisions](../definitions/workflows/revisions.md)

### Standalone graph and single-leaf calls

`ergora workflow run` runs a frozen manifest by digest with exact root inputs, one overall deadline, and a fresh run directory. Ready read-only leaves start as soon as dependencies clear and project, root, and ancestor concurrency limits allow. The [graph runner](../../src/ergora/agents/graphs.py) reserves each attempt in `run.json` before dispatch. Failure fences new dispatch by default, while STOP and expiry fence dispatch and drain owned child calls.

- **Declared branch failure**: A root workflow can name direct Agents in `completion.continue_after_failure` and declare `optional_outputs`. Normal non-zero exits (1 to 255) block hard dependents while unrelated branches finish under the same deadline. [Declared failure policy](../definitions/workflows/compose.md#continue-independent-work-after-a-declared-failure)
- A standalone `operation: "tool"` node resolves `kernel.generate` or `review.hotspots` through `agents.workflow_tools`. Supply the request through a selected root input and authorize that capability with `--allow-tool`.
- **Conditional routing and supervised pause**: `choose-agent` selects one declared sibling Agent or `none` from a checked analyzer result. With `--recoverable --pause-before-route`, the graph pauses before reservation and returns `awaiting_route_decision` so `run graph recover` can record `--route-action follow-up`, `--route-action finish`, or `--route-action select --route-branch`. Python `ergora.agents.graphs.run_graph` can also bind `fixed_follow_up=PinnedFixedReview(...)`, and `--packaging-consultation` pins `ergora-structure-reviewer@1.0.4` and `ergora-dependency-reviewer@1.0.2`. [Decide on a recommended follow-up](../definitions/workflows/compose.md#decide-on-a-recommended-follow-up)
- **Verification and FlowMap gates**: `verify-evidence` reads an original verification locator through the registered reference installation. `verify-fixed-check` waits on a separately authorized fixed-check Job before starting a pinned correctness reviewer. In `ergora-training-proposal@4.2.19`, the FlowMap gate checks source and baseline digests before reserving the profile leaf. [Gated advisory review](../definitions/workflows/compose.md#gate-an-advisory-review-on-a-completed-fixed-check) · [Training proposals](../training/proposals.md#organize-complete-proposals-around-bottlenecks)
- **Offline inspection and recovery**: `run graph inspect` opens the control database read-only and reports saved attempts, routes, and recovery witnesses. On Linux/WSL2, `run graph recover` acquires the original coordinator lock, reconstructs completed ports, and starts only unreserved ready leaves. `run graph leaf` reads the complete input, invocation prompt, `process_start`, optional DeepSeek Harness `native_usage`, and full `result.json` by exact run ID. [Leaf calls](../definitions/workflows/leaf-calls.md)
- **Native implementer calls and project sessions**: On Linux/WSL2, `ergora run agent run` supports native workspace calls through `codex`, `claude-code`, `antigravity-cli` (`agy`), and `deepseek-cli` (`dsh`). Persistent Codex project sessions freeze role, repository, backend config, and recalled memory revisions at session start. `ergora run agent continue` resumes the latest stopped parent with separate `dispatch`, `native_start`, and `run` cleanup receipts. [Agent backends](../agents/backends.md) · [Project sessions](../operations/services.md#project-native-sessions)

### Config-driven Autopilot and Supervisor

`ergora workflow autopilot` starts a workflow from a short YAML, TOML, or JSON file or a saved profile under `$ERGORA_HOME/autopilot/profiles/`. The [Autopilot engine](../../src/ergora/autopilot/engine.py) compiles and freezes the manifest, then runs read-only DAG leaves through `agents.runs` under frozen wall, inactivity, leaf, concurrency, and round budgets.

- The scheduler dispatches ready branches up to `budget.max_concurrency`. Set a checkpoint before or after a compiled Agent leaf using its full path or a unique suffix, or use `final_accept` after the round. Structural joins such as `root/gather` cannot be checkpoint targets. Configure `human_gates` or `checkpoints` at launch, or use `autopilot checkpoint` during a run. Resolve a pending card with `autopilot decide` and its `decision_id`. [Scheduler](../../src/ergora/autopilot/_scheduler.py)
- Only a `required` reviewer’s `request-changes` can start an automatic revision within `budget.max_rounds`. Auto-acceptance requires at least one `required` reviewer and `approve` from each. Advisory verdicts inform the operator. Handoff verifies receipts for every reviewer in the frozen manifest, including `advisory` reviewers.
- **Specialist subsets and evidence inputs**: For `training-optimization-specialists` (`ergora-training-specialist-proposal@1.0.1`), `specialist_selection.py` compiles the selected `specialist_groups` into derived root and fanout packages. Handoff verifies the frozen `specialist-selection.json` against the source definitions and selected groups. Operators can attach bounded UTF-8 files at start time with `--evidence-file` without storing absolute host paths in admission metadata.
- On local Linux, the same specialist preset supports `--owner-receipts` with `text-only` leaves and manual final acceptance. `_owner_receipts.py` links SHA-256-addressed steps with `previous_sha256` and publishes the committed head in `head.json`. Recovery can recommit an original pending reservation under its original clock and deadline. For these runs, export accepts only `--kind training-experiment` and binds that head.
- **Progress events, Console, and TUI**: Autopilot appends events to `events.jsonl`. `autopilot events --after SEQ --limit COUNT` reads one page. `--ndjson` changes the page's output format. Use `--stream` with `autopilot start`, `advance`, or `decide` to send live events to stderr. The Obsidian Web Console (`ergora ui web`) reads a bounded event tail through [autopilot_http](../../src/ergora/interfaces/autopilot_http.py). The terminal console (`ergora ui terminal`, backed by [Supervisor](../../src/ergora/autopilot/supervisor.py)) reads the same state.
- **Non-authorizing handoffs**: Completed runs export SHA-256-bound handoff bundles (`autopilot handoff export --kind training-experiment|development-work`) hard-pinned to `execution_authorized: false`. `autopilot handoff attach-evidence` records post-execution files with `evidence_trust_level: "operator_attestation"`, and `autopilot handoff verify` checks digests offline. Leaves requesting workspace write, shell, or network access fail closed with `workspace_handoff_required`. [Autopilot guide](../operations/autopilot.md) · [Interactive TUI](../operations/tui-and-themes.md)

### Formal development and code review

Choose `ergora run development` when a change requires an approved plan, an exact Git candidate, and trusted checks. [Development use cases](../../src/ergora/development/application.py) check the registered repository, baseline, permissions, nonrenewable budget, and optional issue, memory, shared-case (`project memory shared`), or Skill snapshots. Submission uses the `composition-task-admission` envelope and `PreparationDAGWorkflow`, which extends the bundled Temporal `DevelopmentWorkflow`. [Development execution](execution/development.md) · [Development Tasks](../development/tasks.md)

1. **`inventory`**: Inspects exact starting Git objects and writes canonical inventory sources.
2. **`plan`**: Builds the plan DAG, hashes the plan receipt, and waits for the original owner to approve that exact request via `ergora run development approve`.
3. **`work`**: Runs approved work units (`work:<unit-id>`) in isolated worktrees under declared path scopes, dependencies, and concurrency limits.
4. **`integrate`**: Combines approved work through the trusted executor and fixes the candidate Git SHA.
5. **`verify`**: Runs registered fixed checks against that candidate and checks the complete report, source binding, and process evidence.
6. **`review`**: Collects candidate-bound required and advisory reviews and returns `REVIEW_READY` with original evidence. Explicit `export` writes a local branch for human merge review.

Standalone fixed checks run on Linux/WSL2 through `ergora run development candidate-check`, `candidate-check-status`, and `candidate-check-stop`, sharing the read-only [action observer](../../src/ergora/runtime/action_observations.py) with Campaigns. Standalone PR and MR review runs without creating a Development Task through `ergora run review` (`prepare`, `collect`, `hotspots`, `prepare-input`, `verify`, `report`). [Review materials](../review/materials.md) · [Run and recover](../development/run-and-recover.md)

### Training experiments, local GPU pool, and campaigns

[Training use cases](../../src/ergora/training/application.py) separate baseline and runner registration (`baseline-preview`, `runner-preview`), experiment preparation (`prepare`), explicit managed execution (`execute`), archive inspection (`evidence`, `tracking-observe`), and exact-evidence approval (`approve`). [Execution protocol](../../src/ergora/training/execution_protocol.py) binds cross-process records, retained archives after failed runs, durable primary checkpoints before MLflow export, retained CPU profile captures, and workload-owned `training-guarded-launch-preflight` callbacks. `training.search`, `training.rounds`, and `training.cycles` run finite candidate packages and bounded controllers without advancing baselines automatically. [Training overview](../training/overview.md) · [Training execution](execution/training.md)

On Linux/WSL2, [GPU pool](../../src/ergora/runtime/gpu_pool.py) and [GPU guard](../../src/ergora/runtime/gpu_guard.py) (`ergora ops gpu-pool`) own exclusive local GPU leases, subreaper cleanup proof, and closed-journal release readback. [Cluster allocators](../../src/ergora/runtime/cluster_allocators.py) (`ergora ops cluster`) provide read-only Slurm, Kubernetes, and opt-in plugin observation for jobs, release verdicts, and quota.

On Unix, `ergora run campaign` freezes a finite DAG of up to eight tasks bound to a published project revision, Temporal scheduler, and absolute expiry (`ErgoraCampaign` in [campaigns.workflow](../../src/ergora/campaigns/workflow.py)). Supported roots cover fixed checks, managed training full results, managed screen decisions, and local GPU lease releases. Full-result roots support live wait, receipt recovery, or re-observation, and screen roots support owner notices. A supervised or foreground Worker (`worker-service` or `worker`) handles signed GitHub Actions hints (`receive-notice`), opted-in Continue-As-New (`rollover`), and bounded guarded readback. It also handles independent slot assignment (A2) and one prebound local Codex recipient wake (A1) under the original STOP fence and deadline. [Durable campaigns](../improvement/campaigns.md)

### Retrospectives, evaluation, and skill adoption

`ergora run retrospective` turns source-bound handoff evidence into checked Skill, memory, workflow, or project-document candidates. [Project memory](../../src/ergora/improvement/memory.py) (`ergora project memory`) owns SQLite revisions, validity, shared local Markdown libraries (`project memory shared`), and optional ReMe mirroring. [Evaluation](../../src/ergora/improvement/evaluation.py) (`ergora run evaluation`) freezes trusted evaluators and disjoint `train`, `validation`, and `holdout` splits, then compares full-suite snapshots locally with zero evaluator calls. Optional GEPA search (`improvement.optimization`) runs under explicit call, time, and cost bounds, and `ergora project skill adopt` explicitly advances a revision-checked active Skill head. [Improvement workflow](../improvement/workflow.md) · [Skills and evaluation](../improvement/skills-and-evaluation.md)

## Evidence, recovery, and responsibility boundaries

Control-plane SQLite is not the execution ledger. Native task and training directories keep original jobs, claims, receipts, archives, and runtime histories. Git objects, definition digests, raw-file hashes, and record digests follow [distinct identity contracts](contracts/identities.md).

State home resolution checks CLI `--home` first, then `ERGORA_HOME`, then `XDG_DATA_HOME` or Windows `LOCALAPPDATA`, and falls back to the user home directory ([State](../../src/ergora/storage/state.py)). With writers stopped, `ergora ops state recovery-scope` checks original stack paths, Git alternates, and Temporal SQLite payloads offline. `ergora ops state backup`, `verify-backup`, and `restore` coordinate offline backups. [Backup and recovery](../operations/backup-recovery.md)

Every external side effect records an attempt before sending. A lost reply stays `unknown` until reconciliation checks the original ID, History, or receipt. Restarting never authorizes duplicate execution. Budgets preserve their original clock and consumed slots across recovery. Cancellation request, STOP fence, actual process exit, durable cleanup, terminal outcome, and lease release stay distinct facts owned by their respective modules.

| Responsibility | Primary code owners |
|---|---|
| Transport and UI | [cli.main](../../src/ergora/interfaces/cli.py), [tui](../../src/ergora/interfaces/tui.py), [web.create_app](../../src/ergora/interfaces/web.py), [autopilot_http](../../src/ergora/interfaces/autopilot_http.py), [composition_preview](../../src/ergora/interfaces/composition_preview.py), [console](../../src/ergora/data/console) |
| Configuration and definitions | [catalog](../../src/ergora/configuration/catalog.py), [bindings](../../src/ergora/configuration/bindings.py), [projects](../../src/ergora/configuration/projects.py), [workflows](../../src/ergora/definitions/workflows.py), [packages](../../src/ergora/definitions/packages.py), [bundles](../../src/ergora/definitions/bundles.py) |
| Graphs, Autopilot, and runs | [graphs](../../src/ergora/agents/graphs.py), [runs](../../src/ergora/agents/runs.py), [mcp](../../src/ergora/agents/mcp.py), [autopilot.engine](../../src/ergora/autopilot/engine.py), [autopilot._scheduler](../../src/ergora/autopilot/_scheduler.py), [autopilot.handoff](../../src/ergora/autopilot/handoff.py) |
| Development and review | [development.application](../../src/ergora/development/application.py), [development.runtime](../../src/ergora/development/runtime), [review.packets](../../src/ergora/development/review/packets.py), [review.hotspots](../../src/ergora/development/review/hotspots.py), [issues](../../src/ergora/issues) |
| Training and campaigns | [training.application](../../src/ergora/training/application.py), [execution_protocol](../../src/ergora/training/execution_protocol.py), [training.cycles](../../src/ergora/training/cycles.py), [campaigns.application](../../src/ergora/campaigns/application.py), [campaigns.workflow](../../src/ergora/campaigns/workflow.py) |
| Storage, runtime, and ops | [storage](../../src/ergora/storage), [runtime.processes](../../src/ergora/runtime/processes.py), [gpu_pool](../../src/ergora/runtime/gpu_pool.py), [cluster_allocators](../../src/ergora/runtime/cluster_allocators.py), [native](../../src/ergora/native), [operations](../../src/ergora/operations) |

## Current scope vs planned work

This table separates capabilities shipped in Ergora `0.2.0` from planned work that is not yet delivered.

| Area | Shipped in `0.2.0` | Not yet delivered (planned work) |
|---|---|---|
| Workflow definitions and packages | 36 bundled presets, immutable `DefinitionLibrary`, offline `workflow lock` and `workflow sync`, frozen manifests, `plan-revisions`, and registered `operation: "tool"` capabilities. | A general subset composition spec and portable declarations for new tool implementations. |
| Standalone leaves and reviews | `text-only`, Linux `task-mcp`, and Linux Landlock `readonly-tools` modes. Frozen `--original-evidence` inputs for standalone Antigravity reviewers. Offline Python AST `run review hotspots`. | Local content-addressed storage (CAS) deduplication for review packets. |
| Autopilot and UI | Sliding-window parallel DAG execution, pluggable checkpoints, bounded HTTP event tail, compiled specialist subsets, opt-in owner receipt chains for the local Linux specialist route, non-authorizing handoffs, TUI, and Obsidian Web Console. | A durable outer loop linking proposals, separately authorized execution, and subsequent rounds. |
| Formal execution and campaigns | Six-stage Temporal delivery, fixed-check Jobs, managed training, local GPU pool and guard, read-only cluster observation, and durable Temporal campaigns. | General Repeat loops, arbitrary mixed-stage graphs, multiple native six-stage instances per task, and the executable protected human design-approval channel. |

Static definitions, preset counts, backend authentication, and CI checks do not prove model quality, real GPU speedups, or target-host execution behavior. Full native development, `task-mcp`, Landlock `readonly-tools`, and persistent Codex sessions run on Linux/WSL2. Windows supports the native control plane, static definitions, and documented Windows backends. [Supported scope](current.md) · [Windows guide](../install/windows.md) · [Current plan](../PLAN.md)

## Short source-reading route

1. Open [cli.py](../../src/ergora/interfaces/cli.py) or [web.py](../../src/ergora/interfaces/web.py) and follow one transport call into its domain owner.
2. Read `configuration.catalog`, `configuration.bindings`, and `configuration.registrations` to see effective authority and project revisions.
3. Follow `definitions.workflows.preview` and `definitions.packages.sync` to inspect compilation, freezing, and offline dependency locks.
4. Read `agents.graphs`, `agents.runs`, and `agents.mcp` for standalone graphs, leaf execution modes, and original receipts.
5. Trace `autopilot.engine`, `autopilot._scheduler`, `autopilot.handoff`, and `interfaces.autopilot_http` for Autopilot runs and handoffs.
6. Follow `development.application` through `development.native`, `PreparationDAGWorkflow`, `development.runtime.executor`, and `development.review.hotspots`.
7. Compare `training.application`, `training.execution_protocol`, `training.cycles`, `runtime.gpu_pool`, and `runtime.cluster_allocators`.
8. Trace `campaigns.workflow` (`ErgoraCampaign`) through `campaigns.readback` and `campaigns.recipient` to `agents.runs`.
9. Read `storage.state`, `runtime.processes`, `runtime.budget_clock`, and the [component change protocols](component-change-protocols.md) before editing any owner.
