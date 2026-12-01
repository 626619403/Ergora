# 源码模块与所有权地图

[English](../../architecture/module-map.md) · 简体中文 · [文档索引](../../README.zh-CN.md)

使用本图定位负责具体变更的实现模块。编辑源码前请先阅读所在目录的 `AGENTS.md` 与[组件变更协议](component-change-protocols.md)。[架构概览](current.md)说明整体产品契约；[开发执行](execution/development.md)与[训练执行](execution/training.md)分别阐述各自的原始状态与恢复义务。

## 模块与依赖

包结构按职责对现有所有者进行分组。各子包初始化文件不提供转发导出或 SDK 初始化逻辑。Python 入口仍为 `ergora.__init__` 与 `ergora.__main__`；基于标准库的 `_paths` 所有者负责解析唯一的打包数据目录树。

```text
src/ergora/
  _paths.py
  configuration/       目录元数据、绑定、项目、登记与结构校验
  storage/             SQLite、不可变资产树、完整本地 Git 对象
  agents/              独立工作流图、运行与会话、后端调用、MCP
  definitions/         Agent 与 Workflow 定义包、完整发布包、Skill 资产
  issues/              来源标识、平台后端、观测快照、用例、外部回写
  development/         任务契约、冻结上下文、审查材料、原生客户端
    runtime/           原始六阶段操作进程所有者
    review/            精确审查包、外部 PR/MR 来源、审查输入
  training/            配置材料、配置驱动、执行协议、轮次/周期/搜索
    runtime/           原始实验与控制器进程所有者
  campaigns/           本地操作员计划、原始 Temporal 运行与回执
  improvement/         项目记忆、评测、优化、调研、复盘
  runtime/             进程与 subreaper、预算时钟、本地 GPU 所有权
  native/              参考资源、编译器、登记投影、有界文件读取、历史、Worker 命令
  operations/          诊断检查、离线备份、选定服务控制
  interfaces/          CLI 与 HTTP/控制台传输层
  data/                唯一的 schema / preset / console / reference 数据树
```

