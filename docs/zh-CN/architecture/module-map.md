# 源码模块与所有权地图

[English](../../architecture/module-map.md) · 简体中文 · [文档索引](../../README.zh-CN.md)

使用本图定位负责某项变更的模块。编辑前先阅读该目录的 `AGENTS.md` 与[组件变更协议](component-change-protocols.md)。阅读[架构概览](current.md)了解产品契约，阅读[开发执行](execution/development.md)与[训练执行](execution/training.md)了解恢复义务。

## 模块与依赖

Ergora 将第一方源码组织为 14 个职责子包，外加 `_paths.py` 与 `data/`。各子包 `__init__.py` 不提供转发导出或 SDK 初始化。安装后的 `ergora` 命令调用 `ergora.interfaces.cli:main`。`python -m ergora` 通过 `ergora.__main__` 调用同一函数。根包的 `__init__.py` 保存包元数据。纯标准库模块 `_paths` 负责解析唯一的随包 `data/` 目录树。

```text
src/ergora/
  _paths.py
  configuration/       目录元数据、绑定、路由、项目、登记、结构校验与验证规则
  storage/             SQLite State、不可变资产树、有界本地 Git 对象
  agents/              独立工作流图、运行与会话、调用器、backend_adapters、MCP、a2a
  autopilot/           配置驱动引擎、滑窗调度器、检查点、事件流、监管者、交接包
  definitions/         Agent 与 Workflow 包、离线锁与同步（packages）、graph_contracts、bundles、Skills
  issues/              来源标识、后端、remote_readonly、快照、用例、外部回写
  development/         任务契约、上下文、预算、设计、原生客户端、six_stage
    runtime/           原始六阶段进程所有者、候选固定检查、导出、对账
    review/            精确审查包、Python AST 热点分析、外部 PR/MR 来源、审查请求
  training/            材料、配置、execution_protocol、搜索、轮次、周期
    runtime/           原始实验、证据、tracking 与控制器进程所有者
  campaigns/           本地操作者计划、原始 Temporal 工作流、受护回读、接收方、Worker 服务
  improvement/         记忆、shared_cases、评测、优化、调研、复盘、rsi_policy、内核
  runtime/             进程与 reaper、landlock、windows_job、预算时钟、动作观测、GPU 池、GPU 守护者、集群分配器
  native/              参考资源、编译器、登记投影、有界文件读取、历史、Worker 命令
  operations/          诊断工具（tools）、离线备份、选定服务控制
  interfaces/          CLI、TUI、主题与快捷键、HTTP 路由（web、autopilot_http、campaign_http）、路由预览
  data/                JSON Schema、36 个预设、驱动、设计配置、控制台资产、随包 v2.2 参考树
```

