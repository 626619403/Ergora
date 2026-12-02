# 托管训练执行与恢复

[English](../../../architecture/execution/training.md) · 简体中文 · [文档索引](../../../README.zh-CN.md)

## 原始训练预算提交与截止时间所有者

`training.cycles.start` 仅从原始有限候选集合中选取清单，并调用同一入口 `training.application.start`。原始提交意图可附带可选的预算引用；原始尝试属于不可退还槽位，系统不另建训练台账，也不引入第二个启动客户端。`training.runtime.budget` 拥有原始来源、时钟与独立所有者生命周期；`training.runtime.worker` 拥有应用进程入口、预算适配器工厂、原始取消接线与 SDK Worker 注册。该所有者不反向导入提交或取消模块。

`training.cycles.authorize_controller` 发布当前显式 `schema5` 授权，明确选择完整验收执行（strong full-accepted）范围或有界筛查/剖析/无效果跳过（bounded screen/profile/no-effect-skip）范围。手动 `schema1` 保持独立。当前搜索与周期数据采用 `schema2`；历史 `schema2/3/4` 授权仅作为原始只读数据保留，不再支持当前执行、重放或时钟续期。单一的工作流与常规/停止接口取代了在线版本分发。

原始提交、注册表、执行器与预算所有者共同保留先记尝试后发送（attempt-before-send）、完整不可变候选/来源绑定、原始父级许可、停止/排空与唯一清理机制。`D1` 试验前缀串联原始原生五项记录、类型化筛查/原始数据、诊断/分析以及清理证明；它既不是第二份结果台账，也不会放宽完整验收标准。仅完成全量准备绝不授予 `D` 全量执行权限。已知的局部本地状态绝不伪造远端取消或执行器停止确认。

`C` 与 `A` 仍由材料、配置与准备所有者产出。预算所有者在自身记录中持久化保存捕获的有界 CPU 上下文引用，消费方在完整上下文/源码/主体/SHA 校验下复用这些引用。纯数据模式的所有者解析不会解引用历史主机路径。匹配要求同时具备独立的原始与当前合格硬件/分配事实以及来源/输入/窗口绑定；历史缺口保持明确不受支持。捕获、回读与固定只读分析共享原有的工作/操作/槽位时钟，对账时绝不重新捕获、不反向补填所有者、不重启、也不额外授予预算。详见[训练控制器 D1 来源契约](../../training/controllers.md)；真实运行时验收与业务验收保持相互独立。

