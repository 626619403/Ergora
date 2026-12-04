# Ergora 框架导览

[English](../../architecture/framework-tour.md) · 简体中文 · [文档索引](../../README.zh-CN.md) · [架构合同](current.md)

Ergora `0.2.0` 是一个面向项目绑定专项 Agent、可组合工作流、正式软件交付、训练实验与可核验改进的控制平面。静态定义保持不可变。每次执行都会冻结输入、校验权限，并在原始身份下产出证据。

本导览展示 `0.2.0` 的系统主线、四条执行路径，以及一条从 CLI 到协议的端到端示例。阅读[架构合同](current.md)查看 CI 与治理门禁。阅读[源码所有权地图](module-map.md)查看包边界与代码所有者。

## 系统全貌

Ergora 将静态定义选择、在线执行与离线核验彼此分离。操作者从 36 个随包预设或已保存定义中选择目标，冻结不可变清单，再选择一条明确的执行路径。Worker 与进程所有者记录原始尝试与回执，离线工具无需调用模型即可核验这些证据。

```mermaid
flowchart TB
  Templates["随包与已保存模板\n36 个预设 · ergora workflow presets / lock / sync\ndefinitions.bundles · definitions.packages"]
  Freeze["冻结选择\nergora workflow preview / freeze-manifest / prepare-from-manifest\ndefinitions.workflows · interfaces.composition_preview"]

  Templates --> Freeze

  subgraph Routes["四条显式执行路径"]
    direction LR
    Graph["1. 独立工作流图与单叶调用\nergora workflow run / check-input / run-input\nergora run graph inspect | leaf | recover\nagents.graphs · agents.runs"]
    Autopilot["2. Autopilot 与控制台\nergora workflow autopilot start | advance | decide | handoff\nergora ui web · ergora ui terminal\nautopilot.engine · _scheduler · handoff"]
    Dev["3. 正式开发与代码审查\nergora run development prepare | create | start | approve\nergora run review prepare | hotspots\ndevelopment.application · runtime · Temporal DevelopmentWorkflow"]
    Train["4. 训练实验与 Campaign\nergora run training prepare | execute | evidence | cycle-*\nergora run campaign create | status | worker\ntraining.application · cycles · campaigns.workflow · Temporal ErgoraCampaign"]
  end

  Freeze --> Graph
  Freeze --> Autopilot
  Freeze --> Dev
  Freeze --> Train

  Exec["开发任务、原始尝试与 Worker\n进程回收器 · 预算时钟 · GPU 池 · STOP 围栏\nruntime.processes · budget_clock · gpu_pool · gpu_guard"]

  Graph --> Exec
  Autopilot --> Exec
  Dev --> Exec
  Train --> Exec

  Evidence["受信证据与离线核验\nergora workflow verify-manifest / verify-input\nergora run review hotspots · ergora ops reference verify\nergora ops state recovery-scope"]

  Exec --> Evidence

  Improve["复盘与经核验的 Skill 采纳\nergora run retrospective · ergora run evaluation\nergora project skill adopt · improvement.*"]

  Evidence -. "选中证据" .-> Improve
```

| 执行路径 | 主要 CLI 与界面入口 | 核心模块 | 权限与边界 |
|---|---|---|---|
| 独立工作流图与单叶调用 | `ergora workflow run`、`prepare-from-manifest`、`check-input`、`run-input`、`ergora run graph` | `agents.graphs`、`agents.runs`、`agents.invocation`、`agents.mcp` | 仅运行只读叶节点（`text-only`、`task-mcp`、`readonly-tools`）。记录原始尝试与叶节点回执。 |
| Autopilot 与控制台 | `ergora workflow autopilot`（`start`、`advance`、`decide`、`stop`、`chat`、`handoff`）、`ergora ui web`、`ergora ui terminal` | `autopilot.engine`、`autopilot._scheduler`、`autopilot.handoff`、`autopilot.supervisor` | 配置驱动的只读 DAG 执行，支持滑窗并发与人工检查点。导出的交接包不授权执行（`execution_authorized: false`）。 |
| 正式开发与代码审查 | `ergora run development`（`prepare`、`preview`、`create`、`start`、`approve`、`candidate-check`、`export`）、`ergora run review`（`prepare`、`hotspots`、`report`） | `development.application`、`development.runtime`、`development.review`、Temporal `PreparationDAGWorkflow` / `DevelopmentWorkflow` | 六阶段交付，具备所有者计划审批、隔离工作树、固定检查与候选导出。独立审查包保持只读。 |
| 训练实验与 Campaign | `ergora run training`（`prepare`、`execute`、`evidence`、`cycle-*`）、`ergora run campaign`（`create`、`status`、`observe-check`、`worker`）、`ergora ops gpu-pool` | `training.application`、`training.cycles`、`training.runtime`、`campaigns.application`、`campaigns.workflow`（`ErgoraCampaign`） | 独立的基线与运行器登记、受护本地 GPU 租约、保留归档，以及持久 Temporal 观测与唤醒记录。 |

