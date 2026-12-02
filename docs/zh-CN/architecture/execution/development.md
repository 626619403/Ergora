# 正式开发执行与恢复

[English](../../../architecture/execution/development.md) · 简体中文 · [文档索引](../../../README.zh-CN.md)

本页描述当前正式开发的真实执行所有者。[受支持的任务路由与材料上限](../contracts/formats.md)为权威标准；已准备配方使用组合任务定义（`schema_version: 1`）与 `composition-task-admission` 信封。直接原生输入各自保留原有行为与身份。已退役的历史输入格式不再具备当前执行路由，旧记录也不会通过更改标签被静默升级。

## 正式开发路径

`development.application` 通过专用原生操作准备并创建精确输入；`development.inputs.PreparationDAGInput` 选择 `PreparationDAGWorkflow` 及其适配器与 Activities。当前开发 preset 将准备、工作与审查图冻结在单个原生六阶段实例下，完整保留 `inventory → plan → work → integrate → verify → review` 流程、原始可信检查、精确计划审批以及绑定候选的独立审查。

```mermaid
flowchart LR
  Definitions["精确定义 / 祖先资源 / 显式授权"] --> Prepare["原始带预算准备"]
  Prepare --> Creation["预览 / 双摘要创建 / 组合准入信封"]
  Creation --> Submission["原始任务与运行提交"]
  Submission --> Inventory["盘点专家与协调者"]
  Inventory --> Plan["规划专家与协调者"]
  Plan --> Approval["原所有者批准精确计划"]
  Approval --> Work["原始工作单元 / 依赖集成"]
  Work --> Verify["可信集成与验证"]
  Verify --> Review["必选与建议级绑定候选审查"]
  Review --> Outcome["原始结果 / 证据 / 显式导出"]
```

结构继承提供全部祖先资源；控制依赖决定执行顺序；命名端口传递已声明生产者的输出。工作单元路径与依赖、完整叶覆盖、显式全量汇合（all-join）以及必选/建议审查职责均由原始 DAG 与信封所有者校验。静态图不会授权任意角色、通用 Repeat 或第二套调度器；精确工单来源仅作上下文，不授予执行权限。

## 执行材料与恢复

`development.runtime.executor` 绑定阶段请求、原始作业、认领、回执、调用记录以及精确的 Git 基线与候选对象。材料 v2 与 `stage-artifacts` 传递完整声明产物、可信检查与审查意见，而不递归复制前置提示词。组合正式准入保留完整选定结构资源与准备阶段专家结果。必选 Skill 附件必须具备连续的真实 MCP 读取覆盖；已内联的完整正文无需重复读取。

`agents.runs` 拥有调用记录，`agents.mcp` 仅投递已固定的声明资源。后端加载与能力请求、资源投递以及模型实际理解/产出质量分属不同事实。容量依据原始契约的[作用域上限](../contracts/formats.md)校验，任何完整材料都不做静默截断。恢复时，当前最新绑定、当前时钟或定义库活动头均不会替换任务已保存的原始选择。

所有外部动作均保留先记尝试后发送（attempt-before-send）。应答丢失即保持未知态，直至经原始 ID、历史与回执完成对账；重启不会产生新的授权。取消投递、本地围栏、进程停止、终态结果与适用租约释放分属彼此独立的观测事实。[运维恢复](../../development/run-and-recover.md)与[证据与导出](../../development/evidence-and-export.md)均直接消费原始记录。

## 完整准备材料

组合任务定义（`schema_version: 1`）冻结实际的盘点（inventory）与规划（plan）DAG、显式协调者、每个所选叶节点/后端/模式、来源路径与完整图覆盖。`development.envelopes` 拥有纯只读的冻结读取逻辑；组合正式准入通过 `PreparationDAGInput` 使用独立的队列与请求命名空间。准备分支由原始 Workflow 调度，而非另起一套通用图运行时。

盘点与规划使用精确的起始 Git 对象与必需的祖先指令。协调者接收经校验的完整专家结果，规划输入绑定原始盘点产物。交接核验保留原始请求、回执、认领、调用与产物身份。静态完整性并不证明模型真正理解或满足业务验收。详见[工作流准备契约](../../definitions/workflows/contracts.md)。

## 端到端共享预算

`development.budget` 拥有基于标准库的策略、实例与已知槽位契约。首次准备在安装或材料处理开始前先落盘授权与唯一尝试记录；原始受监督 Worker 在同一截止时间内完成编译与收集、回收自有进程树并清理临时目录后，再发布结果与见证文件。预览读取冻结结果；创建核验 prepare 与 preview 双 SHA。恢复操作不会重新编译、不会续期时钟，也不会退还已消耗的槽位。

`PreparationDAGInput` 的分发与启动方法会检查原始剩余时间并约束 RPC 超时；`BudgetedJob` 与 `development.runtime.jobs` 保留原始所有者、槽位与终结校验。等待、重试、模型运行、材料收集与清理共享同一份不可续期预算。预算预留并不证明模型供应商实际扣费。原始 `OWNED` 作业在重启后继续保持占用；回执或台账存在不确定性时必须先对账。终态发布前必须确认自有进程已实际停止并完成收集与预算检查，由唯一 reaper 与终结器收口。

## 单实例原生六阶段

`development.six_stage` 校验在根节点或受支持父节点内显式选定的单个原生实例，要求具备精确的结构祖先以及工作/审查选择。`PreparationDAGWorkflow` 将该选择保留为只读 `native_invocation` 投影，其原始运行同时拥有审批与回执。多余实例、外部前置依赖或不受支持的混合形态会在原始准备阶段被拒绝。操作步骤见[作为子模板调用六阶段](../../development/preparation.md)。

## 显式项目来源

组合任务定义（`schema_version: 1`）可显式选择有效的精确项目记忆修订版与活动 Skill 头修订版/摘要。`development.context` 仅在原始受监督临时目录内派生同 ID 新根节点，并复用既有定义库、完整资源、权限与容量检查。首次写入意图前，在原始预留与发布锁内校验权威来源，发现漂移即拒绝此次选择。`development.envelopes.selected_context` 使用标准库代码核验已保存选择、根节点差异与完整附件。

`PreparationDAGInput.stage_material` 通过原始阶段接口携带可选的选定上下文。恢复时使用归档的原始来源字节；事后的记忆过期、修正、删除、回滚或定义库修订均不会静默替换已有任务的材料。上下文冻结不增设第二套记忆/资源库、可变状态台账或执行授权。操作步骤见[为正式任务选择项目记忆与活动 Skill](../../development/preparation.md)。
