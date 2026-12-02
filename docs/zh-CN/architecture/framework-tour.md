# Ergora 框架导览

[English](../../architecture/framework-tour.md) · 简体中文 · [文档索引](../../README.zh-CN.md) · [架构合同](current.md)

Ergora `0.2.0` 是一个面向项目绑定专项 Agent、工作流组合、正式软件交付、训练实验以及可复用改进的控制平面。定义描述可复用行为；每次操作都会冻结自身输入、校验执行权限，并在其原始身份下产出证据。

本导览覆盖当前的 `0.2.0` 架构以及在 `portability.yml`、`quality-gates.yml` 与独立的 `campaign-temporal.yml` 中强制执行的静态治理门禁（全仓 Ruff 深规则、Pyright `standard` 目标、AST 权威写所有权门禁、包环棘轮以及公共卫生与保密门禁；详见[测试与 CI](testing.md)）。下文中的历史线上控制引用保留其原始发布提交（例如 `ea8838b0dba3fb75ce64a6ae44e4540f438ada78` 以及位于 `b62fa02` 的日常 CLI 与控制台核验）。本地定义库拥有各自的修订身份。[原始 Portability 运行记录](https://github.com/inferiorMouse/Ergora/actions/runs/46358670705/attempts/1) · [交付与日常启用](../PLAN.md)

## 系统全貌

模板库提供精确的随包内置及已保存起始图。操作者可在选择执行路径之前预览并冻结模板。

```mermaid
flowchart TB
  Entry["CLI 与控制台"] --> Selection["冻结的项目与<br/>模板选择"]
  Selection --> Graph["独立<br/>Agent 图"]
  Selection --> Session["原生项目<br/>会话"]
  Selection --> Development["正式<br/>开发任务"]
  Selection --> Training["训练<br/>实验"]
  Selection --> Campaign["Campaign"]
  Graph -.-> Evidence["原始证据<br/>与恢复"]
  Session -.-> Evidence
  Development -.-> Evidence
  Training -.-> Evidence
  Campaign -.-> Evidence
  Evidence -. "选中证据" .-> Improvement["复盘与经核验的<br/>Skill 采用"]
```

### 详细执行与证据路径

```mermaid
flowchart TB
  Entry["CLI 与 Web 控制台"] --> Select["选择一项操作"]
  Entry --> Freeze["静态预览与冻结<br/>精确 manifest 与选择项"]
  Entry --> RoutePreview["所选路径预览<br/>静态准入与精确阻塞项"]
  Entry -->|CLI| SharedCases["共享案例 CLI<br/>本地 Markdown 案例库"]
  Assets["起始模板库<br/>默认六阶段或其他精确图"] --> Freeze
  Freeze -. "所选材料" .-> Select
  Freeze -. "原始图与绑定" .-> RoutePreview
  RoutePreview -. "准入事实" .-> Select
  RoutePreview -. "固定后续" .-> ReviewPreview["静态固定审查准入<br/>冻结分支、摘要与输出投影"]
  Config["控制主目录、项目修订、绑定与授权"] --> Select

  Select --> Check["固定检查 CLI<br/>独立授权"]
  Select --> Graph["独立工作流图<br/>就绪 Agent 与声明策略"]
  Select --> Session["已准备叶节点或原生项目会话<br/>新 Codex 轮次校验召回记忆"]
  Select --> NativeImplementer["原生 CLI 实现者<br/>Antigravity 与 DeepSeek 选项"]
  Select --> Dev["正式任务<br/>原始准备与创建就绪状态"]
  Select --> Train["训练实验与有限控制器<br/>training.application"]
  Select --> Campaign["Campaign 操作者 CLI<br/>记录、观察或停止"]
  Select --> Improve["复盘与 Skill 评价<br/>improvement"]

  Check --> CheckJob["已登记执行器<br/>原固定检查 Job"]
  Graph --> GraphProof["离线 run graph inspect<br/>已保存恢复与历史 Agent 证据"]
  Graph -->|仅所选路径等待| Choice["可选监督检查点<br/>原始建议与可选分支"]
  Choice -. "已保存决定" .-> GraphProof
  Choice -. "后续或显式选择" .-> Specialist["单个冻结 Agent 分支<br/>原始时钟与 STOP"]
  Specialist -. "原分支结果" .-> GraphProof
  Choice -. "已批准原始后续" .-> Child["固定审查子图<br/>实时原回执检查<br/>原授权、截止时间与 STOP"]
  Child -. "原子图回执" .-> GraphProof
  Choice -. "选中的打包咨询" .-> Consultation["打包审查者请求与回复<br/>原始 Agent 证据"]
  Consultation -. "已保存咨询决定" .-> GraphProof
  Graph --> BranchPolicy["声明的失败策略<br/>独立分支与必选输出"]
  BranchPolicy -. "已核验失败或省略输出" .-> GraphProof
  Graph --> Gate["verify-fixed-check<br/>建议审查前的回执门禁"]
  CheckJob -. "回执或有界等待" .-> Gate
  Gate --> GraphProof
  Graph --> CandidateRead["verify-evidence<br/>与就绪 Agent 并行的单次读取"]
  CandidateRead -. "已核验证据" .-> GraphProof
  Graph --> FlowMap["训练提案<br/>性能剖析前核验 FlowMap"]
  FlowMap -. "原生产者或阻塞" .-> GraphProof
  Graph -. "Agent 图、已存证明或中断等待" .-> Resume["可选 run graph recover<br/>获取原锁并检查已存截止点"]
  Resume --> GraphProof
  Session --> Turn["原叶结果或 Codex 轮次<br/>分派与原生观察"]
  Dev -. "显式准备选择" .-> CaseLeaf["单个冻结准备叶节点<br/>如要求则在首次意图时检查现行案例<br/>按已存意图重放"]
  SharedCases -. "操作者选择 ID、修订与摘要" .-> CaseLeaf
  Dev -->|显式提交| Six["原 Temporal 六阶段<br/>精确批准与候选证据"]
  Train --> Runner["原训练执行器<br/>守卫预检、运行器与归档"]
  Runner -. "已登记本地 GPU 运行器" .-> WorkloadPreflight["可选工作负载启动预检<br/>检查实际命令与设备顺序<br/>申请资源池前复核授权"]
  Campaign --> CampaignRun["原 Temporal Campaign<br/>显式观察、STOP 与到期"]
  Campaign --> Worker["本地 Campaign Worker<br/>有界原 Run 读取与 STOP 屏障"]
  Entry -. "本地 campaign receive-notice" .-> CIHint["签名 GitHub Actions 提示<br/>冻结来源、原 Campaign Run 与 Job"]
  CIHint -. "启用到期前终态所有者观察" .-> Worker
  Worker -. "原队列" .-> CampaignRun
  CampaignRun -. "已确认 record-only 续跑" .-> Rollover["单个经校验后继 Run<br/>原 Job 与截止时间"]
  CampaignRun -->|类型化完整结果或所有者释放| CampaignRead["可选定时器或立即到期读取<br/>单次受保护状态 Activity"]
  CampaignRun -->|已确认操作者等待| CampaignWait["已接受的固定检查等待 Update<br/>同一原 Job 与执行器"]
  CampaignRun -. "冻结固定检查计划" .-> OwnerWindow["自动首次观察与所有者通知截止点<br/>默认到期时间或可选截止时间减清理预留"]
  Worker -->|arm_wait_on_worker| FirstOwner["自动首次观察<br/>精确已授权固定检查 Job"]
  CheckJob -. "已登记请求与 Job 证据" .-> FirstOwner
  OwnerWindow -. "原截止点与 STOP" .-> FirstOwner
  FirstOwner -->|queued 或 attempted| ArmWait["原等待 Update<br/>发送前保存<br/>已存在等待时按同一 ID 对账"]
  FirstOwner -. "已保存或并发等待" .-> ArmWait
  ArmWait -->|经校验原始接受| CampaignWait
  FirstOwner -->|admit_completed_before_first_wait| CompletedFirst["首次等待前已通过的 Job<br/>校验回执与清理<br/>发送前保存终态所有者 Update"]
  CompletedFirst -->|经校验原终态 Update| Ready
  CheckJob -. "默认已完成 Job 阻塞或所有者窗口到期" .-> FirstWaitBlocker["只读首次等待阻塞项<br/>原 Job 观察摘要"]
  CampaignWait -->|原到期时间或迟到等待后立即触发| CampaignRead
  CampaignWait -. "经核验所有者通过与 Job 清理<br/>早于冻结所有者截止点" .-> Ready
  CampaignWait -->|等待接受后的选中指派| Assignment["独立原生任务 A2<br/>同一角色、独立授权"]
  Campaign -->|可选托管训练指派| TrainingWait["冻结的待完成训练尝试<br/>首次 Start 前的所有者确认"]
  Runner -. "当前所选原生门禁来源" .-> TrainingWait
  TrainingWait -->|经核验首个 Workflow Started 与新 A2 检查| Assignment
  CampaignRead -->|固定检查唤醒| Ready["单次经核验原始就绪<br/>受保护结果或已启用观察"]
  CampaignRead -. "带可选实时等待的托管完整结果" .-> TrainingRoot["已观察训练根任务<br/>结果与独立租约证据"]
  CampaignRead -. "心跳超时且具备持久完整结果回执" .-> FullResultRecovery["可选仅核对回执 Activity<br/>同一 Run、读取窗口与 STOP"]
  FullResultRecovery -. "经校验已存结果与清理" .-> TrainingRoot
  CampaignRead -. "心跳超时且确认回执前丢失" .-> FullResultReobservation["可选受保护重读<br/>同一 Job、尝试、截止点与 STOP"]
  FullResultReobservation -. "经核验原始结果" .-> TrainingRoot
  Worker -->|wake_on_screen_owner_notice| ScreenNotice["已保存所有者通知与 Signal<br/>原 Campaign Run"]
  Runner -. "原筛选执行器回收" .-> ScreenNotice
  ScreenNotice --> ScreenNoticeCheck["有界通知检查<br/>匹配已存通知、原生尝试与回收"]
  CampaignRun -->|定时筛选根任务| ScreenTimer["原 due_at Timer<br/>无已接受通知时的兜底"]
  ScreenNoticeCheck -. "不可用通知" .-> ScreenTimer
  ScreenNoticeCheck -->|校验在 due_at 前完成| ScreenRead["单次受保护类型化筛选 Activity<br/>History 记录实际调度<br/>原截止时间与 STOP"]
  ScreenTimer -->|兜底到期| ScreenRead
  ScreenRead --> ScreenRoot["已观察筛选结论<br/>原始结果与独立租约"]
  CampaignRead -. "受保护所有者释放" .-> ReleaseRoot["已观察本地所有者释放<br/>原 Run、尝试、会话与租约"]
  CampaignRead -. "释放读取心跳超时" .-> ReleaseRecovery["可选仅核对回执 Activity<br/>同一 Run、读取窗口与 STOP"]
  ReleaseRecovery -. "经校验回执与清理" .-> ReleaseRoot
  TrainingRoot -. "已记录前置结果" .-> DependentCheck["依赖固定检查观察<br/>实时资格与预授权 Job"]
  CheckJob -. "自身原 Job 证据" .-> DependentCheck
  CampaignRun -. "已确认手动通过" .-> Ready
  Ready --> Wake["可选 Codex 唤醒 Activity<br/>单次原尝试与归属 STOP"]
  TrainingRoot -. "可选已核验训练就绪" .-> Wake
  ScreenRoot -. "可选已核验筛选结论" .-> Wake
  ReleaseRoot -. "可选已核验所有者释放" .-> Wake
  Wake -->|单个接手方| Turn
  Wake -->|带任务指派| AssignmentResume["A1 原生认领与预留<br/>校验原槽位可用性"]
  Assignment -. "原 A2 回收与槽位释放" .-> AssignmentResume
  AssignmentResume --> Turn
  Improve --> Eval["可信评价<br/>经核验清单与互斥划分"]
  Eval --> ScoringArchive["原始评分归档<br/>冻结套件与绑定 Skill 的请求和响应"]
  ScoringArchive --> Adoption["经校验完整套件对比<br/>显式 Skill 采用"]

  GraphProof -.-> Recover["读取原始 ID、回执与结果"]
  CheckJob -.-> ActionRead["原始动作观察<br/>固定检查与训练回执"]
  Turn -.-> Recover
  NativeImplementer -. "原始原生终态与结果" .-> Recover
  Six -. "按原 Run 查找 Plan" .-> Recover
  Runner -.-> Recover
  Runner -. "失败后保留的归档" .-> RetainedArchive["训练证据<br/>显式保留归档读取"]
  Runner -. "通过的托管完整归档" .-> Primary["持久主检查点<br/>早于原 tracking"]
  Primary -. "已保存证据" .-> RetainedArchive
  Primary -. "经核验原生成功与回收" .-> TrainingRoot
  RetainedArchive -.-> Recover
  Runner --> Capture["托管 CPU 剖析<br/>原始字节与持久检查点"]
  Capture -->|渲染前已记录| ProfileExport["派生剖析导出<br/>可选失败可与主结果成功共存"]
  Entry -. "CLI 或 HTTP 证据选择器<br/>精确原尝试与采集 SHA-256" .-> ProfileRead["只读剖析恢复<br/>基于原始采集的有界文本"]
  Capture -. "经核验原始字节" .-> ProfileRead
  ProfileExport -. "锚定到原结果的回执" .-> ProfileRead
  ProfileRead -.-> Recover
  Runner -. "原托管尝试" .-> Lease["训练执行回读<br/>有界释放证明与历史时钟"]
  Lease -.-> ActionRead
  ActionRead -. "同一原 Job" .-> CampaignRead
  ActionRead -. "原 Job 状态" .-> CampaignStatus
  ActionRead -.-> Recover
  CampaignRun -. "Workflow、History 或冻结计划" .-> CampaignStatus["Campaign 状态<br/>History 时序与 Job 关联"]
  CIHint -. "选中建议回执与到期时间" .-> CampaignStatus
  FirstWaitBlocker -.-> CampaignStatus
  Rollover -. "首个与当前 Run" .-> CampaignStatus
  CampaignRead -. "经核验完成或完整结果读取终态" .-> CampaignStatus
  FullResultRecovery -. "完整结果超时与恢复事件" .-> CampaignStatus
  FullResultReobservation -. "原中断与新读取事件" .-> CampaignStatus
  TrainingRoot -. "经核验根结果" .-> CampaignStatus
  ScreenNotice -. "已绑定本地通知" .-> CampaignStatus
  ScreenRoot -. "类型化结论与已核验 History 触发" .-> CampaignStatus
  ReleaseRoot -. "原释放回执" .-> CampaignStatus
  ReleaseRecovery -. "原超时与恢复事件" .-> CampaignStatus
  DependentCheck -. "已保存观察 Update" .-> CampaignStatus
  Ready -. "原始就绪证据" .-> CampaignStatus
  Wake -. "同一原生回执" .-> CampaignStatus
  Assignment -. "认领、History、原生回执与槽位释放" .-> CampaignStatus
  CampaignStatus -. "指定原 Campaign" .-> ConsoleTaskList["正式任务 Campaign 任务列表<br/>任务来源与实时资格<br/>指派槽位、池会话与租约"]
  ConsoleTaskList -->|选择原任务| ConsoleTimeline["正式任务任务时间线<br/>直属依赖与原始证据"]
  CampaignStatus -. "直接原任务查询" .-> ConsoleTimeline
  ConsoleTimeline -.-> Recover
  CampaignStatus -.-> Recover
  ScoringArchive -.-> Recover
  Recover -. "离线恢复检查" .-> Scope["已登记恢复范围<br/>原始路径、Git 与 SQLite"]
```

开发模块的[工作流扩展](../../../src/ergora/development/runtime/workflows.py)与[执行器](../../../src/ergora/development/runtime/executor.py)在随包参考实现之上进行扩展。训练模块的[原生入口](../../../src/ergora/training/runtime/execution.py)进入随包训练执行器。独立进程在导入参考实现之前先选定安装实例、配置与状态。[参考实现边界](reference-boundary.md)

`ergora project memory shared` 可在任意工作区独立于项目 State 搜索和读取显式选定的本地 Markdown 案例库。固定读取会校验案例修订号与摘要；发布则会核对经审阅的 Markdown SHA-256 及预期修订号。[共享本地案例库](../improvement/memory.md)

## 定义与执行路径

`DefinitionLibrary` 存储不可变的 Agent 与 Workflow 版本及其完整的普通文件包。编译器解析精确的 ID/版本/摘要引用、祖先指令与 Skill、权限、容量、依赖以及命名端口。结构祖先提供指令与资源，依赖关系决定执行顺序，端口传递声明的输出，继承材料始终不超出原始授权上限。预览与冻结属于静态操作；执行阶段才会将所选 manifest 或会话上下文绑定到项目修订版本及已准入输入。[工作流编译器](../../../src/ergora/definitions/workflows.py)

“新建模板”会预选随包六阶段图，其余随包图与精确已保存版本为平级选项。选定起始模板后，会在其目标 ID 与版本下打开可编辑草稿。正式任务准入则会单独检查已发布的图与显式选定的路径。[选择起始模板并保存模板](../definitions/workflows/revisions.md)

只读命令 `workflow plan-revisions` 接受精确的已发布替换项以及受影响父级的显式版本，按所选授权校验候选根，并按依赖顺序返回每个完整的父级草稿及其经校验摘要。发布使用 `workflow revise`。[基于已发布替换项准备父级草稿](../definitions/workflows/revisions.md)

定义预览中的可选路径检查接受所选独立图输入、完整正式任务定义或已准备叶节点。CLI、HTTP 与控制台会展示来自原始执行门禁的静态准入结果及必需绑定；当门禁定位到具体实例时，拒绝信息会明确指出受影响的实例。路径事实保留图与 manifest 身份，而实时就绪度保持 `not_queried`。[检查所选执行路径](../definitions/workflows/compose.md) · [预览入口](../../../src/ergora/interfaces/composition_preview.py)

### 独立工作流图

`ergora workflow run` 按摘要选定一份完整 manifest、精确根输入以及一个全新运行目录。只读、`text-only` Agent 叶节点在依赖满足且项目、根与祖先并发限额均有余量时启动；即使无关分支仍在运行，已就绪的后继也可开始执行。图协调者在分派前预留每次原始尝试；默认情况下，失败会阻断新分派，全局 STOP 与到期会阻断分派并排空归属的原调用。嵌套工作流通过声明端口传值，`all-join` 按精确实例路径收集输出。[图命令与限额](../definitions/workflows/compose.md) · [图运行器](../../../src/ergora/agents/graphs.py)

对于由 Agent、Workflow 与普通端口 `all-join` 构成的独立 Workflow 图，根工作流可在 `completion.continue_after_failure` 中显式指定直接 Agent 节点，并声明 `optional_outputs`。经核验的原始正常非零退出（退出码 1–255）会阻塞强依赖节点，但允许独立分支在同一截止时间内继续完成。图会保留原始失败，并在 `unavailable_outputs` 中记录受阻的可选端口；整图成功仍要求产出全部必选输出。其余失败、全局 STOP 与到期仍会阻断新工作。[声明的分支失败策略](../definitions/workflows/compose.md)

- `choose-agent` 读取经核验的分析器结果，并在任何后续分派前记录决定。其类型化路由选择一个已声明的同级 Agent 或 `none`。`all-join` 携带所选分支的原始结果，并为未走分支记录显式跳过状态。[路由合同](../definitions/workflows/contracts.md)
- 操作者可通过 `workflow run --recoverable --pause-before-route` 选择单个冻结的 `choose-agent` 实例。专家建议会在预留前暂停该路由，协调者继续在原始授权、并发限额与截止时间内推进依赖就绪的独立工作，待可运行工作落定后返回 `awaiting_route_decision`。在同一检查点摘要下，`run graph recover` 可接受 `follow-up`、`finish`，或配合 `--route-branch` 指定一个合格普通冻结 Agent 实例的 `select`。检查点同时保留分析器建议与已保存的操作者决定，分派沿用原所有者锁、时钟与 STOP 屏障。若建议为 `none`，选择器会自动完成。[决定是否执行建议后续](../definitions/workflows/compose.md)
- Python 入口 `ergora.agents.graphs.run_graph` 在准入处于选定路由暂停点的可恢复父图时，可通过 `fixed_follow_up=PinnedFixedReview(...)` 固定一个固定检查审查子图。在 CLI 或 HTTP 路径预览中选择相同的 `fixed_follow_up` 可校验冻结分支、manifest、授权、输入与输出投影；报告展示其绑定关系，并在子图专属拒绝时保留原子图实例。执行需要通过 `follow-up` 批准原建议，并在原授权、截止时间与 STOP 屏障下实时校验通过的原 Job 回执。父图恢复会印证已保存的子图预留、原尝试、验证证明与命名输出；未完成的子图保持未解决状态。[Python 固定后续](../definitions/workflows/compose.md) · [所选路径预览](../definitions/workflows/compose.md) · [预览绑定](../../../src/ergora/interfaces/composition_preview.py#L35)
- `--packaging-consultation` 复用原监督检查点，就独立 CLI 中的急切（eager）Temporal 导入提出一项固定咨询问题，并固定完整的 `ergora-structure-reviewer@1.0.4` 与 `ergora-dependency-reviewer@1.0.2` 引用。图在发出限定请求并在原截止时间与 STOP 下接受匹配回复之前，先校验原 Agent 的输入、prompt 与结果。不合要求的回复会阻塞下游输出，同时保持专家的原始结果可读。`run graph inspect` 可在原图身份下读取请求与回复证据。[确认单次打包咨询](../definitions/workflows/compose.md)
- `verify-evidence` 从声明的根输入接收一个精确的原固定验证定位符。原生读取器使用已登记的参考安装、原 Temporal History 与 Job 产物来校验候选、回执、完整检查结果与进程记录。单次候选证据读取可与依赖就绪的 Agent 并行等待；图在暴露节点输出前先保存原定位符与经核验结果，并在停止或到期时汇合原读取器。该验证 Job 的执行归属正式执行器。[验证回读](../definitions/workflows/compose.md)
- `verify-fixed-check` 读取一个独立授权的固定检查 Job。面对 `queued` 或 `attempted` 状态的 Job，它可等待至原图截止时间与请求观察窗口中的较早者；原执行器始终拥有检查执行、停止与清理控制权。门禁要求在启动固定的正确性审查者之前，取得绑定到精确候选、审查材料包、冻结 manifest 与已准备任务的通过回执及确认清理。图会在 `proof` 中发布经核验的回执与报告身份，与独立的建议审查结果并列。[受固定检查门控的建议审查](../definitions/workflows/compose.md)

在独立的 `ergora-training-proposal@4.2.18` 图中，profile 节点接收原始任务及其经检查的 FlowMap 与生产者身份。门禁会根据原始源码与基线摘要校验该映射；为空、缺失、格式错误、不匹配或超限的证据会在预留前阻塞 profile，同时保留独立的设计结果。`run graph inspect` 可结合原任务与生产者印证已保存的阻塞记录。[训练提案与原始证据](../training/proposals.md)

运行中断后，`run graph inspect` 使用原目录与 manifest 摘要以只读方式打开现有控制数据库，报告已保存的图状态与尝试，以及观察到的原 Agent 输入、prompt 与结果身份。经印证的路由会与冻结分支和原分析器证据核对一致；已保存的验证引用会将原生回执标为 `not_queried`。

对于可恢复运行，`recovery` 会报告已保存的授权、锁文件身份、时钟与停止观察，以及本地固定检查尝试与完成见证的绑定关系。协调者推进之后，匹配的完成记录可能与先前捕获的 `attempted` 进度一并出现。即使无法与当前宿主机启动状态比对，有效的已保存证据仍保持可读，`owner_activity` 保持 `unknown`。[图运行观察](../definitions/workflows/compose.md)

对于 Linux / WSL2 上已回收的 `text-only` 图叶节点，`original_run.process_start` 可展示历史直接本地子进程的 PID、boot ID 与启动 ticks。原进程所有者在启动时采样该子进程，并在等待结束后返回采样；叶节点读取器会校验该采样与原运行、冻结输入及 prompt 的绑定关系。图层级的 `process_start` 与 `stop_and_cleanup` 字段保持 `unknown`。如需查看完整结果内容，请按精确原叶运行 ID 使用 `run graph leaf`。[原叶节点回读](../definitions/workflows/leaf-calls.md)

在 Linux / WSL2 上，包含只读 `text-only` Agent 叶节点、嵌套 Workflow、`all-join` 与 `choose-agent` 的图可在启动时通过 `workflow run --recoverable` 启用恢复。`run graph recover` 获取原锁并针对同一目录、控制主目录、宿主机启动实例与已保存截止时间校验准入，通过核验原预留与成功的 Agent 结果重构图端口。恢复过程依据分析器原始结果及（在监督检查点处的）已保存操作者决定推导出每次类型化选择；若路由记录缺失且其下游工作尚未准备或预留，协调者会在继续前基于上述证据重构该选择。只有此前未预留且已就绪的 Agent 叶节点才能启动；活动、已停止、终态或已过期的图，或任何未获证明的原 Agent 尝试，均会阻止恢复。[独立图恢复](../definitions/workflows/compose.md)

固定的正确性审查图可以携带已完成定位符，或对其独立授权的固定检查 Job 进行有界等待来启用恢复。当通过证明已持久化时，恢复会在首次门禁读取保存的截止点与图截止时间内重新校验；对于来自初始等待的证明，原生读取器使用捕获的回执与报告摘要对同一 Job 执行已完成查询，图保留原有的等待定位符与证明。

协调者丢失后，存活的读取器仍可能持有原锁。待 `run graph recover` 获取锁后，若某个未完成等待的持久尝试与已保存的 `attempted` 进度匹配且尚无完成记录或下游工作，恢复可以继续该等待。原生读取器在原截止点与图截止时间下观察同一个已授权 Job；图会在准备审查者之前先持久化通过证明。原执行器始终保留对该 Job 的所有权。正式 `verify-evidence` 则采用常规独立执行。[受固定检查门控的图恢复](../definitions/workflows/compose.md)

### 独立授权的固定检查

在 Linux / WSL2 上，`task candidate-check` 使用精确请求 SHA256 与稳定操作 ID，为已导出的 Git 候选授权一个固定检查 Job。已登记的参考执行器在原时钟下运行 `CandidateCheckJob`，负责检查器启动与清理，并发布限定范围的回执。`task candidate-check-status` 读取该原 Job，`task candidate-check-stop` 为其设立停止屏障。检查器 Job 的执行权限始终归属其原始许可与执行器。[固定检查 CLI 与恢复](../development/run-and-recover.md) · [原生操作](../../../src/ergora/development/runtime/candidate_checks.py) · [Job 所有者](../../../src/ergora/development/runtime/jobs.py)

固定检查状态 CLI 与 Campaign 状态 Activity 共用同一个只读原始动作观察器；`training execution` 则通过其训练操作读取已登记尝试。观察器经由原始原生读取器校验返回的身份；结果、执行器停止与资源释放均各自来自其原所有者。[原始动作观察](../../../src/ergora/runtime/action_observations.py)

### Campaign 操作者记录

在 Unix 上，`campaign create` 将精确确认的计划绑定到原始已发布项目修订版本、所选 Temporal 调度器与绝对到期时间。该操作者入口依赖本地 Unix 进程保证。`campaign status` 可离线读取已保存证据，或在线校验原 Temporal History 中的首个 Start 事件。保存 Start 尝试后，恢复过程会校验其原始身份，除非找到匹配的 History，否则报告不确定状态。前台 `campaign worker` 服务于其专用队列，工作流按原截止时间记录到期。[Campaign 操作指南](../improvement/campaigns.md)

在 Linux / WSL2 上，`campaign worker-service` 可为经校验的本地 Campaign 在其原队列上提供一个由 Supervisor 托管的 Worker。该服务分别报告进程代次与原始轮询证据；替换进程在开始轮询前会重新校验已保存的 Run。瞬态启动与关闭读取（包括校验已启用的 rollover 后继）沿用既有时间窗口，Worker 始终停留在原队列。在进行中的 Campaign 命令或尚未解决的已保存 STOP 期间，维护操作会保留该所有者；重复 Campaign STOP 会读取同一 Update ID；经核验的 Campaign 关闭后才允许维护排空。[管理单个 Campaign Worker](../improvement/campaigns.md#管理单个-campaign-worker)

`campaign stop` 将本地操作者的确认请求绑定到已保存调度器及原始首个 Run（或其经校验的已启用后继）。CLI 在保存 Update 尝试前先核查当前 Worker 能否处理该 Update。若首个 Run 上配置了已授权的原生接手方，同一确认操作在 Worker 不可用时也能保存本地 STOP 屏障；原生所有者在执行期间读取该屏障、停止载荷并记录实际回收，替代 Worker 也会收到同一已保存的 STOP 意图。[停止原 Campaign 计划](../improvement/campaigns.md#停止原-campaign-计划)

仅包含一项待完成固定检查的 record-only Campaign 可在创建时通过 `rollover: true` 启用续跑。手动记录原等待回执后，经确认的 `campaign rollover` 可在同一队列上请求一次 Continue-As-New。校验过程将两段 Run 历史绑定到原 Job、等待 Update 与绝对截止时间；首个 Run ID 保持固定，终态观察与 STOP 可指向经校验的后继。未解决的续跑会阻塞新观察与 STOP，直到原 Update 对账完毕。本地验收在同一固定检查 Job 持续运行期间演练了前台 Worker 替换。[续跑包含待完成固定检查的 Campaign](../improvement/campaigns.md#续跑包含待完成固定检查的-campaign)

一个 Campaign 可在依赖 DAG 中冻结最多 8 个任务，其中固定检查任务绑定一个原 Job。经确认的 `campaign observe-check` 通过既有状态所有者读取该 Job，可为已启用的待完成来源记录等待回执，或记录附带确认 Job 清理的通过终态回执。原工作流在接受 Update 前会检查前置观察；回复丢失后重复该命令即可读取已保存的 Update；STOP 与到期会关闭新观察。[为任务记录原固定检查](../improvement/campaigns.md#为任务记录原固定检查) · [观察待完成检查](../improvement/campaigns.md#观察仍处于待完成状态的原检查)

搭配 Linux Worker，单个待完成固定检查可启用有界回读。已接受的等待回执会武装该读取：若到期时间仍在未来，使用 Temporal Timer 等待，随后工作流在原窗口与清理预留内调度单次受保护状态 Activity；若等待回执在到期时刻及之后才到达，工作流可立即调度。可用证据同时绑定通过的 Job 结果与本地读取器清理，其原窗口与单次尝试在 Worker 替换后继续保留。[定时回读](../improvement/campaigns.md#允许对等待中的检查执行一次定时回读)

在选定的根固定检查任务上，`arm_wait_on_worker: true` 将 `wake_on_owner_notice` 扩展到对该精确登记 Job 的首次观察：`queued` 或 `attempted` 状态的 Job 产生等待 Update，Worker 在发送前保存每次 Update 尝试。默认情况下，首次观察与通过通知的所有者窗口在 `readback.due_at` 关闭；在启用自动首次等待的新计划上，`owner_notice_through_deadline: true` 将窗口设为冻结的 `readback.deadline_at` 减去既有清理预留。受保护 Timer 仍沿用原到期时间；迟到等待被接受且窗口仍留有清理余量时，受保护 Activity 可立即启动。Campaign STOP 屏障约束两个所有者窗口；已登记执行器始终拥有 Job 的启动、独立 STOP 与清理权。[所有者通知与首次等待](../improvement/campaigns.md#准入受保护的回读结果或已确认的观察) · [Worker 准入](../../../src/ergora/campaigns/application.py#L1287) · [冻结所有者截止点](../../../src/ergora/campaigns/records.py#L350)

在启用自动首次等待的新计划上，`admit_completed_before_first_wait: true` 授权将已经通过的 Job 直接作为首次所有者观察。Worker 在所选所有者窗口内校验冻结的 Job 身份、通过回执与确认清理；若尚无原等待记录，原 Run 上的终态 Update 可为绑定接手方提供一次 `owner_update` 唤醒。若原等待已保存（包括并发保存），Worker 会在同一 Run 上读取该 Update，核验接受后将通过结果关联到该等待回执；未解决的等待保留其原 Update ID 以供回读，而缺少匹配本地尝试的已观察等待会阻止新的首次观察。受保护固定检查 Activity 及其独立指派（A2）均须以已接受的等待 Update 为前提。[首次通过的所有者观察](../improvement/campaigns.md#准入受保护的回读结果或已确认的观察) · [原 Update 对账](../../../src/ergora/campaigns/application.py#L1211) · [工作流唤醒与指派](../../../src/ergora/campaigns/workflow.py#L124)

启用了自动首次等待、扩展所有者窗口与直接终态准入的计划还可配置 `github_actions_notice`。本地中继将签名的成功 Actions 正文与投递 ID 传给 `campaign receive-notice`；CLI 对精确字节验证签名、核对冻结仓库、工作流、运行、尝试与 head，并在到期和 STOP 之前为原 Campaign Run 与 Job 保存一条提示。在到期之前，该持久提示使 Worker 得以检查原终态结果；已登记检查器仍负责提供通过回执与清理，接手方保持其冻结授权。若提示缺席或不可读，原到期兜底继续生效：Timer 可读取已接受的等待，Worker 也可在已选的直接终态策略下观察已通过的原 Job。[签名通知操作指南](../improvement/campaigns.md#接收原固定检查的签名-ci-通知) · [本地回执所有者](../../../src/ergora/campaigns/application.py#L1251) · [固定检查所有者循环](../../../src/ergora/campaigns/application.py#L1322)

在默认首次观察策略下，针对指定任务运行 `campaign status --task-id TASK` 时，若原 Job 已有经校验通过结果、确认清理且无 Job STOP，而尚未保存或观察到等待或终态 Update，会报告 `original_job_terminal`。对于开放中的 Campaign，若原 Job 处于待完成状态或符合已选直接终态条件，在达到或超过所选截止点后状态会报告 `original_wait_due_elapsed`（附 `due_at`，默认窗口）或 `original_wait_window_elapsed`（附 `cutoff_at`，扩展窗口），同样受原有观察检查约束。控制台展示相同阻塞项与摘要，并以 UTC 显示适用截止点。[首次等待状态](../improvement/campaigns.md#准入受保护的回读结果或已确认的观察) · [阻塞项投影](../../../src/ergora/campaigns/application.py#L663) · [控制台截止点展示](../../../src/ergora/data/console/campaign-timeline.js#L319)

受控本地 `7fa6fbf` 对照运行在原 CPU 检查待完成期间替换了标准 Worker，替代 Worker 观察到其通过结果与清理，并通过回环恢复了一个预绑定的标准 Codex 接手方。在独立受控 `3fe0823` 安装环境中，另一组对照在首次等待之后接受了 Campaign STOP：原检查完成一次并确认清理，已停止的 Campaign 保持下游依赖不可执行，且接手方认领记录为零。生产业务使用须具备各自独立的 Job 授权与接手方绑定。[Campaign 与 Job STOP 所有者](../improvement/campaigns.md#停止原-campaign-计划)

当 Temporal 服务可达而工作流状态不可用时，`campaign status --online` 可从原 Temporal History 恢复经校验的 `readback_completion`：对于定时固定检查，它会匹配已接受的等待回执、冻结的 Activity 授权与原通过结果，并报告调度和完成事件 ID。同一状态调用还能在 `task_observation_history` 中按任务与阶段核验已保存的等待及终态 Update 回执，经校验条目携带原已接受与已完成事件 ID。经核验的托管完整结果、筛选结论或租约释放同样能使其原根任务显示 `status: observed`、`state_source: history` 与 `eligible: false`。下游依赖任务的当前状态与资格仍须依赖实时工作流状态；只有当全部前置任务具备已接受证据且原 Run 仍允许观察时，依赖任务才可能具备资格。原执行器始终拥有原 Job。[Campaign 操作指南](../improvement/campaigns.md#允许对等待中的检查执行一次定时回读)

对于固定检查任务，`campaign status --online --task-id TASK` 同时读取原 Update History 与独立归属的 Job。`matched` 要求 Job 身份、终态字段与完整观察摘要一致；存在差异、矛盾或不可用证据时会保留各自状态以及已保存的 Run 与 Update 身份。离线 `status --task-id` 读取原 Job 与本地尝试 ID。两者均为只读，即便在 Campaign STOP 或到期之后亦可使用。[关联原固定检查与任务 Update](../improvement/campaigns.md#为任务记录原固定检查)

在只读的“正式任务”Campaign 时间线中，输入原 Campaign ID 并将任务 ID 留空即可列出该 Campaign 的全部任务。每行展示原任务与 Job ID、直属依赖、观察资格与状态来源。经校验的工作流状态可确立当前资格；经校验的 History 可提供历史状态；观察不可用时冻结计划仍保持已声明任务可见；两种回退来源均将任务保持为不可执行。释放任务行还包含原池会话与租约 ID。若声明了独立指派，会显示其角色、已记录槽位状态及（若可用）原生运行，并提供跳转至原等待任务详情的链接。点选任意任务行或直接输入原任务 ID 即可打开详情。[从原计划列出任务](../improvement/campaigns.md#为任务记录原固定检查) · [只读列表投影](../../../src/ergora/interfaces/web.py#L520) · [正式任务列表与详情](../../../src/ergora/data/console/campaign-timeline.js#L345)

每条冻结的直属依赖都以独立行展示其原 ID、可用状态与证据来源，所选任务保留自身的资格与证据。针对固定检查任务，控制台同时展示当前工作流 Activity、经校验原 History 与独立归属的 Job 证据；失败的终态 Update 若有记录原因则会一并展示，附带原 Run、Update 与事件 ID。类型化训练根展示其冻结定位符与读取器守卫清理；完整结果与筛选根展示经核验原结果与训练回收；选中的筛选根还会显示原始原生筛选状态、字面结论及筛选结果 SHA-256；释放根展示原池会话、租约、释放序列与已停止守卫证明摘要。独立的租约面板使用经校验 History 中保存的观察。若根任务配置了接手方，时间线会分别展示原唤醒 Activity 与原生续跑回执；已记录的 Activity 超时可与经核验的原生成功共存。[检查直属依赖](../improvement/campaigns.md#在正式任务中检查直属依赖) · [正式任务 Campaign 时间线](../../../src/ergora/data/console/campaign-timeline.js)

对于选定的固定检查接手方，控制台将原唤醒 History 与原生分派及确认载荷启动独立展示，已记录的 STOP 阻塞项或未完成分派会随可用回执证据一并呈现。当接手方处于 `awaiting_readback` 且尚无意图、History 或原生回执时，不显示接手方面板。[选定固定检查接手方](../improvement/campaigns.md#在正式任务中检查直属依赖)

在选定的 CI 任务与 Run 上，CLI 状态将 `external_notice` 报告为 `received`、`not_received` 或 `unavailable`，并附原到期时间。控制台展示对应限定状态，并在收到提示时展示其投递 ID、接收时间与签名正文摘要；不可读的提示不会妨碍原 Job、History、STOP 与接手方证据的读取。三组本地已登记检查对照实验各自准入了一次已回收原生续跑（包含原 Timer 兜底路径），隔离安装包重放了全部 89 条原始事件。直接实时回调与跨主机时钟校验需另行验收。[限定范围状态所有者](../../../src/ergora/campaigns/application.py#L511) · [HTTP 投影](../../../src/ergora/interfaces/web.py#L1167) · [控制台回执](../../../src/ergora/data/console/campaign-timeline.js#L300)

当操作者选中带指派的等待任务时，时间线会展示独立任务的认领记录、经校验 Temporal Activity History、记录了实际载荷启动（若有）的原生回执以及槽位释放证据。固定检查视图同时展示其原等待 Update 与 Job 证据；托管训练视图可展示绑定其等待证明的首个 Workflow Started 事件。即便投递结果尚未最终解决，经核验的原生启动或释放仍可保持可见。[只读时间线投影](../../../src/ergora/interfaces/web.py) · [指派状态](../../../src/ergora/campaigns/application.py)

经确认的计划可为定时任务显式授权单个既有本地 Codex 接手方。在等待被接受后，`wake_on_observe` 允许首个经核验通过的受保护结果或已确认终态观察在同一回读窗口、截止时间与 STOP 屏障下准入单次原始就绪，受保护结果也可令下游依赖就绪。`recipient.history.intent.source` 用 `activity_id` 标识受保护 Activity，用原始 `update_id` 标识 `manual_update` 或 `owner_update`。如果匹配的终态 Update 在竞态中输给受保护结果，History 会保留其失败处置、原始事件及 `readback_already_admitted` 原因，回执为 `null`。[准入受保护的回读结果或已确认的观察](../improvement/campaigns.md#准入受保护的回读结果或已确认的观察) · [工作流准入](../../../src/ergora/campaigns/workflow.py#L315)

在使用已登记 CPU Job 与回环 Codex 接手方的本地 Temporal 对照中：迟到首次等待与 Worker 替换用例核验了 36 条 History 事件与 1 次已回收原生轮次；超过截止点拒绝用例核验了 12 条事件、0 次等待或终态尝试以及 0 次接手方认领；两组重叠竞态对照分别由所有者通知和受保护读取率先准入结果，各自核验了 36 条事件与 1 次已回收原生轮次。全部四段 History 均与 SQLite 匹配且成功重放。生产业务交接保留各自的 Job 与接手方绑定。[原所有者与受保护回执回读](../improvement/campaigns.md#准入受保护的回读结果或已确认的观察)

另行开展的本地 CPU 与回环对照在启用首次通过所有者观察时匹配并重放了 23 条 History 事件，默认拒绝用例为 12 条，两者均保持 0 次等待与 A2 尝试，启用用例产出了 1 次已回收接手方。在挂起发送对照中，替代 Worker 保持同一未解决等待 Update，且终态尝试与原生启动均为零，全部 12 条事件匹配 SQLite 并重放。冷启动 CLI 回读从原 Run 恢复了该轮次，并保留了 8 个原始 Campaign 文件。[读取原所有者 Update](../improvement/campaigns.md#准入受保护的回读结果或已确认的观察)

Worker 基于已准入来源调度单次原始唤醒。原生会话所有者预留该轮次，并在启动全程借助 Linux 读租约保护所选已安装 ELF 二进制。原 Campaign 到期时间、原生轮次截止时间与 STOP 屏障共同约束启动与清理。未知投递通过固定唤醒 History 与同一原生回执进行回读。[授权单个本地 Codex 接手方](../improvement/campaigns.md#授权单个本地-codex-接手方) · [接手方 Activity](../../../src/ergora/campaigns/recipient.py) · [启动门禁](../../../src/ergora/campaigns/recipient_gate.py)

`recipient.history.timing` 按原始事件 ID 与 Temporal 时间戳关联原就绪事件、唤醒调度、Worker 启动与投递终止。时间间隔使用该 History 时钟下的纳秒值，缺失或倒置的时间戳令对应间隔为 `null`。实际载荷启动与清理以原原生回执为准。[Campaign 时序与回执](../improvement/campaigns.md#授权单个本地-codex-接手方)

对于经核验已停止的原生续跑，`recipient.native_receipt.native_start.payload_timing` 可报告从原始授权到进程所有者首次观察到所选可执行文件之间的耗时。两个端点均采用 Linux `CLOCK_BOOTTIME` 并绑定到原宿主机启动与进程，间隔包含授权后的全部槽位等待。两个有序端点均核验通过时，控制台以毫秒展示。[原生回执读取器](../../../src/ergora/agents/runs.py#L1397) · [所选时间线投影](../../../src/ergora/interfaces/web.py#L554)

定时固定检查可为同一角色与权限代次启用一项独立授权的原生任务（A2）。已接受的等待 Update 及其精确回执准入该交接，同时原 Job 与受保护回读独立推进。一旦 A2 启动，原生所有者必须先确认其原轮次已停止且槽位可用，等待中的接手方（A1）才能依据原通过结果续跑。Campaign 的两个轮次与受保护回读均受 Campaign 原 STOP 屏障与截止时间约束；固定检查执行器保留原 Job 自身的授权与生命周期。[独立任务指派](../improvement/campaigns.md#为同一指派角色安排一项独立任务) · [调度逻辑](../../../src/ergora/campaigns/workflow.py) · [原生槽位校验](../../../src/ergora/campaigns/recipient.py)

计划可将单个根任务绑定到已授权托管完整验证的 `training_full_result`。定位符在同一已登记项目修订版本下固定原始实验、Workflow、Run、Job 以及原始请求和尝试摘要。原 Campaign Run 调度单次受保护读取；经核验成功的原生结果与归档证据令根任务变为 `observed`，回读分别报告结果摘要与资源所有者的租约观察。下游固定检查任务针对自身预授权 Job 使用经确认的 `campaign observe-check`。

在完整结果来源上设置 `wait_for_live: true`，可在同一受保护 Activity 内等待原已确认尝试的执行器退出与持久回收。读取器在冻结读取截止点与 STOP 屏障下跟随原监督器代次，并为清理预留时间。省略该选项则表示在 `due_at` 执行一次即时读取。

托管完整结果实时等待同样可为 A2 启用同一共享指派槽位。在首次 Temporal Start 之前，Campaign 创建会冻结并复核该精确登记尝试的持久待完成启动确认，原训练门禁来源须与所选运行时匹配。Worker 依据冻结开局核验首个 `WorkflowExecutionStarted` 事件与原 A2 调度，并在 A2 认领、会话槽位等待后的原生预留以及载荷启动前一刻重复校验同一待完成证明。原训练结果、原生清理、指派槽位释放与训练租约观察各自保留独立证据。[托管训练指派](../improvement/campaigns.md#为同一指派角色安排一项独立任务) · [待完成尝试读取器](../../../src/ergora/training/runtime/evidence.py) · [A2 准入](../../../src/ergora/campaigns/recipient_gate.py)

对于原完整结果读取 Activity，`readback_terminal` 报告经核验的失败、超时或取消，包含原调度与终态事件 ID 以及（若存在）启动事件 ID，并在可用时给出类型化原因，将取消绑定到原请求。`readback_completion` 携带经核验成功的回读。原 Job 所有者提供执行结果，实时工作流提供任务资格。

在声明了接手方的完整结果任务上，于任务层级设置 `recover_full_result_receipt: true` 可允许在原心跳超时后执行一次独立的仅核对回执 Activity。它在同一 Run、原读取截止点与 STOP 屏障内校验持久完整结果回执、原读取器回收与进程身份；持久回执缺失或不完整会使读取保持不可用。History 校验要求有效的恢复完成时间戳严格早于原读取截止时间。

`readback_terminal` 保留原心跳超时，`readback_completion.recovery_history` 将该超时关联到恢复 Activity 的调度、启动与完成。已接受的恢复完成为声明接手方提供就绪信号；唤醒拥有自己的 `recipient.history`，原生回执记录续跑的启动与清理。

带 `wait_for_live: true` 且声明接手方的任务可选择 `reobserve_full_result_after_reader_loss: true` 作为其唯一的完整结果后续手段。原心跳超时后的准入条件包括：证明原 Worker 与守卫已退出、守卫在异常退出后回收了被中断的读取器，且原结果、取消与 STOP 记录均不存在。原读取器成功但缺失回执时，结果保持不可用。后续 Activity 在等待原 Campaign 锁期间保持心跳，受限于原墙钟、单调时钟截止点与 STOP 屏障，并在加锁后再次核验中断证明再保存单次尝试。该流程仅重复受监管读取，复用同一原训练 Job 与尝试。

`readback_completion` 通过 `reobservation_activity_id` 与 `reobservation_interruption_sha256` 标识新读取，其 `recovery_history` 将原超时关联至重读的调度、启动与完成。[读取单次托管训练完整结果](../improvement/campaigns.md#读取单次托管训练完整结果)

在已发布版本 `09a5d5d` 的受控本地 CPU 用例中，原 Worker 丢失中断了读取器，而训练执行器与 A2 仍在继续运行。替代 Worker 使用原授权重读了同一通过的训练结果；其 A1 Activity 在 A2 仍占用共享槽位时被调度，A1 的原生认领与预留等待精确的 A2 回收与槽位释放证明，随后 A1 将其原线程续跑了一次。[托管指派操作指南](../improvement/campaigns.md#为同一指派角色安排一项独立任务)

在该根任务上显式配置 `recipient`，可基于经核验的原训练 Activity 启用一次唤醒。既有本地 Codex 接手方在同一已登记项目修订版本下使用其已授权的已停止父轮次与批准 prompt。原生门禁先校验原结果与唤醒调度，再在原截止点与 STOP 屏障下预留轮次。本地验收使用回环 Temporal、已登记 CPU 尝试与无供应商依赖的 Codex 夹具，核验了 1 次唤醒 Activity、1 次预留、1 次原生启动及确认回收。[训练结果接手方门禁](../../../src/ergora/campaigns/recipient_gate.py)

`training_screen_result` 根任务按精确定位符与读取窗口选中单个原托管筛选任务。既有守卫与 History 核验 `SCREEN_COMPLETED` 或 `SCREEN_REJECTED`、字面结论、诊断证据以及独立租约观察。经核验的拒绝同样是可用决策证据，可为其显式授权接手方触发一次唤醒；关联的完整验证仍需独立准备的实验与执行授权。[读取单次托管训练筛选结论](../improvement/campaigns.md#读取单次托管训练筛选结论)

在声明了 `recipient` 的该定时筛选根任务上，`wake_on_screen_owner_notice: true` 允许 Worker 保存绑定到所选原生尝试与原执行器回收摘要的通知，并向原 Campaign Run 发送 Signal。一个有界 Activity 负责核验该已存通知与原回收；若检查在 `due_at` 前被接受，即可触发既有的受保护类型化筛选读取器。通知缺失或不可用时，由原到期 Timer 兜底。两条路径共用冻结的 `deadline_at`、清理预留与 STOP 屏障。接手方门禁要求类型化结果与原读取器清理，对于经通知触发的读取还会核对结果的回收摘要与通知一致。[操作者选项](../improvement/campaigns.md#读取单次托管训练筛选结论) · [通知所有者](../../../src/ergora/campaigns/application.py#L1371) · [受保护调度](../../../src/ergora/campaigns/workflow.py#L153) · [接手方门禁](../../../src/ergora/campaigns/recipient_gate.py#L58)

History 会核验 `due_at` 之前的原始 Signal 与通知检查完成。类型化读取拥有独立的 `ActivityTaskScheduled` 事件：当它紧随已接受的通知检查且早于冻结截止时间时，Temporal 可能会将其调度记录在 `due_at` 之后。在受控本地 CPU 用例中，类型化调度发生在到期后 152.903 ms，原接手方启动并回收了一次。另几组本地对照分别记录了 1 次提前唤醒、1 次陈旧通知后的 Timer 唤醒，以及在独占 SQLite 写入期间保存 STOP 后 0 次通知和接手方副作用。[History 中的类型化读取](../../../src/ergora/campaigns/workflow.py#L703) · [通知时序检查](../../../src/ergora/campaigns/workflow.py#L857)

对于选定的已启用筛选任务，CLI 状态与控制台将绑定的本地 `screen_owner_notice` 展示为 `saved`、`not_saved` 或 `unavailable`，附带冻结到期时间以及（若可用）已保存回收摘要。经核验的 `readback_completion.original_trigger` 记录原 Run 实际采用的路径：`screen_owner_notice` 标明 Signal 与通知检查完成事件，`due_time` 标明在原到期时刻及之后的回读。同一 Run 可以同时保留已保存通知与经核验的 `due_time` 触发。[本地通知状态](../../../src/ergora/campaigns/application.py#L524) · [原始触发校验](../../../src/ergora/campaigns/workflow.py#L740)

`training_gpu_release` 根任务用于启用对单次原始本地资源池释放的观察。其定位符将已登记 Run 与原始训练尝试绑定到精确的资源池会话和租约，同时附带原实验、Workflow、Job 与原始请求摘要。受保护读取器可在原授权释放截止点前等待匹配的所有者回执；单名声明的接手方可在原所有者释放获核验后唤醒。释放、训练结果与 STOP 各自保留独立证据；当前容量由现行资源池决定，后继任务须使用自身的授权与消费请求。[读取单次原始托管 GPU 租约释放](../improvement/campaigns.md#读取单次原始托管-gpu-租约释放)

声明了接手方的释放任务可设置 `recover_release_receipt: true`，以授权在原读取 Activity 发生心跳超时后执行一次独立的仅核对回执 Activity。它在同一 Run、原读取窗口与 STOP 屏障内校验持久所有者回执与原读取器清理；History 校验要求有效的恢复完成时间戳严格早于原读取截止时间。`readback_completion.recovery_history` 保留原超时事件 ID 与恢复 Activity 事件 ID；经核验的回执可按原授权唤醒声明的接手方。

对于经核验的原回读，`readback_completion.timing` 展示可用的调度、Worker 启动与已接受完成事件 ID 及时间戳，调度到启动与启动到完成的跨度采用同一 Temporal History 时钟下的纳秒值，端点缺失、畸形或倒置时对应跨度为 `null`。唤醒时序使用 `recipient.history.timing`。当回读经由回执恢复或重读完成时，被接受的后续完成事件作为唤醒的就绪事件。租约释放请以资源池回执为准，载荷启动与清理请以原生回执为准。[回读与唤醒时序](../improvement/campaigns.md#授权单个本地-codex-接手方)

原读取截止点与 Campaign STOP 屏障共同约束读取器及其观察发布。已保存的本地 STOP 会关闭新的下游资格，同时保持经核验的结果证据可读（包括在 Worker 退出后通过在线原 History 读取）。已登记训练执行器保持执行控制权，原资源所有者负责确认租约释放。[受保护 Campaign 回读](../../../src/ergora/campaigns/readback.py)

### 原生 CLI 实现者调用

在 Linux / WSL2 上，`run agent run` 可在可信工作区中使用 `antigravity-cli`（`agy`）或 `deepseek-cli`（`dsh`）执行单次原生实现者调用。Ergora 会校验原工作目录以及该次调用的成功终态事件；结构化调用还会校验 Ergora 结果 schema。Antigravity 会请求其终端沙箱，DeepSeek 则选择无头 `workspace-write` 预设。可执行文件探针报告 `authentication: not_checked`；账号权限、生效沙箱权限、实际编辑内容与测试结果均需各自独立证据。[Antigravity CLI 与 DeepSeek CLI](../agents/backends.md)

### 单叶调用或原生项目会话

`workflow run-input` 显式运行单个已准入叶节点，并随已准备输入提供其前置证据。后端会校验所请求的模式；使用固定任务 MCP 时，会暴露冻结资源表并记录资源读取。后端准入、投递字节、实际阅读与模型质量属于彼此独立的观察。[叶调用](../definitions/workflows/leaf-calls.md)

受限 DeepSeek 叶节点使用 DeepSeek Harness SDK。对于已完成的 `text-only` Chat Completions 叶节点，`run graph leaf` 会对照原原生结果哈希与从 0 开始的 assistant 事件索引校验 `native_usage`，保留 SDK 的 token 字段（包括提供时的独立 input 与 cache-read 计数器）。SDK 对省略用量和显式零用量均返回全零计数器，此处统一呈现为 `zero_or_unreported`。非法的必选之外用量观察可保持不可用，同时已接受的叶结果依然可读。账单与工作流级总成本各有独立证据。[DeepSeek Harness 叶节点回读](../agents/deepseek-harness.md)

普通原生项目会话使用该角色的原始工作区授权，并在会话启动时冻结角色、仓库、所选后端配置与上下文。当前持久原生会话路径运行在 Linux / WSL2 的 Codex 上。续跑须指定最新已停止父轮次、已保存的原生会话身份及稳定轮次意图。通过 `run agent continue --wait-for-slot` 启用的调用方可在同一轮次超时内等待原会话槽位。CLI 与控制台按原会话、父轮次与意图读取同一回执。[项目会话](../operations/services.md)

新的普通轮次须提供当前项目修订版本，并记录准入时核对的版本。无关绑定更新可以保留冻结的会话上下文；但对所选角色、登记或修正策略的有效改动会吊销原授权——即便随后恢复旧设置亦然。Campaign 接手方则保留原 Campaign 所冻结的授权。[原生会话权限](../operations/services.md) · [Campaign 接手方选择](../improvement/campaigns.md#授权单个本地-codex-接手方)

新的原生续跑仅纳入该会话原先选中且在当前目录中仍匹配有效修订的记忆记录。在首次持久写入前的最后一次检查中，如果所选记忆已变更、目录不可用或轮次截止时间已过，本次意图将保持未记录。精确意图回读保留已保存输入，而原生对话记录中仍可能携带历史副本。[原生续跑与召回记忆](../agents/deepseek-harness.md)

| 回执证据 | 所确立的事实 |
|---|---|
| `dispatch` | `reserved` 记录原始预留；`attempted` 记录启动监管之前的分派；`accepted` 记录在继承会话锁下的原始监管。缺少经核验预留的已发布请求会记为 `incomplete` 且 `run: null`，并保持原意图待决；`unrecorded` 可能与发布存在竞态。 |
| `native_start` | 原生所有者观察实际子进程；对于 Campaign 接手方，还会校验该进程对所选 Codex 载荷的 `exec`。`running` 核对已保存的 PID、boot ID 与进程启动 ticks；`started` 保留历史启动证据；`incomplete` 报告证据缺失或非法。 |
| `run` 与清理 | 原运行可显示存活监管进程、经核验终态记录或未知结果。停止请求与通知不同于 `execution_stopped`——后者确认原所有者已无待回收的残留执行。丢失响应后请使用同一原意图回读。 |

启动回执的元数据写入线程与原生子进程的唯一回收线程相互分离，因此存储发布可能尚未落盘时取消与清理仍可推进；所有者会用原停止信号与截止时间限定对该写入线程的等待。缺失启动回执不会妨碍读取独立的分派与终态结果。上述记录仅针对本地 Agent 进程；供应商回执与外部训练执行各有独立证据。[续跑读取器与会话所有者](../../../src/ergora/agents/runs.py) · [进程所有者](../../../src/ergora/runtime/processes.py)

## 从开发请求到可审查候选

当交付需要经批准的计划、精确的 Git 候选与可信检查时，应选择正式任务路径。在组合任务定义（`schema_version: 1`）中，`composition.native` 可在 `root` 处或转发任务和结果的受支持父级下显式选择一个六阶段实例。`development.application` 校验已登记仓库、基线、权限、预算及可选工单、记忆与 Skill 快照，再准备并创建冻结任务。显式提交通过组合正式准入信封（`schema_version: 1`，`kind: "composition-task-admission"`）与 `PreparationDAGWorkflow` 完成，原 Temporal Run 负责管理各阶段。[正式任务路径选择](../definitions/workflows/compose.md)

对于已准备且受预算约束的原生任务，控制台在提供首次创建操作前会核对原准备与预览摘要并读取原创建状态。`run development preview` 在标准错误上报告该就绪状态，同时保持其静态 JSON 输出与退出码不变。当原创建处于待决、已发布或不确定状态时，`task creation` 按原任务 ID 读取该意图；当原预算阻塞发布时，`task preparation` 读取其回执。创建所有者在显式发布时会再次检查该预算。[正式任务页面](../development/tasks.md)

受预算约束的正式任务可为处于 `task-mcp` 模式的单个只读准备 Agent 显式设置 `context.shared_case`。准备阶段将精确 Markdown 与来源引用冻结到所选叶节点的上下文资源中；冻结输入校验会将案例 ID 和修订号绑定到 Markdown front matter，并将摘要绑定到完整字节。当 `require_current: true` 时，创建所有者在保存首次意图期间会在案例库锁下重新校验修订号、摘要与有效性；为 `false` 时，首次创建使用准备阶段冻结的有效案例。`task resume-create` 会沿用原冻结案例重放已保存意图，即便该案例随后被修订或撤回亦然。[为准备 Agent 选择单个共享案例](../development/preparation.md)

1. **`inventory`** 检查精确的起始 Git 对象。冻结的盘点专家向其协调者提交声明结果，规范盘点记录可信来源。
2. **`plan`** 使用该盘点与选定的规划 DAG。原工作流计算计划回执摘要并等待**原所有者对该精确请求与计划的批准**。`development.application.approve` 通过原生批准所有者投递该决定；仅有提案计划不授予任何工作执行权。
3. **`work`** 执行经批准的工作单元（`work:<unit-id>`），遵守依赖提交、路径范围与并发限额。隔离工作树与原始回执将每项产出绑定到其生产者，声明端口传递前驱产物。
4. **`integrate`** 通过可信执行器整合各项工作并确立候选 Git SHA。Agent 文本不能替代该集成结果。
5. **`verify`** 针对该候选运行可信检查。已登记固定验证在任务创建时冻结检查声明，并校验完整检查结果报告、来源绑定与进程证据；模型自称测试通过并不充分。
6. **`review`** 汇总绑定到候选的独立会话、必选/建议职责与验证材料。成功后返回携带原始证据的 `REVIEW_READY`。通过显式导出获取供人工合并评审的精确候选；合并、推送与部署属于独立操作。

如果浏览器丢失了 Plan 决定 ID，“正式任务”页面可按已提交的任务与 Run 查找本地原始批准记录。该查找为只读；恢复已准备意图或对账未知信号均使用同一原始决定并要求显式确认；实际接受状态须另行读取原 Run 观察。[正式任务页面](../development/tasks.md)

详细图规则归属[工作流合同](../definitions/workflows/contracts.md)；[正式任务恢复](../development/run-and-recover.md)沿原任务与运行 ID 推进。

PR / MR 审查也可在不创建正式开发任务的情况下独立运行：`development.review.packets.prepare` 捕获精确本地 base/head Git 材料与需求，`review.sources.collect` 绑定受支持的同仓库平台观察，`review.requests.prepare` 冻结审查者输入，`report` 汇总实际结果。工单快照属于可选上下文。外部评论/标签与候选关联拥有各自的显式回写所有者；采集审查材料不会批准或合并远端请求。

## 训练实验与评价

### 托管训练与原始证据

`training.application` 负责预览并登记基线与运行器、准备实验清单、提交原运行、显式请求托管执行、读取归档以及投递精确证据批准。`training.native` 使用专用操作与读取器。`training.runtime.execution.Execution` 核对原排队运行并发布单一请求与启动链，随后执行器再进入既有锁、沙箱、运行器与归档路径。`training.execution_protocol` 负责跨进程记录、来源与上下文绑定以及离线生命周期读取。目标模型、优化器、数据集、梯度与数值质量仍由目标训练项目负责。

`training evidence --retained-archive` 会对照原请求、进程结果、门禁、归档输出与产物摘要，校验未成功托管完整实验的本地保留归档。响应保留原执行状态，并将保留证据与已接受证据分开报告。基线引用与批准仍以原已接受归档为准。[读取保留本地归档](../training/evidence-and-approval.md)

对于通过的托管完整归档，归档步骤会在报告成功前先同步其经核验的主证据。随后原执行器持久化一个绑定到托管尝试、原时钟、门禁、归档输出与证据摘要的检查点，再调用原 MLflow 导出器。保留回读会报告已保存的导出器返回或本地错误；若经校验检查点缺少已保存的 tracking 结果，状态保持 `unknown`，外部结果与任何重试均处于未解决状态。[持久主证据与 tracking](../training/evidence-and-approval.md)

当拥有经核验的保留归档且 tracking 检查点不确定时，`training tracking-observe` 会先校验独立标识的原 MLflow Run，再读取选定的指标与产物。回复丢失或定长响应提前终止会将受影响观察标记为 `unavailable` 并附 `provider_transport_unavailable`，其余选中观察保留各自结果；Run 绑定失败与非法 HTTP 帧仍会拒绝读取。该读取保持重试授权为 `false`。[tracking 回读](../training/evidence-and-approval.md) · [Run 绑定与效果读取器](../../../src/ergora/training/runtime/tracking.py#L130)

托管 CPU 剖析子进程会在渲染或写出派生文本之前先发布原始 cProfile 采集数据及其持久检查点。原执行器被回收后，使用带 `--profile-attempt-sha256` 和 `--profile-capture-sha256` 的 `training evidence`，或带 `profile_attempt_sha256` 和 `profile_capture_sha256` 参数的本地 HTTP 证据 GET，即可选中该精确原尝试与采集。同一只读所有者校验已保存策略、检查点与原始字节，再返回有界文本窗口；若完整归档或筛选结果锚定了原剖析回执，也会一并返回，未锚定时仍可派生文本且回执字段为 `null`。缺失或被篡改的原始采集证据会被拒绝。[操作者命令](../training/evidence-and-approval.md) · [采集发布](../../../src/ergora/training/configuration.py#L871) · [恢复读取器](../../../src/ergora/training/runtime/evidence.py#L593)

可选的剖析导出失败可与主结果成功共存，原始诊断回执在只读恢复后仍保留其失败信息。已安装 CPU 对照验证了受保护 Activity 核验成功原生结果、归档与回收后的一次 record-only Campaign 读取以及一次独立的预绑定接手方唤醒。在实时 STOP 对照中，Campaign 回收了自己的读取器，而独立归属的训练执行器继续运行，已停止的 Campaign 调度了 0 次唤醒。科学结论对比与 GPU 性能仍需各自实测证据。[读取单次托管训练完整结果](../improvement/campaigns.md#读取单次托管训练完整结果) · [完整结果校验器](../../../src/ergora/training/runtime/evidence.py#L339)

本地 GPU 守卫在进入 READY 和资源池准入之前，会使用子进程的实际工作目录与 `PATH` 解析已登记的可执行文件。如果进程启动在消费租约之后抛出 OS 错误，原守卫会检查子进程列表为空并可为该尝试发布已停止证据；资源池在接受原释放之前会独立校验守卫证明与所分配设备。[GPU 守卫](../../../src/ergora/runtime/gpu_guard.py)

符合条件的已登记本地 GPU 运行器可声明 `training-guarded-launch-preflight`。其工作负载侧的 `check_guarded_launch` 在连接资源池之前读取有效 `argv`、`cwd` 与环境（含分配设备顺序）的副本；封装层在连接池前复核原启动权限，并为守卫保留原时钟。在搭配模拟设备清单的本地 CPU 对照中，匹配的恢复角色与检查点启动一次并释放了原租约；错误角色、错误检查点与缺失回调均在发出任何资源池请求或守卫 READY 之前被拒绝。任何外部工作负载仍须具备工作负载所有者的可信登记与已授权 CPU 探针。[登记可信运行器](../training/prepare-experiments.md) · [受保护运行器封装](../../../src/ergora/training/configuration.py#L1129)

对于经审查的本地 GPU 运行器，`training execution PROJECT EXPERIMENT_ID` 会将 `local_gpu_lease` 关联到原托管尝试及其资源请求的原始 SHA-256。它既可读取仍在开放的原资源池，也可在后继接管后从关闭日志（closed journal）中恢复已接受的释放。释放要求具备原已停止守卫证明以及资源池自身对所分配设备已清空的观察。执行结果、确认清理、释放与当前容量各自归属其原所有者。[观察本地 GPU 租约](../training/execution.md) · [池关闭后读取原释放](../training/execution.md)

本地资源池在其有界日志中提交必需的停止与设备证据；新释放会记录这些必需证据。实时与归档读取在所有者已记录时保留 `release_ref.owner_decision_clock`，其中的 UTC 与 Linux 启动时钟值描述日志发布前的原始决策时刻；恢复与后续载荷启动各有独立事件。[资源池所有者决策时钟](../training/execution.md)

`training.search` 冻结有限候选包；`training.cycles` 授权有界控制器；`training.runtime.worker` 使用原提交、预算与停止所有者执行受支持协议。当前同意边界区分完整已接受执行与有界筛选/剖析/无效果跳过。`training.rounds` 关联原始观察，其索引既不执行候选也不推进基线。资源授权、专家提案、实验执行与证据批准保持分离；模板中的 GPU 拓扑或优化建议不构成 GPU 实测。

### 可信评价与采用

`improvement.retrospectives` 将来源绑定的交接材料转化为经检查的 Skill、记忆或 Workflow 候选。`memory` 负责修订、有效期、删除与恢复以及可选 ReMe 镜像。`evaluation` 冻结可信评价器文件及 `train`、`validation`、`holdout` 用例，并将结果绑定到精确 Skill 内容；使用所选套件时会核验其已登记清单摘要。新套件登记、GEPA 搜索与采用均要求按规范 JSON 输入与声明血缘（lineage）严格互斥划分。套件可固定评价器上报的供应商、模型与计费单位；缺失或不一致的上报会扣留评分并保留原证据，供应商与计费声明取决于可信评价器提供的证据。[评价与采用](../improvement/skills-and-evaluation.md)

配对比较会在本地核验每一份原完整套件快照与用例归档，零次调用评价器。它核对用例顺序与划分、已保存请求与精确 Skill 及用例输入的一致性，以及已保存响应与已记录分数、正确性和任何固定评价器身份的一致性；新运行会以 SHA-256 绑定精确请求与响应字节。若任一侧归档未通过校验，比较会扣留采用资格，历史记录仍可供检查。`skill_adoption.adopt` 依据经核验的比较显式移动经过修订检查的活动头（head）。[原始评分证据与采用](../improvement/skills-and-evaluation.md)

`optimization` 中的可选 GEPA 搜索从已登记 Skill 的精确种子字节出发，在调用次数、时间与上报成本约束内评价可见用例。固定了执行身份的套件要求提案器使用同一计费单位；含糊的提案器成本会以不完整成本覆盖结束搜索。回退与后续任务上下文冻结各自拥有独立操作；项目文档修正建议也有其独立的精确预览同意与应用所有者；调研调度与原生内核活动保留各自的领域生命周期与能力检查。[可选 GEPA](../improvement/skills-and-evaluation.md#可选-gepa)

## 各项职责的源码归属

| 职责 | 代码入口与合同 |
|---|---|
| 传输层与页面 | [cli.main](../../../src/ergora/interfaces/cli.py)、[web.create_app](../../../src/ergora/interfaces/web.py)、[route preview](../../../src/ergora/interfaces/composition_preview.py)、[console assets](../../../src/ergora/data/console)。解析请求、调用原准入门禁并渲染领域结果。 |
| 配置管理 | [catalog](../../../src/ergora/configuration/catalog.py)、[bindings](../../../src/ergora/configuration/bindings.py)、[projects](../../../src/ergora/configuration/projects.py)、[registrations](../../../src/ergora/configuration/registrations.py)。有效选择、项目修订版本与单向原生发布。 |
| 可复用资产 | [agents](../../../src/ergora/definitions/agents.py)、[workflows](../../../src/ergora/definitions/workflows.py)、[bundles](../../../src/ergora/definitions/bundles.py)、[skills](../../../src/ergora/definitions/skills.py)。准入、编译、不可变内容与活动 Skill 头。 |
| 图与 Agent 调用 | [graphs](../../../src/ergora/agents/graphs.py)、[runs](../../../src/ergora/agents/runs.py)、[native record readers](../../../src/ergora/agents/native_sources.py)、[invocation](../../../src/ergora/agents/invocation.py)、[backends](../../../src/ergora/agents/backends.py)、[MCP](../../../src/ergora/agents/mcp.py)。独立图调度、路由决策与检查、原叶与会话记录、后端选择及固定资源。 |
| 开发与审查 | [application](../../../src/ergora/development/application.py)、[native](../../../src/ergora/development/native.py)、[runtime](../../../src/ergora/development/runtime)、[review](../../../src/ergora/development/review)、[verification](../../../src/ergora/development/verification.py)。精确任务/候选决策与可信证据。 |
| 外部来源 | [issue backends](../../../src/ergora/issues/backends.py)、[snapshots](../../../src/ergora/issues/snapshots.py)、[writebacks](../../../src/ergora/issues/writebacks.py)。平台身份、冻结上下文与外部回写尝试。 |
| 训练 | [application](../../../src/ergora/training/application.py)、[execution protocol](../../../src/ergora/training/execution_protocol.py)、[runtime](../../../src/ergora/training/runtime)、[cycles](../../../src/ergora/training/cycles.py)、[rounds](../../../src/ergora/training/rounds.py)。原始实验、托管尝试与本地租约回读、有限控制器及[归档证据读取](../../../src/ergora/training/runtime/evidence.py)。 |
| Campaign 操作者记录 | [application](../../../src/ergora/campaigns/application.py)、[records](../../../src/ergora/campaigns/records.py)、[workflow](../../../src/ergora/campaigns/workflow.py)、[readback](../../../src/ergora/campaigns/readback.py)、[Worker service](../../../src/ergora/campaigns/worker_service.py)、[recipient](../../../src/ergora/campaigns/recipient.py)。原始计划、Update、Worker 所有权、History 与 Job 关联、定时回读及可选唤醒。 |
| 复盘与改进 | [retrospectives](../../../src/ergora/improvement/retrospectives.py)、[memory](../../../src/ergora/improvement/memory.py)、[evaluation](../../../src/ergora/improvement/evaluation.py)、[optimization](../../../src/ergora/improvement/optimization.py)、[adoption](../../../src/ergora/improvement/skill_adoption.py)。候选生成、评价与显式复用。 |
| 持久化与活跃资源 | [State](../../../src/ergora/storage/state.py)、[assets](../../../src/ergora/storage/assets.py)、[Git material](../../../src/ergora/storage/git.py)、[processes](../../../src/ergora/runtime/processes.py)、[budget clock](../../../src/ergora/runtime/budget_clock.py)、[GPU pool](../../../src/ergora/runtime/gpu_pool.py)。持久控制记录、完整材料与受控生命周期。 |
| 原生集成与运维 | [resources](../../../src/ergora/native/resources.py)、[compiler](../../../src/ergora/native/compiler.py)、[registration](../../../src/ergora/native/registration.py)、[operations](../../../src/ergora/operations)。来源身份、隔离集成、诊断、服务与协调备份。 |

## 证据、恢复与当前边界

控制平面 SQLite 不是执行总账：原生任务与训练目录保存原始作业、认领记录、回执、归档与运行时历史。精确 Git 对象、定义包摘要、原始文件哈希与记录摘要各自遵循[不同的身份合同](contracts/identities.md)。登记或定义库头部的变更仅影响新选择；恢复始终读取原始冻结材料。

控制主目录（State home）的解析顺序为：显式根目录（例如 CLI `--home`）优先，其次 `ERGORA_HOME`，再次由 `XDG_DATA_HOME` 或 Windows `LOCALAPPDATA` 指定的平台数据目录，最后回退到系统用户主目录。[State home 解析](../../../src/ergora/storage/state.py)

在所有写入方停止后，`state recovery-scope` 会发现已登记本地栈的原始路径、规范 Git 元数据以及 Temporal SQLite 链接与数据本体（含保留的 sidecar 文件）。它识别备用 Git 对象目录与链接的 alternates 文件，离线校验可达借用历史，并在经核验的私有副本中读取控制数据库及保留 WAL。可选的原任务选择器可绑定其本地创建与提交记录。在原路径恢复之后，`--expected` 会在服务重新开放前校验已保存范围，包括恢复链接背后的外部 SQLite 本体。[已登记恢复范围](../operations/backup-recovery.md) · [同路径恢复](../operations/backup-recovery.md)

外部副作用在发送前先记录尝试。丢失回复的结果保持 **unknown**，直到针对原始 ID / History / 回执完成对账；重启绝不授权重复执行。预算跨恢复保留其原始时钟与已消耗槽位。取消投递、屏障、实际进程停止、持久清理、终态结果与租约释放是彼此独立的事实。每棵受监管进程子树只有一个回收者（reaper），其已停止记录紧随实际回收写入，且停止后不能再派生子进程。修改这些所有者前请先阅读[开发执行](execution/development.md)与[训练执行恢复](execution/training.md)。

本地验收通过前台 Campaign Worker 与原固定检查，搭配无凭据回环响应替身演练了标准 Codex 接手方，核验了原始唤醒恢复、STOP、到期与进程清理；宿主机隔离与真实供应商接入各有独立证据。本地 GPU 资源池独立于训练输出保留托管尝试的资源请求与已接受释放。[当前计划](../PLAN.md) · [本地 GPU 资源池](../../../src/ergora/runtime/gpu_pool.py)

通用 Repeat、任意混合阶段图、多原生六阶段实例以及受保护的人工设计批准通道目前不在执行范围内。可选后端模式、ReMe、GEPA、调研与 ForgeKernel 取决于实际集成支持与可用性。模型质量与 GPU 收益需要对应的实测运行证据。完整原生开发与持久 Codex 会话使用 Linux / WSL2；Windows 具备自身的控制平面与后端支持；本地容器运行在当前受信任用户边界内。[受支持范围](current.md) · [Windows 指南](../install/windows.md) · [当前计划](../PLAN.md)

## 简明源码阅读路线

1. 从 `interfaces.cli.main` 或 `interfaces.web.create_app` 入手，顺着追踪一次领域调用。
2. 阅读 `configuration.catalog`、`bindings` 与 `registrations`，了解生效权限与发布机制。
3. 沿 `definitions.workflows.preview` 深入 `_Compilation` 与 `DefinitionLibrary`；再读 `interfaces.composition_preview` 与 `agents.graphs`，理解选中路径准入、独立图执行与证据回读。
4. 追踪 `development.application` → `development.native` → `PreparationDAGWorkflow` → 随包 `DevelopmentWorkflow.run`。
5. 阅读 `development.runtime.executor.Executor`、`jobs` 与 `verification`，再看 `agents.invocation.invoke` 与 `AgentBackend`。
6. 对比 `training.application.execute`、`runtime.execution.Execution` 与 `execution_protocol`，并沿原所有者追踪归档与本地租约读取。
7. 顺着 `campaigns.workflow` 经 `readback` 与 `recipient` 追踪到 `agents.runs` 与原生回执，理解原 Campaign 闭环。
8. 追踪 `retrospectives` 经可信 `evaluation` 与 `skill_adoption.adopt` 到下一次任务的 `development.context`。
9. 修改任何所有者前，先检查 `storage.state`、`runtime.processes`、`budget_clock` 及相应恢复指南。[组件变更协议](component-change-protocols.md)

请保持本导览聚焦于关系与边界。当所有权发生变化时同步更新受影响的源码链接与说明；详细 schema、操作命令以及不断更新的验收状态应保留在各自既有归属文档中。
