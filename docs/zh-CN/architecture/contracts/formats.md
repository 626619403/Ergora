# 结构化格式与校验所有者

[English](../../../architecture/contracts/formats.md) · 简体中文 · [文档索引](../../../README.zh-CN.md)

共享结构采用 JSON Schema Draft 2020-12，核心结构校验由 `ergora.configuration.validation` 基于 `jsonschema==4.24.0` 完成。业务 API 接收并保留普通 Python JSON 值；校验过程不做类型强转、不自动注入 schema 默认值，也不通过 Pydantic dump 重新编码。当前调用链路参见[架构概览](../current.md)。格式版本、定义语义版本、项目修订号与内容摘要分别标识不同事实，不可互相替代。

## 当前格式与职责

| 输入 / 结果 | 结构来源与版本 | 业务职责 |
| --- | --- | --- |
| 内置分层与组件目录 | `data/components.json`，目录 `schema_version: 1`；配置按 Draft 2020-12 解释 | `configuration.catalog` 拥有内置目录与展示投影；不运行外部插件 |
| 角色与受支持工具绑定 | 上述配置；项目 v1 中的绑定沿用既有独立无版本 `{tool, ...}` 格式 | `configuration.bindings` 委托给实际所有者：`agents.invocation` 校验角色/能力，`improvement.kernel` 校验原生路径，`issues.backends` 校验 tracker 连通性；其他支持层校验 schema 与 ReMe URL/环境变量名；共享结构校验 |
| 指定工单观测 | `data/schemas/issue-observation.json`，独立于任务与请求版本 | `issues.backends` 校验原生响应与完整原始字节摘要；`issues.application.show` 附加固定项目修订号、配置摘要与观测时间。`source` 包含完整 API 基址、命名空间与编号或 `iid`，原生 ID 单独存入 `issue`；正文属于 `context_only`，`show` 既不写入表行也不派发工作。`ETag` 与更新时间不构成写入 CAS |
| 工单快照与显式上下文关联 | `issues.identity.validate_snapshot`、`issues.snapshots` 所有者与 `issues.application._LINK` 在统一 SQLite 基线表上校验严格领域记录 | 快照 SHA 对不含 `observed_at` 的完整观测及其对应 tracker 绑定的 UTF-8 规范 JSON 计算摘要；首次观测时间单独存储。关联记录固定快照 SHA、任务 ID 与原始创建意图/编译 SHA；`created_revision` 为项目修订号，`operator_asserted_context` 不授予执行权。离线备份在不解析当前凭据或原执行目录的前提下校验记录、列、摘要与引用 |
| 显式候选评论 | `issues.writebacks` 中的严格领域 v1 意图/尝试/结果与观测契约；统一 SQLite schema 1 包含其两张专用表 | 固定正文与范围绑定原始工单来源、任务/创建/运行/候选/导出；意图 SHA 还包含准备行为者与项目历史。逻辑范围全局唯一；重新准备或新请求 ID 不会重发，已提交尝试不再留出新 POST 槽位。只有完整原始 201 响应中受支持的目标、作者、完整正文及已保存结果才构成已确认（acknowledged）；后续观测绝不能证明原始尝试 |
| Agent 结构化结果 | `agents.invocation.result_schema` 生成所选模板角色的必需产物与审查结论；命令信封沿用 `stage-json` | `agents.invocation.validate_result` 用同一 schema 校验实际输出，保留非空摘要/产物并拒绝多余字段；进程成功不等于正式验收通过 |
| 静态 Agent 定义包 | `data/schemas/agent-definition.json`，严格整数版本 `1`；定义库所有者校验索引 | `definitions.agents` 校验功能/后端、包内资源与精确版本；离线备份按索引→对象→资源链路核验，不增设新数据库表，也不授予运行时准入 |
| 静态工作流定义包与预览 | `data/schemas/workflow-definition.json`，严格整数版本 `1`；预览与授权均为严格整数 `1` | 支持在 `reviewer` 节点上可选声明 `required`/`advisory` `review_requirement`、独立操作节点与根 `completion`；`definitions.workflows` 校验精确引用、端口/有界 DAG、完整祖先材料/权限与预算。预览保持 `executable: false`；`definitions.bundles` 逐包发布且不附带执行权限 |
| 完整静态清单、叶输入与 MCP 作用域 | `composition-manifest.json` / `composition-input.json` / `task-mcp-scope.json` | 固定完整包目录树与已接受预览，包含精确材料与来源；`definitions.workflows` 拥有冻结与核验，`agents.runs` 拥有调用准入，`agents.mcp` 仅投递本次调用的固定资源；导出包不会改变静态 `execution_authorized: false` |
| 用户正式任务定义 | `data/schemas/task-definition.json`，严格整数版本 **1**；直接原生任务省略 `composition`/`budget`，组合准备任务包含 `composition` 与 `budget` | 应用层绑定项目修订号与有效绑定。组合任务定义选择单个原生六阶段实例、准备/工作/审查图、预算以及可选工单来源或项目上下文。创建阶段先发布原始文件，再由独立操作提交 |
| 正式任务 spec / 组合信封 | 直接原生 spec 与组合态 `composition-task-admission` 信封（严格整数 `schema_version: 1`） | 信封所有者校验完整身份；输入所有者选择已登记的 Workflow、Activities 与请求根目录。组合准入信封冻结完整组合准入及其原生 spec 投影 |
| 当前带预算准备 | `development.budget` 拥有严格标准库策略/实例/槽位契约；`PreparationDAGInput` 与原始任务创建共同消费 | 首次授权在昂贵工作开始前先保存定义、项目、登记身份以及 UTC/同次启动基准起点。预览读取冻结结果；创建核对 prepare 与 preview 双 SHA。等待、重试、执行、收集与清理共享同一截止时间。槽位有限且不可退还；唯一终结器要求原始自有进程已停止并通过收集与预算检查 |
| 组合任务中的原生六阶段实例 | `development.six_stage` 校验 `composition.native`；当前 `PreparationDAGInput`/Workflow 执行受支持投影 | 在根节点或受支持父节点内选定单个原生实例，绑定精确祖先引用及其工作/审查子图。多余原生实例或不受支持的兄弟/前置形态会在准入阶段被拒绝。`native_invocation` 是只读结果投影，不是第二个父运行、审批或状态台账 |
| 组合任务中的可选项目上下文 | `development.context` 冻结精确的记忆 ID/修订号与 Skill 名称/头修订号/摘要；`development.envelopes.selected_context` 核验原始绑定 | 选定清单与根节点仅在原始受监督准备中派生，保留完整资源、权限与容量检查。首次写意图前在原始预留/发布锁内核验权威来源，发现漂移即拒绝；恢复使用已保存原件，不替换为当前活动头。`PreparationDAGInput.stage_material` 承载所选上下文 |
| 正式执行材料 | `development.runtime.executor` 发布原始准备/工作/审查材料记录；`stage-artifacts` 仍为声明产物协议 | 组合正式准入传递完整声明阶段产物、可信检查与审查意见。准备阶段保留精确专家与协调者结果以及完整必选 Skill 附件读取覆盖。前置提示词与日志留在原始回执中。容量不足时拒绝整份输入。正式上下文、独立叶输入、静态资源上限与证据响应上限分属不同契约，见下表 |
| 离线任务交接包 | `task-handoff` ZIP、清单与去重 blob；`development.handoff` 校验完整原始契约 | 组合交接包包含完整 `contract.original_input` 及其规范 SHA。清单容量遵循经校验的原始契约：组合正式准入允许 4 MiB，直接原生交接包允许 1 MiB；blob、总载荷、成员数与包体上限各自独立。核验仅证明内部字节与声明关系一致，不证明来源认证或执行成功，也不能替代执行/控制/Git 备份 |
| 评测输入 | `data/schemas/evaluation-manifest.json`，严格整数版本 `1` | `improvement.evaluation.register` 拥有严格整数版本 `1`、安全/唯一用例 ID、三划分、可信文件解析与指纹；禁止顶层与用例中出现多余字段 |
| 评测器响应 | `data/schemas/evaluation-result.json` 校验计分与无分两种信封 | 计分结果提供有限数值的 `score` 与 `cost`、布尔值 `passed` 与字符串 `feedback`。不可评测结果提供 `outcome: "unevaluable"`、`cost`（有限非负数或 `null`）与字符串 `feedback`。若套件固定了 `execution_identity`，两种响应均会识别该字段，接受分数前先核验并在冻结单位下汇总成本。[评测器协议](../../improvement/skills-and-evaluation.md) |
| 离线控制平面备份 | `data/schemas/state-backup.json`，严格整数版本 `1` | `operations.backups` 校验数据库、文件、Skill 与来源身份以及同平台原主目录恢复；CLI 状态命令不会先创建或迁移 `State` |
| 完整项目登记与旧登记导入 | `data/schemas/project-registration.json`；导入规范与旧项目格式复用其属性结构，版本均严格为整数 `1` | `configuration.registrations` 拥有 Git 根目录、角色能力、检查项、修订号以及意图/恢复；`native.registration` 拥有投影路径、原始范围/路径校验与不覆盖发布。每份投影上限 1 MiB；旧来源需为原始运行时可读的 UTF-8 |
| CLI JSON 文件 / Web 请求体 | CLI 保留 `utf-8-sig`（接受 UTF-8 BOM）；Web 保留原有 Pydantic 传输 DTO | 业务绑定与评测复用同一组函数；传输层错误仍由各自入口解释。Agent 与评测器的 stdout 保持严格 UTF-8 JSON，不自动剥离 BOM |
| 冻结参考的编译 / 请求 / 回执 / 训练契约 | 原始 `dev_platform` / `agent_platform` 版本与校验器 | 冻结 schema、可信检查、审批权限与规范编码保持不变；训练准备与 Worker 不会启动实际训练 |
| 训练准备恢复意图 | `training.runtime.preparation` 领域 v1；原始状态目录中的不可变 JSON，总计不超过 16 MiB | 固定项目、主目录、执行安装、登记与修订号、完整请求、原始源码内容/字节 SHA 以及三份精确发布字节序列。预览与已保存意图的规范 SHA 标识同一对象；原始清单绑定仍对原始文件字节做哈希，不引入实验数据库、自动重试或自动批准 |
| Skill 元数据与资产、记忆、调研与持久化文档 | 沿用各领域既有格式与 `schema_version` | 原模块在统一 SQLite schema 1 基线上拥有目录、修订号、来源与领域状态，并执行显式 schema 版本校验 |

