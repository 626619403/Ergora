# 源码模块与职责

[English](../../architecture/module-map.md) · 简体中文 · [文档索引](../../README.zh-CN.md)

`src/ergora/` 下有 15 个顶层 Python 子包。两个 CLI 启动入口均调用 `ergora.interfaces.cli:main`。

|子包|职责|
|---|---|
|[agents](../../../src/ergora/agents/)|后端适配、叶节点准入、图分派、原始 Agent 运行与绑定来源的审查请求|
|[autopilot](../../../src/ergora/autopilot/)|带检查点的运行、配置、操作决策与交接|
|[configuration](../../../src/ergora/configuration/)|项目登记、角色绑定与可信验证配置|
|[definitions](../../../src/ergora/definitions/)|Agent 结果模式、版本化 Agent、工作流和 Skill，以及授权、清单与提示词渲染|
|[development](../../../src/ergora/development/)|审查材料、审查 DAG 与源码包|
|[evidence](../../../src/ergora/evidence/)|可移交证据校验、原始 Agent 与作业证据与 MCP 清理|
|[execution](../../../src/ergora/execution/)|已登记候选固定检查及其执行器|
|[experiments](../../../src/ergora/experiments/)|冻结基线与运行器、提交、有界选择、配对证据、归档与批准|
|[graph](../../../src/ergora/graph/)|就绪节点窗口、工具生命周期、有界 LoopNode、STOP、原始决策与回执|
|[improvement](../../../src/ergora/improvement/)|记忆、评估、复盘候选及研究|
|[interfaces](../../../src/ergora/interfaces/)|CLI 解析、HTTP 路由、TUI 与传输层展示|
|[issues](../../../src/ergora/issues/)|跟踪系统观测、工单快照与候选回写意图|
|[operations](../../../src/ergora/operations/)|备份、服务控制与工具诊断|
|[runtime](../../../src/ergora/runtime/)|进程监督、预算时钟、GPU 租约与 local/k8s 作业运行器|
|[storage](../../../src/ergora/storage/)|原子文件与 SQLite 状态、锁与内容身份|

## 数据与依赖边界

`data/` 保存打包资源。五个随包预设共用 `data/presets/skills/` 中的 Skill 库。顶层子包依赖图无环。`storage` 和 `runtime` 均不导入其他 Ergora 子包。[组件变更协议](component-change-protocols.md)

从 `ergora.runtime.jobs` 导入 `JobSpec`、`JobHandle`、`JobObservation`、`JobArtifacts`、`JobState`、`JobRunner` 和 `get_job_runner`。选择 `local` 或 `k8s` 时才加载对应实现。

`agents.review_requests` 将源码材料包绑定到 Agent 运行。`evidence.agent_sources` 读取 Agent 原始产物，`definitions.agents` 定义 `result_schema` 和 `validate_result`。自动驾驶通过 `autopilot._agent_receipts` 校验 Agent 回执，通过 `autopilot.benchmark` 对作业证据评分。实验模块通过 `experiments.mlflow` 读取跟踪数据。
