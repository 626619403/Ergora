# CLI Reference

English · [简体中文](../zh-CN/reference/cli.md) · [Documentation](../README.md)

This page lists the command groups in Ergora `v0.1.0` with UI extensions. Run `ergora <group> --help` or `ergora <group> <subcommand> --help` to inspect every flag on your installed binary.

## 1. Global Options and Output Contracts

Every `ergora` invocation accepts these top-level options before the subcommand:

```bash
ergora [--version] [--home HOME] <command> [args...]
```

- `--version`: Print the installed package version (`0.1.0`) and exit `0`.
- `--home HOME`: Override `ERGORA_HOME` (default `~/.local/share/ergora`) for one command.

Output and exit-code rules:

1. **Clean non-TTY output**: When stdout is not a TTY, `ergora` emits zero ANSI escape codes.
2. **Structured JSON receipts**: Machine-oriented commands write one valid JSON object to stdout and diagnostics to stderr.
3. **Explicit exit codes**:
   - `0`: Command completed (note that read-only inspection commands such as `ergora composition inspect-run` return `0` even when the inspected historical run has `run.status: "failed"`).
   - `2`: Usage error, missing subcommand on non-TTY bare `ergora`, or rejected static validation.
   - Non-zero (`1` or command-specific): Runtime error, admission rejection, digest mismatch, or failed model invocation.

## 2. Setup, State, and Diagnostics

| Command | Purpose | Key Flags |
|---|---|---|
| `ergora doctor` | Check Python version, state directory, projects, and optional extras | `--json` |
| `ergora status` | Show active project summary, runs count, and theme | `--project`, `--json` |
| `ergora resume` | List recent sessions for a project | `--project`, `--json` |
| `ergora reference verify` | Check the bundled v2.2 reference archive (`283` files) offline | — |
| `ergora tools list` | List built-in agent and support component definitions | — |
| `ergora tools profiles` | Show installation profile recipes (`control`, `development`, `research`) | — |
| `ergora tools routing-profiles` | List five built-in multi-provider routing presets and model catalog | — |
| `ergora tools doctor` | Check registered project tool readiness | Project ID |
| `ergora state info` | Inspect database schema version (`6`) without mutating state | — |
| `ergora state backup` | Create an offline checked backup of `$ERGORA_HOME` | `--offline` |
| `ergora state verify-backup` | Check an offline backup directory digest and structure | Backup path |
| `ergora state restore` | Restore a checked backup into an empty original `$ERGORA_HOME` | `--offline` |
| `ergora state recovery-scope` | Inspect recovery scope for a formal task | `--task`, `--expected` |
| `ergora services` | Inspect and manage local control-plane and reference services | Subcommand `--help` |

Read [Backup and recovery](../operations/backup-recovery.md) and [Diagnose and manage services](../operations/services.md) for operational details.

## 3. Interactive UI, TUI, and Themes

| Command | Purpose | Key Flags |
|---|---|---|
| `ergora serve` | Start the local Obsidian Dark web console on loopback (`127.0.0.1`) | `--port` |
| `ergora console` | Alias for `ergora serve` | `--port` |
| `ergora tui` | Start the inline streaming terminal UI | `--project`, `-p`, `-c`, `-r`, `--mode`, `--model`, `--goal`, `--yes`, `--animation-mode`, `--banner`, `--allow-shell` |
| `ergora keymap` | Show, override, or reset keyboard shortcuts in `keybindings.json` | `--set`, `--reset`, `--json` |
| `ergora theme show` | Show Obsidian palette and brand metadata | `--json` |
| `ergora theme animations` | List all 26 built-in animations and custom packs | `--scene`, `--json` |
| `ergora theme banner` | Preview one monochrome or colored startup banner | `--scene`, `--mode`, `--rate`, `--seed`, `--color`, `--json` |
| `ergora theme import-gif` | Convert a local GIF into a local `$ERGORA_HOME` animation pack | `--scene`, `--id`, `--title`, `--cols`, `--max-frames`, `--fps` |
| `ergora pet catalog` | List curated `awesome-codex-pet` slugs | `--theme`, `--json` |
| `ergora pet install` | Install one local pet pack from a curated slug or local `pet.json` directory | `target`, `--from-dir`, `--slug`, `--cols`, `--timeout` |
| `ergora pet list` / `preview` | List installed local packs or preview one pack | `--id`, `--scene`, `--color`, `--json` |

Read [Interactive TUI, Console Shortcuts, and Themes](../operations/tui-and-themes.md) for interactive usage.

## 4. Projects and Issues

| Command | Purpose | Key Flags |
|---|---|---|
| `ergora project add` | Register a Git repository as an Ergora project | `--repo` |
| `ergora project list` / `show` | List projects or show current revision and bindings | Project ID |
| `ergora project bind` | Save a typed tool or issue-tracker binding for one revision | `--binding`, `--revision` |
| `ergora project role-bindings` | Show per-role backend, model, and effort matrix for a project | `--template` |
| `ergora project bind-roles` | Preview or atomically apply multi-role bindings by revision and digest | `--profile`, `--template`, `--set`, `--tool-model`, `--tool-effort`, `--revision`, `--dry-run`, `--preview-sha256` |
| `ergora issue show` | Read one GitHub or GitLab issue as read-only context | Project ID, issue number |
| `ergora issue capture` | Save one immutable content-addressed issue snapshot | `--revision` |
| `ergora issue snapshots` / `snapshot` | List saved snapshots or read one snapshot by SHA-256 | `--limit`, `--after` |
| `ergora issue link-task` / `links` | Explicitly bind a saved issue snapshot to a formal task | `--creation-sha256`, `--revision`, `--reason` |

