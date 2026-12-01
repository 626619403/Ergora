# 原生参考访问与迁移职责

[English](../../architecture/reference-boundary.md) · 简体中文 · [文档索引](../../README.zh-CN.md)

请通过本页列出的语义所有者访问参考实现；持久化身份见[结构化格式与校验](contracts/formats.md)，统一登记见[项目登记指南](../projects/registration.md)，初始奠基决策见 [ADR 0001](decisions/0001-refactoring-foundations.md)。

## 入口与所有者

```mermaid
flowchart LR
  UI["CLI / HTTP"] --> Resources["native.resources"]
  UI --> Compiler["native.compiler"]
  UI --> Registration["configuration.registrations"]
  Registration --> Projection["native.registration"]
  UI --> Tasks["development.application"]
  Tasks --> TaskClient["development.native"]
  TaskClient --> TaskProcesses["development.runtime 专用操作进程"]
  UI --> Training["training.application"]
  Training --> TrainingClient["training.native"]
  TrainingClient --> TrainingProcesses["training.runtime 专用操作进程"]
  Compiler --> Portable["原始 portable 契约"]
  Projection --> Files["原始有界文件 / 不可变发布"]
  TaskProcesses --> Formal["原始 Temporal 工作流 / Executor / 台账"]
  TrainingProcesses --> Experiment["原始实验 / 运行器 / 归档"]
  Services["operations.services"] --> Commands["native.commands"]
  Commands --> Workers["选定的 Worker / Executor 解释器"]
  Workers --> Formal
  Workers --> Experiment
  Resources --> Source["唯一打包参考目录树 / 清单"]
```

