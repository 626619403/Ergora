# CLI、HTTP 与控制台传输层

[English](../../architecture/interfaces.md) · 简体中文 · [文档索引](../../README.zh-CN.md)

## 图形页面与低代码能力

前端采用第一方原生 ES 模块并随包携带 Cytoscape，无需 Node 构建流程，也不依赖运行时 CDN，默认使用 **Obsidian 暗色工作室主题**（`data-theme="obsidian"`，可选持久化切换亮色对比主题）。`app.js` 负责导航、刷新以及画布挂载与销毁；`studio.js` 负责 48px 活动栏、`Cmd/Ctrl+K` 命令面板、非阻塞右侧滑出详情/目标抽屉、纯文本安全字符微动画角标挂件（消费可选只读 `/api/ui/animations*` 端点并提供纯 Unicode Convergent Prism 降级与 `prefers-reduced-motion: reduce` 支持）以及只读监管者 Goal Mode 状态栏；`api / ui / state` 提供传输、DOM 操作与界面选择状态，不保存正式执行的权威真相。

```mermaid
flowchart TB
  App["app.js"] --> Studio["studio.js / 活动栏、命令面板、抽屉、字符挂件、Goal HUD"]
  App --> Views["overview / tools / memory / skills / research / projects"]
  App --> Draft["workflow.js / 工作单元草稿"]
  App --> Definitions["definitions.js / 定义库与修订会话"]
  App --> Tasks["tasks.js / 开发任务详情与原始 ID 恢复"]
  App --> Training["training.js / 显式原始实验控制"]
  Training --> TrainingPanels["training-preparation / training-cancellation / training-evidence"]
  App --> Retrospectives["retrospectives.js / 完整证据与候选导出"]
  Retrospectives --> Shared
  App --> Issues["issues.js / 当前工单与离线快照"]
  Views --> Agents["agents.js / 独立调用"]
  Views --> RoleMatrix["role-matrix.js / 角色后端与模型路由矩阵"]
  Definitions --> Graph["composition-graph.js / 已发布预览图"]
  Definitions --> Compare["composition-comparison.js / 两个精确预览对比"]
  Tasks --> Selection["task-composition.js / 清单与逐叶选择"]
  Tasks --> Candidate["candidate-observation.js / 显式原始候选分支观测"]
  Candidate --> Shared
  Tasks --> SavedReview["candidate-review.js / 已有审查链接与离线读取"]
  Tasks --> WritebackView["issue-writeback.js / 原始意图准备、发送、状态与有界观测"]
  WritebackView --> WritebackOwner["issue_writebacks / 既有统一生命周期"]
  SavedReview --> Shared
  Selection --> Fields["binding-fields.js"]
  Views --> Fields
  App --> Shared["api / ui / state"]
```