| 职责 | 实际所有者与消费方 |
|---|---|
| 配置管理 | [catalog](../../../src/ergora/configuration/catalog.py)、[bindings](../../../src/ergora/configuration/bindings.py)、[routing](../../../src/ergora/configuration/routing.py)、[projects](../../../src/ergora/configuration/projects.py)、[registrations](../../../src/ergora/configuration/registrations.py)、[validation](../../../src/ergora/configuration/validation.py)、[verification](../../../src/ergora/configuration/verification.py)、[有界 YAML 解析器](../../../src/ergora/configuration/document_yaml.py)。领域用例消费归一化设置与项目修订号。 |
| 持久存储 | [State](../../../src/ergora/storage/state.py)、[资产树](../../../src/ergora/storage/assets.py)、[有界 Git 材料](../../../src/ergora/storage/git.py)、[HTTP(S) URL 校验](../../../src/ergora/storage/urls.py)。定义库、审查包、离线备份与运行时证据均复用这些基础所有者。 |
| Agent 执行 | [graphs](../../../src/ergora/agents/graphs.py)、[backends](../../../src/ergora/agents/backends.py)、[backend_adapters](../../../src/ergora/agents/backend_adapters)、[invocation](../../../src/ergora/agents/invocation.py)、[runs](../../../src/ergora/agents/runs.py)、[native_sources](../../../src/ergora/agents/native_sources.py)、[mcp](../../../src/ergora/agents/mcp.py)、[stage_driver](../../../src/ergora/agents/stage_driver.py)、[a2a_client](../../../src/ergora/agents/a2a_client.py)、[工作流工具注册表](../../../src/ergora/agents/workflow_tools.py)。独立图通过与单叶调用相同的叶运行所有者分派。 |
| Autopilot | [engine](../../../src/ergora/autopilot/engine.py)、[scheduler](../../../src/ergora/autopilot/_scheduler.py)、[dispatch](../../../src/ergora/autopilot/_dispatch.py)、[checkpoints](../../../src/ergora/autopilot/_checkpoints.py)、[events](../../../src/ergora/autopilot/_events.py)、[store](../../../src/ergora/autopilot/_store.py)、[profiles](../../../src/ergora/autopilot/profiles.py)、[supervisor](../../../src/ergora/autopilot/supervisor.py)、[handoff](../../../src/ergora/autopilot/handoff.py)、[所有者回执哈希链](../../../src/ergora/autopilot/_owner_receipts.py)、[专家子集编译](../../../src/ergora/autopilot/specialist_selection.py)、[实验卡片校验](../../../src/ergora/autopilot/experiment_cards.py)。运行只读 DAG 并导出不授权执行的交接包。 |
| 静态定义 | [agents](../../../src/ergora/definitions/agents.py)、[workflows](../../../src/ergora/definitions/workflows.py)、[packages](../../../src/ergora/definitions/packages.py)、[graph_contracts](../../../src/ergora/definitions/graph_contracts.py)、[bundles](../../../src/ergora/definitions/bundles.py)、[skills](../../../src/ergora/definitions/skills.py)。负责不可变版本、离线依赖锁与同步以及静态编译。 |
| 工单来源 | [identity](../../../src/ergora/issues/identity.py)、[backends](../../../src/ergora/issues/backends.py)、[remote_readonly](../../../src/ergora/issues/remote_readonly.py)、[snapshots](../../../src/ergora/issues/snapshots.py)、[application](../../../src/ergora/issues/application.py)、[writebacks](../../../src/ergora/issues/writebacks.py)。将外部观测、本地上下文与回写尝试分开记录。 |
| 正式开发 | [application](../../../src/ergora/development/application.py)、[envelopes](../../../src/ergora/development/envelopes.py)、[inputs](../../../src/ergora/development/inputs.py)、[context](../../../src/ergora/development/context.py)、[native](../../../src/ergora/development/native.py)、[runtime](../../../src/ergora/development/runtime)、[review](../../../src/ergora/development/review)（含 [hotspots](../../../src/ergora/development/review/hotspots.py)、[工作流工具适配器](../../../src/ergora/development/review/hotspot_tool.py)）。负责开发任务、候选证据与离线审查包。 |
| 托管训练 | [application](../../../src/ergora/training/application.py)、[materials](../../../src/ergora/training/materials.py)、[execution_protocol](../../../src/ergora/training/execution_protocol.py)、[native](../../../src/ergora/training/native.py)、[search](../../../src/ergora/training/search.py)、[rounds](../../../src/ergora/training/rounds.py)、[cycles](../../../src/ergora/training/cycles.py)、[runtime](../../../src/ergora/training/runtime)。[未成功执行后的保留归档读取](../training/evidence-and-approval.md#在执行未成功后读取保留的本地归档)核验失败运行证据，但不批准基线。 |
| Campaign | [application](../../../src/ergora/campaigns/application.py)、[records](../../../src/ergora/campaigns/records.py)、[workflow](../../../src/ergora/campaigns/workflow.py)、[readback](../../../src/ergora/campaigns/readback.py)、[worker_service](../../../src/ergora/campaigns/worker_service.py)、[recipient](../../../src/ergora/campaigns/recipient.py)、[recipient_gate](../../../src/ergora/campaigns/recipient_gate.py)、[task_acceptance](../../../src/ergora/campaigns/task_acceptance.py)、[github_actions_notice](../../../src/ergora/campaigns/github_actions_notice.py)。拥有持久 `ErgoraCampaign` 就绪、回读与唤醒记录。[Campaign 指南](../improvement/campaigns.md) |
| 持续改进 | [memory](../../../src/ergora/improvement/memory.py)、[shared_cases](../../../src/ergora/improvement/shared_cases.py)、[evaluation](../../../src/ergora/improvement/evaluation.py)、[skill_adoption](../../../src/ergora/improvement/skill_adoption.py)、[retrospectives](../../../src/ergora/improvement/retrospectives.py)、[document_corrections](../../../src/ergora/improvement/document_corrections.py)、[optimization](../../../src/ergora/improvement/optimization.py)、[research](../../../src/ergora/improvement/research.py)、[scheduling](../../../src/ergora/improvement/scheduling.py)、[rsi_policy](../../../src/ergora/improvement/rsi_policy.py)、[kernel](../../../src/ergora/improvement/kernel.py)。 |
| 活体资源 | [processes](../../../src/ergora/runtime/processes.py)、[landlock](../../../src/ergora/runtime/landlock.py)、[windows_job](../../../src/ergora/runtime/windows_job.py)、[budget_clock](../../../src/ergora/runtime/budget_clock.py)、[action_observations](../../../src/ergora/runtime/action_observations.py)、[gpu_pool](../../../src/ergora/runtime/gpu_pool.py)、[gpu_guard](../../../src/ergora/runtime/gpu_guard.py)、[cluster_allocators](../../../src/ergora/runtime/cluster_allocators.py)。提供共享进程、时钟、租约与集群观测原语。 |
| 原生集成 | [resources](../../../src/ergora/native/resources.py)、[compiler](../../../src/ergora/native/compiler.py)、[registration](../../../src/ergora/native/registration.py)、[files](../../../src/ergora/native/files.py)、[history](../../../src/ergora/native/history.py)、[commands](../../../src/ergora/native/commands.py)。负责参考边界核验与隔离原生调用。 |
| 运维操作 | [tools](../../../src/ergora/operations/tools.py)、[backups](../../../src/ergora/operations/backups.py)、[services](../../../src/ergora/operations/services.py)。组合既有领域所有者，提供诊断检查、离线备份与服务控制。 |
| 传输层与界面 | [cli](../../../src/ergora/interfaces/cli.py)、[tui](../../../src/ergora/interfaces/tui.py)、[autopilot_cli](../../../src/ergora/interfaces/autopilot_cli.py)、[cluster_cli](../../../src/ergora/interfaces/cluster_cli.py)、[web](../../../src/ergora/interfaces/web.py)、[autopilot_http](../../../src/ergora/interfaces/autopilot_http.py)、[campaign_http](../../../src/ergora/interfaces/campaign_http.py)、[composition_preview](../../../src/ergora/interfaces/composition_preview.py)。仅解析请求并调用领域用例。控制台静态资产保留在 `data/console/`。 |

无环规则作用于完全限定的模块导入图。`tests/test_repo_governance.py` 与 `tests/test_architecture_boundaries.py` 强制执行包环棘轮、Tarjan SCC 棘轮以及 `_AUTHORITATIVE_WRITE_GATES`（见 [ADR 0008](decisions/0008-subpackage-topology-and-write-ownership-gates.md)）。`storage/` 与 `runtime/` 对其他 Ergora 包保持零出边依赖。领域模块不得导入 `ergora.interfaces` 或 `ergora.__main__`。跨包私有导入保持为 `0`，参考内部实现隔离在声明的原生与运行时边界之后。

## 调用关系与数据所有权

传输层模块只解析用户请求。领域用例拥有身份、权限、修订号与生命周期状态。Web 控制台与 TUI 均不运行第二套调度器。控制台[异步视图契约](interfaces.md)将项目、控制目录与选择代际绑定到每次响应。

正式开发经由 `development.application` 进入 `development.native`，再进入专用操作进程与 Temporal 工作流。[开发执行边界](execution/development.md)记录完整材料、任务准备、预算与终结规则。工作与审查数据来自声明的生产者与回执。依赖边本身不授予额外资源访问权。

### 独立图、Autopilot、单叶调用、持续改进与训练

`agents.graphs` 在冻结并发上限内调度就绪 Agent 叶节点并写出图运行记录。`agents.runs` 拥有叶运行、冻结 `--original-evidence` 核验与原生会话续接。`agents.invocation` 拥有后端调用与结果校验。`agents.native_sources` 读取有界原生记录。[运行独立工作流图](../definitions/workflows/compose.md#运行独立工作流图) · [执行路径](framework-tour.md#定义与执行路径)

`autopilot.engine` 与 `autopilot._scheduler` 复用 `definitions.workflows` 与 `agents.runs` 驱动配置化只读 DAG。`autopilot._events` 写出有界事件日志，供 CLI 流式输出、TUI 面板与 `interfaces.autopilot_http` 消费。`autopilot.handoff` 导出不授权执行的交接包（`execution_authorized: false`），并离线核验操作者声明的证据包。

改进候选生成、评测、采纳、回滚与上下文冻结均为独立用例。`training.application` 调用 `training.native` 及自身运行时进程。索引或提案本身不会运行实验，也不会推进基线。修改授权、时钟、停止或恢复所有者前，先阅读[训练执行边界](execution/training.md)。

## Agent 后端集成

在 `agents.backend_adapters` 下扩展 `AgentBackend`，并在 `agents.backends._BACKENDS` 中注册以供 `for_binding` 调用。将后端专属配置、调用参数、提示词上限与支持模式保留在适配器内部。`IssueBackend` 在 `issues.backends` 中拥有独立工厂，`ClusterAllocator` 在 `runtime.cluster_allocators` 中拥有只读集群适配器。不同家族之间的相似命名不构成统一插件注册表。

GEPA、ReMe、调研调度与 ForgeKernel 各自保留真实领域集成点。声明、安装状态、原生身份、认证状态、支持操作与实际运行必须分开报告。可选能力不可用时必须显式失败。仅添加目录元数据不会实现能力。

## 配置、数据与证据所有权

| 持久化材料 | 权威所有者 |
|---|---|
| 项目、记忆修订号、评测与本地记录 | `storage.state` 连接与所属领域事务。见[状态迁移](state-migrations.md)。 |
| Agent、Workflow、Skill 对象、依赖锁与清单 | `definitions.bundles`、`definitions.packages` 与[资源契约](../definitions/resources.md)。精确摘要覆盖字节与可执行位。 |
| Autopilot 配置、运行状态、事件流与交接包 | `$ERGORA_HOME/autopilot/` 下的 `autopilot._store`、`autopilot._events`、`autopilot.profiles` 与 `autopilot.handoff`。启用所有者回执后，`state.json` 是精简视图。`autopilot._owner_receipts` 根据已提交的 `head.json` 找到对应的状态快照，并从中读取完整状态。 |
| 登记意图、发布与恢复 | `configuration.registrations` 与 `native.registration`。控制记录不能替代外部状态备份。 |
| 任务运行、审批、候选、认领与外部作业 | 原始开发操作、Temporal、执行器与证据所有者。[任务恢复](../development/run-and-recover.md)保留原始 ID 与未知结果。 |
| 训练清单、运行器、执行、租约与归档 | 训练协议、按操作划分的运行时所有者与 `runtime.gpu_pool`。[证据批准](../training/evidence-and-approval.md)与执行相互独立。 |
| 进程生命周期与预算 | 原始领域所有者及 `runtime.processes`、`runtime.budget_clock`。子树回收与信号投递相互独立。 |

模块迁移绝不重命名 SQLite 表、存储目录、schema 标识、队列名称或证据键。彼此不同的[摘要契约](contracts/identities.md)保持独立。历史观测保留原始身份。修改代码不会继承旧候选的检查结果，也不会重启原预算。

## 变更影响与集成边界

修改代码前，先沿配置、构造、调用、结果与恢复完整链路核查。将可互换实现留在各自家族接口之后。仅在存在真实变体时引入新接缝。将领域输入与身份核验保留在所属模块内，不要在界面或调度器中复制重复守卫。

修改目标训练框架的模型、优化器、数据集或前向计算须遵循该项目自身的目录协议与授权。Ergora 提案预设不拥有目标训练业务代码。阅读[组件变更协议](component-change-protocols.md)，核查数据、梯度、并行、资源与恢复义务。

## 原生参考实现职责

随包 v2.2 参考目录树仍是正式运行时的实现载体。`native.resources`、`native.compiler`、`native.registration`、`native.files`、`native.history` 与 `native.commands` 各自负责参考集成。任务与训练操作分别使用 `development.native` 与 `training.native`。仓库不保留根级 `reference.py` 门面。

专用原生进程保留每个所选安装的 `ROOT`、`CONFIG`、`STATE` 与导入顺序。普通 CLI 与 HTTP 导入不会初始化原生平台或可选 SDK 事件循环。阅读[参考访问边界](reference-boundary.md)查看精确的进程与读取器契约。仅修改源码不会升级已登记安装，也不能证明线上恢复。