| 操作 | 当前所有者 / 真实消费方 | 边界约束 |
| --- | --- | --- |
| 随包资源身份核验 | `native.resources.info / verify`；CLI | 清单拥有当前资源的逐项字节身份；历史 HTML/zip 保留原始分发基线身份；`verify` 不启动任何运行时 |
| 模板复制 / 角色契约 / 页面输入 | `native.resources.copy_template / agent_contract / template_details`；CLI、HTTP、`agents.runs` | Web 直接获取结构化数据而无需自行拼装 `ROOT` 路径；复制保留源字节并附加角色契约；开发模板返回输入结构，训练模板返回文件列表，不将训练伪装为开发 DAG |
| 草稿结构校验 | `native.compiler.validate_input`；草稿模块、Web | 专用子进程调用原始 `make_spec`；仅报告结构化 PASS 与原始输入摘要，不创建正式任务或审批 |
| portable 编译 / 转换 / 导出 | `native.compiler.workflow`；CLI | 专用 Python 进程采用显式打包路径与 `-P -S`，防止业务仓库或可选 site-packages 替换原始编译器；Windows 有界不跟随符号链接读取补丁仅作用于对应专用子进程 |
| 当前训练源码准备 / 识别 | `native.resources.prepare_training / validate_installation`；CLI 与原始训练入口 | 当前原生源码直接归属打包所有者；仅物化到全新目录，先同步空描述符再复制，随后校验完整平台源码并同步最终描述符；不安装依赖也不调用执行器。普通任务安装校验实际 Python 源码；识别源码本身不授予任何执行权限 |
| 原始执行安装定位 | `development.native.executor`；CLI 与隔离验收夹具 | 仅限 Linux；先校验所选安装中本地/上游 Python 文件身份再加载适配器；不从任意配置字符串动态导入执行插件 |
| 项目投影读取、校验与发布 | `native.registration.registration_io / registration_paths` 与 `native.resources.validate_installation`；登记模块与执行入口 | 固定打包代码的专用子进程按项目仅读取登记文件及其他项目的 tracker 配置，不读取凭据或平台全局配置；复用原始路径/范围校验、有界不跟随读取与不可变写入；Windows 复用同一读取补丁 |
| 新任务角色绑定快照 | `configuration.bindings.development_snapshot`；任务创建与 `development.runtime.executor` 首次选择 | 复用同一快照格式冻结 4 个角色与项目修订版；执行器首次选择仍核对同一 Git 根目录；后续阶段读取同一份 `agent-bindings.json`；已有回执的旧任务拒绝切换至可选执行器 |
| 阶段 Agent 与原生继承钩子 | `development.runtime.executor.Executor.model / receipt` | 仅替换生成阶段调用与行为者标识；原始 Executor 保留提交、只读检查、集成/验证、候选 SHA 与回执；`agents.stage_driver` 在专用进程中处理凭据与信号 |
| 原始配置、文件、回执发布与台账更新 | `development.runtime.executor` / `development.runtime.jobs` 中的原始 core/`FileAdapter` 接口 | 原始 CONFIG/STATE、认领/台账与不可变写入/发布不向应用层扩散；当前预算所有者仅在确认停止并完成收集后才发布正式终态，且原始 `OWNED` 在重启后仍保留占用；不另建重复台账或调度器 |
| 正式任务本地契约读取 | `development.native.task_files` → 固定只读子进程；任务/CLI/API | 按项目、Git 根目录、tracker、基线与目录 ID 复用 `validate_spec` 与有界不跟随读取；每页最多核验 100 份契约、流式 O(N) 枚举目录名，不读取日志或凭据、不连接 Temporal、也不推断运行时终态 |
| 正式任务预览 / 创建 / 创建状态 / 恢复 | `development.runtime.creation_process.task_creation` → 专用 `development.runtime.creation`；任务/CLI/API | 父进程管理临时目录与超时清理；子进程在导入前设置临时 STATE 以复用原始 `create_task`/portable，实际发布落盘到已登记目录；原始写入/安全读取、Windows 适配、意图与同 ID 非阻塞锁/结果回执保留在此边界 |
| 正式任务原生运行态查询 | `development.native.task_runtime_status` → 专用 `development.runtime.status`；任务/CLI/API | 已登记安装的原始 `Transport.lookup/poll` 核对原始 spec 并固定 run ID；带显式 SDK/网络预算，严格区分未找到与错误；不触发启动、发信号、改租约或写台账 |
| 原始运行有界事件读取 | `development.native.task_events` → 专用 `development.runtime.events`；任务/CLI/GET API | 复用原始提交、spec 与 memo；经原始校验后读取单个物理 SDK 分页与页内位置游标，限制 1–100 条事件与 1 MiB 响应，保留显式续页与实时尾随；事件投影不解码 payload，也不写执行台账 |
| 正式任务启动 / 本地提交状态 / 原始 ID 恢复 | `development.native.task_submission` → 专用 `development.runtime.submission`；任务/CLI/API | 创建阶段先核验原始契约。正式提交与原生 CLI 共用 `agent_platform.cli.start_task` 处理就绪性、策略、可信检查与租约认领。正式提交持有任务锁完成原始输入校验、保存尝试记录并携带提交 memo 调用原生传输层。恢复操作查询原始标识，竞争运行各自独立记录 |
| 精确计划审批 / 投递读取 / 恢复 | `development.native.task_approval` → 专用 `development.runtime.approval`；任务/CLI/API | 复用原始创建与提交所有者、严格 spec/memo/固定 run、原始所有者回执与 `approve_plan`；无网络准备完成后即释放控制数据库连接，状态未知时仅检查原始历史；不新增第二套审批状态机 |
| 取消请求 / 本地记录 / 投递恢复 | `development.native.task_cancellation` → 专用 `development.runtime.cancellation`；任务/CLI/API | 在真正发信号前复用原始 `Transport.cancel`、严格原始 spec/memo/run、检查点与操作 SHA；已关闭运行显式不发信号，状态未知时仅检查分页历史而不接管围栏或租约 |
| 精确候选导出 / 本地回执 / 恢复 | `development.native.task_export` → 专用 `development.runtime.export`；任务/CLI/API | 原始提交固定 spec/memo/run；原始 `REVIEW_READY` 结果校验精确候选。先记尝试后写入，异步抓取 Git 对象并执行条件事务，调用原始 `ingress.release` 并写入 `export.json`；未知时仅核对实际 ref 补全回执，不拉取也不新建；不做 checkout、merge 或 push |
| 原始运行外部证据查询 | `development.native.task_external_status` → 专用 `development.runtime.reconciliation`；任务/CLI/API | 校验原始创建/提交所有权、固定已关闭运行与最新运行；连续完整历史经真实转换器恢复作业，绑定 5 个已登记 STATE 根目录与原始 `FileAdapter`/轮询；缺失、多余或非法证据保持未决。GET 不发布围栏、不保存运行记录、不释放租约 |
| 原始运行显式外部对账 / 本地记录 / 恢复 | `development.native.task_reconciliation` → 同一专用进程；任务/CLI/API | 组合原始 Inspection；短修订事务仅保存意图，在远端操作前落盘原始结果与历史检查点。发布原始围栏后复核完整历史、两个目录与可信证据；获得持久清理证据后由原始 `IngressLeases` 释放精确原始认领。恢复保留原始摘要与 run；GET 仅读取本地记录 |
| 正式任务运行时结果 | 原始 `DevelopmentTransport / Runtime / Workflow`；`development.application.status` 只读返回原始结果 | 运行时事实与可信验收保留在原始运行时内；显式终态对账单独保存清理事实，保留原始 `CANCEL_UNCONFIRMED` 等结果；适用租约仅通过显式写操作释放 |

