# Config-Driven Autopilot and Template Supervisor

English · [简体中文](../zh-CN/operations/autopilot.md) · [Documentation](../README.md)

`ergora workflow autopilot` lets you start a workflow from a 3–5 line YAML, TOML, or JSON file (or a saved reusable profile), run proposal and independent review nodes automatically under frozen budgets and manifests, insert manual `human` checkpoints on compiled Agent leaves or at `final_accept` before or during a run, observe live execution progress across CLI, TUI, and Web Console, hand accepted proposals to explicit training or development preparation, and converse with a persistent Template Supervisor.

## 1. Quick Start: 4-Line Config

Write a minimal config file (YAML, TOML, or JSON):

```yaml
project: demo-opt
workflow: training-optimization-specialists
goal: Profile forward-pass bottlenecks and propose a paired A/B plan
budget:
  wall_seconds: 1800
```

`training-optimization-specialists` (`ergora-training-specialist-proposal@1.0.4`) is the default preset for parallel bottleneck screening. Use `ergora workflow presets` to inspect the exact root and validated `coverage` offline.

To focus on a known bottleneck subset instead of running all four domain groups (the default when `specialist_groups` is omitted), set top-level `specialist_groups`, optionally paired with `inputs.source_excerpts` and `inputs.carryover_blockers`:

```yaml
project: demo-opt
workflow: training-optimization-specialists
specialist_groups: [kernels-compile, parallel-memory]
goal: Eliminate recompilation churn and reclaim activation memory headroom
budget:
  wall_seconds: 1800
```

Save it once as a reusable profile under `$ERGORA_HOME/autopilot/profiles/` and launch any run with one command:

```bash
ergora workflow autopilot profile save opt-train ./autopilot.yaml
ergora workflow autopilot start --profile opt-train --goal "Reduce attention latency"
```

You can also launch directly from a file without saving a profile:

```bash
ergora workflow autopilot start ./autopilot.yaml
```

For a local Linux specialist run, `--owner-receipts` records original reservations, retained attempts and final acceptance. Use the exact `training-optimization-specialists` preset in `text-only` mode with manual final acceptance. Approve or revise with the current `--decision-id`. The training handoff records the committed owner head and still requires separate formal execution authorization.

```bash
ergora workflow autopilot start --profile opt-train --owner-receipts --no-advance
```

Use a trusted local control home. New dispatch and reservation recovery require the original Linux boot and monotonic clock domain. You can still inspect the original run and issue STOP after a clock change.

To attach an external operator-selected read-only UTF-8 evidence file at start time (for example, freezing inputs and inspecting admission with `--no-advance` before running leaves):

```bash
ergora workflow autopilot start --profile opt-train --evidence-file ./baseline.json --no-advance
```

`--evidence-file` is an explicit local operator CLI option (repeatable) for ordinary regular UTF-8 files: it rejects symlinks (including ancestor symlinks), NUL bytes, and oversized inputs (sharing the `64 KiB` per-file and `256 KiB` combined context snapshot limits). At start time it freezes the raw UTF-8 bytes, size, and SHA-256 into the run snapshot, while admission metadata records only the safe filename, size, and SHA-256—never an absolute host path. YAML `inputs.context_files` remains strictly repository-relative, and `ergora workflow autopilot handoff attach-evidence` remains reserved for post-execution handoff evidence.

All `ergora workflow autopilot` subcommands support unique prefix completion (for example, `ergora wo au p l` runs `ergora workflow autopilot profile list`).

### Frozen resources for each leaf

A graph can share one digest-addressed copy of each frozen attachment across its leaves. A leaf's input identifies its permitted Skill attachments and operator evidence by URI, size, SHA-256 and provenance. Task MCP lists those URIs and serves bounded reads with `next_offset`. Keep the original inventory with the run for recovery. Standalone exports carry their own resources, as do the leaf-local inputs required by Antigravity's Landlock sandbox.

For `engineering-review-orthogonal`, attach a bundled domain Skill to the correctness reviewer at admission.

```bash
ergora workflow autopilot start review.json --leaf-skill root/correctness=ergora-pretraining-reviewer
```

In a config or saved profile, use `"leaf_skills": {"root/correctness": "ergora-pretraining-reviewer"}`. Each full Agent leaf path accepts one ID or a list. Repeating the flag adds to the configured selection. Each leaf loads its distinct IDs in sorted order.