结构错误统一采用 `CONTEXT at /field/0: REASON` 格式；路径使用 JSON Pointer，将 `/` 与 `~` 分别转义为 `~1` 与 `~0`。缺失字段或多余字段的结构错误指向所属容器对象并在原因中列出字段名。业务错误仍返回具体业务原因，而不把 URL 可达性、文件可用性或评分判断伪装为 schema 规则。

`integer` 要求 Python 层满足 `type(value) is int`，拒绝 `bool` 与 `1.0`，同时复用 `number` 的有限数判定，防止超大整数因类型检查不一致绕过范围约束。各字段各自声明边界；原生工单 ID 与项目修订号仅设正数下界，不预设较小的上界。`number` 保留经原有 `math.isfinite` 判定为有限的 `int`/`float`，拒绝 `bool`、`NaN`、`Infinity` 以及超出该数值表示范围的超大整数，后者会转换为可读的 `ValueError` 而非让 `OverflowError` 中断用例。字段范围沿用原实现（例如 mini 步数 1–1000、成本 `> 0` 且 `≤ 100`）。这比 JSON Schema 默认的“数学整数”解释更严格，外部校验器同样须遵守这些领域语义。

评测清单强制要求严格整数 `schema_version: 1`，拒绝 `1.0`、布尔值及其他任何版本。未知内置目录版本仍在既有加载边界处被拒绝。