| 职责 | 实际所有者与消费方 |
| --- | --- |
| 配置管理 | [catalog](../../../src/ergora/configuration/catalog.py)、[bindings](../../../src/ergora/configuration/bindings.py)、[projects](../../../src/ergora/configuration/projects.py)、[registrations](../../../src/ergora/configuration/registrations.py)、[validation](../../../src/ergora/configuration/validation.py)。领域用例消费归一化配置与项目修订版；元数据声明本身不实现任何后端。 |
| 持久存储 | [State](../../../src/ergora/storage/state.py)、[资产树](../../../src/ergora/storage/assets.py)、[有界 Git 材料](../../../src/ergora/storage/git.py)。定义库、审查材料采集、离线备份与运行时证据均复用这些既有所有者。 |
| Agent 执行 | [独立图](../../../src/ergora/agents/graphs.py)、[后端契约与工厂](../../../src/ergora/agents/backends.py)、[调用器](../../../src/ergora/agents/invocation.py)、[运行与会话](../../../src/ergora/agents/runs.py)、[原生来源读取](../../../src/ergora/agents/native_sources.py)、[固定 MCP](../../../src/ergora/agents/mcp.py)、[阶段驱动入口](../../../src/ergora/agents/stage_driver.py)。独立图通过与单次调用相同的叶运行所有者进行分发。 |
| 静态定义 | [Agent 准入](../../../src/ergora/definitions/agents.py)、[Workflow 编译](../../../src/ergora/definitions/workflows.py)、[图契约](../../../src/ergora/definitions/graph_contracts.py)、[完整发布包](../../../src/ergora/definitions/bundles.py)、[Skill 资产](../../../src/ergora/definitions/skills.py)。Agent 调用、任务准备与审查均消费精确的不可变版本。 |
| 工单来源 | [标识规范化](../../../src/ergora/issues/identity.py)、[后端契约与工厂](../../../src/ergora/issues/backends.py)、[快照](../../../src/ergora/issues/snapshots.py)、[应用用例](../../../src/ergora/issues/application.py)、[外部回写](../../../src/ergora/issues/writebacks.py)。原生观测、本地上下文与外部写入尝试各自保留独立记录。 |
| 正式开发 | [任务用例](../../../src/ergora/development/application.py)、[信封校验](../../../src/ergora/development/envelopes.py)、[输入接口](../../../src/ergora/development/inputs.py)、[冻结上下文](../../../src/ergora/development/context.py)、[原生客户端](../../../src/ergora/development/native.py)、[runtime](../../../src/ergora/development/runtime)、[审查材料](../../../src/ergora/development/review)。负责任务准备、原始操作以及绑定候选的证据。 |
| 托管训练 | [应用用例](../../../src/ergora/training/application.py)、[配置材料](../../../src/ergora/training/materials.py)、[保存执行协议](../../../src/ergora/training/execution_protocol.py)、[原生客户端](../../../src/ergora/training/native.py)、[轮次索引](../../../src/ergora/training/rounds.py)、[周期控制](../../../src/ergora/training/cycles.py)、[runtime](../../../src/ergora/training/runtime)。[未成功执行后的保留归档读取](../training/evidence-and-approval.md)负责核对原实验保存的证据；精确批准使用原始已接受归档。 |
| Campaign 操作员记录 | [应用用例](../../../src/ergora/campaigns/application.py)、[本地记录](../../../src/ergora/campaigns/records.py)、[Temporal 工作流](../../../src/ergora/campaigns/workflow.py)、[受护读取器](../../../src/ergora/campaigns/readback.py)、[Worker 服务](../../../src/ergora/campaigns/worker_service.py)、[接收器](../../../src/ergora/campaigns/recipient.py)、[启动门禁](../../../src/ergora/campaigns/recipient_gate.py)、[任务验收](../../../src/ergora/campaigns/task_acceptance.py)与[GitHub Actions 通知](../../../src/ergora/campaigns/github_actions_notice.py)。工作流拥有任务就绪、回执、原始截止时间与可选定时回读调度；受护读取器读取原始固定检查 Job 状态。当工作流状态不可用时，在线状态可通过原始 History 核对已保存的观测 Update 与已记录的 Activity 完成结果。[Campaign 操作指南](../improvement/campaigns.md) |
| 持续改进 | [项目记忆](../../../src/ergora/improvement/memory.py)、[共享案例](../../../src/ergora/improvement/shared_cases.py)、[评测](../../../src/ergora/improvement/evaluation.py)、[Skill 采纳](../../../src/ergora/improvement/skill_adoption.py)、[复盘](../../../src/ergora/improvement/retrospectives.py)、[项目文档修正](../../../src/ergora/improvement/document_corrections.py)、[文本优化](../../../src/ergora/improvement/optimization.py)、[调研](../../../src/ergora/improvement/research.py)、[调度](../../../src/ergora/improvement/scheduling.py)、[内核 Campaign](../../../src/ergora/improvement/kernel.py)。各模块拥有各自的真实选择、可用性报告与生命周期。 |
| 活体资源 | [进程与 reaper](../../../src/ergora/runtime/processes.py)、[Windows Job](../../../src/ergora/runtime/windows_job.py)、[预算时钟](../../../src/ergora/runtime/budget_clock.py)、[动作观测](../../../src/ergora/runtime/action_observations.py)、[GPU 池](../../../src/ergora/runtime/gpu_pool.py)、[GPU 守护者](../../../src/ergora/runtime/gpu_guard.py)。领域执行所有者复用这些资源，但不接管其他所有者的工作。 |
| 原生集成 | [参考资源](../../../src/ergora/native/resources.py)、[编译器](../../../src/ergora/native/compiler.py)、[登记投影](../../../src/ergora/native/registration.py)、[有界文件读取](../../../src/ergora/native/files.py)、[历史读取](../../../src/ergora/native/history.py)、[Worker 命令](../../../src/ergora/native/commands.py)。任务与训练客户端仍归各自领域所有。 |
| 运维操作 | [工具与诊断](../../../src/ergora/operations/tools.py)、[离线备份](../../../src/ergora/operations/backups.py)、[服务管理](../../../src/ergora/operations/services.py)组合既有领域所有者。 |
| 传输层 | [CLI](../../../src/ergora/interfaces/cli.py)、[HTTP](../../../src/ergora/interfaces/web.py) 与[路由预览](../../../src/ergora/interfaces/composition_preview.py)仅解析传输输入并调用同一套领域用例。控制台静态资产仍保留在 `data/console` 下。 |

无环约束作用于完全限定的**模块**依赖图，顶层包拓扑同时受到 `tests/test_repo_governance.py` 中的包环与 Tarjan SCC 棘轮以及 `tests/test_architecture_boundaries.py` 中的 AST 权威写所有权门禁（`_AUTHORITATIVE_WRITE_GATES`）保护（参见 [ADR 0008](decisions/0008-subpackage-topology-and-write-ownership-gates.md)）。具体而言，`storage/` 与 `runtime/` 对其他 Ergora 包必须保持零出边依赖，领域模块不得导入 `ergora.interfaces` 或 `ergora.__main__`，随包参考内部实现仅允许在声明的原生与运行时边界导入。静态边界检查递归遍历全部第一方模块，并将打包数据排除在导入图之外。当前资源身份单独核验；随包参考内部的集成导入点遵循其当前清单。

## 调用关系与数据所有权