`native.resources.ROOT` 是资源与工具读取器直接使用的打包参考根目录常量。当前导入路径为 `from ergora.native.resources import ROOT`，不再保留根级门面或旧路径重导出。`native.resources.template_details` 为 Web 提供结构化资源数据；路径构造权留在各领域客户端与固定原生读取器手中。

## 配置与进程作用域

安装位置由 `reference executor --installation` 显式指定，或通过 `--project ID` 选取统一登记保存的安装、配置与状态目录。原始配置与状态目录在模块导入前由 `AGENTFLOW_CONFIG_DIR` 与 `AGENTFLOW_STATE_DIR` 决定，未设置时沿用原有默认目录；Ergora 的 `--home` 提供控制平面项目存储。统一登记通过单向投影生成项目、策略与所有权文件，同时保留适配器、凭据与服务配置。旧登记仍需显式导入；在途任务继续沿用原始运行时与冻结快照。

`agent_platform.core` 在导入时即固定 `ROOT/CONFIG/STATE`；`development.native.executor` 是面向单一安装的专用进程入口，而不是可在 Web 内并发热切换多套安装或配置的服务对象——同一解释器中已缓存的模块无法切换运行时，当前 HTTP 服务也不会直接调用它。登记 I/O 与任务/训练查询均使用固定代码的专用进程并显式选择配置与状态目录。既有原生全局状态绝非请求局部数据。

原始编译与发布生命周期留在 `development.runtime.creation`；原始 Executor 继承钩子与 Windows 读取器兼容性分别留在 `development/runtime/executor.py` 与 `native/files.py`，对应既有框架与平台接口的真实变更点。编译器 `sys.path / PYTHONPATH` 与私有读取器知识不得扩散到项目配置、资产库或 Web 层。系统不引入新的 Runtime 基类、配置镜像、文件仓储或与 Temporal 竞争的调度器。

## 身份、恢复与迁移条件

原始契约继续校验六阶段状态、精确计划审批、工作单元 DAG、可信集成/验证、候选 SHA、审查会话与回执。项目绑定变更仅影响新任务；在途任务继续使用冻结快照。已启动但未见终态的原始提交保持未知状态并拒绝自动重跑；仅仅重启 Worker 不会自动创建任务或切换引擎。训练准备与控制 Worker 不会隐式生成执行请求；新托管执行需要确认原始运行与请求，旧 `run-local` 仍需确认清单 SHA。

随包清单固定当前参考资源的字节身份。原始分发包、已安装环境与测量证据各自保留记录时的身份；改动源码后不能继承先前运行的结论。持久化字段、表名、schema 标识、队列名称与既有证据键不随 Python 模块迁移而更名。

| 变更点 | 替换当前消费方前必须履行的义务 |
| --- | --- |
| 项目登记与原生配置 | 保留单向投影、显式导入、完整身份以及原始发布意图的恢复能力。 |
| 正式工作流、执行文件与台账 | 保留正常/取消/未知/重启行为、精确审批、候选证据、导出与自有进程清理；在途历史保持原样。 |
| 训练运行器、门禁与归档 | 保持工作负载、基线、证据绑定与人工执行批准；CPU 合同、真实服务与 GPU 质量/性能验收相互独立。 |
| 打包源码与引导载荷 | 同步更新实际源码清单、manifest 与全部当前消费方，保留唯一资源目录树。仅迁移源码不会自动升级已登记的安装。 |
| Windows 有界读取器 | 保留长度上限、拒绝符号链接/重解析点与不可变发布。Linux 源码检查不能认证原生 Windows 行为。 |

新后端与新工具集成必须走各自家族的真实所有者并遵循实际支持模式。源码重构或新增元数据本身都不授予新的执行权限。

## 版本化原生训练源码

`training-executor-admission-v3` 使用当前训练实现、运行器示例、参考清单以及位于 `data/native-runtime/training-executor-admission-v3.json` 的固定描述符；其参考清单为 `data/reference-manifest.json`。同一个参考所有者负责源码准备与完整字节校验。准备流程先同步空描述符，复制全部平台文件后再校验完整源码，最后同步绑定当前清单的最终声明；缺失或被篡改的声明必须显式失败。普通任务安装仍校验各自的 Python 源码契约。

```mermaid
flowchart LR
  CLI["reference prepare-training"] --> Prepare["参考源码准备"]
  Current["当前源码 / 清单 / 描述符"] --> Prepare
  Prepare --> Pending["新建目录 / 先同步空描述符"]
  Pending --> Copy["复制当前平台源码"]
  Copy --> Verify["完整源码校验 / 同步最终描述符"]
  Verify --> Ready["源码已就绪 / 未安装依赖且未启动服务"]
  Ready -. 不自动调用 .-> Hook["原始 executor.lock 内的 admit / before_runner"]
```

