# Getting Started With Ergora

English · [简体中文](zh-CN/getting-started.md) · [Documentation](README.md)

This guide uses Ergora `0.2.0` at public `main` commit `8077f92070bcb5cf2de975a42fe3bf1c0d6275ae`. Every example uses synthetic data in one project (`demo-opt`). The guide marks each output as a proposal contract, an advisory model map, a synthetic demo receipt, or a real measurement.

![Ergora quickstart terminal session](assets/demos/quickstart-flow.svg)

## 1. Quick Install

### Prerequisites

Install these tools before you install Ergora:

- Linux or WSL2 for the full guide (native Windows supports the CLI and static composition steps, described in [Windows install](install/windows.md))
- Git
- Python 3.11 or newer with `venv` and `pip`
- [Install the Codex CLI](agents/configuration.md#install-and-authenticate-agent-clis) for Section 2.5. Install it separately from the Ergora control plane. Use native login or your existing provider.

### Install Ergora from the verified commit

Clone the public repository and check out exact commit `8077f92070bcb5cf2de975a42fe3bf1c0d6275ae` so the installed package matches every preset version and digest verified below. The historical `v0.2.0` release tag remains readable under its original identity (it packages `ergora-training-proposal@4.2.18` without `training-optimization-specialists`); use [Linux/WSL2 install](install/linux.md) or [Windows install](install/windows.md) when installing a release tag or another pinned commit.

```bash
git clone https://github.com/inferiorMouse/Ergora.git
cd Ergora
git checkout --detach 8077f92070bcb5cf2de975a42fe3bf1c0d6275ae
```

Check the exact commit SHA of the checked-out tree.

```bash
git rev-parse HEAD
```

Expected output:

```text
8077f92070bcb5cf2de975a42fe3bf1c0d6275ae
```

Run the installer script for the default `control` profile.

```bash
bash scripts/install.sh
export PATH="$HOME/.local/bin:$PATH"
```

The installer creates a virtual environment in `~/.local/share/ergora-app/venv`, installs the `web` extra (`fastapi` and `uvicorn`), and writes the `ergora` launcher to `~/.local/bin/ergora`. For custom virtual environments, offline wheels, or Windows PowerShell installation, follow [Linux/WSL2 install](install/linux.md) or [Windows install](install/windows.md).

### Check the installation

Check the CLI version immediately after installation.

```bash
ergora --version
```

Expected output:

```text
0.2.0
```

Check the bundled reference archive.

```bash
ergora ops reference verify
```

Expected output fields:

```json
{
  "status": "PASS",
  "version": "2.2",
  "files": 283,
  "runtime_started": false
}
```

List the bundled workflow templates.

```bash
ergora workflow templates list
```

Expected output:

```json
{
  "templates": [
    "repository-governance",
    "large-change",
    "training-optimization"
  ]
}
```

Check the bundled composition presets (this commit packages `36` presets, including both the five-leaf `training-optimization` base root and the seven-leaf `training-optimization-specialists` root).

```bash
ergora workflow presets | python3 -c '
import json, sys
presets = json.load(sys.stdin)
selected = {
    p["id"]: {
        "root": p["root"]["id"] + "@" + p["root"]["version"],
        "coverage": p["coverage"]["kind"],
    }
    for p in presets
    if p["id"] in ("training-optimization", "training-optimization-specialists")
}
print(json.dumps({"count": len(presets), "selected": selected}, indent=2))
'
```

Expected output:

```json
{
  "count": 36,
  "selected": {
    "training-optimization": {
      "root": "ergora-training-proposal@4.2.19",
      "coverage": "generic-base"
    },
    "training-optimization-specialists": {
      "root": "ergora-training-specialist-proposal@1.0.1",
      "coverage": "specialist-fanout"
    }
  }
}
```

The installation does not start background services, contact model APIs, or request GPUs.

## 2. Start Your First Task With an Optimization Template

In this section, you use the bundled `training-optimization` template and preset on one synthetic project (`demo-opt`). You freeze the static manifest, prepare the first specialist leaf (`root/flow/map`), run that leaf with `run-input`, and read the saved `training-flow-map` result with `run graph leaf`.

```mermaid
flowchart LR
  S1["2.1 Create demo-opt repo"] --> S2["2.2 Register project + copy 11 files"]
  S2 --> S3["2.3 Install preset + freeze manifest"]
  S3 --> S4["2.4 Build task.json + check root/flow/map"]
  S4 --> S5["2.5 Run leaf + inspect saved result"]
  S3 -. "Proposal contract" .-> R1["manifest digest 175e48df"]
  S4 -. "Admission receipt" .-> R2["policy.mode=text-only"]
  S5 -. "Advisory model receipt" .-> R3["succeeded + training-flow-map"]
```

### 2.1 Create an isolated workspace and synthetic repository

Create a working directory. Set `ERGORA_HOME` to a local state directory so your real workspace stays unchanged.

```bash
export WORK_DIR="$HOME/ergora-quickstart"
export ERGORA_HOME="$WORK_DIR/ergora-home"
mkdir -p "$WORK_DIR/demo-repo"
```

Create two minimal synthetic files in `$WORK_DIR/demo-repo`.

```bash
cat > "$WORK_DIR/demo-repo/README.md" <<'EOF'
# Synthetic Optimization Demo

Minimal synthetic repository for the Ergora quick-start guide.
EOF

cat > "$WORK_DIR/demo-repo/train.py" <<'EOF'
"""Synthetic training loop placeholder for the quick-start guide."""


def run_step(batch_size: int = 8) -> float:
    return 1.0 / max(batch_size, 1)
EOF
```

Initialize a Git repository in `$WORK_DIR/demo-repo`. Commit the two synthetic files.

```bash
git -C "$WORK_DIR/demo-repo" init -q
git -C "$WORK_DIR/demo-repo" config user.name "Demo User"
git -C "$WORK_DIR/demo-repo" config user.email "demo@example.invalid"
git -C "$WORK_DIR/demo-repo" add README.md train.py
git -C "$WORK_DIR/demo-repo" commit -q -m "Add synthetic training workload"
```

### 2.2 Register the project and copy the `training-optimization` template

Register `demo-opt` in Ergora.

```bash
ergora project add demo-opt --repo "$WORK_DIR/demo-repo"
```

Check that the JSON output sets `"id"` to `"demo-opt"` and `"revision"` to `1`.

Copy the `training-optimization` contract template into `$WORK_DIR/training-task`.

```bash
ergora workflow templates copy training-optimization "$WORK_DIR/training-task"
ls -1 "$WORK_DIR/training-task"
```

Expected files in `$WORK_DIR/training-task` (11 files):

- `LOCAL-GUIDE.md`, `agent-contract.json`, `attestation.json`, `baseline.json`, `evidence.json`, `experiment.json`
- `hypothesis.md`, `negative-results.jsonl`, `result.md`, `runner-template.example.json`, `workload-contract.md`

These files are contract templates with placeholder values. Do not treat placeholder fields as real experiment measurements.

### 2.3 Install the optimization preset and freeze a static manifest

Install the bundled `training-optimization` composition preset.

```bash
ergora workflow install-preset training-optimization
```

Check the JSON output for these exact fields:

- `"id"`: `"training-optimization"`
- `"runtime"`: `"proposal-leaves"`
- `"execution_authorized"`: `false`
- `"root"`: `ergora-training-proposal` version `4.2.19` (digest `cfbda23b064e231c6e0bf0dd648aee39735fa5e3a0a357a787f40d5a01ba6a20`)

The preset imports five readonly specialist agents (`ergora-training-flow-analyst@1.1.1`, `ergora-experiment-designer@2.1.3`, `ergora-performance-analyst@2.3.2`, `ergora-kernel-designer@2.2.1`, and `ergora-measurement-reviewer@2.0.4`). Run `ergora workflow presets` at any time to check current packaged versions (including the seven-leaf `training-optimization-specialists` preset backed by `ergora-training-specialist-proposal@1.0.1`); the commands below pin `4.2.19` from commit `8077f920` for exact digest reproduction.

Write a readonly permission grant file in `$WORK_DIR/grant.json`.

```bash
cat > "$WORK_DIR/grant.json" <<'EOF'
{
  "schema_version": 1,
  "permissions": {
    "read": ["workspace", "definitions"],
    "write": [],
    "shell": false,
    "network": []
  },
  "limits": {
    "depth": 8,
    "instances": 16,
    "concurrency": 4,
    "material_bytes": 262144
  }
}
EOF
```

Preview the resolved composition graph. Save the output to `$WORK_DIR/preview.json`.

```bash
ergora workflow preview --grant "$WORK_DIR/grant.json" ergora-training-proposal 4.2.19 \
  > "$WORK_DIR/preview.json"
```

Read `preview_sha256` from `$WORK_DIR/preview.json`.

```bash
PREVIEW_SHA="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["preview_sha256"])' "$WORK_DIR/preview.json")"
echo "$PREVIEW_SHA"
```

Expected digest: `6b744d5d9c63fc990cb9a8fe79ce69156f313d720d9d549cf90f1cbf50bb9b0e`.

Freeze the static manifest from that exact preview digest.

```bash
ergora workflow freeze-manifest \
  --grant "$WORK_DIR/grant.json" \
  --preview-sha256 "$PREVIEW_SHA" \
  ergora-training-proposal 4.2.19 \
  > "$WORK_DIR/manifest-receipt.json"
```

Read the manifest path from `$WORK_DIR/manifest-receipt.json`. Check the frozen manifest offline.

```bash
MANIFEST_PATH="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["path"])' "$WORK_DIR/manifest-receipt.json")"
ergora workflow verify-manifest "$MANIFEST_PATH"
```

Expected receipt fields:

- `"digest"`: `"175e48dfa02b391f4e29eedc76cafe81968f35307e0f6139e718d35a1beba630"`
- `"manifest.execution_authorized"`: `false`

### 2.4 Build the source-bound task and prepare `root/flow/map`

Because `text-only` mode disables filesystem tools, the task file must include the exact source body and baseline hashes. Write a source-only baseline file in `$WORK_DIR/source-only-baseline.json`.

```bash
cat > "$WORK_DIR/source-only-baseline.json" <<'EOF'
{
  "kind": "synthetic-source-only-baseline",
  "entrypoint": "train.py:run_step",
  "default_batch_size": 8,
  "timing_samples": [],
  "quality_assessment": "NOT_EVALUATED"
}
EOF
```

Build `$WORK_DIR/task.json` with the exact text and SHA-256 of `train.py`, your synthetic Git commit SHA, and the baseline SHA-256.

```bash
python3 - "$WORK_DIR" <<'PY'
import hashlib, json, subprocess, sys
from pathlib import Path

work = Path(sys.argv[1])
src_path = work / "demo-repo" / "train.py"
base_path = work / "source-only-baseline.json"
src_bytes = src_path.read_bytes()
base_bytes = base_path.read_bytes()
commit = subprocess.check_output(
    ["git", "-C", str(work / "demo-repo"), "rev-parse", "HEAD"], text=True
).strip()

task = {
    "task": (
        "Map this synthetic source with line anchors. Record dependencies, "
        "unmeasured facts and the baseline fields to measure before a "
        "performance claim. Return the typed source map when the supplied "
        "code is enough. Use the supplied exact source and baseline hashes."
    ),
    "source": {
        "path": "train.py",
        "commit": commit,
        "source_sha256": hashlib.sha256(src_bytes).hexdigest(),
        "text": src_bytes.decode("utf-8"),
    },
    "baseline": {
        "raw_sha256": hashlib.sha256(base_bytes).hexdigest(),
        "document": json.loads(base_bytes.decode("utf-8")),
    },
}
(work / "task.json").write_text(json.dumps(task, indent=2) + "\n", encoding="utf-8")
PY
```

Prepare the first specialist leaf (`root/flow/map`, agent `ergora-training-flow-analyst@1.1.1`) from the frozen manifest. Set `--max-prompt-bytes` to `65536` because the complete inherited prompt with bundled Skills and `task.json` is about `40` KiB (`40997` bytes in verification).

```bash
ergora workflow prepare-from-manifest "$MANIFEST_PATH" root/flow/map \
  --task "$WORK_DIR/task.json" \
  --directory "$WORK_DIR/flow-input" \
  --max-prompt-bytes 65536 \
  > "$WORK_DIR/flow-prepare.json"
```

Read the digest from `$WORK_DIR/flow-prepare.json`. The digest includes your synthetic Git commit, so use the value from your own run. Check the input bundle and leaf admission for `demo-opt`.

```bash
INPUT_DIGEST="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["digest"])' "$WORK_DIR/flow-prepare.json")"
ergora workflow verify-input "$WORK_DIR/flow-input"
ergora workflow check-input demo-opt "$WORK_DIR/flow-input" --input-digest "$INPUT_DIGEST"
```

Check these fields in the `check-input` JSON receipt:

- `"kind"`: `"composition-admission"`
- `"role"`: `"performance-analyst"`
- `"formal_execution_authorized"`: `false`
- `"policy.mode"`: `"text-only"`

### 2.5 Run `root/flow/map` and inspect the saved result

Choose **only one** authentication route below to invoke the frozen leaf. Do not run both commands on the same step, and never put credentials in task files or repository definitions.

Check that you can run the Codex CLI in this terminal.

```bash
codex --version
```

- **Option A — Native Codex login** (omit `--codex-config`):

```bash
ergora workflow run-input demo-opt "$WORK_DIR/flow-input" \
  --input-digest "$INPUT_DIGEST" --mode text-only \
  --timeout 120 > "$WORK_DIR/flow-run.json"
```

- **Option B — Existing inference provider**. Set `CODEX_CONFIG` to the path of your local TOML file. In this terminal, set the environment variables that the file references in `env_key`.

```bash
CODEX_CONFIG="/path/to/codex.toml"
test -r "$CODEX_CONFIG" && \
ergora workflow run-input demo-opt "$WORK_DIR/flow-input" \
  --input-digest "$INPUT_DIGEST" --mode text-only \
  --codex-config "$CODEX_CONFIG" --timeout 120 > "$WORK_DIR/flow-run.json"
```

If the call fails, check `flow-run.json` for its saved run ID. An invalid configuration can prevent Ergora from creating a run. If there is an ID, read the saved run below.

Read `id` from `$WORK_DIR/flow-run.json`. Inspect the complete original run record offline with `run graph leaf`.

```bash
RUN_ID="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["id"])' "$WORK_DIR/flow-run.json")"
ergora run graph leaf demo-opt "$RUN_ID" > "$WORK_DIR/original-run.json"
```

`run graph leaf` verifies the saved input, prompt, and result. Run the script below to check the map type and its two hashes against `task.json`.

```bash
python3 - "$WORK_DIR/original-run.json" "$WORK_DIR/task.json" <<'PY'
import json
import sys

try:
    with open(sys.argv[1], encoding="utf-8") as stream:
        run = json.load(stream)
    with open(sys.argv[2], encoding="utf-8") as stream:
        task = json.load(stream)

    facts = {
        "run.status": run["run"]["status"],
        "input.available": run["input"]["available"],
        "prompt.input_compared": run["prompt"]["input_compared"],
        "result.available": run["result"]["available"],
        "formal_execution_authorized": run["formal_execution_authorized"],
    }
    if facts["run.status"] != "succeeded" or not all(
        facts[key] is True
        for key in ("input.available", "prompt.input_compared", "result.available")
    ):
        raise SystemExit(f"Run verification failed: {facts}")
    if facts["formal_execution_authorized"] is not False:
        raise SystemExit("Unexpected formal execution authorization.")

    response = json.loads(run["result"]["document"]["artifacts"]["response"])
    kind = response["kind"]
    map_text = response["map"]
    if kind != "training-flow-map" or not isinstance(map_text, str) or not map_text.strip():
        raise SystemExit("Expected a training-flow-map with a nonempty map.")

    source_sha = response["source_sha256"]
    baseline_sha = response["baseline_sha256"]
    if source_sha != task["source"]["source_sha256"] or baseline_sha != task["baseline"]["raw_sha256"]:
        raise SystemExit("Result hashes differ from task.json.")
except (OSError, KeyError, TypeError, ValueError) as error:
    raise SystemExit(f"Cannot read the saved result: {error}") from None

facts.update({"map.kind": kind, "source_sha256": source_sha, "baseline_sha256": baseline_sha})
print(json.dumps(facts, indent=2))
print("\n--- map excerpt ---")
print("\n".join(map_text.splitlines()[:6]))
PY
```

Expected output shape from a verified run (the `source_sha256` and `baseline_sha256` match your `task.json` hashes, followed by the source-anchored `train.py` map excerpt):

```text
{
  "run.status": "succeeded",
  "input.available": true,
  "prompt.input_compared": true,
  "result.available": true,
  "formal_execution_authorized": false,
  "map.kind": "training-flow-map",
  "source_sha256": "67877d55fcad00474c61b7e7ee536b89a37f36cd3dd57a963a0d852523dc00e4",
  "baseline_sha256": "b475008577afc95cba9aa4ff553a926424f791a0319c66b176e98471730a1497"
}

--- map excerpt ---
## Source and coverage

The supplied `train.py` has five lines. Its bytes match the supplied source SHA-256...
```

Check that `$WORK_DIR/demo-repo` stays clean (`git -C "$WORK_DIR/demo-repo" status --short` prints nothing). `formal_execution_authorized` stays `false`. This call produced an advisory `training-flow-map` and used no GPU. Read [Invoke and inspect one frozen workflow leaf](definitions/workflows/leaf-calls.md#call-a-prepared-leaf) for Claude Code, DeepSeek Harness, and `task-mcp` options.

### 2.6 Result types and boundaries

Every output in this quick start belongs to a specific evidence tier. Never treat a proposal contract, an advisory model map, or a synthetic demo receipt as a real GPU measurement.

| Step | Command | Result type | What this result proves | What this result does not prove |
|---|---|---|---|---|
| 2.2 | `ergora workflow templates copy training-optimization` | Template contract files | Ready-to-edit 11-file experiment layout | Real commits, hardware, or measured metrics |
| 2.3 | `ergora workflow freeze-manifest` | Frozen proposal contract | Immutable 5-specialist composition graph and digest | Execution authorization or model output |
| 2.4 | `ergora workflow check-input` | Static admission receipt | Exact leaf prompt digest and readonly permission ceilings | Model authentication, live API run, or code change |
| 2.5 | `ergora workflow run-input` and `run graph leaf` | Advisory model receipt | Saved run evidence plus a local check of the map type and both hashes against the task | Real GPU throughput, code edits, or formal training authorization |
| 5.2 | `demo.py`, `compare_runs.py`, `perfctl.py gate` | Synthetic demo receipt | Deterministic AB/BA comparison recomputation and gate format (`ELIGIBLE_FOR_HUMAN_REVIEW`) | Real GPU performance, training quality, or promotion approval |
| Next | Real runner with registered project | Real measurement | Actual paired training runs, independent quality checks, and human adoption by `evidence_sha256` | Automatic promotion without human review |

## 3. Core Capabilities: Task Input, Roles, Status, and Evidence

Section 2 ran a complete first leaf on `demo-opt`. This section explains the four core concepts that those commands exercised.

### 3.1 Task inputs and permission grants

An optimization task splits its input into two parts.

1. **Domain contract and task files**: `$WORK_DIR/training-task` holds 11 files from `training-optimization` (`workload-contract.md`, `baseline.json`, `experiment.json`, `runner-template.example.json`, `negative-results.jsonl`, and related records). `$WORK_DIR/task.json` supplies the concrete source text, commit SHA, and baseline hashes for one leaf call.
2. **Permission and budget grant**: `$WORK_DIR/grant.json` sets the ceiling for `ergora-training-proposal@4.2.19`.

In Section 2.3, `grant.json` lists `workspace` and `definitions` as the read permission limits. It sets `write` to `[]`, `shell` to `false`, and `network` to `[]`. It caps static expansion at `depth: 8`, `instances: 16`, `concurrency: 4`, and `material_bytes: 262144`. In `text-only` mode, Ergora includes the frozen material in the prompt. The mode supplies no project file, shell, or network tools. The Codex CLI still contacts the model provider. The host process retains its operating system permissions.

Read [Prepare an exact training experiment](training/prepare-experiments.md) and [Inherited resources, permissions and static budgets](definitions/workflows/permissions.md) before you edit placeholders for real hardware.

### 3.2 Execution roles and authority boundaries

`ergora-training-proposal@4.2.19` divides proposal work across five specialist leaves. Every leaf stays readonly (`policy.mode = "text-only"`).

| Leaf instance path | Agent definition | Role | Required input or review contract |
|---|---|---|---|
| `root/flow/map` | `ergora-training-flow-analyst@1.1.1` | `performance-analyst` | Reads `task` and returns a source-anchored `training-flow-map` |
| `root/analysis/design` | `ergora-experiment-designer@2.1.3` | `experiment-planner` | Reads `task` and designs an experiment plan |
| `root/analysis/profile` | `ergora-performance-analyst@2.3.2` | `performance-analyst` | Requires `flow` output (`required_flow_map: "flow"`) |
| `root/kernel/assess` | `ergora-kernel-designer@2.2.1` | `kernel-tuner` | Reads `task` and `analysis` output to assess kernel changes |
| `root/measurement/review` | `ergora-measurement-reviewer@2.0.4` | `reviewer` | Reads `flow`, `analysis`, and `kernel` (`review_requirement: "required"`) |

Proposal agents do not write repository files, run shell commands, or start training jobs. A separate registered runner executes real experiments after explicit approval. An operator approves final adoption by exact `evidence_sha256`.

```mermaid
flowchart TD
  subgraph Proposal["Read-only proposal (no file, shell, or network tools)"]
    F["root/flow/map - ergora-training-flow-analyst@1.1.1"] --> A1["root/analysis/design - ergora-experiment-designer@2.1.3"]
    F --> A2["root/analysis/profile - ergora-performance-analyst@2.3.2"]
    A1 --> K["root/kernel/assess - ergora-kernel-designer@2.2.1"]
    A2 --> K
    F --> M["root/measurement/review - ergora-measurement-reviewer@2.0.4"]
    A1 --> M
    A2 --> M
    K --> M
    M --> G["gather output: advisory proposal only"]
  end

  F -. "Section 2.5 run graph leaf" .-> MapReceipt["training-flow-map (source + baseline SHA bound)"]
  G -->|"Explicit operator contract approval"| Runner["Trusted Runner (separate authority)"]
  Runner -->|"Paired AB/BA runs"| Bundle["Content-Addressed Evidence Bundle"]
  Bundle -->|"Read-only perfctl.py gate"| Gate["Gate Receipt (evidence_sha256)"]
  Gate -->|"Manual review: promotion_approved=false"| Adopt["Exact Human Adoption"]
```

Read [Turn expert proposals into experiment contracts](training/proposals.md) and [Select an optimization specialist](training/specialists.md) to map proposals to real runners.

### 3.3 Status states and verifiable evidence receipts

Each command in Section 2 saves a JSON receipt with explicit status flags and SHA-256 digests.

```text
# demo-opt proposal and first-leaf receipt chain (Section 2.3 through Section 2.5)
preview_sha256 (6b744d5d...)
  -> manifest digest (175e48df..., execution_authorized: false)
  -> leaf input_digest (pins task.json + prompt + Skills, formal_execution_authorized: false)
  -> run graph leaf (run.status: succeeded, input.available: true, result.available: true, kind: training-flow-map)
```

Read the verification fields after you inspect the run. A saved failed run has `run.status: failed`. Its result can be unavailable. Check the saved input and prompt fields separately. When a run succeeds, use the script in Section 2.5 to check the returned map.

Read [Read training evidence and approve exact results](training/evidence-and-approval.md) for real multi-round archives and approval commands.

## 4. Key Features That Protect Real Runs

Ergora enforces the same safety rules on `demo-opt` and on production repositories.

### 4.1 Content-addressed identity and explicit confirmation

This tutorial pins exact content digests between steps so each command checks the frozen inputs that you reviewed.

- `ergora workflow freeze-manifest` requires `--preview-sha256 "$PREVIEW_SHA"`.
- This tutorial passes the optional `--input-digest "$INPUT_DIGEST"` to `check-input` and `run-input`. They check the frozen input against that digest.

Edits to the source grant or task leave the frozen copies intact. If the grant changes, preview and freeze the manifest again. Prepare a new input bundle after either change. Use the digest from each step you repeat.

### 4.2 Local console and offline operation

The control plane stores project metadata, definitions, and run receipts in `$ERGORA_HOME`. Run `ergora ui web` to open the local console against the same `demo-opt` state directory.

```bash
ergora ui web
```

If you installed without `scripts/install.sh` (for example, bare `pip install .`), install the `web` extra (`pip install '.[web]'`) before you run `ergora ui web`. `scripts/install.sh` installs `web` by default.

The console uses first-party assets with no Node build and no external CDN. Opening the console does not authenticate a model backend or start a training run. Read [Use the local console](operations/console.md) and [Diagnose and manage services](operations/services.md) for sign-in steps.

### 4.3 Separation of proposal, execution, and promotion

Ergora keeps three decisions separate so an agent message never grants approval.

1. **Proposal**: `ergora-training-proposal@4.2.19` recommends changes under readonly permissions (`training-flow-map`, plans, and reviews).
2. **Execution**: A registered trusted runner executes one approved experiment manifest.
3. **Promotion**: An operator inspects the archived evidence bundle and adopts or rejects the exact `evidence_sha256`.

Failed trials stay in `negative-results.jsonl` and retained archives so later rounds do not repeat rejected changes.

## 5. System Structure: Composition, Training, and Recovery

The `demo-opt` workflow shows how Ergora organizes static definitions, execution control, and recovery.

### 5.1 Composition inheritance, dependencies, and named ports

In Section 2.4, `root/flow/map` produced a `40`-KiB prompt because Ergora expands three graph relationships cleanly:

- **Structural inheritance**: The root workflow `ergora-training-proposal@4.2.19` attaches its instructions (`ergora-training-proposal-instructions`), two bundled Skills (`ergora-bottleneck-optimization-skill` and `ergora-library-environment-optimization-skill`), and `ergora-environment-change-record` to every child node. Child permissions can narrow parent permissions, never widen them.
- **Control dependencies**: `depends_on` orders `flow`, then `analysis`, then `kernel`, then `measurement`, then `gather`.
- **Named data ports**: `flow` passes its `result` output into `analysis` and `measurement`. `analysis` passes its `result` into `kernel` and `measurement`. `kernel` passes its `result` into `measurement`.

Read [Compose and freeze a workflow](definitions/workflows/compose.md) and [Workflow data and execution contracts](definitions/workflows/contracts.md) for custom graphs.

### 5.2 Training execution, offline CPU demo, and finite controllers

To move `demo-opt` from an advisory `training-flow-map` to real hardware, follow four explicit stages.

1. Preview and initialize a versioned baseline (`baseline.json` -> `baseline_sha256`).
2. Preview and register a trusted runner (`runner-template.example.json` -> `runner_sha256`).
3. Prepare an exact experiment manifest against those digests.
4. Submit the prepared experiment (`ergora run training start`), then run explicit managed execution (`ergora run training execute`) or authorize a finite controller with fixed budget bounds and stop observation.

To inspect the paired AB/BA comparison format without a model API or GPU, run the standalone Linux/WSL2 [offline paired-measurement demo](training/overview.md#offline-paired-measurement-demo). That demo outputs a synthetic `perfctl.py gate` receipt (`ELIGIBLE_FOR_HUMAN_REVIEW`, `quality_assessment: NOT_EVALUATED`, `promotion_approved: false`).

Each stage requires its own preview digest and explicit confirmation. Installing a preset, running a proposal leaf, or running the CPU demo does not authorize real execution. Read [Submit, execute and recover a training experiment](training/execution.md) and [Authorize and supervise a finite training controller](training/controllers.md).

### 5.3 Original-identity recovery and offline backup

Real runs can fail, time out, or lose network connectivity. `$ERGORA_HOME` stores control metadata, definitions, run slots (`runs/`), and recorded original task, run, intent, and experiment IDs. External execution `STATE` stores execution ledgers, workspaces, and the Temporal database.

- **Interrupted operations**: Recover with the original recorded ID or `intent_sha256` instead of creating a duplicate run.
- **Unsuccessful runs and experiments**: Inspect saved leaf runs with `ergora run graph leaf` and inspect unsuccessful training archives through the readonly archive reader before you change code or budget.
- **Offline backups**: Stop writers first. Run `ergora ops state backup "$BACKUP/control" --offline` and `ergora ops state verify-backup "$BACKUP/control"` to back up `$ERGORA_HOME`. For full task recovery, also archive external execution `STATE`, the Temporal database, and business Git repositories from the same offline window.

```mermaid
flowchart LR
  subgraph ControlHome["Local Control Plane (ERGORA_HOME)"]
    Defs["Static Definitions + Frozen Manifests"] --> Prep["Leaf Inputs + Saved runs/ Receipts"]
    Prep --> State["SQLite State + Original Intent IDs"]
  end

  subgraph External["External Project and Runner Boundary"]
    Repo["Project Git Repo (demo-opt)"]
    Run["Trusted Runner / Real Hardware"]
  end

  State -->|"Explicit confirmation + digest"| Run
  Repo -->|"Pinned commit + workload"| Run
  Run -->|"Evidence bundle + retained archive"| Audit["Read-Only Gate + Archive Reader"]
  Audit -->|"Original ID reconciliation / backup"| State
```

Read [Back up and restore the local task stack](operations/backup-recovery.md) and [Ergora framework tour](architecture/framework-tour.md) for the complete system map.

## 6. Next Steps and Deep References

Choose the next guide based on your target workflow.

| Goal | Reference guide |
|---|---|
| Install offline wheels or run on native Windows | [Linux/WSL2 install](install/linux.md) · [Windows install](install/windows.md) |
| Authenticate Codex, Claude Code, or DeepSeek Harness backends | [Configure and authenticate Agents](agents/configuration.md) · [Single-leaf calls](definitions/workflows/leaf-calls.md) |
| Register a real repository with trusted checks | [Register a project](projects/registration.md) |
| Run the offline CPU demo or real training experiments | [Training overview](training/overview.md) · [Prepare experiments](training/prepare-experiments.md) |
| Run formal six-stage development templates | [Follow bundled development templates](development/templates.md) |
| Collect PR/MR review evidence or run retrospectives | [Review materials](review/materials.md) · [Improvement workflow](improvement/workflow.md) |