传输层负责解析输入；领域用例拥有身份、权限、修订版与生命周期决策。页面不会演变为第二个调度器或状态机。控制台的[异步视图契约](interfaces.md)将项目、控制目录与选择代际（selection generation）绑定到每次响应上。

正式开发经过 `development.application` → `development.native` → 选定的专用操作进程与原始 Temporal 工作流。[执行细节](execution/development.md)涵盖完整材料、任务准备、统一预算以及唯一终结器（finalizer）。工作与审查数据来自声明的生产者与原始回执；依赖边本身不授予额外资源访问权限。

### 独立图、单次调用、持续改进与训练

`agents.graphs` 在冻结的并发上限内调度依赖已就绪的 Agent 叶节点，并发布独立工作流图的操作记录。`agents.runs` 拥有原始叶运行与原生会话续接。`agents.invocation` 拥有后端调用与结果校验。`agents.native_sources` 读取原始有界记录，并为运行器与文档修正所有者保留原生数据包序列化。定义库按准入模式提供完整的冻结祖先资源。[独立工作流图执行](../definitions/workflows/compose.md) · [执行路径与续接回执](framework-tour.md)

改进候选生成、可信评测、采纳与回滚以及新任务材料冻结均为独立用例。`training.application` 使用自身的原生客户端与原始运行时进程；证据索引或提案本身既不会启动实验，也不会推进基线。在修改其授权、时钟、停止或恢复行为前，请先阅读[训练执行](execution/training.md)。

## Agent 后端集成

通过 `agents.backends._BACKENDS` 与 `for_binding` 扩展 `AgentBackend`；将特定后端的配置、初始化与实际支持模式保留在该实现内部。调用层、任务调度与传输层均通过共享接口协作。`IssueBackend` 拥有独立的工厂与原生平台协议。跨家族的相似命名并不构成统一的通用插件注册表。

GEPA、ReMe、调研调度与内核工具各自保留真实的领域集成点。声明、安装状态、原生身份、身份认证、支持的操作与实际执行必须分开报告。可选能力不可用时必须显式失败；仅增加元数据不会实现能力。

## 配置、数据与证据所有权

| 持久化材料 | 权威所有者 |
| --- | --- |
| 项目、记忆修订版、评测与本地记录 | State 连接以及所属领域的事务；[迁移规则](state-migrations.md)必须保持显式。 |
| Agent / Workflow / Skill 对象与索引 | 既有定义库与[完整普通文件资源契约](../definitions/resources.md)；精确内容身份包含原始字节与可执行位。 |
| 登记意图、发布与恢复 | `configuration.registrations` 与 `native.registration`；控制记录不能替代外部配置与状态备份。 |
| 任务运行、审批、候选、认领与外部作业 | 原始开发操作、Temporal、执行器与证据所有者；[任务恢复](../development/run-and-recover.md)保留原始 ID 与未知结果。 |
| 训练来源、清单、基线/运行器、执行与归档 | 训练材料/协议与按操作划分的运行时所有者；[精确证据批准](../training/evidence-and-approval.md)与执行和测量验收相互独立。 |
| 进程生命周期与预算 | 原始领域所有者及共享进程/时钟资源；子孙进程停止与清理的观测独立于信号投递本身。 |

Python 模块迁移不会重命名 SQLite 表、存储目录、schema 标识、Activity 或队列名称、产物文件名或既有证据键。彼此不同的[摘要契约](contracts/identities.md)保持各自独立。历史观测保留其实际身份；修改后的代码不能继承旧候选的检查结果，也不能重启原有预算。

## 变更影响与集成边界

编辑前请沿着真实的“配置 → 构造 → 调用 → 结果 → 恢复”链路逐层确认。将可互换实现置于各自家族的既有接口之后；仅在存在真实变体时引入新接缝。领域输入与身份校验留在其所有者内部，避免在界面或调度器中复制重复守卫。

若要修改目标训练框架的模型、优化器、数据集或前向计算，必须遵循该项目自身的目录协议与授权。Ergora 的提案模板不拥有这些业务实现。[组件变更协议](component-change-protocols.md)列出了需要核查的数据、梯度、并行、资源与恢复义务。

## 原生参考实现职责

随包参考实现仍是既有正式运行时的实际承载者。`native.resources`、`native.compiler`、`native.registration`、`native.files`、`native.history` 与 `native.commands` 各自拥有其集成职责；任务与训练操作分别使用 `development.native` 与 `training.native`。仓库不保留根级 `reference.py` 门面或旧模块重导出。

专用原生进程保留每个所选安装的 ROOT/CONFIG/STATE 及原有导入优先级。普通 HTTP/CLI 导入不会初始化所选原生平台或可选 SDK 事件循环。[参考访问边界](reference-boundary.md)详细说明了各进程与读取器的职责；仅做源码重构本身不会升级已登记的安装，也不能替代线上恢复验证。