Read [Register a project](../projects/registration.md) and [Project issues](../projects/issues.md).

## 5. Templates, Workflows, and Composition

| Command | Purpose | Key Flags |
|---|---|---|
| `ergora templates list` | List bundled templates (`repository-governance`, `large-change`, `training-optimization`) | — |
| `ergora templates copy` | Copy one template bundle and `agent-contract.json` into a target directory | Template ID, target path |
| `ergora templates agents` | Inspect role capability requirements for a template | Template ID |
| `ergora composition presets` | List bundled composition presets | — |
| `ergora composition install-preset` | Import a preset workflow and its versioned specialist agents | Preset ID |
| `ergora composition list` / `show` | List or inspect stored workflow composition definitions | `--material` |
| `ergora composition preview` | Resolve graph expansion and permissions under a grant (`preview_sha256`) | `--grant`, `--admission` |
| `ergora composition freeze-manifest` | Freeze an immutable static manifest bound to `--preview-sha256` | `--grant`, `--preview-sha256` |
| `ergora composition verify-manifest` | Check a frozen manifest digest offline | Manifest path |
| `ergora composition prepare-from-manifest` | Assemble one specialist leaf input bundle and digest | `--task FILE`, `--directory`, `--max-prompt-bytes` |
| `ergora composition verify-input` | Check a prepared leaf input bundle offline | Input directory |
| `ergora composition check-input` | Run static admission checks for one project and leaf input | `--input-digest`, `--mode`, `--backend`, `--model`, `--effort`, `--use-project-bindings`, `--routing-profile`, `--allow-provider-switch`, `--backend-reason`, `--codex-config` |
| `ergora composition run-input` | Invoke one admitted leaf under strict read-only policy | `--input-digest`, `--mode`, `--backend`, `--model`, `--effort`, `--use-project-bindings`, `--routing-profile`, `--allow-provider-switch`, `--backend-reason`, `--codex-config`, `--timeout` |
| `ergora composition inspect-run` | Inspect original input, prompt, and result receipts for one run ID | `--max-result-bytes` |
| `ergora composition revise` / `plan-revisions` | Revise versioned definitions and inspect downstream impact | `--base-digest`, `--document`, `--check`, `--impact` |

Read [Getting Started](../getting-started.md) and [Single-leaf calls](../definitions/workflows/leaf-calls.md).

## 6. Formal Tasks, Agents, Training, and Campaigns

| Command Group | Primary Commands | Purpose |
|---|---|---|
| `ergora task` | `prepare`, `preview`, `create`, `creation`, `start`, `status`, `approve`, `cancel`, `export` | Preview, create, run, and recover formal six-stage development tasks |
| `ergora agent` | `definition`, `run`, `sessions`, `session`, `continue`, `stop`, `runs`, `output` | Manage specialist Agent definitions and invoke registered backends (`--prompt FILE`) |
| `ergora training` | `baseline-preview`, `init-baseline`, `runner-preview`, `register-runner`, `prepare`, `start`, `execute`, `cancel`, `stop-status` | Manage versioned baselines, trusted runners, paired experiments, and finite controllers |
| `ergora kernel` | `plan`, `prepare`, `list`, `run`, `status` | Run bounded native kernel campaigns (`ForgeKernel`) |
| `ergora gpu-pool` | `inspect`, `request`, `cancel`, `release`, `reconcile`, `close` | Manage explicit local GPU leases with subreaper protection |
| `ergora campaign` | `preview`, `create`, `status`, `observe-check`, `record-acceptance`, `receive-notice`, `rollover`, `stop`, `worker` | Run durable multi-task Temporal campaigns and fixed-check goals |

Read [Training overview](../training/overview.md), [Formal tasks](../development/tasks.md), and [Durable campaigns](../improvement/campaigns.md).

## 7. Review, Handoff, Memory, Skills, and Research

| Command Group | Primary Commands | Purpose |
|---|---|---|
| `ergora review` | `prepare`, `collect`, `read-source`, `prepare-input`, `verify-input`, `prepare-finding`, `verify`, `read`, `report` | Build offline Git/PR review packets, check findings, and export evidence reports |
| `ergora handoff` | `verify`, `read` | Check and inspect structured handoff packets by SHA-256 |
| `ergora retrospective` | `prepare`, `prepare-memory`, `prepare-workflow`, `prepare-document`, `check*`, `export*`, `apply-document` | Convert checked findings into source-bound Skill, memory, workflow, or doc candidates |
| `ergora memory` | `list`, `catalog`, `search`, `save`, `history`, `delete`, `restore`, `sync`, `shared` | Store and retrieve project memory in SQLite or optional ReMe HTTP |
| `ergora skill` | `import`, `list`, `export`, `adopt`, `rollback`, `optimize`, `optimizations` | Manage versioned Skills and bounded GEPA candidate optimization |
| `ergora evaluation` | `register`, `run`, `list`, `show`, `compare` | Run paired evaluation suites and compare candidate metrics |
| `ergora research` | `run`, `list`, `show`, `cancel`, `proposal`, `review`, `schedule`, `worker` | Collect bounded explicit-URL source snapshots and review proposals |

Read [Review materials](../review/materials.md) and [Improvement workflow](../improvement/workflow.md).