## 端到端示例：从 CLI 到协议

本示例沿一条小型审查预设，从 CLI 命令追踪到落盘协议文件。示例在本地 Git 项目 `demo-app` 上使用随包预设 `engineering-review-orthogonal`（`ergora-orthogonal-review@1.0.1`，包含四个只读审查叶节点与 `root/gather` 汇聚节点）。在显式调用 `run-input` 或 `workflow run` 之前，所有命令都在本地运行，且 `execution_authorized: false`。

```mermaid
sequenceDiagram
  autonumber
  participant Op as 操作者 CLI
  participant Pkg as definitions.packages
  participant Comp as definitions.workflows
  participant Runs as agents.runs 与 mcp
  participant Rev as development.review 与 ops

  Op->>Pkg: workflow lock --preset engineering-review-orthogonal
  Pkg-->>Op: workflow.lock.json (workflow-requirements v1)
  Op->>Comp: workflow install-preset + preview + freeze-manifest
  Comp-->>Op: manifest.json + composition.json + assets/ (composition-manifest v1)
  Op->>Pkg: workflow sync --source manifest-dir workflow.lock.json
  Pkg-->>Op: 离线写入冷定义库
  Op->>Comp: workflow prepare-from-manifest ... root/architecture
  Comp-->>Op: request.json + prompt.txt + assets/ (composition-input v1)
  Op->>Runs: workflow check-input demo-app ./leaf-input --mode text-only
  Runs-->>Op: composition-admission v1
  Op->>Runs: workflow run-input（或 workflow run）
  Note over Runs: task-mcp 模式在启动 MCP 服务前保存 runs/RUN_ID.scope.json
  Op->>Runs: run graph leaf
  Runs-->>Op: 在 runs/RUN_ID/、runs/RUN_ID.input/ 与 runs/RUN_ID.protocol/ 写入原始回执
  Op->>Rev: verify-manifest、verify-input、run review hotspots、ops reference verify
  Rev-->>Op: 离线摘要校验、AST 热点分析与参考资产校验
```

按以下六个步骤依次执行：

1. 注册本地 Git 仓库，锁定预设依赖，并将预设安装到 `$ERGORA_HOME`。

```bash
ergora project add demo-app --repo ./demo-repo
ergora workflow lock --preset engineering-review-orthogonal -o ./workflow.lock.json
ergora workflow install-preset engineering-review-orthogonal
```

`workflow lock` 写出 `workflow.lock.json`（`kind: "workflow-requirements"`，`schema_version: 1`）。文件记录 `root`（`ergora-orthogonal-review@1.0.1`）、根授权 `grant`、`preview_sha256`，以及全部五个精确包摘要（四个审查 Agent 与一个根工作流）及其内嵌 Skill 摘要。

2. 用 `jq` 从锁文件提取预设的精确授权与预览摘要，再用两者冻结清单。离线同步时，同一锁文件会校验该清单。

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

`workflow preview` 展开六个实例（`root`、`root/architecture`、`root/code-quality`、`root/correctness`、`root/test-quality` 与 `root/gather`）并返回 `preview_sha256`。`workflow freeze-manifest` 在 `$ERGORA_HOME/composition-manifests/PREVIEW_SHA256/` 下写出 `manifest.json`（`kind: "composition-manifest"`，`execution_authorized: false`）、`composition.json` 与 `assets/`。`workflow sync` 直接从该本地清单目录将全部五个锁定包安装到冷定义库。

