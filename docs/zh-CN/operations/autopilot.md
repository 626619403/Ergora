# 配置化 Autopilot 与模板监管者

[English](../../operations/autopilot.md) · 简体中文 · [文档目录](../../README.zh-CN.md)

`ergora workflow autopilot` 支持通过 3–5 行 YAML、TOML 或 JSON 配置（或保存后的可复用配置档）一键启动工作流：在冻结清单与预算上限内**默认自动提出并自动独立审查**，允许在运行前或运行中对**任意 DAG 节点**插入 `human` 人工检查点，并提供中英双语持久化**模板监管者**对话入口。

## 1. 快速上手：4 行配置

编写一份极简配置文件（支持 `.yaml`、`.yml`、`.toml` 或 `.json`）：

```yaml
project: demo-opt
workflow: training-optimization
goal: 分析前向计算瓶颈并提出配对 A/B 优化方案
budget:
  wall_seconds: 1800
```

保存为 `$ERGORA_HOME/autopilot/profiles/` 下的可复用配置档，之后单命令即可启动任务：

```bash
ergora workflow autopilot profile save opt-train ./autopilot.yaml
ergora workflow autopilot start --profile opt-train --goal "降低注意力层延迟"
```

也可以直接从文件启动而无需预先保存配置档：

```bash
ergora workflow autopilot start ./autopilot.yaml
```

`ergora workflow autopilot` 的全部子命令均支持唯一前缀补全（例如 `ergora wo au p l` 等价于 `ergora workflow autopilot profile list`）。

## 2. 默认全自动与可插拔节点检查点

默认行为如下：

- 所有只读 DAG 叶节点默认自动流转（`default_gate: auto`），底层通过冻结清单（`prepare-manifest`）与逐叶冻结输入包（`prepare-from-manifest`）执行，并通过 `agent_runs.inspect_run` 校验原结构化结果与 SHA-256 回执后，将上游正文证据传递给后继叶节点。
- 当独立审查节点返回需修改结论（如 `request-changes`、`needs-changes`）时，Autopilot 会在 `budget.max_rounds` 上限内自动携带审稿意见开启下一轮修订。
- 审稿结论采用 fail-closed 原则：若审查节点未给出显式通过结论，即便配置了 `auto_accept: true`，Autopilot 也会停下等待人工验收。
- 所有叶节点完成后默认停在最终验收门禁 `final_accept`（`status: awaiting_acceptance`），生成结构化 `acceptance_report` 供操作者最终确认。

如需在任意中间 DAG 节点（执行前 `before`、执行后 `after` 或前后 `both`）暂停等待人工决策，可在配置文件中使用 `human_gates` / `checkpoints`，或在启动时传入 `--human-gate`：

```yaml
project: demo-opt
workflow: training-optimization
goal: 分析瓶颈并评估算子优化方案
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
  backend_reason: 独立跨模型审查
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

节点目标支持完整路径（`root/kernel/assess`）、唯一后缀（`kernel/assess`）或 `final_accept`。

## 3. 查看状态、决策、运行中调整检查点与停止

每次在人工检查点暂停时，Autopilot 都会生成携带唯一 `decision_id`（防止重复或过期提交）和可选过期时间（`checkpoint_ttl_seconds`）的待决策卡片：

```bash
# 查看运行状态、待决策卡片与各叶节点原回执
ergora workflow autopilot status RUN_ID

# 对当前暂停检查点执行通过、退回修订或中止
ergora workflow autopilot decide RUN_ID approve --decision-id DECISION_ID --note "同意推进"
ergora workflow autopilot decide RUN_ID revise --decision-id DECISION_ID --note "补充 batch=8 方差数据"
ergora workflow autopilot decide RUN_ID abort --note "切换工作负载"

# 在运行中按原运行身份动态插入或移除任意节点的检查点
ergora workflow autopilot checkpoint RUN_ID kernel/assess --mode human --when before
ergora workflow autopilot checkpoint RUN_ID kernel/assess --mode auto

# 推进 --no-advance 启动的运行，或随时人工 STOP 任意未结束运行
ergora workflow autopilot advance RUN_ID
ergora workflow autopilot stop RUN_ID --reason "操作者主动中止实验"
```

## 4. 与模板监管者对话

如果不希望手动记忆子命令，可以直接与持久化的模板监管者（存储在 `$ERGORA_HOME/autopilot/sessions/`）用中文或英文对话，由它自动推进并在需要决策时主动提示：

```bash
ergora workflow autopilot chat --profile opt-train
```

也可以发送单轮非交互指令（加 `--json` 输出结构化 JSON 回执）：

```bash
ergora workflow autopilot chat --session sup-opt --profile opt-train -m "启动 优化显存占用" --json
```

在 `ergora ui terminal` 中，同一套持久化监管者会话同时支撑 `/autopilot <指令>` 命令与 `/goal` 目标锁定契约的跨重启持久化（通过 `--resume SESSION_ID` 自动恢复）。

常用监管者对话指令包括：`配置列表` / `profiles`、`使用配置 <名>` / `use profile <name>`、`读取配置 <路径>` / `load config <path>`、`保存配置 <名>` / `save profile <name>`、`启动 [目标]` / `start [goal]`、`继续` / `advance`、`需要我决策` / `status`、`在 <节点> 前暂停` / `pause [before|after] <node>`、`自动 <节点>` / `auto <node>`、`同意 [备注]` / `approve [note]`、`修改 <意见>` / `revise <note>`、`停止 [原因]` / `stop [reason]`、`取消 [原因]` / `abort [reason]`。

## 5. 安全与权限边界

- **配置零密钥**：严禁在配置文件或已保存配置档中写入密钥字段（如 `api_key`、`token`、`secret`、`password`、`authorization`）；同时拒绝 YAML 锚点/别名、非 JSON 原生类型与符号链接配置文件。
- **上下文文件限仓内读取**：`inputs.task_file` 与 `inputs.context_files` 必须为仓库内普通相对路径，禁止 `..` 越界与中间符号链接，并受单文件（`64 KiB`）与总计（`256 KiB`）大小限制。
- **绝不静默扩权**：Autopilot 仅执行只读叶准入（`text-only` / `task-mcp`）。遇到申请工作区 `write`、`shell` 或 `network` 权限的叶节点时会自动 fail-closed（`workspace_handoff_required`），提示转交正式开发授权（`ergora run development`）。包含 `tool`、`choose-agent`、`verify-evidence` 或 `verify-fixed-check` 节点的图会在启动前拒收，需改用 `ergora workflow run`。
- **预算与超时硬约束**：Autopilot 与模板监管者均不能绕过冻结的 `budget.wall_seconds`、`budget.max_rounds` 与 `budget.checkpoint_ttl_seconds` 上限。
- **运行中无阻塞控制与失联恢复**：`stop` 与 `checkpoint` 均在推进锁之外立即登记控制意图，不会被正在运行的叶进程阻塞；`stop` 通过 `stop_requested` 通知底层回收子进程（`stopping` → `stopped`）并永久禁止再次推进。每次派发后端前，Autopilot 会先持久化具体 `agent_run_id` 与 `input_digest`（`status: dispatched`）；若驱动进程异常失联，后续 `advance` 仅只读核验该原尝试，在状态未明时保留 `needs_reconciliation`，绝不盲目重复拉起第二个后端进程。