- **工作单元草稿**：`workflow.js` 拥有草稿语义、完整 JSON 与原始工作单元正文、目标 ID 与已观测修订号、有界编辑命令、撤销/重做以及画布布局。缓冲区按控制目录与项目相互隔离；保存操作仍调用草稿与参考校验入口，不会直接生成开发任务。
- **独立定义修订**：`definitions.js` 调用既有的两类应用用例；JSON 与 YAML 仅是同一数据结构的不同输入语法。完整资源变更基于新的暂存目录树派生；预览返回候选摘要与目录列表，检查与发布环节会重新核验已接受的候选。CLI 与 HTTP 均不另行实现独立的文件身份算法。
- **已发布图与对比**：`composition-graph.js` 展示原始编译器产出的完整路径、结构/控制/数据三类关系以及全文检查器，支持折叠、搜索与键盘选择；画布坐标不进入摘要计算。对比视图仅投影同一授权下两个已发布预览的差异，不会在浏览器中推断权限或编译未发布候选。
- **开发任务选择**：`tasks.js` 遵循原始创建与原始 ID 恢复用例，收集可选来源快照，并在具备完整执行组合时提交既有 `definition3`（及现行受支持组合格式）；`task-composition.js` 仅持有完整清单选择、工作单元分配与逐叶绑定；`binding-fields.js` 负责共享 schema 字段展示。正式准入始终由后端把关。原始 v7 导出记录可打开 `candidate-observation.js` 中的内聚观测弹窗，调用既有的 `issues.application.remote_candidate`；任务所有者提供固定的原始记录与存活性条件，不依赖旧弹窗内容。观测视图仅管理临时基线选择、异步代际与安全结果展示，不做持久化也不做平台分发。`candidate-review.js` 封装已有 PR/MR 的显式保存、原始字段恢复与独立 SHA 读取，复用既有的 `issues.application.link_review` 与 `review_link`；通过同一幂等 POST 进行恢复时可能发生首次落盘，因此页面不宣称其为只读操作，也不在浏览器端另建恢复台账。`issue-writeback.js` 封装评论与标签的准备、原始字段恢复、独立 SHA 状态、显式发送以及有界观测，直接消费既有的 `issue_writebacks` 统一生命周期；页面仅管理临时选择与忙碌态，不做平台分发也不维护第二套台账，且在状态未知时不提供发送入口。

- Web 控制台通过 `/api/autopilot/*` 读取 Autopilot 运行并提交检查点决策。`POST /api/autopilot/runs` 转发 `owner_receipts`，用于在启动时启用所有者回执。`POST /api/autopilot/runs/{run_id}/decide` 转发 `carryover_blockers`，用于选择带入下一轮修订的建议性阻塞项。对应的 CLI 参数为 `--owner-receipts` 和 `--carryover-blocker`。[Autopilot 指南](../operations/autopilot.md)
- **Obsidian 暗色工作室外壳与 Goal Mode 状态栏**：`studio.js` 绑定活动栏分区、`Cmd/Ctrl+K` 命令面板、主题切换、滑出抽屉以及可选 `/api/ui/*` 只读元数据，全程不引入内联事件处理器与 `innerHTML` 注入面。监管者 Goal Mode 状态栏严格在当前 `(project, control_home, selection_generation)` 作用域内探测 `/api/goals`，当服务端未挂载 Goal Mode 端点时如实降级为只读契约说明；浏览器状态绝不创建第二调度器或伪造目标锁定。
- **角色后端与模型路由矩阵**：`role-matrix.js` 挂载于 `tools.js`（亦可通过 `Cmd/Ctrl+K` 命令面板直达），消费 `GET /api/projects/{project_id}/role-bindings`、`POST /api/projects/{project_id}/role-bindings/preview` 与 `PUT /api/projects/{project_id}/role-bindings`（并在 `binding-fields.js` 中提供基于 `model_catalog` 的 `<datalist>` 模型建议）。操作者可按模板筛选角色、套用内置预设（如 `hybrid-gemini-codex`）或按角色/按后端设置自定义模型 ID 与推理强度字段（`reasoning_effort` 与 `effort` 按工具隔离，绝不跨工具泄漏）；所有写入均须携带预览摘要（`preview_sha256`）与期望项目修订号显式确认，草稿一经修改即清空旧预览，服务端返回 HTTP 404 时诚实降级，绝不静默切换模型。

视图、控制目录、项目、原始运行与编辑代际共同约束迟到应答；已被替换的会话无法写回新会话。草稿与资源缓冲区使用有界内存历史与 `sessionStorage`，在数据损坏或超出配额时提供明确的下载与清空选项。画布布局、折叠状态与浏览器缓存都不是契约、执行台账或协同编辑存储。

当前低代码能力可调整受支持的工具与模型、预算、资源、专家组合、受约束 DAG 以及按实例配置的后端。新增可信阶段、任意角色调度、自定义运行器或通信协议仍需通过代码实现与版本化验收；在画布上连线不会自动实现这些能力。
