# 读取原始证据与导出候选

[English](../../development/evidence-and-export.md) · 简体中文 · [文档目录](../../README.zh-CN.md)

## 读取闭合运行的证据索引

通过统一入口创建并保存了原提交回执的任务，在原运行闭合且没有后继运行后，可集中读取证据引用：

```bash
ergora run development evidence my-project TASK_ID --run-id RUN_ID --timeout 20
```

API：`GET /api/projects/PROJECT_ID/tasks/TASK_ID/evidence?run_id=RUN_ID&timeout=20`。需使用已登记的完整 Linux/WSL2 运行时。查询预算为 1–60 秒，父进程另留 5 秒，本地合同预检另计。超时、超大响应或归属错误会显式失败，不会返回不完整索引并冒充完整结果。

`contract` 固定原创建/提交摘要、spec 及 Agent 绑定快照；`original_outcome` 及其摘要保留原结果。`jobs` 列出原调度事件 ID、上下文摘要、请求/回执状态与完整已校验回执；回执含 actor、候选、检查与材料的名称/路径/SHA，不含材料正文。读取正文请用所列调度事件调用[原作业回执与文本证据入口](run-and-recover.md#读取原作业回执与文本证据)。

`published_evidence: verified` 仅表示本次检查的全部原请求/已发布回执及产物字节完全匹配，不代表检查通过、独立审查批准或任务可合入，`execution_success` 保持 null。只有原 outcome 显式保存的验证/审查回执会与对应作业逐项比对，`outcome_reference_state` 显示 `matches`/`differs`/`unavailable`；其他阶段显示 `not_recorded`，不能由文件存在推断已采用。缺失或损坏的回执/产物使 `published_evidence` 为 `incomplete`；错误请求、fence、根或历史均显式拒绝。外部清理由独立的 `external_confirmed`/`fence`/`unresolved_jobs` 描述：正常任务没有 fence 也可具备完整材料，取消任务仍保留原 `CANCEL_UNCONFIRMED`。

索引响应上限为 1 MiB，但仍会扫描完整原历史并通过 FileAdapter 读取并校验每份产物（单份上限 16 MiB），不将总 I/O 或总内存限制在 1 MiB 内。结果仅反映当前观察，后续读取须再次校验。原任务未记录的评价集、Skill、记忆和来源采用快照在 `context_snapshots` 中显示为 `not_recorded`，不会从当前配置回填历史。查询不启动服务、不执行模型、不写 fence、不释放租约，也不改动 Git 引用。

`budget` 字段仍投影同一冻结 profile 的 `limits`、阶段等待、人工批准等待与轮询间隔，附原 profile SHA 与 `workflow_admission_and_waiting` 范围。`max_parallel_units` 约束工作单元调度，并非所有外部进程的全局并发上限。阶段期限在原 `dev_submit` 返回后建立并在空回执轮询后检查，既不保证外部进程硬截止，也不是总任务时长或成本上限。历史执行器的独立 walltime 无法从当前配置重建。统一预算授权另存于 `contract.original_input.budget`，运行观察存于 `original_outcome.budget`，切勿把旧 profile 投影误作该持久授权或实际模型调用计费。

`usage` 列出完整原历史的事件计数：Activity 调度、实际记录的 Activity 启动、信号、`dev_submit` 事件与不重复作业数，并给出冻结请求的工作单元数。SDK 会合并部分重试历史，故这些计数不能推导出全部重试、模型调用或计费。`workflow_span` 按原首/终事件时间戳计算秒数并附事件引用，包含排队、人工等待、并发和服务停机时间，既不是模型运行时间也不是各作业时长之和。缺时间戳记为 `not_recorded`，反向时间戳记为 `invalid_timestamps` 且值为 null，仅真实零跨度才为 0。缺少对照原作业验证的结构化用量来源时，`model_calls`/`tokens`/`cost` 均为 `not_recorded`（值为 null），币种与来源也为 null，不会从材料文本或当前价格自动估算。

## 收集与离线核对交接包

原运行闭合且上述索引材料完整时，可显式收集为一个新的本地文件。需使用已登记的完整 Linux/WSL2 运行时，无需启动 Worker 或重跑 Agent：

```bash
ergora run development handoff my-project TASK_ID --run-id RUN_ID --output ./task-handoff.zip --timeout 20
```

收集仅读取原索引与回执引用的产物，不扫描环境、凭据、任意用户目录或整个仓库。缺失/损坏材料或额外作业会导致收集被拒绝。原业务失败或取消不妨碍交接完整材料，且不会改写为成功。先在同目录写完临时文件，再以只创建不覆盖语义发布，目标已存在时拒绝覆盖（需要支持硬链接的本地文件系统）。普通异常会清理临时文件；若进程被强制中止，应先检查目标与同目录 `.ergora-handoff-*` 残留，确认无收集进程存活后再处理。查询预算为 1–60 秒加父进程 5 秒；超时不保证文件未发布，应先核查已有目标而非盲目覆盖。

接收方只需安装基础 `ergora`，可在原生 Windows 或 Linux 上离线运行，无需控制数据库、SDK 或在线服务：

```bash
ergora run handoff verify ./task-handoff.zip
ergora run handoff verify ./task-handoff.zip --sha256 EXPECTED_PACKET_SHA256
```

可选的 `--sha256` 接收独立获取的整包 64 位小写十六进制摘要；匹配时为 `external_sha256: matches`，省略时为 `not_recorded`。校验通过输出 `status: verified`、整包/manifest 摘要、项目/原运行/候选引用与原 outcome。`verification_scope: packet_bytes_and_declared_internal_identities` 仅证明包字节、摘要与声明的 spec/request/profile/binding、作业/回执/材料关系一致；`origin_authenticated: false` 与 `execution_success: null` 保持不变。包中不含完整创建/提交意图、服务历史、上下文或 Git 对象（仅保存其 SHA 引用）；离线核验不能认证原执行器、验证历史计数或审查独立性、重放执行或复验候选代码。外部 SHA 本身也不构成签名或来源认证。

v1 采用标准 ZIP_STORED、UTF-8 JSON、SHA256 与公开[版本化 schema](../../../src/ergora/data/schemas/task-handoff-v1.json)，仅含 `manifest.json` 及按摘要去重的 `blobs/SHA256`。[按输入版本划分的 manifest 上限](../architecture/contracts/formats.md)为：已核验当前 input12 为 4 MiB，其余受支持输入为 1 MiB；其余上限保持单 blob 16 MiB、去重材料总量 64 MiB、4,096 成员及整包 72 MiB。重复、多余、缺失、非规范路径、链接、加密或压缩成员均显式拒绝。验证直接读取成员，不解压也不执行。这些上限不把 ZIP 库峰值内存或原索引扫描成本限制在 1 MiB 内。交接包用于材料复查，不能替代原执行目录、Git 与租约数据库的联合备份；本地输出路径与传输方式由操作员另行决定。

HTTP 客户端可显式调用 `POST /api/projects/PROJECT_ID/tasks/TASK_ID/handoff`，JSON 正文为 `{"run_id":"RUN_ID","timeout":20}`，保留同源保护与 `X-Ergora-Request: 1`，不接受服务端源/输出路径等额外字段。成功返回 `application/zip` 与固定附件名 `ergora-handoff.zip`，`X-Ergora-Handoff-SHA256` 为本次响应字节的整包摘要。服务端在私有临时目录执行同一收集用例，在限额内读回并核验 SHA，清理临时目录后再返回响应；常规失败同样清理，不启动服务或修改原任务。客户端自行选择保存位置并避免覆盖需保留的本地文件。该入口缓冲最多 72 MiB 包字节且具额外内存开销，非流式下载；强制终止残留按运维方式处理。响应摘要用于比对本次下载，并非签名；独立预期 SHA 须经其他可信渠道获取。

## 网页证据、预算与交接

在正式任务中先点击“读取原运行”，再于闭合的原运行上选择“证据、预算与交接”。打开窗口不请求索引或材料；点击“读取证据索引”才集中核验原材料并显示原结果、完整性、外部协议确认与租约事实。预算与用量保留原来源与单位，未记录的模型调用、token 与成本显示未知，真实 0 保持为 0；冻结等待上限不能当作进程或成本上限，缺失上下文关系不会从当前配置补填。

原作业目录每页显示 20 条。“原作业回执与材料”复用原回执窗口，须在其中显式选择并读取文本。索引、完整合同与材料内容均以纯文本展示。重新读取失败时保留上次观察并标注失败；关闭后重开从空状态开始，不自动轮询、重试或预取正文。

“收集并下载交接包”无需先读索引。页面调用上述[离线交接包收集接口](#收集与离线核对交接包)，核对实际响应字节与摘要头后交浏览器保存；成功提示不证明文件已落盘，请检查浏览器下载记录与保存路径。页面显示整包 SHA、字节数与 `ergora run handoff verify` 命令，仍需独立核验来源、原结果与候选。服务端与浏览器均缓冲包字节，非流式下载。失败不会触发本次下载，旧下载信息仅代表先前操作。

关闭或替换窗口、编辑运行或切换任务/项目会阻止迟到索引回写页面或迟到包触发下载，但不会撤销服务端已发出的只读收集。窗口忙碌时禁止并行读取/下载。这些操作均不自动启动服务、Worker 或模型，也不发布 fence、释放租约、批准候选或改写原取消结果。

## 核对闭合运行的外部作业证据

对于统一入口创建并保存了原提交回执的任务，固定原运行读取完整历史、原作业请求、可信终态回执及已有 fence：

```bash
ergora run development external-status my-project TASK_ID --run-id RUN_ID --timeout 20
```

API：`GET /api/projects/PROJECT_ID/tasks/TASK_ID/external-status?run_id=RUN_ID&timeout=20`。原运行必须已闭合且仍为该 workflow ID 的最新运行，不支持 continued-as-new 或其他后续运行。使用已登记的完整 Linux/WSL2 运行时；预算 1–60 秒，父进程另加 5 秒，本地合同预检另计。

`original_outcome` 保留原工作流结果；失败、取消、终止或超时的 Temporal 运行无结果时为 null。`jobs` 列出原历史作业及请求/回执状态与摘要；`unresolved_jobs` 包含缺失请求、缺失或损坏回执、额外请求与孤立回执。错误根、冲突请求、错误 fence 或不完整历史均显式拒绝。仅支持已登记执行状态目录下的 `requests`/`receipts`/`artifacts`/`approvals`/`fences` 布局。

仅当完整历史对应的全部请求与可信终态回执匹配、无额外作业且已存在正确 fence 时，`external_confirmed` 才为 true。检查同时覆盖 requests 与 receipts 作业目录；无法绑定原历史的孤立回执不能确认。`FAILED`/`CANCELLED` 回执同样证明外部作业终止，但不证明开发成功。这是可信文件协议的当前快照，依赖执行器按原协议发布回执并遵守 fence，不替代操作系统进程检查。目录缺失不会把已知历史作业变成零作业通过。

查询不保存工具运行记录、不发布 fence 也不释放租约：`lease_released_by_operation: false`、`execution_success: null`。CLI 退出码 0 仅表示查询成功，须核查 `external_confirmed` 与未决项。未确认时保留原任务、运行目录与租约，先沿原 ID 补齐证据。

## 导出精确候选与恢复回执

本节仅适用于统一入口创建且已保存提交回执的任务。先用 `task status --run-id RUN_ID` 确认原运行已结束且 outcome 为 `REVIEW_READY`，审阅精确候选及可信检查/独立审查证据，再显式指定本地目标分支：

```bash
ergora run development export my-project TASK_ID --revision 1 --run-id RUN_ID --candidate-sha CANDIDATE_SHA --branch agent/TASK_ID --confirm --timeout 20
ergora run development export-status my-project TASK_ID
# 中断后先查 export-status，再以原 intent_sha256 与当前项目修订恢复：
ergora run development resume-export my-project TASK_ID --revision 1 --intent-sha256 EXPORT_SHA --confirm --timeout 20
```

一个任务只保存一个不可变导出目标。重复 export 仅返回原记录，不能更换 run、candidate 或 branch。`prepared` 表示尚无写前检查点，可显式 resume 继续；`unknown` 表示已保存原结果摘要，恢复仅核对原 run/outcome 及实际分支，不再重新 fetch 或创建。分支缺失返回 `unknown/branch_not_found`，避免复活人工删除的分支，应保留原记录并人工对账。已有分支指向其他提交、原结果变化或记录冲突均显式拒绝。

Git 只抓取对象，不写 `FETCH_HEAD`，不 checkout、merge 或 push。目标分支通过 Git 条件事务创建；已指向精确候选的现有分支可接受，其他分支与符号引用保持不变。确认分支后按原规则释放适用工单租约，并保存原格式 `tasks/TASK_ID/export.json` 及本工具回执。`exported` 表示导出事实已保存，`checked_out: false`、`merged: false`，后续审查与集成遵循项目策略。重复读取终态结果不会实时核查后续人工对分支的修改。

`export-status` 只读本地记录，不连接 Temporal 也不释放租约。意图、写前检查点与回执存于执行状态目录 `ergora/task-exports/TASK_ID.{intent,attempt,result}.json`，须与原创建、提交、任务、工作区及租约记录一同备份，仅备份控制数据库不足以恢复。准备阶段严格核对当前 revision/confirm 并无阻塞获取原任务锁；网络/Git 阶段释放控制库写锁。每阶段 1–60 秒预算，父进程另加 5 秒，预检另计。超时后先读记录，再依据原分支与检查点对账实际写入。Linux/WSL2 使用登记的完整运行时，不隐式接管旧入口导出。

API：`GET/POST .../tasks/TASK_ID/export`，POST 正文含 `revision`/`run_id`/`candidate_sha`/`branch`/`confirm`/`timeout`；同路径 `/resume` 的 POST 使用 `revision`/`intent_sha256`/`confirm`/`timeout`。写请求保留同源保护与 `X-Ergora-Request: 1`，`confirm` 必须为 true。变更 CLI 仅在 `exported` 时返回 0，HTTP 成功响应亦须核查状态。

继续阅读：[从原始证据撰写报告](../review/evidence-reports.md) · [将复盘带入后续任务](../improvement/workflow.md)。