3. 从冻结清单准备单个专项叶节点的输入包，并离线核验其摘要。

```bash
ergora workflow prepare-from-manifest \
  "$manifest_dir" root/architecture \
  --task ./task.md --directory ./leaf-input --max-prompt-bytes 120000
ergora workflow verify-input ./leaf-input
```

`prepare-from-manifest` 生成 `request.json`（`kind: "composition-input"`，`execution_authorized: false`）、`composition.json`、`prompt.txt`、`task.txt` 与 `assets/`。`request.json` 绑定 `preview_sha256`、`task_sha256`、`prompt_sha256` 与 `prompt_bytes`。面向独立 Antigravity 审查者（例如 `readonly-tools` 模式下的 `ergora-measurement-review`），可重复传入 `--original-evidence RUN_ID INPUT_SHA256 RESULT_SHA256`，将精确上游结果引用冻结到 `request.json`。

4. 在调用任何后端之前，为 `demo-app` 校验静态准入与生效权限。

```bash
ergora workflow check-input demo-app ./leaf-input \
  --input-digest INPUT_DIGEST --mode text-only
```

`check-input` 返回 `kind: "composition-admission"`，包含 `formal_execution_authorized: false`、`project_revision`、解析后的 `binding`、`context.resources`（全部继承指令与 Skill 的 SHA-256）以及 `policy`。只读叶节点支持三种模式：

- `text-only`：将全部祖先指令、Skill 与 `task.txt` 内联到 `prompt.txt`，不提供文件、Shell 或网络工具。
- `task-mcp`：在 Linux / WSL2 上，执行入口先保存范围文件，再启动只读 MCP 服务。模型通过 `list` 和 `read` 读取已声明的 Skill 附件。
- `readonly-tools`：在启用 Landlock 的 Linux / WSL2 上配合受支持后端（例如具备全工作区只读授权的 `antigravity-cli`），让后端以只读方式检查工作区实时文件。

5. 执行已准入的单叶或完整独立图，再按原始运行 ID 回读不可变回执。

```bash
ergora workflow run-input demo-app ./leaf-input \
  --input-digest INPUT_DIGEST --mode text-only
ergora run graph leaf demo-app RUN_ID
```

`run-input` 重新核验准入，并在 SQLite 中记录该次运行。它将完整输入包复制到 `$ERGORA_HOME/runs/RUN_ID.input/`，将 `prompt.txt`、`schema.json` 与 `command.json`（`argv`）写入 `$ERGORA_HOME/runs/RUN_ID.protocol/`，并将 `stdout.txt`、`stderr.txt` 与结构化 `result.json` 保存到 `$ERGORA_HOME/runs/RUN_ID/`。若要一起运行受支持只读图的全部叶节点，调用 `ergora workflow run`，再用 `ergora run graph inspect` 回读。

6. 离线执行代码审查热点分析与参考资产校验，不调用任何模型或外部服务。

```bash
ergora run review prepare ./demo-repo --repository-id demo/router \
  --base BASE_SHA --head HEAD_SHA --requirements ./req.md --directory ./review-packet
ergora run review verify ./review-packet --sha256 PACKET_SHA256
ergora run review hotspots ./review-packet --sha256 PACKET_SHA256
ergora ops reference verify
```

`run review hotspots` 使用纯标准库迭代式 AST 分析检查已校验审查包中的 Python 变更块（`authority_effect: "none"`，`language_scope: "python-only"`）。`ops reference verify` 离线校验全部 283 个随包 v2.2 参考文件（`runtime_started: false`）。

### 协议产物与 Schema

