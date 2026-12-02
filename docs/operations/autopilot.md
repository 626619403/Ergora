# Config-Driven Autopilot and Template Supervisor

English · [简体中文](../zh-CN/operations/autopilot.md) · [Documentation](../README.md)

`ergora workflow autopilot` lets you start a workflow from a 3–5 line YAML, TOML, or JSON file (or a saved reusable profile), run proposal and independent review nodes automatically under frozen budgets and manifests, insert manual `human` checkpoints on any DAG node before or during a run, and converse with a persistent Template Supervisor.

## 1. Quick Start: 4-Line Config

Write a minimal config file (YAML, TOML, or JSON):

```yaml
project: demo-opt
workflow: training-optimization
goal: Profile forward-pass bottlenecks and propose a paired A/B plan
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

All `ergora workflow autopilot` subcommands support unique prefix completion (for example, `ergora wo au p l` runs `ergora workflow autopilot profile list`).

## 2. Default Automation and Pluggable Checkpoints

By default:

- Every read-only DAG leaf runs automatically (`default_gate: auto`) through frozen manifests (`prepare-manifest`) and per-leaf inputs (`prepare-from-manifest`), verifying structured results and SHA-256 receipts through `agent_runs.inspect_run` and passing upstream evidence bodies to downstream leaves.
- When an independent reviewer leaf returns a change-request verdict (such as `request-changes` or `needs-changes`), Autopilot automatically loops into the next revision round up to `budget.max_rounds`, threading reviewer feedback into downstream prompts.
- Reviewer verdicts fail closed: if a reviewer omits an explicit approval verdict, Autopilot pauses for human acceptance even if `auto_accept: true` is configured.
- The run pauses at `final_accept` (`status: awaiting_acceptance`) with a structured `acceptance_report` so the operator performs final sign-off.

To pause at any intermediate DAG node (before, after, or both), configure `human_gates` or `checkpoints` in your config or pass `--human-gate` at launch:

```yaml
project: demo-opt
workflow: training-optimization
goal: Profile and review kernel candidates
mode: text-only
budget:
  wall_seconds: 1800
  leaf_timeout_seconds: 300
  max_rounds: 3
  checkpoint_ttl_seconds: 3600
routing:
  backend: codex
  model: gpt-5.4
  effort: high
  codex_config: ~/.codex/config.toml
  review_backend: claude-code
  review_model: claude-sonnet-4-6
  review_effort: high
  allow_provider_switch: true
  backend_reason: Independent cross-provider review
human_gates:
  - kernel/assess
  - final_accept
checkpoints:
  analysis/profile:
    mode: human
    when: after
inputs:
  context_files:
    - docs/perf-notes.md
```

Target names match either a full leaf path (`root/kernel/assess`), a unique suffix (`kernel/assess`), or `final_accept`.

## 3. Inspect, Decide, Adjust Checkpoints, and Stop

Every paused run emits a pending decision card with a unique `decision_id` (preventing duplicate or stale approvals) and optional expiration timestamp (`checkpoint_ttl_seconds`):

```bash
# Inspect state, pending decision card, and leaf receipts
ergora workflow autopilot status RUN_ID

# Approve, request targeted revision, or abort the pending checkpoint
ergora workflow autopilot decide RUN_ID approve --decision-id DECISION_ID --note "Proceed"
ergora workflow autopilot decide RUN_ID revise --decision-id DECISION_ID --note "Include batch=8 variance"
ergora workflow autopilot decide RUN_ID abort --note "Switching workload"

# Dynamically add or remove a checkpoint under the original run identity
ergora workflow autopilot checkpoint RUN_ID kernel/assess --mode human --when before
ergora workflow autopilot checkpoint RUN_ID kernel/assess --mode auto

# Continue a run launched with --no-advance, or halt any active/paused run immediately
ergora workflow autopilot advance RUN_ID
ergora workflow autopilot stop RUN_ID --reason "Operator halted experiment"
```

## 4. Converse with the Template Supervisor

Instead of running individual subcommands, talk directly to the persistent Template Supervisor (`$ERGORA_HOME/autopilot/sessions/`) in English or Chinese:

```bash
ergora workflow autopilot chat --profile opt-train
```

Or send a single structured turn (JSON-clean when `--json` is passed):

```bash
ergora workflow autopilot chat --session sup-opt --profile opt-train -m "start Optimize memory footprint" --json
```

Inside `ergora ui terminal`, the same Supervisor session backs `/autopilot <message>` and persists `/goal` contracts across restarts (`--resume SESSION_ID`).

Supported Supervisor directives include `profiles`, `use profile <name>`, `load config <path>`, `save profile <name>`, `start [goal]`, `advance`, `status`, `pause [before|after] <node>`, `auto <node>`, `approve [note]`, `revise <note>`, `stop [reason]`, and `abort [reason]` (matching Chinese directives are also accepted; see the Simplified Chinese guide for the full Chinese command table).

## 5. Security and Permission Boundaries

- **Zero secrets in configs**: Autopilot rejects credential-named keys (such as `api_key`, `token`, `secret`, `password`, `authorization`) anywhere in configs or saved profiles, rejects YAML anchors/aliases, rejects non-JSON native types, and refuses symlinked config paths.
- **Repository-contained inputs**: `inputs.task_file` and `inputs.context_files` must be ordinary repository-relative paths with no `..` traversal or intermediate symlinks, bounded by per-file (`64 KiB`) and combined (`256 KiB`) limits.
- **No silent privilege escalation**: Autopilot executes strictly within read-only leaf admission (`text-only` or `task-mcp`). If a workflow reaches a leaf requesting workspace `write`, `shell`, or `network` permissions, Autopilot fails closed with `workspace_handoff_required` and directs you to formal authorization (`ergora run development`). Graphs containing `tool`, `choose-agent`, `verify-evidence`, or `verify-fixed-check` nodes fail closed at start and should run via `ergora workflow run`.
- **Budget and TTL enforcement**: Neither Autopilot nor the Supervisor can exceed frozen `budget.wall_seconds`, `budget.max_rounds`, or `budget.checkpoint_ttl_seconds`.
- **Non-blocking live control and lost-parent recovery**: `stop` and `checkpoint` update run control state without waiting on an in-flight leaf process; `stop` signals active leaves through `stop_requested` (`stopping` → `stopped`) and permanently blocks further `advance`. Before spawning any leaf backend, Autopilot persists the exact `agent_run_id` and `input_digest` (`status: dispatched`); if the driver process exits unexpectedly, a later `advance` inspects only that original attempt and holds `needs_reconciliation` rather than blindly dispatching a duplicate backend process.