The run freezes each complete tree once. Its admission record lists the Skill ID, tree digest and run-relative path for each selected leaf. Only that leaf receives the instructions and attachment handles under its read grant. Text-only and readonly-tools prompts inline supporting files. Task MCP exposes them by URI. Admission checks the complete prompt against the leaf’s byte limit. Advance and retry verify the frozen trees before dispatch. Standalone exports include the complete workflow for independent verification. The backend receives the selected prompt and, in Task MCP mode, its permitted URIs.

### Run a specialist benchmark

Set `loop.feedback_node` to `root/measurement/review` and specify the metric, comparison and target. In `loop.benchmark`, freeze the job request, seed, allowed candidate digests, baseline, workload, quality oracle, constraints and unit. A local request pins the driver's SHA-256. A Kubernetes request pins the image digest and sets zero retries. At start, pass the matching `--allow-tool job.local` or `--allow-tool job.k8s`. This adds a single tool slot at `root/benchmark`. The specialist Agent leaves retain read-only permissions.

For each measured round, the checkpoint reads the original successful job output and recomputes the mean of the candidate column in the paired samples. It checks the independent review, quality result, scoring window and drift from the seed baseline before advancing the incumbent on a strict improvement. Baseline drift tolerance defaults to zero.

Two consecutive gains below 1% with a target gap above 10%, or two consecutive out-of-memory trials hitting the same wall, flag a stall. An explicitly granted diagnostic can use the next ordinary round with a 180–300 second timeout, subject to the remaining budget. A verified diagnostic bound must cover every admitted candidate under the frozen constraints. When the design and independent review corroborate that bound, status and the accepted handoff carry `loop_stop_reason` set to `ceiling_reached` and a `decision_card` with the incumbent, physical bottleneck and possible constraint relaxations.

## 2. Default Automation, Concurrency, Timeout Semantics, and Checkpoints

By default:

- Every read-only DAG leaf runs automatically (`default_gate: auto`) through frozen manifests (`prepare-manifest`) and per-leaf inputs (`prepare-from-manifest`), verifying structured results and SHA-256 receipts through `agent_runs.inspect_run` and passing upstream evidence bodies to downstream leaves.
- Independent ready DAG branches can execute in parallel up to `budget.max_concurrency` (bounded by the frozen workflow graph's dependency edges and per-ancestor concurrency limits).
- Execution mode supports `text-only` (default), `task-mcp`, and `readonly-tools`. Use `readonly-tools` only when each leaf has the whole `workspace` read grant and a backend with native read-only inspection tools.
- Leaf execution separates **inactivity tolerance** from **hard wall caps**:
  - The default inactivity timeout is 600 seconds for proposal presets and 1,200 seconds for review presets. Output activity resets this timer.
  - `budget.leaf_timeout_seconds` is an optional explicit hard upper bound per leaf when you want to cap total single-leaf runtime regardless of ongoing output.
  - Both are always bounded by the remaining run-level `budget.wall_seconds` budget.
- Reviewer leaves default to `review_requirement: required`. Only a required reviewer’s `request-changes` verdict triggers automatic revision. Autopilot carries the feedback into the next round if `budget.max_rounds` allows it.
- `auto_accept: true` requires at least one `required` reviewer and an explicit `approve` verdict from every required reviewer. An `advisory` verdict can inform the operator without triggering revision or blocking auto-acceptance. Handoff still verifies receipts for every reviewer in the frozen manifest, including advisory reviewers.
- By default, the run pauses at `final_accept` (`status: awaiting_acceptance`) with a structured `acceptance_report` so the operator performs final sign-off.

To pause before or after a compiled Agent leaf, or at both points, configure `human_gates` or `checkpoints` in your config or pass `--human-gate` at launch:

```yaml
project: demo-opt
workflow: training-optimization-specialists
goal: Profile and review optimization candidates
mode: text-only
budget:
  wall_seconds: 1800
  inactivity_timeout_seconds: 600
  leaf_timeout_seconds: 900
  max_concurrency: 2
  max_rounds: 3
  checkpoint_ttl_seconds: 3600
human_gates:
  - design/synthesize
  - final_accept
checkpoints:
  probe/inventory:
    mode: human
    when: after
inputs:
  context_files:
    - docs/perf-notes.md
```

At launch and during a run, specify a full Agent leaf path (`root/design/synthesize`), a unique suffix (`design/synthesize`), or `final_accept`. The final checkpoint occurs after the round. Structural joins such as `root/gather` cannot be checkpoint targets.

This example uses each leaf's definition-selected backend, model, and effort. If Codex leaves need a custom inference provider, set `routing.codex_config` to the Codex TOML path. This supplies inference fields to Codex leaves while the workflow still determines backend selection and tool permissions. Create `docs/perf-notes.md` in the registered checkout or replace it with an existing repository-relative file. [Codex inference settings](../definitions/workflows/leaf-calls.md#call-a-prepared-leaf)

## 3. Inspect, Stream Progress, Decide, Adjust Checkpoints, and Stop

Every paused run emits a pending decision card with a unique `decision_id` (preventing duplicate or stale approvals) and optional expiration timestamp (`checkpoint_ttl_seconds`). Structured lifecycle events—including leaf dispatch, periodic elapsed heartbeats, parallel branch states, checkpoint pauses, and terminal receipts—are appended to `events.jsonl` and surfaced through the `events` feed, CLI live progress streaming, and the TUI live Autopilot panel:

```bash
# Inspect state, pending decision card, and leaf receipts (optionally with recent events)
ergora workflow autopilot status RUN_ID --events

# Read structured progress events (dispatch, heartbeats, completions; supports --after and --ndjson)
ergora workflow autopilot events RUN_ID --after 0

# Stream live progress to stderr during start or advance while stdout stays clean JSON
ergora workflow autopilot start --profile opt-train \
  --inactivity-timeout 600 --max-concurrency 2 --stream --stream-format human

# Approve, request targeted revision, or abort the pending checkpoint
ergora workflow autopilot decide RUN_ID approve --decision-id DECISION_ID --note "Proceed"
ergora workflow autopilot decide RUN_ID revise --decision-id DECISION_ID --note "Include batch=8 variance"
ergora workflow autopilot decide RUN_ID abort --note "Switching workload"

# Dynamically add or remove a leaf checkpoint under the original run identity
ergora workflow autopilot checkpoint RUN_ID design/synthesize --mode human --when before
ergora workflow autopilot checkpoint RUN_ID design/synthesize --mode auto

# Continue a run launched with --no-advance, or halt any active/paused run immediately
ergora workflow autopilot advance RUN_ID --stream
ergora workflow autopilot stop RUN_ID --reason "Operator halted experiment"
```

Exit-code and failure-reporting semantics across `start`, `advance`, and `status`:

- **`start` and `advance`**: exit with code **`1`** when the resulting run status is `failed` or `expired` in both `--format json` (default) and `--format human`, while still emitting the complete JSON run payload on `stdout` in JSON mode. When `--stream --stream-format human` is enabled, failure and expiration events also include bounded, sanitized `error=...` details on `stderr`.
- **`status`**: purely observes an existing run and exits with code **`0`** whenever the run state is read successfully (in either `--format json` or `--format human`), even when that run's recorded status is `failed` or `expired`.

## 4. Converse with the Template Supervisor

Instead of running individual subcommands, talk directly to the persistent Template Supervisor (`$ERGORA_HOME/autopilot/sessions/`) in English or Chinese:

```bash
ergora workflow autopilot chat --profile opt-train
```

Or send a single structured turn (JSON-clean when `--json` is passed):

```bash
ergora workflow autopilot chat --session sup-opt --profile opt-train -m "start Optimize memory footprint" --json
```

Inside `ergora ui terminal`, the same Supervisor session backs `/autopilot <message>`, refreshes the TUI live Autopilot status panel during active runs, and persists `/goal` contracts across restarts (`--resume SESSION_ID`).

Supported Supervisor directives include `profiles`, `use profile <name>`, `load config <path>`, `save profile <name>`, `start [goal]`, `advance`, `status`, `pause [before|after] <node>`, `auto <node>`, `approve [note]`, `revise <note>`, `stop [reason]`, and `abort [reason]` (matching Chinese directives are also accepted; see the Simplified Chinese guide for the full Chinese command table).

## 5. Web Console Autopilot Dashboard

The local Web Console (`ergora ui web`, see [Web Console](console.md)) exposes the same Autopilot state and Supervisor sessions over `/api/autopilot/*`:

- **Run list, profiles, and live detail**: manage saved profiles (`/api/autopilot/profiles`), launch or browse Autopilot runs by project (`GET` / `POST /api/autopilot/runs`), and inspect node progress, concurrency status, and leaf receipts (`GET /api/autopilot/runs/{run_id}`).
- **Checkpoint approval cards**: when a run pauses at a leaf checkpoint or `final_accept`, the dashboard renders the pending decision card with `approve`, `revise`, and `abort` actions bound to the exact `decision_id` compare-and-swap token (`POST /api/autopilot/runs/{run_id}/decide`).
- **Live control**: advance runnable runs (`POST /api/autopilot/runs/{run_id}/advance`), toggle `human`/`auto` checkpoints for a leaf or `final_accept` under the original run identity (`POST /api/autopilot/runs/{run_id}/checkpoint`), and trigger immediate `STOP` (`POST /api/autopilot/runs/{run_id}/stop`) without waiting on an in-flight leaf.
- **Supervisor chat panel**: converse with persistent bilingual Supervisor sessions directly from the browser (`GET /api/autopilot/sessions`, `POST /api/autopilot/chat`) while sharing state with CLI and TUI sessions.

All mutating `/api/autopilot/*` requests retain the Web Console's same-origin check and `X-Ergora-Request: 1` guard.

## 6. Proposal-to-Execution Handoff and Evidence Return

Export an accepted proposal and give the receiving project its handoff ID. After authorized work finishes, attach its evidence and verify the returned packet path.

```bash
ergora workflow autopilot handoff export RUN_ID --kind training-experiment
ergora workflow autopilot handoff list RUN_ID
ergora workflow autopilot handoff inspect RUN_ID HANDOFF_ID
ergora workflow autopilot handoff attach-evidence RUN_ID HANDOFF_ID \
  --evidence-file ./artifacts/paired-ab-report.json --correctness passed
ergora workflow autopilot handoff verify PACKET_PATH
```

Use `--kind development-work` for a development proposal. The commands return JSON, and `verify` exits 1 if the packet is stale or mismatched. `--correctness passed` records operator attestation. The formal runner's original acceptance remains the source for trusted execution evidence.

The CLI uses the `ergora.autopilot.handoff` APIs below.

1. **Export a cryptographically bound handoff bundle (`export_execution_handoff`)**:
   - Accepts only runs in a verified terminal accepted state (`status == "completed"` with a matching accepted `acceptance_report`). Any `awaiting_acceptance`, `aborted`, `stopped`, `running`, or `needs_reconciliation` run is rejected fail-closed.
   - Re-verifies the frozen workflow manifest and every recorded leaf receipt's SHA-256 against its on-disk `result.json` via `agent_runs.inspect_run`, failing closed if any receipt is missing, symlinked, or tampered.
   - Supports two explicit target kinds, both hard-pinned to **`execution_authorized: false`**:
     - A `training-experiment` handoff binds the accepted run, frozen manifest, verified leaf receipts, proposed workload and budget. Its `experiment.json` scaffold records `contract_approved: false`. Authorize the benchmark Job separately. [Bounded rounds](../training/controllers.md)
     - A `development-work` handoff binds the run ID, verified planning, contract and review receipts, repository-relative `allowed_paths`, acceptance criteria and constraints. Prepare and authorize the draft in the project’s development workflow. Ergora can collect standalone review materials and run registered candidate checks. [Review materials](../review/materials.md) · [Candidate checks](../development/run-and-recover.md#run-registered-fixed-checks-on-an-exported-candidate)
   - Writes an immutable canonical JSON bundle with `handoff_sha256` atomically under `$ERGORA_HOME/autopilot/runs/<run_id>/handoffs/<handoff_id>.json` (and an optional validated `output_dir/handoff.json`). Use `list_handoffs` and `inspect_handoff` to verify stored bundles on read.

2. **Attach real execution evidence and feed the next round (`attach_execution_evidence` / `verify_evidence_packet`)**:
   - After an operator explicitly runs and validates the experiment or development work unit through the applicable training or project development workflow, pass an `EvidenceSubmission(evidence_files=..., correctness_passed=..., metrics=..., summary=...)` to `attach_execution_evidence(state, run_id, handoff_id, submission)` with regular evidence files (non-symlink across the entire ancestor chain, `<= 4 MiB` each, bounded count) and finite JSON `metrics`.
   - Every evidence packet explicitly records `"evidence_trust_level": "operator_attestation"` and `"operator_attestation": {"correctness_passed": ..., "verified_by_training_readback": false, ...}` in both the packet body and `next_round_inputs["extra"]`, making clear that `correctness_passed` is caller-supplied operator attestation and SHA-256 verifies file integrity only—not independent training-runner readback.
   - Atomically writes an immutable `evidence-<id>.json` packet under the run's `handoffs/` directory and returns a ready-to-feed `next_round_inputs` payload (`context_files` for repo-relative UTF-8 artifacts + `extra` binding exact `handoff_id`, `handoff_sha256`, `evidence_sha256`, `correctness_passed`, `evidence_trust_level`, `operator_attestation`, and `metrics`) that can be passed directly into `ergora.autopilot.profiles.normalize_config(...)` and the next Autopilot round.
   - `verify_evidence_packet(packet_path)` independently re-checks the packet digests, `next_round_inputs` bindings, and every referenced evidence file's on-disk SHA-256 and non-symlink status.

## 7. Security and Permission Boundaries

- **Zero secrets in configs and metrics**: Autopilot rejects credential-named keys (such as `api_key`, `token`, `secret`, `password`, `authorization`) anywhere in configs, saved profiles, or attached evidence metrics, rejects YAML anchors/aliases, rejects non-JSON native types and non-finite `NaN`/`Infinity` numbers, and refuses symlinked paths.
- **Repository-contained inputs**: `inputs.task_file` and `inputs.context_files` must be ordinary repository-relative paths with no `..` traversal or intermediate symlinks, bounded by per-file (`64 KiB`) and combined (`256 KiB`) limits.
- **No silent privilege escalation**: Agent calls execute within read-only leaf admission (`text-only`, `task-mcp`, or `readonly-tools`). If a workflow reaches a leaf requesting workspace `write`, `shell`, or `network` permissions, Autopilot fails closed with `workspace_handoff_required` and offers the abort action. Obtain workspace authorization in the project’s development workflow. A granted job tool can execute its frozen request. Graphs containing `choose-agent`, `verify-evidence`, or `verify-fixed-check` nodes fail closed at start and should run via `ergora workflow run`.
- **Handoff authority**. Exports record `execution_authorized: false`. The receiving project authorizes a benchmark Job or candidate check under its own grant.
- **Budget and TTL enforcement**: Neither Autopilot nor the Supervisor can exceed frozen `budget.wall_seconds`, `budget.inactivity_timeout_seconds`, `budget.leaf_timeout_seconds`, `budget.max_concurrency`, `budget.max_rounds`, or `budget.checkpoint_ttl_seconds`.
- **Non-blocking live control and lost-parent recovery**: `stop` and `checkpoint` update run control state without waiting on in-flight leaf processes; `stop` signals active leaves through `stop_requested` (`stopping` → `stopped`) and permanently blocks further `advance`. Before spawning any leaf backend, Autopilot persists the exact `agent_run_id` and `input_digest` (`status: dispatched`); if the driver process exits unexpectedly, a later `advance` inspects only that original attempt and holds `needs_reconciliation` rather than blindly dispatching a duplicate backend process.

[Bounded rounds, Job grants and metric feedback](../training/controllers.md)

## Route and recover review leaves

Set `routing.node_overrides` by compiled leaf path. An entry such as `root/review: {backend: codex, model: YOUR_MODEL_ID}` selects that leaf’s backend and model. Use a path from the expanded workflow and a model supported by the selected backend.

For a preset with runtime `review-leaves`, defaults are 3,600 seconds for the run, 1,200 seconds of inactivity and one round. Use `ergora workflow autopilot start CONFIG --review-packet DIR` with the directory containing `packet.json`. This is the output of `ergora run review prepare`, or the `material/` subdirectory from `ergora run review collect`. Autopilot verifies the packet digest and freezes the requirements, evidence and diff within the context limits (64 KiB per file, 256 KiB total). It lists unchanged context paths by name.

After a failed read-only Agent leaf, use `ergora workflow autopilot advance RUN_ID --retry-failed` to retry eligible leaves under the original budget and reuse verified completed siblings. A partial review remains incomplete.