当前进程继续沿用原始锁、双臂 Git 检出、沙箱、完整归档与结果所有者：在产生业务副作用前检查处于不确定态的 `started` 或缺少回调的受管命名空间，`admit` 仅发布一次 `attempt/ack`；配置驱动仅在原始克隆之后进入 `before_runner`，并在原始活动检查保护下准备请求。已有结果优先只读返回，且不能事后追认停止。在最终源码校验后、首次业务工作前，包装器会独立复核原始完整链、父进程、所有者、原生围栏与时钟；不重复 `admit`，也不另建实验台账。

纯标准库模块 `training.materials` 拥有配置材料的精确描述符、原始 JSON 以及不可变发布与持久回读；原生 `prepare/create_job`、参考原生读取器与配置包装器共同消费它。底层模块不反向导入包装器、协议层、参考层或 `State`/SDK。清单中的 `configuration_inputs` 互斥地选择 Git 文件或 `prepared-json`；运行器仅声明可信来源与 `prepared_json_format` 能力。完整搜索输入包会先持久化落盘；在原始准备锁保护下，同步并按同 inode 与原始字节重读意图文件及目录链后，才正式发布两份材料与原有三份文件。材料原始 SHA 进入原始源码清单与周期记录；每次运行将实际输入副本冻结到原始作业目录，并通过原始完整产物归档上下文回执与两份原始文件，不引入第二份结果台账或额外预算。

应用层的 `_BudgetPhase` 交替编排各原始监督进程的 `start/poll/finish`；父进程不执行阶段内的业务文件系统 I/O，而由 `S` 独占唯一的 `processes.run` 回收算法。仅在实际回收完成后才输出 `stopped` 帧，此后 `S` 禁止再派生子进程。当前所有者固定源码与上下文能力；执行、观测、围栏与清理共享同一原始截止时间。源码准备本身不赋予任何执行权限。操作步骤见[训练实验准备指南](../training/prepare-experiments.md)。

### 同一预算下的显式执行与冻结离线读取

`training.application.execute` 经 `training.native.training_execution` 调用受监督的应用 Worker；`training.runtime.execution.Execution` 接收原始提交与预算对象，拥有请求、启动、原始运行准入与交替阶段监督权，且不反向导入这两个所有者。其 `native_main` 拥有选定原生解释器入口以及原始锁内的 `admit`/`before_runner` 回调；`training.execution_protocol` 基于标准库提供完整记录、上下文/源码校验与离线读取，供应用写入方、执行监督者 `S`、离线读取器与原生回调共享。`State` 与 `file_lock` 导入仅延迟至应用控制方法内；原始时钟、SHA、安全发布与唯一 reaper 仍由原所有者持有，原生解释器则独立使用其锁定依赖。

出生能力（birth capability）固定完整源码与上下文；`request → launch → attempt → ack → stopped` 全链路保存在原始作业的 `managed-execution` 目录下，且 `launch` 永不复用。父所有者仅交替执行轮询与发信号；磁盘、RPC 与文件锁都留在各自 `S` 子树内。`stopped` 严格发生在真实回收之后，此后 `S` 仅直接读写落盘。等待围栏不会阻塞既有执行的停止；`compute` 与 `total` 分别约束计算工作与清理收尾结果。

`training.application.execution` 通过原始 `_training_reader` 读取，固定打包平台源码并以 `-S` 运行，先读取原始历史链，再在另一个有界进程中观测当前源码；`training.application.evidence` 与 `training.application.baseline_reference` 共用同一读取器，且所选原生安装缺失不得阻塞历史读取。后者与托管配置包装器共享当前 `training.runtime.evidence` 的完整清单算法；普通检查与固定参考共享已接受归档绑定校验。固定路径不消费当前 head、runner 或 ticket 的诊断侧读。原始证据与当前登记守卫共享同一有界初始原始字节/设备/inode 检查与最终确认；纯守卫信息不进入不可变索引或哈希。围栏缺失通过最终 `lstat` 确认，不忽略晚到文件或悬空符号链接。已保存能力按原始结构读取；原始清单与协议字面声明以及描述符原始字节共同核验历史源码，缺失维度各自标为不可用。新产生运行时副作用仍需完整的当前源码、原生安装、存活所有者与原始时钟。持久化确认仅同步并重读既有原件，不新建记录、不修改原字节、不恢复执行。原始 `training_files` 共用此读取器传输实现；CLI 仅解析参数。历史记录严格按原始身份观测，不附带执行能力，也不重启所有者。完整用法见[训练执行指南](../training/execution.md)。
