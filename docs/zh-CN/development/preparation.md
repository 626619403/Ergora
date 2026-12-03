# 准备任务的冻结组合

[English](../../development/preparation.md) · 简体中文 · [文档目录](../../README.zh-CN.md)

## 为正式任务冻结审查组合

直接原生任务定义（`schema_version: 1`，不含 `composition`/`budget`）使用项目的四角色绑定和完整六阶段。若需冻结完整组合、阶段成员、后端与预算，请在同一 `schema_version: 1` 任务定义中添加 `composition` 与 `budget`。准备阶段生成组合正式准入信封（`schema_version: 1`，`kind: "composition-task-admission"`）。

先按[完整组合包说明](../definitions/workflows/compose.md#保存和分享完整组合)准备 manifest。用 `ergora workflow verify-manifest` 读取摘要。选择包含原生六阶段实例及其审查子树的根。从[完整任务示例](../../../examples/composition/optimization-selected-moe/task.example.json)开始，填入实际 manifest 路径、摘要、执行绑定与成员路径。按[单次预算授权](#在单次预算授权下完成准备)执行预览、准备和创建。

审查子树接收一个原 task 输入。它可以包含一名只读审查者或多个分支。声明必需与建议分支时，至少保留一名必需审查者，并通过一个明确的 all-join 收集全部结果。若审查节点需要前驱结果，用 [`review_protocol: dag`](../definitions/workflows/contracts.md) 选择数据端口，并绑定这些端口。

使用 `backend_overrides` 按实际成员路径选择后端。按 `diversity` 策略记录选择理由。每个成员保留原调用与回执，只有全部必需成员批准且其他合同满足后才能通过可信聚合。

## 为盘点和规划选择模板 Agent

[盘点与规划的完整材料配置](../definitions/workflows/contracts.md#盘点与规划的完整材料)使用组合任务定义（`schema_version: 1`）及其组合正式准入信封。两个准备阶段各选一个只读工作流子树和标准协调者：盘点成员为只读 `inspector`，规划成员为只读 `planner`。就绪专家在原祖先并发上限内运行，标准协调者消费完整原前驱结果。每位规划者接收原标准盘点结果；仅盘点协调者拥有可信基线检查。

当前图形向导、CLI 与 HTTP 共用此合同；单成员组使用相同表示。准备、工作与审查恰好覆盖全部叶。必需 Skill 附件读取、可信来源绑定、完整输出字节、原所有者计划批准与候选证据仍为强制项。具体阶段化优化树示例见 [18 叶 MoE 示例](../../../examples/composition/optimization-selected-moe/README.md)；该准备过程不执行训练或采集 profile。

## 在单次预算授权下完成准备

在 Linux/WSL2 上使用组合[任务定义（`schema_version: 1`）](../../../src/ergora/data/schemas/task-definition.json)配合显式 native 与 preparation-DAG 选择，为原六阶段赋予单次授权总预算。添加 `budget`，例如 `{"wall_seconds":3600,"cleanup_seconds":60,"model_invocations":16}`。清理预留包含在总时长内；调用次数上限覆盖盘点、规划、每个工作单元和每位审查者（含建议审查），至少应覆盖已知槽位；它计数的是模型启动槽位，而非后端内部 API 请求、token 或费用。

```bash
ergora run development preview my-project --definition task-definition.json --revision 1
# 授权准备前先审阅静态路由检查结果。
ergora run development prepare my-project --definition task-definition.json --revision 1
ergora run development preparation my-project TASK_ID
ergora run development preview my-project --definition task-definition.json --revision 1
ergora run development create my-project --definition task-definition.json --revision 1 --prepare-sha256 PREPARE_SHA --preview-sha256 PREVIEW_SHA
```

授权前预览返回 `status: route-preview`，绑定精确定义、项目修订与基础 manifest；它检查所选阶段并报告首个阻塞点，但不启动预算。准备阶段仍会检查工单来源、所选上下文与完整冻结输入。控制台在提供授权入口前调用同一预览。

首次 prepare 在读取安装或材料前保存单次预算。重复调用或回执丢失时，继续读取原 TASK_ID 而不重置开始时间。prepare 报告 `status: prepared` 后，再次预览返回完整冻结结果及 create 所需的两个 SHA；时间流逝不改变其正文，但过期后 create 不再允许发布。已保存意图继续通过原 `creation`/`resume-create` 恢复而不重新编译材料。准备绑定项目修订与登记身份，修改这些信息不会把旧授权变成新预算。

`authorized` 表示预算已保存但正文尚未启动；`unknown` 表示原尝试或清理尚未确认；`failed`/`exhausted` 不发布可用准备结果。请检查 `budget_status` 与原私有输出。失败或不确定不会自动重跑正文，须先对账原身份；新的独立授权需要新任务 ID。单次观察超过 30 秒返回 unknown 并保留原清理进程而不延长业务时长。`prepared` 仅证明准备完成。创建后沿原 `task start`/`submission`/`resume-start`/`status`/`plan`/`approve` 执行。请升级并重启本版 Worker/Executor 以消费 `.composition` 队列与 `requests-composition` 请求根，并按[显式服务管理](../operations/services.md)启动所需栈。预算自首次 prepare 起算：材料读取、排队、人工批准、重试、等待并发槽位、模型/可信命令、结果收集与进程清理均消耗同一授权，重启不续期。授权真实任务前请先备妥服务与认证。既有记录保留原身份；历史旧版输入格式须在升级前用原安装完成、取消或对账，当前安装明确报告不支持。

工作截止时间为总时长减去清理预留。到达工作截止后不再启动新工作，清理遵循原围栏。若总额在停止确认前耗尽，原 `unknown`/`CANCEL_UNCONFIRMED` 保持不变。确认停止后迟到的结果只能成为失败终态，不能发布过期 `SUCCEEDED`。一次 Agent CLI 调用不等同于一次 provider API 调用，预留槽位也不证明实际启动。输入预算与原 outcome 的 `budget` 保留原身份、期限与观察事实，既非账单，也非内核级硬实时保证。

首次启动在发送前过期不会创建新运行。若 attempt 已存在，即便新配置禁用了执行，`resume-start` 也仅查询原工作流/运行与完整输入而不重发。执行期间重启 Executor 会继续在原 jobs 账本中计入 `OWNED` 占用；当 Future 或 Temporal 运行结束时，存活或未知原作业的占用槽位不会退还。若正式回执已关联但账本更新丢失，守护进程仅对账原终态而不重跑正文。未知占用可能阻塞安装级 `max_parallel_jobs`，此时应保留原请求、尝试、所有者及停止/收集见证进行排查，切勿删除账本或手工修改终态来释放槽位。该上限不同于单任务祖先并发约束，也不构成跨任务的项目级配额。

该入口选择单个六阶段工作流实例，既可以是 manifest 根，也可以是受支持父级下的嵌套调用。多个原生实例或任意混合外层图调度仍需后续合同。

对应 API 为 `POST .../tasks/prepare`（`definition`/`revision`）、`GET .../tasks/TASK_ID/preparation` 以及原 preview/create；当前 create 显式传入 `prepare_sha256`，写请求保留同源保护与 `X-Ergora-Request: 1`。备份须同时保留已登记执行状态中的 `ergora/task-creations` 与控制目录中的 `operations/task-preparations`，仅备份控制数据库不足以包含全部材料。跨重启/跨主机或 UTC 与单调时钟偏差过大时拒绝恢复新工作，静态合同仍保持可读。

## 将六阶段作为一个子模板调用

组合任务定义（`schema_version: 1`）在同一预算合同中纳入 `composition.native`，将所选工作流实例绑定到原六阶段任务。若 manifest 根直接拥有所选准备、工作与审查，设 `instance: "root"` 并选择其直接工作与审查子级。[native-development](../../../examples/composition/native-development/workflow.json) 展示了嵌套 [prepared-delivery](../../../examples/composition/prepared-delivery/workflow.json) 的用法：按[示例依赖顺序](../../../examples/composition/README.md)导入依赖，再从目标根生成完整 manifest。

保持 `schema_version: 1`、其输入、预算与模式，使用父 manifest 的实际路径与摘要并在该实例内选择路径：

```json
{"native":{"protocol":"six-stage","instance":"root/development"},
 "review_instance":"root/development/review"}
```

将上述两个字段写入 `composition`，其余必填字段见[任务定义 schema](../../../src/ergora/data/schemas/task-definition.json)。对应 `execution.instance` 为 `root/development/work`，各单元分配至实际 Agent 叶；`preparation.inventory`/`plan` 通过 `{instance, coordinator}` 对象选择子树，协调者路径附加 `/coordinator`；`backend_overrides` 同样使用新的完整路径。仍须显式选择受信任写者边界并遵循执行/审查后端多样性策略。

沿相同的 `task preview → prepare → preview → create → start` 顺序推进，create 仍确认 prepare 与 preview 双摘要，再批准原计划。升级并重启 Worker/Executor 后使用 `.composition` 队列与 `requests-composition` 请求根，旧版本队列与历史保持完整。原任务创建记录的 `composition.native` 保存精确父定义链，原状态与终态 outcome 中的 `native_invocation` 投影同一调用。任务/运行/候选身份、批准、取消、未知恢复与证据仍由原所有者负责。

初始支持形状要求祖先仅包含此单次调用并直接转发 task 与 result；work 与 review 须为所选六阶段实例的直接子模板，inventory/plan 可有自身结构包装。准备阶段拒绝额外父分支、第二个原生实例、未执行外部输入或控制依赖。内部 work/review 继续支持既有串并行 DAG，不授权任意外层图执行。图形化任务向导可按[在正式任务页面选择组合](../definitions/workflows/compose.md#在正式任务页面选择组合)选择原生六阶段、显式授权准备后预览并创建组合正式任务；CLI/HTTP 仍可提交完整定义。

## 为正式任务选择项目记忆与活动 Skill

从复盘候选经独立采用到冻结新任务的完整串联流程，见[改进工作流](../improvement/workflow.md)。

在 Linux/WSL2 上使用同一组合[任务定义（`schema_version: 1`）](../../../src/ergora/data/schemas/task-definition.json)并附带可选 `context`。先运行 `ergora project memory catalog PROJECT` 查看当前有效记忆的 `id`/`revision`，运行 `ergora project skill list PROJECT` 查看活动头的 `name`/`digest`/`revision`。保持 `schema_version: 1`，追加以下字段并替换为真实身份：

```json
{
  "context": {
    "root_version": "1.0.1",
    "memories": [{"id": "MEMORY_ID", "revision": 2}],
    "skills": [{"name": "your-skill", "digest": "ACTIVE_SHA256", "revision": 1}]
  }
}
```

至少选择一条项目记忆、Skill 或共享案例。仅接受项目当前有效的最新记忆修订和当前活动 Skill 的精确头版本（初次导入的基线可选，但不证明已测改进）。`root_version` 是所选 manifest 根定义的新版本，必须不同于原根版本；系统保留原根 ID、全部成员路径、原权限与上限，仅追加来源上下文与完整 Skill 目录。派生包随本任务冻结，不改变活动 Skill 或全局定义库。Skill 附件要求对应实例使用 `task-mcp`/`workspace-task-mcp` 模式；读范围未覆盖新根资源 URI、同名 Skill 内容冲突或容量不足均会显式拒绝。如需调整权限，请先按原父子定义修订流程发布新 manifest。

沿原 `task preview → prepare → preview → create → start` 推进，create 仍显式确认双摘要。预览中的 `files["task.spec.json"].context` 展示所选身份，`composition.manifest` 携带完整来源与文件，`development.envelopes.selected_context` 支持离线核对原正文、来源、有效期与 Skill 附件身份。各叶的 `material_bytes` 与各作用域的 `usage`/`limits` 展示静态容量；动态仓库内容、前驱结果与完整 prompt 仍在实际阶段校验，静态余量不保证未来必然成功。

在更正、删除、过期或活动头变更后，旧选择不能首次发布；但已保存完整创建意图的中断恢复会沿用原快照（即使材料随后失效）。`task creation` 检查原意图，`task resume-create` 按其 SHA 恢复而不重选材料或延长预算。归档输入属于运行证据，删除标准记忆不会删除冻结任务或独立备份。新协议注册 `.composition` 队列与 `requests-composition` 请求根，使用前须升级并重启 Worker/Executor。CLI 与 HTTP 共用此合同。

在“正式任务 → 预览与创建”中选择原生六阶段并读取完整 manifest。“本任务资料来源”默认仅继承模板材料；如需添加项目材料，选择“继承模板并追加项目资料”、填写精确派生根版本、点击“读取当前资料目录”再显式勾选记忆与活动 Skill。页面展示完整记忆正文/来源/有效期、不可选状态与精确 Skill 头，过期与已删除记录不可选。刷新目录会清空选择；读取失败后须成功重读才可使用。目录仅为观察快照，原准入会再次核验。随后显式授权准备、审阅冻结来源与完整文件，再以双摘要确认创建。下载的授权输入包含完整上下文选择。所有既有祖先材料继续继承，页面不提供移除祖先资源或扩大权限的操作。轻量只读接口 `GET /api/projects/PROJECT_ID/skills/heads` 仅返回当前活动头而不触发工具诊断。

### 为准备阶段的一名 Agent 选择共享案例

先用共享搜索与固定查看核对案例的适用性与来源。在同一 `context` 对象下添加 `shared_case`，填写精确 ID、修订号、SHA-256 及一个使用 `task-mcp` 模式的只读准备 Agent 路径；带预算盘点 Agent 是首个已验证调用方。命令见[本地共享案例库](../improvement/memory.md#本地共享案例库)。

```json
{
  "root_version": "1.1.1",
  "memories": [],
  "skills": [],
  "shared_case": {
    "library": "/PATH/TO/SHARED/CASES",
    "id": "task-mcp-missing-sdk",
    "revision": 1,
    "sha256": "SHA256_FROM_SEARCH",
    "instance": "root/development/preparation/inventory/expert",
    "require_current": true
  }
}
```

案例库路径位于宿主机侧。所选 Agent 通过其冻结上下文资源接收精确已发布 Markdown 及其来源引用。准备阶段会校验该来源；`require_current: true` 时，create 在保存首次意图时会再次校验修订、摘要与有效性；设为 `false` 时使用准备阶段选中的有效案例即可。保存意图后，即使案例随后被更正或撤回，`resume-create` 仍读取原冻结资源与摘要。

## 使用重构配方

`refactoring` 将行为保持型重构委派给原 `large-change` 六阶段所有者。默认先执行资料盘点、规划与原所有者批准；重构实现者完成 `rewrite` 后，兼容性专家在集成了前驱的候选上完成 `compatibility`；经原可信集成/验证后，结构、正确性与测试价值三位必需审查者并行审查。

```bash
ergora workflow install-preset refactoring
ergora workflow prepare-manifest ergora-refactoring-template 1.3.11 \
  --grant examples/composition/refactoring/grant.json \
  --directory ./refactoring-manifest
```

示例位于仓库 [refactoring 目录](../../../examples/composition/refactoring/README.md)；wheel 已包含所有 Agent 与子模板，使用自有 grant 时无需示例目录。复制 [task.example.json](../../../examples/composition/refactoring/task.example.json) 为任务定义，填写真实工单、任务 ID、基线、manifest 路径/摘要及项目实际模块与调用方，同时核查完整材料范围、行为不变量、迁移与隔离回退检查。随后沿原 `task preview → prepare → preview → create` 双摘要确认及启动/计划批准推进。有效 JSON 或 prepare 成功仅证明合同可装配，行为保持由实际检查与审查证据支撑。

共享的模块/校验/协调者盘点与规划组各含 3 次真实调用，加上 2 个重构工作单元与 3 位独立终审，默认共需 11 个模型槽位。这些可复用开发 Agent 因 Agent 级下限覆盖规划阶段，在所有角色上均使用 Codex `gpt-6.2-sol/max`；独立审查者与纯文档 Agent 至少使用 `high`。完整 `backend_overrides` 须保留满足定义下限的 model/reasoning_effort，写者还须显式选择 `current-container`。`prefer-distinct` 下选用同后端须提供 `diversity.reason`，`require-distinct` 继续拒绝同后端。兼容性工作单元不替代独立最终审查。

父模板直接包含 [`ergora-codebase-quality`](../../../src/ergora/data/presets/workflows/ergora-refactoring-template/skills/ergora-codebase-quality/SKILL.md)，所有后代继承关于目标仓库规范、真实调用方与测试接缝的完整指导。原任务/预算/候选身份与恢复所有者保持不变；安装与静态预览不批准业务迁移。

重构实现者、结构审查者、正确性与测试价值审查者以及兼容校验者的定义与组合均由本仓库维护；工程指导参考[内置专家定义](../definitions/agents.md#内置专家)并保留各来源许可。它们是独立可版本化的专长配置，Codex/Claude Code 为实际运行后端；选择后端不会自动导入该工具的所有私有提示、Skill 或调度框架，后端能力与完整材料读取按[Agent 后端指南](../agents/backends.md)分别核验。

若仅需在独立项目调用中使用该 Skill，可在登记真实 `my-project` 后从本仓库 checkout 根目录运行：

```bash
ergora project skill import my-project \
  src/ergora/data/presets/workflows/ergora-refactoring-template/skills/ergora-codebase-quality
```

独立 `agent run --skill ergora-codebase-quality` 消费项目当前采用版本，这与模板内固定 Skill 是两种显式选择。首次同名导入成为初始基线，后续候选仍须经过[Skill 评价与采用](../improvement/skills-and-evaluation.md)。项目导入或编辑宿主机 Skill 不会修改冻结模板；正式任务更换材料须选择新版本与 manifest。

继续阅读：[创建正式开发任务](tasks.md) · [提交、观察与恢复开发任务](run-and-recover.md)。