| 产物或文件 | Schema 文件 | 关键绑定字段 | 权限边界 |
|---|---|---|---|
| `workflow.lock.json` | [workflow-requirements.json](../../../src/ergora/data/schemas/workflow-requirements.json) | `root`、`grant`、`preview_sha256`、`preset`、`packages[]` | 精确离线依赖锁。不授予执行权。 |
| `manifest.json` | [composition-manifest.json](../../../src/ergora/data/schemas/composition-manifest.json) | `root`、`grant`、`preview_sha256`、`execution_authorized: false` | 完整冻结图与资产树。不授予执行权。 |
| `request.json` | [composition-input.json](../../../src/ergora/data/schemas/composition-input.json) | `instance`、`preview_sha256`、`task_sha256`、`prompt_sha256`、可选 `original_evidence[]` | 单叶冻结输入包。不授予正式审批权。 |
| 单次调用 MCP 范围 | [task-mcp-scope.json](../../../src/ergora/data/schemas/task-mcp-scope.json) | `run_id`、`input_digest`、`instance`、`tools: ["list", "read"]`、`files` | `runs/RUN_ID.scope.json` 保存一次调用的只读附件表。MCP 服务核验文件摘要，再将附件表载入内存。 |
| 审查包（`packet.json`）与热点报告 | [local-review-packet.json](../../../src/ergora/data/schemas/local-review-packet.json) | `repository.{base,head,diff_base}`、`source.diff_sha256`、`changes[]`、`coverage.execution_authorized: false` | 完整本地 Git 差异包。`run review prepare` 返回整包 `packet_sha256`，供 `--sha256` 校验。热点报告携带 `authority_effect: "none"`。 |

## 定义与执行路径

`DefinitionLibrary` 存储不可变的 Agent 与 Workflow 包及其完整的普通文件资产树。[工作流编译器](../../../src/ergora/definitions/workflows.py)解析精确的 `id@version` 与摘要引用、祖先指令与 Skill、逐层收窄的权限、容量上限、控制依赖以及具名端口。结构祖先提供指令与资源。控制依赖决定执行顺序。具名端口传递输出。新增资源不会扩大原始授权。

Ergora 随包内置 36 个预设（`ergora workflow presets`），覆盖治理、重构、大型变更、正交与领域审查、证据与优化报告、复盘以及 19 个训练优化方向。[离线工作流包](../../../src/ergora/definitions/packages.py)（`workflow lock` 与 `workflow sync`）无需网络即可导出与重装精确依赖闭包。`workflow plan-revisions` 按依赖顺序生成受影响父级草稿，再由 `workflow revise` 发布新版本。[路由预览](../../../src/ergora/interfaces/composition_preview.py)（`workflow preview --admission`）对独立图、开发任务或单叶执行静态准入检查，同时保持实时就绪度为 `not_queried`。[组合与冻结工作流](../definitions/workflows/compose.md) · [工作流修订](../definitions/workflows/revisions.md)

### 独立工作流图与单叶调用

`ergora workflow run` 按摘要运行冻结清单，使用精确根输入、统一总截止时间与全新运行目录。只要依赖就绪且项目、根与祖先并发上限有余量，只读叶节点即可启动。[图运行器](../../../src/ergora/agents/graphs.py)在分派前先在 `run.json` 中预留每次尝试。默认情况下，失败会阻断新分派；STOP 与到期会阻断分派并排空归属子调用。