## 新增或调整字段

现有驱动的配置结构应在组件配置中统一调整；表单、目录与核心结构校验随包同步生效。跨字段角色能力、凭据、可信文件与审批规则保留在责任模块中；仅增加字段描述不会自动生成 SDK 适配器。测试应覆盖真实输入、失败路径、CLI/API 一致性以及必要的旧身份兼容，而不只是把同一份描述抄写成断言。

引入新格式版本或修改摘要编码时，必须同步设计迁移、旧客户端访问防护与回滚方案；schema 默认值、DTO 强转或二次 dump 都不能替代迁移设计。基础包仅引入 schema 校验栈，Web、GEPA、Temporal 等继续保持为可选依赖。

## 受支持的任务路由与材料上限

当前路由集合由[应用定义](../../../../src/ergora/development/application.py)、[创建准入](../../../../src/ergora/development/runtime/creation.py)、[输入选择](../../../../src/ergora/development/inputs.py)与[信封校验](../../../../src/ergora/development/envelopes.py)共同确定。用户任务定义与组合准入信封均采用严格整数 `schema_version: 1`：直接原生任务省略 `composition`/`budget`，组合任务包含 `composition` 与 `budget`（以及可选的 `source`、`context` 或 `amendment`），并编译为 `composition-task-admission` 信封。原始证据始终绑定到生成它的格式。

| 边界 | 当前精确范围 |
| --- | --- |
| 用户定义 JSON | 1 MiB，由 `task-definition.json` 独立校验。 |
| 正式准入 / 作业传输载荷（wire） | 组合 `composition-task-admission` 为 4 MiB（`4 * 1_048_576` 字节）；直接原生 spec 保持 1 MiB。`wire_limit` 校验完整原始文档。 |
| 正式材料上下文 | 组合 `composition-task-admission` 为 4 MiB；直接原生 spec 保持 1,000,000 字节。`context_limit` 独立于模型 token 容量与具体工具的输入上限。 |
| 创建契约文件 | 普通文件每个保持 1 MiB；`task.spec.json` 遵循实际准入 wire 上限。完整创建意图保持 16 MiB（含编码后的完整材料）。 |
| 独立组合叶准备 | `--max-prompt-bytes` 保持 1–1,000,000 字节；发布包的文件大小、数量与深度限制依然生效，与组合正式上下文上限相互独立。 |
| 静态工作流资源 | 声明的 `material_bytes` 上限保持不超过 1,000,000，覆盖全图及祖先作用域内的完整静态提示词。动态端口与正式上下文另有各自校验。 |
| 离线交接包 | 经校验的组合正式准入清单上限 4 MiB，直接原生清单 1 MiB；单个 blob 16 MiB；去重后总载荷 64 MiB；整包 72 MiB；成员数 4096。 |

其他读取器各自保留独立的产物、窗口与响应上限。4 MiB 的正式传输上限不会自动放大 256 KiB 计划条目、16 MiB 证据产物、独立叶提示词或模型上下文窗口。调整任何上限前，请先查阅[证据与交接操作](../../development/evidence-and-export.md)、[叶准备指南](../../definitions/workflows/leaf-calls.md)以及对应的真实源码所有者。
