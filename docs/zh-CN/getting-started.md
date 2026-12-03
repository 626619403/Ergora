# Ergora 新手入门

[English](../getting-started.md) · 简体中文 · [文档索引](../README.zh-CN.md)

本指南使用公开 `main` 分支精确提交 `8077f92070bcb5cf2de975a42fe3bf1c0d6275ae` 上的 Ergora `0.2.0`。全部示例均使用同一合成项目（`demo-opt`）中的合成数据。本指南明确标出每项输出属于提案合同、参考性模型流程图、合成演示回执还是实际测量。

![Ergora 快速上手终端示范](../assets/demos/quickstart-flow.svg)

## 1. 快速安装

### 先决条件

安装 Ergora 之前，请先准备以下工具：

- Linux 或 WSL2（用于走通完整指南；原生 Windows 支持 CLI 与静态组合步骤，详见[Windows 安装](install/windows.md)）
- Git
- Python 3.11 或更新版本，且包含 `venv` 与 `pip`
- 为第 2.5 节[安装 Codex CLI](agents/configuration.md#安装与认证-agent-cli)。Codex CLI 和 Ergora 控制面分别安装。使用原生登录或已有的推理供应商。

### 从已验证提交安装 Ergora

克隆公开仓库并检出精确提交 `8077f92070bcb5cf2de975a42fe3bf1c0d6275ae`，使已安装的包与下方核验的全部预设版本及摘要一一对应。历史 `v0.2.0` 发布标签仍按其原身份读取（其中打包的是 `ergora-training-proposal@4.2.18`，不含 `training-optimization-specialists`）；如需安装发布标签或其他指定提交，请参阅[Linux/WSL2 安装](install/linux.md)或[Windows 安装](install/windows.md)。

```bash
git clone https://github.com/inferiorMouse/Ergora.git
cd Ergora
git checkout --detach 8077f92070bcb5cf2de975a42fe3bf1c0d6275ae
```

核对当前检出树的精确提交 SHA。

```bash
git rev-parse HEAD
```

预期输出：

```text
8077f92070bcb5cf2de975a42fe3bf1c0d6275ae
```

运行安装脚本，安装默认 `control` profile。

```bash
bash scripts/install.sh
export PATH="$HOME/.local/bin:$PATH"
```

安装脚本会在 `~/.local/share/ergora-app/venv` 创建虚拟环境，安装 `web` 扩展（`fastapi` 与 `uvicorn`），并在 `~/.local/bin/ergora` 写入 `ergora` 启动入口。如需自定义虚拟环境、离线 wheel 或 Windows PowerShell 安装，请参阅[Linux/WSL2 安装](install/linux.md)或[Windows 安装](install/windows.md)。

### 检查安装结果

安装完成后立即核对 CLI 版本。

```bash
ergora --version
```

预期输出：

```text
0.2.0
```

检查随包参考归档。

```bash
ergora ops reference verify
```

预期输出字段：

```json
{
  "status": "PASS",
  "version": "2.2",
  "files": 283,
  "runtime_started": false
}
```

列出随包工作流模板。

```bash
ergora workflow templates list
```

预期输出：

```json
{
  "templates": [
    "repository-governance",
    "large-change",
    "training-optimization"
  ]
}
```

核对随包组合预设（本提交包含 `36` 套预设，同时涵盖五叶 `training-optimization` 通用基线根与七叶 `training-optimization-specialists` 专项根）。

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

预期输出：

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

安装本身不会启动后台服务、连接模型 API 或申请 GPU。

## 2. 用现成优化模板启动首个任务

本节在单一合成项目（`demo-opt`）上使用随包的 `training-optimization` 模板与预设。你将冻结静态 manifest、准备首个专家叶节点（`root/flow/map`）、用 `run-input` 执行该叶节点，并用 `run graph leaf` 读取保存下来的 `training-flow-map` 结果。

```mermaid
flowchart LR
  S1["2.1 创建 demo-opt 合成仓库"] --> S2["2.2 登记项目并复制 11 个模板文件"]
  S2 --> S3["2.3 安装预设并冻结静态 manifest"]
  S3 --> S4["2.4 构建 task.json 并核验 root/flow/map"]
  S4 --> S5["2.5 执行叶节点并读取保存结果"]
  S3 -. "提案合同" .-> R1["manifest 摘要 175e48df"]
  S4 -. "准入回执" .-> R2["policy.mode=text-only"]
  S5 -. "参考性模型回执" .-> R3["succeeded + training-flow-map"]
```

### 2.1 创建隔离工作空间与合成仓库

创建工作目录，并将 `ERGORA_HOME` 指向本地状态目录，避免改动你的真实工作区。

```bash
export WORK_DIR="$HOME/ergora-quickstart"
export ERGORA_HOME="$WORK_DIR/ergora-home"
mkdir -p "$WORK_DIR/demo-repo"
```

在 `$WORK_DIR/demo-repo` 中创建两个最小合成文件。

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

在 `$WORK_DIR/demo-repo` 中初始化 Git 仓库并提交这两个合成文件。

```bash
git -C "$WORK_DIR/demo-repo" init -q
git -C "$WORK_DIR/demo-repo" config user.name "Demo User"
git -C "$WORK_DIR/demo-repo" config user.email "demo@example.invalid"
git -C "$WORK_DIR/demo-repo" add README.md train.py
git -C "$WORK_DIR/demo-repo" commit -q -m "Add synthetic training workload"
```

### 2.2 登记项目并复制 `training-optimization` 模板

在 Ergora 中登记 `demo-opt`。

```bash
ergora project add demo-opt --repo "$WORK_DIR/demo-repo"
```

检查返回的 JSON 输出中 `"id"` 为 `"demo-opt"` 且 `"revision"` 为 `1`。

将 `training-optimization` 合同模板复制到 `$WORK_DIR/training-task`。

```bash
ergora workflow templates copy training-optimization "$WORK_DIR/training-task"
ls -1 "$WORK_DIR/training-task"
```

`$WORK_DIR/training-task` 中的预期文件（共 11 个）：

- `LOCAL-GUIDE.md`、`agent-contract.json`、`attestation.json`、`baseline.json`、`evidence.json`、`experiment.json`
- `hypothesis.md`、`negative-results.jsonl`、`result.md`、`runner-template.example.json`、`workload-contract.md`

这些文件是带有占位值的合同模板。不要把占位字段当作真实实验测量结果。

### 2.3 安装优化预设并冻结静态 manifest

安装随包的 `training-optimization` 组合预设。

```bash
ergora workflow install-preset training-optimization
```

检查返回的 JSON 输出包含以下精确字段：

- `"id"`: `"training-optimization"`
- `"runtime"`: `"proposal-leaves"`
- `"execution_authorized"`: `false`
- `"root"`: `ergora-training-proposal` 版本 `4.2.19`（摘要 `cfbda23b064e231c6e0bf0dd648aee39735fa5e3a0a357a787f40d5a01ba6a20`）

该预设导入五个只读专家 Agent（`ergora-training-flow-analyst@1.1.1`、`ergora-experiment-designer@2.1.3`、`ergora-performance-analyst@2.3.2`、`ergora-kernel-designer@2.2.1` 与 `ergora-measurement-reviewer@2.0.4`）。随时运行 `ergora workflow presets` 可查看当前随包版本（包括由 `ergora-training-specialist-proposal@1.0.1` 提供的七叶 `training-optimization-specialists` 预设）；下方命令固定为提交 `8077f920` 的 `4.2.19`，以便精确复现摘要。

在 `$WORK_DIR/grant.json` 写入只读权限授予文件。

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

预览解析后的组合图，并将输出保存到 `$WORK_DIR/preview.json`。

```bash
ergora workflow preview --grant "$WORK_DIR/grant.json" ergora-training-proposal 4.2.19 \
  > "$WORK_DIR/preview.json"
```

从 `$WORK_DIR/preview.json` 读取 `preview_sha256`。

```bash
PREVIEW_SHA="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["preview_sha256"])' "$WORK_DIR/preview.json")"
echo "$PREVIEW_SHA"
```

预期摘要：`6b744d5d9c63fc990cb9a8fe79ce69156f313d720d9d549cf90f1cbf50bb9b0e`。

按该精确预览摘要冻结静态 manifest。

```bash
ergora workflow freeze-manifest \
  --grant "$WORK_DIR/grant.json" \
  --preview-sha256 "$PREVIEW_SHA" \
  ergora-training-proposal 4.2.19 \
  > "$WORK_DIR/manifest-receipt.json"
```

从 `$WORK_DIR/manifest-receipt.json` 读取 manifest 路径，并在离线状态下核验冻结后的 manifest。

```bash
MANIFEST_PATH="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["path"])' "$WORK_DIR/manifest-receipt.json")"
ergora workflow verify-manifest "$MANIFEST_PATH"
```

预期回执字段：

- `"digest"`: `"175e48dfa02b391f4e29eedc76cafe81968f35307e0f6139e718d35a1beba630"`
- `"manifest.execution_authorized"`: `false`

### 2.4 构建含源码与摘要的任务并准备 `root/flow/map`

因为 `text-only` 模式禁用文件系统读取工具，任务文件必须包含精确的源码正文与基线哈希。在 `$WORK_DIR/source-only-baseline.json` 写入纯源码基线文件。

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

生成 `$WORK_DIR/task.json`，嵌入 `train.py` 的精确正文与 SHA-256、你的合成 Git 提交 SHA 以及基线 SHA-256。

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

从冻结的 manifest 准备首个专家叶节点（`root/flow/map`，对应 `ergora-training-flow-analyst@1.1.1`）。因为包含随包 Skill 与 `task.json` 在内的完整继承提示词约 `40` KiB（实测 `40997` 字节），请将 `--max-prompt-bytes` 设为 `65536`。

```bash
ergora workflow prepare-from-manifest "$MANIFEST_PATH" root/flow/map \
  --task "$WORK_DIR/task.json" \
  --directory "$WORK_DIR/flow-input" \
  --max-prompt-bytes 65536 \
  > "$WORK_DIR/flow-prepare.json"
```

从 `$WORK_DIR/flow-prepare.json` 读取输入摘要。摘要包含本地合成仓库的 Git 提交，请使用本次运行返回的值。核验输入包与 `demo-opt` 的叶节点准入条件。

```bash
INPUT_DIGEST="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["digest"])' "$WORK_DIR/flow-prepare.json")"
ergora workflow verify-input "$WORK_DIR/flow-input"
ergora workflow check-input demo-opt "$WORK_DIR/flow-input" --input-digest "$INPUT_DIGEST"
```

检查 `check-input` JSON 回执中的以下字段：

- `"kind"`: `"composition-admission"`
- `"role"`: `"performance-analyst"`
- `"formal_execution_authorized"`: `false`
- `"policy.mode"`: `"text-only"`

### 2.5 运行 `root/flow/map` 并检查保存的原结果

从下面两种认证方式中**只选一种**运行冻结叶节点，不要在同一轮重复执行两条命令，也不要将凭据写入任务文件或仓库定义。

在当前终端检查能否运行 Codex CLI。

```bash
codex --version
```

- **方式 A —— 原生 Codex 登录**（省略 `--codex-config`）：

```bash
ergora workflow run-input demo-opt "$WORK_DIR/flow-input" \
  --input-digest "$INPUT_DIGEST" --mode text-only \
  --timeout 120 > "$WORK_DIR/flow-run.json"
```

- **方式 B · 已有推理供应商**。将 `CODEX_CONFIG` 设为本机 TOML 文件的路径。在当前终端设置文件中 `env_key` 引用的环境变量。

```bash
CODEX_CONFIG="/path/to/codex.toml"
test -r "$CODEX_CONFIG" && \
ergora workflow run-input demo-opt "$WORK_DIR/flow-input" \
  --input-digest "$INPUT_DIGEST" --mode text-only \
  --codex-config "$CODEX_CONFIG" --timeout 120 > "$WORK_DIR/flow-run.json"
```

如果调用失败，先检查 `flow-run.json` 是否有保存的运行 ID。配置无效时，Ergora 可能在创建运行之前就退出。如果有 ID，请按下方步骤读取这次运行。

从 `$WORK_DIR/flow-run.json` 读取本次运行 `id`，并用 `run graph leaf` 离线核验完整的原始运行记录。

```bash
RUN_ID="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["id"])' "$WORK_DIR/flow-run.json")"
ergora run graph leaf demo-opt "$RUN_ID" > "$WORK_DIR/original-run.json"
```

`run graph leaf` 校验保存的输入、提示词和结果。运行下方脚本，检查流程图类型，并将两个摘要与 `task.json` 比对。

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

实跑通过后的预期输出结构（其中的 `source_sha256` 与 `baseline_sha256` 应与你的 `task.json` 哈希一致，随后输出锚定 `train.py` 的源码分析摘录）：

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

核对 `$WORK_DIR/demo-repo` 保持干净（`git -C "$WORK_DIR/demo-repo" status --short` 无输出）。`formal_execution_authorized` 保持 `false`。本次调用产出的是供参考的 `training-flow-map`，未使用任何 GPU。如需使用 Claude Code、DeepSeek Harness 或 `task-mcp` 模式，详见[单叶调用手册](definitions/workflows/leaf-calls.md#调用准备好的叶)。

### 2.6 结果类型与边界

快速开始中的每项输出都属于明确的证据层级。切勿将提案合同、参考性模型流程图或合成演示回执当作真实 GPU 测量结果。

| 步骤 | 命令 | 结果类型 | 该结果证明什么 | 该结果不证明什么 |
|---|---|---|---|---|
| 2.2 | `ergora workflow templates copy training-optimization` | 模板合同文件 | 可直接填写的 11 文件实验结构 | 真实提交、硬件环境或实测指标 |
| 2.3 | `ergora workflow freeze-manifest` | 冻结提案合同 | 不可变的 5 专家组合图与精确摘要 | 执行授权或模型输出 |
| 2.4 | `ergora workflow check-input` | 静态准入回执 | 精确叶节点提示词摘要与只读权限上限 | 模型认证、在线 API 运行或代码改动 |
| 2.5 | `ergora workflow run-input` 与 `run graph leaf` | 参考性模型回执 | 已保存的运行证据，以及对流程图类型和两个任务摘要的本地校验 | 真实 GPU 吞吐、仓库修改或正式训练授权 |
| 5.2 | `demo.py`、`compare_runs.py`、`perfctl.py gate` | 合成演示回执 | 可确定复算的 AB/BA 比较结果与门禁格式（`ELIGIBLE_FOR_HUMAN_REVIEW`） | 真实 GPU 性能、训练质量或采用批准 |
| 下一步 | 已登记项目上的可信运行器 | 实际测量 | 真实配对训练运行、独立质量检查与按 `evidence_sha256` 人工采用 | 未经人工审查的自动采用 |

## 3. 核心功能：任务输入、运行角色、状态与证据

第 2 节在 `demo-opt` 上完成了首个叶节点的端到端运行与回读。本节沿同一案例拆解上述命令涉及的四项核心概念。

### 3.1 任务输入与权限授予

一项优化任务把输入明确分为两部分。

1. **领域合同与任务文件**：`$WORK_DIR/training-task` 包含 `training-optimization` 复制出的 11 个文件（`workload-contract.md`、`baseline.json`、`experiment.json`、`runner-template.example.json`、`negative-results.jsonl` 及配套记录）。`$WORK_DIR/task.json` 为单次叶调用提供精确源码正文、提交 SHA 与基线哈希。
2. **权限与预算授予**：`$WORK_DIR/grant.json` 为 `ergora-training-proposal@4.2.19` 设定权限与展开上限。

第 2.3 节的 `grant.json` 将读取权限上限设为 `workspace` 和 `definitions`。它将 `write` 设为 `[]`、`shell` 设为 `false`、`network` 设为 `[]`。静态展开上限为 `depth: 8`、`instances: 16`、`concurrency: 4` 和 `material_bytes: 262144`。在 `text-only` 模式下，Ergora 将冻结材料纳入提示词。该模式不提供项目文件、Shell 或联网工具。Codex CLI 仍会连接模型供应商。宿主进程保留原有的操作系统权限。

在把占位符替换为真实硬件配置前，先阅读[准备精确训练实验](training/prepare-experiments.md)与[继承资源、权限与静态预算](definitions/workflows/permissions.md)。

### 3.2 运行角色与权限边界

`ergora-training-proposal@4.2.19` 将提案分析拆分给五个专家叶节点，每个叶节点都保持只读（`policy.mode = "text-only"`）。

| 叶节点实例路径 | Agent 定义 | 角色 | 必需输入或审查契约 |
|---|---|---|---|
| `root/flow/map` | `ergora-training-flow-analyst@1.1.1` | `performance-analyst` | 读取 `task`，返回锚定源码的 `training-flow-map` |
| `root/analysis/design` | `ergora-experiment-designer@2.1.3` | `experiment-planner` | 读取 `task`，设计实验方案 |
| `root/analysis/profile` | `ergora-performance-analyst@2.3.2` | `performance-analyst` | 依赖 `flow` 输出（`required_flow_map: "flow"`） |
| `root/kernel/assess` | `ergora-kernel-designer@2.2.1` | `kernel-tuner` | 读取 `task` 与 `analysis` 输出，评估内核改动 |
| `root/measurement/review` | `ergora-measurement-reviewer@2.0.4` | `reviewer` | 读取 `flow`、`analysis` 与 `kernel`（`review_requirement: "required"`） |

提案 Agent 不写仓库文件、不执行 Shell 命令，也不启动训练作业。真实实验由独立登记的可信运行器在显式批准后执行，最终采用则由操作员按精确 `evidence_sha256` 批准。

```mermaid
flowchart TD
  subgraph Proposal["只读提案（无文件、Shell 或联网工具）"]
    F["root/flow/map - ergora-training-flow-analyst@1.1.1"] --> A1["root/analysis/design - ergora-experiment-designer@2.1.3"]
    F --> A2["root/analysis/profile - ergora-performance-analyst@2.3.2"]
    A1 --> K["root/kernel/assess - ergora-kernel-designer@2.2.1"]
    A2 --> K
    F --> M["root/measurement/review - ergora-measurement-reviewer@2.0.4"]
    A1 --> M
    A2 --> M
    K --> M
    M --> G["gather 汇总输出：仅限参考性提案"]
  end

  F -. "第 2.5 节 run graph leaf" .-> MapReceipt["training-flow-map（绑定源码与基线 SHA）"]
  G -->|"操作员显式批准实验合同"| Runner["可信运行器（独立执行权限）"]
  Runner -->|"配对 AB/BA 运行"| Bundle["内容寻址证据包"]
  Bundle -->|"只读 perfctl.py gate"| Gate["门禁回执（evidence_sha256）"]
  Gate -->|"人工复核：promotion_approved=false"| Adopt["精确人工采用"]
```

要将提案映射为真实可信运行器实验，继续阅读[把专家提案转为实验合同](training/proposals.md)与[选择优化专家](training/specialists.md)。

### 3.3 状态与可核验的证据回执

第 2 节中的每条命令都保存带明确状态标志和 SHA-256 摘要的 JSON 回执。

```text
# demo-opt 提案与首叶执行回执链（第 2.3 节至第 2.5 节）
preview_sha256 (6b744d5d...)
  -> manifest digest (175e48df..., execution_authorized: false)
  -> leaf input_digest (pins task.json + prompt + Skills, formal_execution_authorized: false)
  -> run graph leaf (run.status: succeeded, input.available: true, result.available: true, kind: training-flow-map)
```

读取运行记录后，检查其中的校验字段。已保存的失败运行会显示 `run.status: failed`。结果可能不可用。分别检查已保存的输入和提示词。运行成功时，用第 2.5 节的脚本校验返回的流程图。

真实多轮归档与批准命令见[读取训练证据并批准精确结果](training/evidence-and-approval.md)。

## 4. 保护真实运行的核心特性

Ergora 在 `demo-opt` 与真实生产仓库上执行相同的安全规则。

### 4.1 内容寻址身份与显式确认

本教程在各步骤之间锁定精确的内容摘要，使每条命令都校验你审查过的冻结输入。

- `ergora workflow freeze-manifest` 要求传入 `--preview-sha256 "$PREVIEW_SHA"`。
- 本教程为 `check-input` 和 `run-input` 传入可选参数 `--input-digest "$INPUT_DIGEST"`。两条命令用该摘要校验冻结输入。

编辑源授权文件或任务文件后，冻结副本仍可读取。授权变化时，重新预览并冻结清单。任一源文件变化后，都要重新准备输入包。使用每个重跑步骤返回的摘要。

### 4.2 本地控制台与离线运行

控制平面将项目元数据、定义与运行回执保存在 `$ERGORA_HOME`。运行 `ergora ui web` 即可针对同一个 `demo-opt` 状态目录打开本地控制台。

```bash
ergora ui web
```

如果你未通过 `scripts/install.sh` 安装（例如裸装 `pip install .`），运行 `ergora ui web` 前需先安装 `web` 扩展（`pip install '.[web]'`）；`scripts/install.sh` 默认已包含 `web`。

控制台全部使用一等本地资源，无需 Node 构建，也不访问外部 CDN。打开控制台不会认证模型后端，也不会启动训练运行。登录与服务管理步骤见[使用本地控制台](operations/console.md)与[诊断和管理服务](operations/services.md)。

### 4.3 提案、执行与采用分离

Ergora 将三类决定彼此隔离，因此任何 Agent 消息都不会自动授予批准。

1. **提案**：`ergora-training-proposal@4.2.19` 在只读权限下给出优化建议（`training-flow-map`、实验方案与测量审查）。
2. **执行**：已登记的可信运行器按单份批准后的实验 manifest 执行。
3. **采用**：操作员审阅归档证据包，并按精确 `evidence_sha256` 决定采用或拒绝。

失败尝试会保留在 `negative-results.jsonl` 与本地归档中，防止后续轮次重复已被否决的方案。

## 5. 系统结构：组合、训练与恢复

`demo-opt` 工作流展示了 Ergora 如何组织静态定义、执行控制与故障恢复。

### 5.1 组合继承、依赖与命名端口

在第 2.4 节中，`root/flow/map` 生成了约 `40` KiB 的提示词，因为 Ergora 显式展开了三类图关系：

- **结构继承**：根工作流 `ergora-training-proposal@4.2.19` 将自身说明（`ergora-training-proposal-instructions`）、两个随包 Skill（`ergora-bottleneck-optimization-skill` 与 `ergora-library-environment-optimization-skill`）以及 `ergora-environment-change-record` 完整附加到每个子节点。子节点权限只能收窄，不能放宽。
- **控制依赖**：`depends_on` 规定执行顺序为 `flow`、`analysis`、`kernel`、`measurement` 与 `gather`。
- **命名数据端口**：`flow` 将 `result` 传入 `analysis` 与 `measurement`；`analysis` 将 `result` 传入 `kernel` 与 `measurement`；`kernel` 将 `result` 传入 `measurement`。

自定义工作流图见[组合并冻结工作流](definitions/workflows/compose.md)与[工作流数据与执行合同](definitions/workflows/contracts.md)。

### 5.2 训练执行、离线 CPU 演示与有限控制器

将 `demo-opt` 从参考性 `training-flow-map` 推进到真实硬件，需要按四个显式阶段依次完成。

1. 预览并初始化版本化基线（`baseline.json` -> `baseline_sha256`）。
2. 预览并登记可信运行器（`runner-template.example.json` -> `runner_sha256`）。
3. 基于上述摘要准备精确实验 manifest。
4. 显式提交已准备实验（`ergora run training start`），再启动受管执行（`ergora run training execute`），或授权带固定预算上限与停止观测的有限控制器。

若想在不依赖模型 API 与 GPU 的条件下核对配对 AB/BA 比较格式，可在 Linux/WSL2 上运行独立的[离线配对测量演示](training/overview.md#离线配对测量演示)。该演示会输出合成的 `perfctl.py gate` 回执（`ELIGIBLE_FOR_HUMAN_REVIEW`、`quality_assessment: NOT_EVALUATED`、`promotion_approved: false`）。

每个阶段都需要各自的预览摘要和显式确认。安装预设、运行提案叶节点或运行 CPU 演示都不会授予真实执行权限。详见[提交、执行并恢复训练实验](training/execution.md)与[授权并监管有限训练控制器](training/controllers.md)。

### 5.3 原身份恢复与离线备份

真实运行可能失败、超时或断网。`$ERGORA_HOME` 保存控制元数据、定义、运行槽位（`runs/`）以及原始任务、运行、意图与实验 ID；外部执行 `STATE` 目录保存执行账本、工作区与 Temporal 数据库。

- **中断恢复**：使用原记录 ID 或 `intent_sha256` 恢复，而不是另起重复运行。
- **未成功运行与实验**：先用 `ergora run graph leaf` 核查保存的叶运行记录，并通过只读归档读取器检查未成功的训练归档，再决定是否调整代码或预算。
- **离线备份**：先停止所有写入方，再运行 `ergora ops state backup "$BACKUP/control" --offline` 与 `ergora ops state verify-backup "$BACKUP/control"` 备份 `$ERGORA_HOME`。完整任务恢复还需在同一离线窗口归档外部执行 `STATE`、Temporal 数据库与业务 Git 仓库。

```mermaid
flowchart LR
  subgraph ControlHome["本地控制平面（ERGORA_HOME）"]
    Defs["静态定义与冻结 manifest"] --> Prep["叶输入与保存的 runs/ 回执"]
    Prep --> State["SQLite 状态与原始意图 ID"]
  end

  subgraph External["外部项目与运行器边界"]
    Repo["项目 Git 仓库（demo-opt）"]
    Run["可信运行器 / 真实硬件"]
  end

  State -->|"显式确认与精确摘要"| Run
  Repo -->|"固定提交与工作负载"| Run
  Run -->|"证据包与保留归档"| Audit["只读门禁与归档读取器"]
  Audit -->|"原身份对账与离线备份"| State
```

完整系统结构见[备份与恢复本地任务栈](operations/backup-recovery.md)与[框架结构图与运行路径](architecture/framework-tour.md)。

## 6. 下一步与深层参考

按你的下一步目标进入对应参考指南。

| 目标 | 参考指南 |
|---|---|
| 准备离线 wheel 或在原生 Windows 上运行 | [Linux/WSL2 安装](install/linux.md) · [Windows 安装](install/windows.md) |
| 认证 Codex、Claude Code 或 DeepSeek Harness 后端 | [配置并认证 Agent](agents/configuration.md) · [单叶调用手册](definitions/workflows/leaf-calls.md) |
| 登记真实仓库与可信检查 | [登记项目](projects/registration.md) |
| 运行离线 CPU 演示或真实训练实验 | [训练概览](training/overview.md) · [准备精确实验](training/prepare-experiments.md) |
| 运行正式六阶段开发模板 | [内置模板旅程](development/templates.md) |
| 采集 PR/MR 审查证据或执行复盘改进 | [审查材料](review/materials.md) · [改进工作流](improvement/workflow.md) |