- **声明的分支失败策略**：根工作流可在 `completion.continue_after_failure` 中命名直接 Agent 并声明 `optional_outputs`。正常非零退出（1 到 255）会阻塞强依赖方，无关分支可在同一截止时间内完成。[分支失败策略](../definitions/workflows/compose.md#在声明的分支失败后继续独立工作)
- 独立图中的 `operation: "tool"` 节点通过 `agents.workflow_tools` 解析 `kernel.generate` 或 `review.hotspots`。请求须来自选定的根输入，并通过 `--allow-tool` 授权该能力。
- **条件路由与监督暂停**：`choose-agent` 依据已核验分析结果选择单个同级 Agent 或 `none`。启用 `--recoverable --pause-before-route` 后，图在预留前暂停并返回 `awaiting_route_decision`，供 `run graph recover` 记录 `--route-action follow-up`、`--route-action finish` 或 `--route-action select --route-branch`。Python `ergora.agents.graphs.run_graph` 还可绑定 `fixed_follow_up=PinnedFixedReview(...)`，`--packaging-consultation` 则固定 `ergora-structure-reviewer@1.0.4` 与 `ergora-dependency-reviewer@1.0.2`。[决定是否采用建议后续](../definitions/workflows/compose.md#决定是否采用建议的后续专家)
- **验证门禁与 FlowMap 门禁**：`verify-evidence` 通过已登记参考安装读取原始验证定位符。`verify-fixed-check` 在启动固定正确性审查者之前，等待独立授权的固定检查作业完成。在 `ergora-training-proposal@4.2.19` 中，FlowMap 门禁在预留剖析叶之前校验源码与基线摘要。[受固定检查门控的审查](../definitions/workflows/compose.md#用已完成的固定检查门控建议性审查) · [训练提案](../training/proposals.md#围绕瓶颈组织完整提案)
- **离线检查与恢复**：`run graph inspect` 以只读方式打开控制数据库，报告已保存尝试、路由与恢复见证。在 Linux / WSL2 上，`run graph recover` 获取原协调者锁、重构已完成端口，并仅启动此前未预留的就绪叶节点。`run graph leaf` 按精确运行 ID 读取完整输入、调用提示词、`process_start`、可选 DeepSeek Harness `native_usage` 与完整 `result.json`。[单叶调用](../definitions/workflows/leaf-calls.md)
- **原生实现者调用与项目会话**：在 Linux / WSL2 上，`ergora run agent run` 支持通过 `codex`、`claude-code`、`antigravity-cli`（`agy`）与 `deepseek-cli`（`dsh`）执行原生工作区调用。持久 Codex 项目会话在会话启动时冻结角色、仓库、后端配置与召回记忆修订号。`ergora run agent continue` 从最新已停止父轮次续接，并分别记录 `dispatch`、`native_start` 与 `run` 清理回执。[Agent 后端](../agents/backends.md) · [项目原生会话](../operations/services.md#项目原生会话)

### 配置化 Autopilot 与模板监管者

`ergora workflow autopilot` 从简短的 YAML、TOML 或 JSON 文件，或从 `$ERGORA_HOME/autopilot/profiles/` 中的已保存配置启动工作流。[Autopilot 引擎](../../../src/ergora/autopilot/engine.py)编译并冻结清单，再在冻结的墙钟、静默、单叶、并发与轮次预算内通过 `agents.runs` 运行只读 DAG 叶节点。

- 调度器在 `budget.max_concurrency` 上限内分派就绪分支。使用编译后 Agent 叶节点的完整路径或唯一后缀，可在执行前后设置检查点，也可通过 `final_accept` 在本轮结束后暂停。`root/gather` 等结构性汇合节点不能作为检查点目标。启动时配置 `human_gates` 或 `checkpoints`，运行中使用 `autopilot checkpoint` 调整。使用 `autopilot decide` 和待决策卡片的 `decision_id` 处理该卡片。[调度器](../../../src/ergora/autopilot/_scheduler.py)
- 只有 `required`（必需）审查者给出 `request-changes` 才可在 `budget.max_rounds` 内触发自动修订。自动验收要求至少有一位必需审查者，且每位都明确给出 `approve`。建议性结论供操作者参考。交接时会核验冻结清单中每位审查者的回执，包括 `advisory`（建议性）审查者。
- **专家子集与外部证据输入**：针对 `training-optimization-specialists`（`ergora-training-specialist-proposal@1.0.1`），`specialist_selection.py` 将 `specialist_groups` 选定的组编译成派生的根工作流包和扇出工作流包。交接时根据源定义和选定组核验冻结的 `specialist-selection.json`。操作者可在启动时通过 `--evidence-file` 附加有界 UTF-8 文件，准入元数据不会记录宿主机绝对路径。
- 在本地 Linux 上，此专家预设支持 `--owner-receipts`，要求叶节点使用 `text-only` 模式且由人工最终验收。`_owner_receipts.py` 通过 `previous_sha256` 串联按 SHA-256 寻址的记录，并用 `head.json` 发布已提交的链头。恢复时可在原时钟域与截止时间内重新提交原有的待提交预留记录。这类运行导出时仅接受 `--kind training-experiment`，交接包绑定该链头。
- **进度事件、Web 控制台与 TUI**：Autopilot 将事件追加到 `events.jsonl`。`autopilot events --after SEQ --limit COUNT` 读取一页事件，`--ndjson` 改变这一页的输出格式。使用 `autopilot start`、`advance` 或 `decide` 的 `--stream` 时，CLI 将实时事件写到标准错误。Obsidian Web 控制台（`ergora ui web`）通过 [autopilot_http](../../../src/ergora/interfaces/autopilot_http.py) 读取有界尾窗。交互式终端界面（`ergora ui terminal`，由 [Supervisor](../../../src/ergora/autopilot/supervisor.py) 驱动）读取同一份状态。
- **不授权执行的交接包**：已完成运行导出绑定 SHA-256 的交接包（`autopilot handoff export --kind training-experiment|development-work`），其中硬锁定 `execution_authorized: false`。`autopilot handoff attach-evidence` 记录后置执行文件并标明 `evidence_trust_level: "operator_attestation"`，`autopilot handoff verify` 离线核验摘要。请求工作区写入、Shell 或网络权限的叶节点会以 `workspace_handoff_required` 安全拒收。[Autopilot 指南](../operations/autopilot.md) · [交互式 TUI](../operations/tui-and-themes.md)

### 正式开发与代码审查

当交付需要经批准的计划、精确的 Git 候选与可信检查时，选择 `ergora run development`。[开发用例](../../../src/ergora/development/application.py)核验已登记仓库、基线、权限、不可续期预算，以及可选工单、记忆、共享案例（`project memory shared`）或 Skill 快照。提交使用 `composition-task-admission` 信封与 `PreparationDAGWorkflow`，后者扩展随包 Temporal `DevelopmentWorkflow`。[开发执行边界](execution/development.md) · [开发任务](../development/tasks.md)

1. **`inventory`**：检查精确的起始 Git 对象，写出规范盘点来源。
2. **`plan`**：构建计划 DAG，计算计划回执摘要，等待原所有者通过 `ergora run development approve` 批准该精确请求。
3. **`work`**：在隔离工作树中运行已批准工作单元（`work:<unit-id>`），遵守声明路径范围、依赖与并发上限。
4. **`integrate`**：由可信执行器整合已批准工作并固定候选 Git SHA。
5. **`verify`**：针对该候选运行已登记固定检查，核验完整报告、来源绑定与进程证据。
6. **`review`**：汇总绑定到候选的必选与建议审查意见，返回携带原始证据的 `REVIEW_READY`。显式 `export` 导出本地分支供人工合并审查。

在 Linux / WSL2 上，独立固定检查通过 `ergora run development candidate-check`、`candidate-check-status` 与 `candidate-check-stop` 运行，并与 Campaign 共用只读[动作观测器](../../../src/ergora/runtime/action_observations.py)。独立 PR 与 MR 审查无需创建开发任务，直接通过 `ergora run review`（`prepare`、`collect`、`hotspots`、`prepare-input`、`verify`、`report`）运行。[审查材料](../review/materials.md) · [运行与恢复](../development/run-and-recover.md)

### 训练实验、本地 GPU 池与 Campaign

[训练用例](../../../src/ergora/training/application.py)将基线与运行器登记（`baseline-preview`、`runner-preview`）、实验准备（`prepare`）、显式托管执行（`execute`）、归档检查（`evidence`、`tracking-observe`）与精确证据批准（`approve`）相互分离。[执行协议](../../../src/ergora/training/execution_protocol.py)绑定跨进程记录、失败后的保留归档、MLflow 导出前的持久主检查点、保留的 CPU 剖析采集以及工作负载自有的 `training-guarded-launch-preflight` 回调。`training.search`、`training.rounds` 与 `training.cycles` 运行有限候选包与有界控制器，不会自动推进基线。[训练总览](../training/overview.md) · [训练执行边界](execution/training.md)

在 Linux / WSL2 上，[GPU 池](../../../src/ergora/runtime/gpu_pool.py)与 [GPU 守护者](../../../src/ergora/runtime/gpu_guard.py)（`ergora ops gpu-pool`）拥有独占本地 GPU 租约、subreaper 清理证明与关闭日志的释放回读。[集群分配器](../../../src/ergora/runtime/cluster_allocators.py)（`ergora ops cluster`）提供只读 Slurm、Kubernetes 及可选插件观测，用于查询作业、释放结论与配额。

在 Unix 上，`ergora run campaign` 冻结最多 8 个任务的有限 DAG，绑定已发布项目修订号、Temporal 调度器与绝对到期时间（[campaigns.workflow](../../../src/ergora/campaigns/workflow.py) 中的 `ErgoraCampaign`）。受支持根任务覆盖固定检查、托管训练完整结果、托管筛查结论与本地 GPU 租约释放。完整结果根支持实时等待、回执恢复或重读，筛查根支持所有者通知。托管或前台 Worker（`worker-service` 或 `worker`）处理签名 GitHub Actions 提示（`receive-notice`）、可选 Continue-As-New（`rollover`）与有界受护回读，并在原 STOP 围栏与截止时间下处理独立槽位指派（A2）及单个预绑定本地 Codex 接收方唤醒（A1）。[持久 Campaign](../improvement/campaigns.md)

### 复盘、可信评测与 Skill 采纳

`ergora run retrospective` 将来源绑定的交接证据转化为经核验的 Skill、记忆、工作流或项目文档候选。[项目记忆](../../../src/ergora/improvement/memory.py)（`ergora project memory`）管理 SQLite 修订、有效期、共享本地 Markdown 案例库（`project memory shared`）与可选 ReMe 镜像。[评测](../../../src/ergora/improvement/evaluation.py)（`ergora run evaluation`）冻结可信评测器及互斥的 `train`、`validation`、`holdout` 划分，在本地零次调用评测器完成整套快照配对比较。可选 GEPA 搜索（`improvement.optimization`）在显式调用次数、时间与成本上限内运行，`ergora project skill adopt` 显式推进经修订校验的活动 Skill 头。[持续改进工作流](../improvement/workflow.md) · [Skill 与评测](../improvement/skills-and-evaluation.md)

## 证据、恢复与职责边界

控制平面 SQLite 不是执行总账。原生任务与训练目录保存原始作业、认领记录、回执、归档与运行时历史。Git 对象、定义摘要、原始文件哈希与记录摘要各自遵循[独立的身份合同](contracts/identities.md)。

控制主目录解析依次检查 CLI `--home`、`ERGORA_HOME`、`XDG_DATA_HOME` 或 Windows `LOCALAPPDATA`，最后回退到用户主目录（[State](../../../src/ergora/storage/state.py)）。停止所有写入方后，`ergora ops state recovery-scope` 离线检查原始栈路径、Git alternates 与 Temporal SQLite 数据本体。`ergora ops state backup`、`verify-backup` 与 `restore` 协调离线备份。[备份与恢复](../operations/backup-recovery.md)

所有外部副作用在发送前先记录尝试。丢失回复的结果保持 `unknown`，直到对账核验原始 ID、History 或回执。重启绝不授权重复执行。预算跨恢复保留原时钟与已消耗槽位。取消请求、STOP 围栏、实际进程退出、持久清理、终态结果与租约释放是彼此独立的事实，由各自模块拥有。

| 职责 | 主要代码所有者 |
|---|---|
| 传输层与界面 | [cli.main](../../../src/ergora/interfaces/cli.py)、[tui](../../../src/ergora/interfaces/tui.py)、[web.create_app](../../../src/ergora/interfaces/web.py)、[autopilot_http](../../../src/ergora/interfaces/autopilot_http.py)、[composition_preview](../../../src/ergora/interfaces/composition_preview.py)、[console](../../../src/ergora/data/console) |
| 配置与定义 | [catalog](../../../src/ergora/configuration/catalog.py)、[bindings](../../../src/ergora/configuration/bindings.py)、[projects](../../../src/ergora/configuration/projects.py)、[workflows](../../../src/ergora/definitions/workflows.py)、[packages](../../../src/ergora/definitions/packages.py)、[bundles](../../../src/ergora/definitions/bundles.py) |
| 工作流图、Autopilot 与运行 | [graphs](../../../src/ergora/agents/graphs.py)、[runs](../../../src/ergora/agents/runs.py)、[mcp](../../../src/ergora/agents/mcp.py)、[autopilot.engine](../../../src/ergora/autopilot/engine.py)、[autopilot._scheduler](../../../src/ergora/autopilot/_scheduler.py)、[autopilot.handoff](../../../src/ergora/autopilot/handoff.py) |
| 开发与代码审查 | [development.application](../../../src/ergora/development/application.py)、[development.runtime](../../../src/ergora/development/runtime)、[review.packets](../../../src/ergora/development/review/packets.py)、[review.hotspots](../../../src/ergora/development/review/hotspots.py)、[issues](../../../src/ergora/issues) |
| 训练与 Campaign | [training.application](../../../src/ergora/training/application.py)、[execution_protocol](../../../src/ergora/training/execution_protocol.py)、[training.cycles](../../../src/ergora/training/cycles.py)、[campaigns.application](../../../src/ergora/campaigns/application.py)、[campaigns.workflow](../../../src/ergora/campaigns/workflow.py) |
| 存储、运行时与运维 | [storage](../../../src/ergora/storage)、[runtime.processes](../../../src/ergora/runtime/processes.py)、[gpu_pool](../../../src/ergora/runtime/gpu_pool.py)、[cluster_allocators](../../../src/ergora/runtime/cluster_allocators.py)、[native](../../../src/ergora/native)、[operations](../../../src/ergora/operations) |

## 当前范围与后续规划

下表区分 Ergora `0.2.0` 已交付能力与尚未交付的规划项。

| 领域 | `0.2.0` 已交付 | 尚未交付（规划中） |
|---|---|---|
| 工作流定义与包管理 | 36 个随包预设、不可变 `DefinitionLibrary`、离线 `workflow lock` 与 `workflow sync`、冻结清单、`plan-revisions` 与已注册的 `operation: "tool"` 能力。 | 通用的子集组合规格，以及用于定义新工具实现的可移植声明。 |
| 独立叶节点与代码审查 | `text-only`、Linux `task-mcp` 与 Linux Landlock `readonly-tools` 模式。独立 Antigravity 审查者的冻结 `--original-evidence` 输入。离线 Python AST `run review hotspots`。 | 审查包的本地内容寻址存储（CAS）去重。 |
| Autopilot 与交互界面 | 滑窗并发 DAG 执行、可插拔检查点、有界 HTTP 事件尾部、编译后的专家子集、本地 Linux 专家运行可选的所有者回执链、不授权执行的交接包、TUI 与 Obsidian Web 控制台。 | 衔接提案、单独授权的执行与后续轮次的持久外循环。 |
| 正式执行与 Campaign | 六阶段 Temporal 交付、固定检查作业、托管训练、本地 GPU 池与守护者、只读集群观测以及持久 Temporal Campaign。 | 通用 Repeat 循环、任意混合阶段图、单任务多原生六阶段实例，以及可执行的受保护人工设计批准通道。 |

静态定义、预设数量、后端认证与 CI 检查不能证明模型质量、真实 GPU 加速或目标主机执行表现。完整原生开发、`task-mcp`、Landlock `readonly-tools` 与持久 Codex 会话运行在 Linux / WSL2 上。Windows 支持原生控制平面、静态定义与文档列明的 Windows 后端。[受支持范围](current.md) · [Windows 指南](../install/windows.md) · [当前计划](../PLAN.md)

## 简明源码阅读路线

1. 打开 [cli.py](../../../src/ergora/interfaces/cli.py) 或 [web.py](../../../src/ergora/interfaces/web.py)，追踪一次传输层调用如何进入领域所有者。
2. 阅读 `configuration.catalog`、`configuration.bindings` 与 `configuration.registrations`，了解生效权限与项目修订号。
3. 沿 `definitions.workflows.preview` 与 `definitions.packages.sync` 查看编译、冻结与离线依赖锁。
4. 阅读 `agents.graphs`、`agents.runs` 与 `agents.mcp`，了解独立图、叶节点执行模式与原始回执。
5. 追踪 `autopilot.engine`、`autopilot._scheduler`、`autopilot.handoff` 与 `interfaces.autopilot_http`，了解 Autopilot 运行与交接。
6. 沿 `development.application` 追踪 `development.native`、`PreparationDAGWorkflow`、`development.runtime.executor` 与 `development.review.hotspots`。
7. 对比 `training.application`、`training.execution_protocol`、`training.cycles`、`runtime.gpu_pool` 与 `runtime.cluster_allocators`。
8. 从 `campaigns.workflow`（`ErgoraCampaign`）经 `campaigns.readback` 与 `campaigns.recipient` 追踪到 `agents.runs`。
9. 编辑任何所有者前，先阅读 `storage.state`、`runtime.processes`、`runtime.budget_clock` 以及[组件变更协议](component-change-protocols.md)。