[当前训练取消契约](../../training/execution.md)的内部入口 `training.runtime.worker.stop_live_controller` 首先使用异步 `S-H` 冷检视（cold inspect）核验完整的原始授权、策略与有序候选列表，再独立监督写入者、父级许可排空、逐所有者的精确 `pidfd` 通知以及原始执行链观测。全部业务文件、文件锁与 `fsync` 均留在各自 `H` 进程内；异步父循环仅监督管道、内核身份与时钟。冷检视在派生子进程前固定一段 1 至 60 秒的观测截止窗口，而生效分支遵循原始总截止时间；超时或未知一律保持未知，绝不续期授权。每个 `S` 仅调用原始 `runtime.processes.run(supervised=True)` 来回收单个 `H` 及其子孙进程，一旦匹配到 `stopped` 即禁止再派生任何子进程；最终结果读取仍受同一截止时间约束。通知、可见/持久停止、父级许可排空与执行器停止证明分别返回，同时保留对原有已完成轮次的人工放行流程。共享的 `training.execution_protocol.PhaseFrames` 仅拥有双帧解析；原始预算选择器与新 `asyncio` 驱动保留既有运行时边界。`cycles` 保留 `Path` 记录读取，且不反向依赖 `worker`。周期服务与停止队列见下文[独立周期 Activity 服务](#独立周期-activity-服务)；有限候选执行沿用同一套原始预算与停止协议。

在[当前控制器准备契约](../../training/controllers.md)下，`training.cycles.prepare_controller` 在本地项目预留与原始父级共享许可内组合原始状态检查与不覆盖发布器；`CycleAdmission.intent_record` 为生产方与原始完整读取方生成一致身份。当原始就绪发布器仍持有锁时，准备会被阻塞；重试仅同步并重读原始意图，既不创建尝试或回执，也不改变时钟。结果携带最终周期观测，已耗尽计算窗口不能报告就绪；链接前出现的空意图停止记录保留原始否决权，不尝试修复停止文件。准备本身不等于投递或执行许可，需由[控制器提交与对账](../../training/controllers.md)显式消费原始意图。

[当前控制器准备契约](../../training/controllers.md)为原始 `S-H` 驱动新增 `prepare-controller` 模式，复用既有应用层准备逻辑。普通请求在派生前固定单个 BOOT 窗口，受原始剩余计算时间与控制超时联合约束；完整请求还会核验原始 boot 标识、绝对计算上界与控制跨度。父进程管道/等待、`S` 停止检查以及 `H` 激活前后均消耗同一窗口。所有 `State`、SQLite 与 `fsync` 留在 `H` 内；超时只能返回未知，此时意图元数据可能已落盘，但并未授予尝试或训练许可。原始冷检视与停止总窗口保持不变；调用方取消仍在实际回收完成后重新抛出。单次准备结果不能证明 SDK 投递、跨进程恢复或常驻服务运行正常。

```mermaid
flowchart LR
  Cycle["cycle-start / 原始授权选择"] --> Start["training.start / 原始提交意图"]
  Start --> Owner["独立预算所有者"]
  Start --> Attempt["原始尝试 / 同一启动 RPC"]
  Attempt --> Queue["预算版本队列"]
  Queue --> Worker["可选 training-budget-worker"]
  Worker --> Gate["注册表锁内最终预算门禁"]
  Gate --> Request["原始原生请求"]
  Owner --> Drive["training.runtime.execution.Execution.drive"]
  Drive --> Phase["逐阶段独立监督进程"]
  Phase --> Helpers["原始 processes.run / 本阶段辅助进程子树"]
  Helpers --> Fence["原始注册表围栏 / 持久观测"]
  Helpers --> Cancel["原始运行 / 稳定取消意图"]
  Request -. 原始手动执行入口 .-> Existing["原始执行器 / 原始证据与人工放行"]
```

预算队列与旧 Worker 隔离；缺少所有者、原始授权或截止时间时禁止新建。该新增工作门禁不会改写对既有请求、围栏与放行的读取。所有者绝不跨 RPC 持有提交锁；阻塞操作仅在受监督辅助进程中执行。缓存全文摘要绑定原始所有者身份以支撑原始截止清理；持久围栏、控制平面取消、原生结果与执行器停止分别报告。单作业托管执行接入同一所有者，详见下文；自适应候选生成仍位于有界冻结搜索之外，当前逐轮诊断遵循显式[D1 范围](../../training/controllers.md)。用户入口与恢复操作见[训练控制器指南](../../training/controllers.md)。

当前 `BudgetedStart.own` 固定完整源码与上下文能力，随后将交替进行的监控、准入、执行、围栏与清理监督委托给 `training.runtime.execution.Execution.drive`；终态发布仍复用原始监督流程。每个阶段监督者独占原始 Linux subreaper，预算所有者自身不开启 subreaper。所有者通过非阻塞管道传递完整上下文；在原始 `run` 完成真实回收返回后，监督者先刷出携带完整身份的 `stopped` 帧，再读取辅助进程结果。总截止时间或可捕获取消不能打断已经开始的安全回收；仅在收到合法 `stopped` 帧后才允许终止超时的结果读取器。原始终态记录保存简短的阶段观测，并将业务未知与该子树的 `stopped` 状态分开报告。单独的 2 MiB 终态读写信封用于容纳原始结果与新增摘要，辅助记录与普通记录仍保持 1 MiB 上限。已落盘的所有者仅按原始身份观测，不重启也不补发能力。

`_BudgetPhase` 提供 `start` / `request_stop` / 非阻塞 `poll` / `finish` 接口，`Execution` 消费同一生命周期。父进程仅根据已核验的预算目录构造固定阶段路径；对应 `S` 在实际使用时处理安全文件、目录与 `stderr` 文件。`stderr` 管道带上限读取；请求发出前若初始化失败，立即清理并等待子进程退出。多阶段调用方先向所有阶段发出停止请求，再统一轮询，且仅对已终止阶段调用 `finish`；收到 `stopped` 后，`S` 只做直接读写或观测，不再派生新进程。阶段接口本身不创造执行权限。

[`PhaseFrames`](../../../../src/ergora/training/execution_protocol.py) 拥有双帧拆包、完整身份与顺序校验、进程观测及容量检查，已归入基于标准库的 `training.execution_protocol.PhaseFrames`。原始预算配置 2 MiB 结果容量，其 `poll` / `finish` 与 `record_phase` 读取同一响应，同时原始所有者保留选择器、原始时钟、TERM 信号与唯一 reaper。共享编解码器只解析事实，不产生动作也不伪造停止证明；后续周期操作另行采用 32 KiB 结果容量。编解码器自身不拥有扇出或工作流调度权。

`training.cycles` 原有的私有记录函数直接接收主目录 `Path`，并通过[原始登记上下文恢复](../../training/execution.md)核验完整身份；公开应用入口保留 `State` 并传入 `state.root`，所有真实预算与 Worker 调用已同步迁移。后续只读检视可直接复用原有完整校验而无需初始化数据库，避免引入第二套读取器、校验器或持久化格式。原始 Worker 继续拥有异步操作与停止入口。

历史 `schema3/4` 授权以纯数据形式保留完整的测量来源映射。历史状态查询与纯存储停止在满足其他身份与时钟约束下保持原主体不变，不会将其重新标记为新来源路径。若要准入新的副作用，必须单独核验精确的当前物理来源键与字节。归档中的来源声明按纯数据读取，附带显式能力/主体以及固定原始产物关联，缺失关联保持不可用；不会扫描重命名文件，也不会执行归档源码。

## 独立周期 Activity 服务

`native.commands.training_cycle_worker_command` 使用当前应用解释器启动原始 Worker 所有者中的 `cycle_main`，`services` 将其作为独立 Supervisor 程序托管。原有预算入口与 8 个 Activity 槽位保持不变；周期入口在独立 PID 与事件循环内建立两个真实 SDK Worker，分别拥有 1 个常规槽位与 1 个停止槽位。Activity SDK 来源由适配器提供；`H` 与原始协议复核完整授权、控制器意图/尝试/回执以及最终动作许可。

```mermaid
flowchart LR
  Caller["控制器集成调用方"] --> Normal["周期 PID / 常规队列 / 1 槽位"]
  Caller --> Stop["同一周期 PID / 停止队列 / 1 槽位"]
  Normal --> SH["原始 S-H 监督 / 真实原始鉴权"]
  SH --> Root["交接后的独立预算根进程"]
  SH --> Budget["独立预算 PID / 原始 ExperimentWorkflow / 8 槽位"]
  Stop --> Branches["独立写入 / 排空 / 逐所有者通知与执行观测"]
  Branches --> Reaper["原始 S / 唯一 reaper / 真实退出"]
  Root --> Reaper
```

SDK 父事件循环仅监督异步进程与管道；全部 `State`、文件锁、`fsync`、原生加载与业务 SDK 操作均留在 `H` 或原始预算根进程中。原始 `S` 仅在匹配 `stopped` 帧之后读取实际 `stdout` 并计算引用；后续父侧的 `Popen`、交接与清理事实内联保留在同一操作中，不完整原件无法产出引用。SDK Payload 含元数据在内的 32 KiB 容量上限、全部 `2 + 2N` 条停止分支以及单个冷观测或 `compute ∩ control` 窗口均在原始边界逐项检查。原始 `training.cycles` 读取器拥有带类型的容量异常，Worker 直接复用而不复制安全读取器。

该服务借助公开 SDK 的 `on_fatal_error` 及时进入常规优先关闭（normal-first shutdown）并协调实际运行与关闭终态；启动校验失败后不会盲等永不触发的关闭等待器。停止通道仅在常规 Activity 的真实资源结束后才关闭；已交接的根进程继续在原预算下自我托管。Supervisor 在 70 秒后的强制击杀仅证明服务 PID 已退出，业务停止事实仍需单独观测。当前 Activity 与使用边界见[独立周期服务集成入口](../../training/controllers.md)；有限候选控制器执行与恢复沿用同一原始 Worker，服务运行态不能替代真实业务验收。

## 原生训练源码与锁内准入接缝

`native.resources.prepare_training` 与 `validate_installation` 共享当前本地源码校验。CLI 显式指定唯一协议 `training-executor-admission-v3` 与全新目录；准备过程直接复制当前 `data/reference/platform`，先同步空描述符，经完整随包清单校验后再同步最终声明。训练源码必须携带匹配的当前描述符，缺失或被篡改时显式失败。普通任务安装仍校验其实际 Python 源码契约。准备命令为 `ergora ops reference prepare-training --protocol training-executor-admission-v3 --directory NEW_DIRECTORY`。

当前 `training_executor.process` 在原始 `executor.lock` 内部、进入 `started` / Git / 运行器之前调用收窄的 `admit` 钩子；拒绝无结果的旧 `started` 状态以及无钩子接管受管命名空间，已有结果保持只读返回。原所有者保留执行、归档、跟踪与结果算法。源码准备不安装原生依赖、不创建实验、不消费请求，也不赋予原始预算所有者新能力；同一预算下的显式托管执行见下文，全自动循环仍属独立范围。生命周期与源码流图见[原生参考访问边界](../reference-boundary.md)；内核专家继续沿既有 v3 提案路径评估。

## 单作业显式托管执行

`training.application.execute → training.native.training_execution → reference_training_worker.execution_main` 装配原始 `_Submission`、`BudgetedStart` 与 `training.runtime.execution.Execution`。执行用例拥有原始运行/历史/memo/`QUEUED` 准入、不可变请求、单次启动以及原始阶段交替监督，不另建提交客户端、实验数据库或调度器。只有在出生时完整校验新源码的 `schema2` 所有者才声明该能力；旧 `schema1` 或空能力不会获得执行权限。常规启动、状态查询、恢复与升级均不会创建显式请求。

`training.runtime.execution.native_main` 拥有原生入口以及锁内的 `admit`/`before_runner` 回调，并调用当前 `training_executor.process`。`training.execution_protocol` 拥有跨解释器严格记录、源码/CPU/帧校验与离线编解码。既有的 `training.runtime.evidence` 所有者在严格清单校验之外一并读取原始准备准入，并校验带证据支撑的上下文、失败/跳过与试验绑定。纯准备观测编码留在 `training.materials`。该依赖方向保证导入图无环且不引入第二套校验器或旧接口。原生入口直接复用当前所有者；`State` 与 `file_lock` 导入仍延迟到应用控制方法内。原生端使用所选独立 `.venv` 及其原有依赖，引导阶段仅短暂定位 Ergora 包路径。

配置驱动运行器在原始克隆之后通过 `before_runner` 调用 `training.configuration.stage_request`，固定可信驱动源码以及基线/候选配置源码。`training.configuration` 调用驱动的 `prepare` / `describe` / `run`，先对同一实际配置对象完成观测、落盘与回执重读，再启动训练；回执作为带哈希产物归档进原始完整证据。原有执行、归档、质量门禁与审批所有者保持不变。

经过审查的完整验证配置驱动可选定一个已有的本地 GPU 会话及有序设备列表。在实际 `run` 期间，包装器提供单次受护子进程调用，并沿用原始尝试字节、授权、时钟与清理保留时间。专用 GPU 守护者在包装器将其持久化绑定到受管作业前提供精确请求 ID 与租约 ID。随后原始执行监督者对该存活守护者完成身份鉴权，并通过绑定进程的本地套接字确认精确租约请求，GPU 池才会准入该租约。存活守护者同时确认提交状态转换，并在提交结果未知时继续承担清理责任。受护子进程、原始训练结果、执行器停止与已接受资源释放均保留各自既有所有者。不依赖 SDK 的 `training execution` 读取器通过原始存活所有者或已关闭日志核对精确租约，比对受管尝试的原始摘要与请求身份；该观测不执行准入、对账、释放或调度。遇到可捕获停止信号时，原始执行监督者仅向源自其精确原生子进程、按 PID 绑定的守护者发信号；守护者在原始总时钟内保留清理窗口，原始监督者仍负责回收整棵受管子树。资源释放验收仍要求原始守护者自身出具的证明。

```mermaid
flowchart TD
  Explicit["显式 execute / 原始修订号与 SHA"] --> Request["原始运行核验 / 同作业不可变请求"]
  Birth["原始存活预算所有者 / 出生能力"] --> Monitor["独立监控 S"]
  Birth --> Admission["独立准入 S"]
  Request --> Admission
  Admission --> Launch["持久消耗 launch / 单次内存许可"]
  Launch --> Birth
  Birth --> Execute["独立执行 S / 原始进程 reaper"]
  Execute --> Native["选定原生 Python / training.runtime.execution.native_main"]
  Native --> Locked["training_executor.process / 原始 executor.lock 内回调"]
  Native --> Records["training.execution_protocol / 记录与源码校验"]
  Locked --> Clone["原始 Git / 双臂检出"]
  Clone --> Config["配置驱动运行器 / training_configuration"]
  Clone --> Body["原始运行器 / 归档 / 跟踪"]
  Config --> Body
  Body --> Reap["真实回收（含新会话子树）"]
  Reap --> Frame["匹配的 stopped 帧"]
  Frame --> Stored["同一 S 直接落盘 stopped / 不再派生"]
  Birth --> Fence["独立围栏 / 原始注册表锁"]
  Fence --> Cancel["原始取消用例 / 同一运行与尝试"]
  Stored --> Offline["随包标准库读取器 / 同步并重读同一原件"]
  Birth --> Final["原始终态 / 控制与执行分别报告"]
```

既有启动记录、部分发布、授权丢失、`Popen` 失败或钩子中断均不能授予第二次启动。原生回调在原始锁内核验完整出生上下文、原始授权/周期/策略/就绪状态、登记与实验源码、原始请求以及进程身份，按顺序同步落盘 `attempt` 与 `ack`，进入核心主体前再次核对原始计算窗口、所有者与围栏。新增记录各自上限 1 MiB；原有意图、周期与终态容量上限不变，不引入第二套审批权限。

父所有者不执行业务磁盘 I/O，对所有阶段做非阻塞轮询。遇到计算窗口到期或可捕获取消时，先实际通知业务阶段，再立即启动独立围栏而不等待注册表锁或落盘同步；执行工作按计算窗口停止，回收完成后的完整停止结果可在原始总窗口内收集。原始 `runtime.processes.run(supervised=True)` 是唯一回收实现；真实回收完成后，`S` 先发送帧再直接落盘。原生结果先出现不能触发托管完成；缺少完整持久停止记录时状态保持未知。

原始取消所有者在落盘精确运行的取消意图后，使用 `pidfd` 与 `boot` / `start_ticks` 通知同一具备能力的所有者；若 Python 封装缺失则调用同一 libc `pidfd` 接口，不回退到宽泛的 PID 信号发送。远端信号仍沿用原有尝试与历史链路。离线 `training execution` 使用随包 `-S` 读取器，不要求所选原生环境仍然存在；只有对同一链条中既有文件与目录执行同步并重读未变更原件后，才确认持久化成立。源码漂移在限时内独立观测，不恢复执行权限。完整操作步骤见[训练执行与离线停止观测指南](../../training/execution.md)。
