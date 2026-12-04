# 提交、观察与恢复开发任务

[English](../../development/run-and-recover.md) · 简体中文 · [文档目录](../../README.zh-CN.md)

## 查询正式任务运行状态

安装 `development` profile 或 `ergora[temporal]`，并准备所登记的参考运行时。通过 CLI 或 `GET /api/projects/ID/tasks/TASK_ID/status?run_id=RUN_ID&timeout=20` 只读查询原生运行事实：

```bash
ergora run development status my-project TASK_ID --timeout 20
# 后续查询固定上一次返回的原生 run_id：
ergora run development status my-project TASK_ID --run-id RUN_ID --timeout 20
```

该操作先校验本地任务的项目归属与 spec，再通过登记安装中的原 `DevelopmentTransport` 核对 Temporal 的原始启动输入。`runtime_status: queried` 返回原生 workflow/run ID、阶段及状态或结果；未提供 run ID 时先解析当前工作流并返回其确定 run ID，供后续查询固定。仅原生 `NOT_FOUND` 返回 `runtime_status: not_found`（不编造阶段）；连接、认证、超时与原始输入碰撞均报错，不得当作“未启动”。查询不提交、不批准、不取消、不释放工单租约，也不写入任务状态。

`terminal: true` 仅表示 Temporal 运行已闭合；结果仍可能是 `CANCEL_UNCONFIRMED`，或阶段为 `NEEDS_RECONCILIATION`，两者均须沿原 ID 对账。该入口使用登记参考环境的连接规则（当前为本机 `127.0.0.1:7233/default`）；项目 scheduler 绑定的地址/队列仅用于资料研究调度。1–60 秒超时约束网络查询，子进程另留 5 秒启动/回收余量，本地合同预检与安装身份检查另计。SDK 缺失会显式报错，不会自动安装或从本地 `COMPILED` / 服务 `RUNNING` 状态推断运行态。完整六阶段执行仍使用 Linux/WSL2。

## 提高待派发工作单元的优先级

计划批准后的实现期间，监督者可为原任务中某个待派发工作单元设置优先派发。任务必须已有记录的 `task start` 提交回执。先查询原运行，获取 `status.work_priority.pending_work_unit_ids`、`plan_sha256` 与项目修订。该能力需要当前 Linux/WSL2 带预算准备工作流及报告 `work_priority.available` 的 Worker。为本次请求选择唯一的决策 ID。

在正式任务页面选择“读取原运行”，再选“提高待派发工作单元的优先级”；从返回的待派发列表中选择单元、输入并核对决策 ID，审阅原运行、已批准计划摘要与项目修订后确认。结果不确定时，在同一任务上使用“按原 ID 读取优先决定”；运行闭合后也可打开该读取器并输入通过 CLI 或 API 记录的决策 ID。

```bash
ergora run development status my-project TASK_ID --run-id RUN_ID
ergora run development prioritize-work my-project TASK_ID UNIT_ID --revision REVISION \
  --run-id RUN_ID --plan-sha256 PLAN_SHA --decision-id DECISION_ID --confirm
ergora run development work-priority my-project TASK_ID DECISION_ID --run-id RUN_ID
```

同源 API 使用 `POST /api/projects/ID/tasks/TASK_ID/work-priority/DECISION_ID`，携带 `X-Ergora-Request: 1` 及包含 `revision`、`run_id`、`plan_sha256`、`work_unit_id`、`confirm: true` 与可选 `timeout` 的 JSON 正文。只读查询接口为 `GET /api/projects/ID/tasks/TASK_ID/work-priority/DECISION_ID?run_id=RUN_ID&timeout=20`。

`applied` 表示工作流已记录偏好：当其原前置单元全部成功且原并发上限允许派发时，该单元优先派发；等待期间其他就绪单元仍可启动。后续决策可替换优先偏好。每个工作单元保留原输入、所有者与作业 ID，沿用同一计划批准、预算截止、集成、验证与审查流程。

任务会在发送单次 Temporal Update 前将精确尝试记录保存在提交记录旁。回复丢失时，使用只读控制台入口、API 或 `task work-priority` 传入原运行与决策 ID 查询；重复提交已保存决策仅返回其结果，不可查时保持 `unknown`。发送前遇拒绝或 Worker 不可用则不留尝试记录。与派发、取消或截止竞态的 Update 可能返回已记录拒绝。全执行与恢复期间该队列须始终使用支持此 Update 的 Worker。

## 预览需求修订并准备后续任务

为同一登记项目、仓库与原生工单准备一个新任务 ID 及修订后的组合任务定义（`schema_version: 1`，包含修订要求与新预算策略），先对照精确的原带预算运行执行预览比较：

```bash
ergora run development preview-amendment my-project ORIGINAL_TASK --run-id ORIGINAL_RUN \
  --revision REVISION --definition revised.json --change '说明本次修订内容' > amendment.json
```

只读预览展示变更后的需求、工作单元成员、指令、范围、分配与依赖，以及原作业和原计划的观察状态。在运行中尚未出现在可见历史里的单元标记为 `not_observed`。检查点未确认时返回 `status: blocked` 且 `successor_definition` 为 null：请先核对原提交、按需请求取消并通过现有命令完成闭合对账。后续任务需要已停作业证据以及原入口账本中的匹配释放记录；仅推进到 `confirmed` 的中断对账须先按原意图恢复。若存在活跃 SQLite WAL、回滚日志或变动中的账本，预览在读到稳定检查点前保持未确认。

预览返回 `status: ready` 后，保存完整 `successor_definition` 对象（如用 `jq` 提取）并运行常规 `prepare`：

```bash
jq -e '.successor_definition | select(. != null)' amendment.json > successor.json
ergora run development prepare my-project --revision REVISION --definition successor.json
```

常规 `prepare` 在授权后续任务前会校验精确的原闭合运行、匹配围栏、终态作业证据以及原入口账本中的持久释放记录，并重新计算与原定义的实质差异；仅换 ID 或预算不构成工作定义变更。修改拟议工作或项目修订后须重新预览。随后按常规 `task preview`、`create`、`start` 推进，并审阅批准后续任务自身的精确计划。`task creation` 记录其固定修订链接。后续任务拥有独立时钟、模型槽位与六阶段证据，早期工作仍可通过原身份读取；若期间其他任务占用了该工单，后续任务启动时仍按原规则处理。

## 分段读取原运行事件

对于统一入口创建且保存了原提交回执的任务，固定该回执的 run ID 读取事件元数据：

```bash
ergora run development events my-project TASK_ID --run-id RUN_ID --limit 20 --timeout 20
# 仅需继续翻页时，原样传入上次返回的 next_after：
ergora run development events my-project TASK_ID --run-id RUN_ID --limit 20 --after CURSOR --timeout 20
```

同源只读 API 为 `GET /api/projects/ID/tasks/TASK_ID/events?run_id=RUN_ID&limit=20&after=CURSOR&timeout=20`（首次调用省略 `after`）。该入口沿用上述 Linux/WSL2 参考运行时与原提交/spec/memo 校验，不跟随其他运行。仅返回事件 ID、类型、时间戳及适用的 activity/scheduled_event/signal 关联字段，不返回原始输入、prompt、结果或 payload（事件投影不解码 payload，仅原身份校验需解码启动 spec）。`read_only: true` 与 `execution_success: null` 表明这只是事实片段。原生运行不存在返回 `runtime_status: not_found`；连接、超时、归属或游标错误均显式失败，不自动重试或重发任务。

完成原身份校验后，每次调用读取一个 SDK 物理事件页并返回最多 `limit` 条（1–100，默认 20），不保证填满；整体请求还包含 describe 原运行及读取启动前缀，并非单次 RPC。Temporal 物理页大小为建议值且可能多于请求数，游标保留该页未读位置并在下次调用优先续读。`next_after` 是绑定原提交/运行的只读导航游标，既非授权也非完整历史证明，不能跨运行使用。显示 `limit` 可调整，SDK 页大小保留原游标值。总 JSON 响应上限 1 MiB，但不约束 SDK 物理页网络内存。`timeout` 为 1–60 秒墙钟预算，父进程另加 5 秒启动/回收余量，预检另计。

`has_more` 表示已知存在未读内容，`at_current_end` 仅表示读到当前可见末尾。运行中的任务即使暂无新事件仍保留 `next_after` 供后续显式读取；仅终态运行读至末尾才返回 null。事件片段不证明六阶段完成、候选验收或外部进程已停，须通过原状态/结果与外部对账核实。

在正式任务页面先选“读取原运行”，再选“读取原运行事件”。打开读取首批，每次点击再读最多 20 条，无自动轮询或重试。页面展示累计读取数与最近 200 条，超过 256 个 Unicode 字符的关联字段以省略号截断（完整元数据通过 CLI/API 读取）。运行中到达当前末尾仍可手动点击“读取新增事件”，终态读完后按钮禁用。读取失败保留本会话已读片段与原位置，须显式点击重试。关闭重开从首批开始；切换项目、任务或运行会使旧响应失效。展示内容仅属当前会话观察，非持久证据或完整历史证明。

## 读取原作业回执与文本证据

从上述原事件中选择 Activity 类型为 `dev_submit` 的 `ACTIVITY_TASK_SCHEDULED` 事件 ID（不是 activity ID 或完成事件 ID），先读取作业目录（下方 42 仅作示例，请替换为实际 ID）：

```bash
ergora run development job my-project TASK_ID --run-id RUN_ID --event-id 42 --timeout 20
# 从返回的 receipt.artifacts 中选择名称并保留本次 receipt_sha256；切勿传入本地路径
ergora run development job my-project TASK_ID --run-id RUN_ID --event-id 42 --artifact model-log --receipt-sha256 RECEIPT_SHA --offset 0 --limit 8192 --timeout 20
```

API 为 `GET /api/projects/ID/tasks/TASK_ID/jobs/42?run_id=RUN_ID&timeout=20`；读取文本窗口时附带 `artifact=model-log&receipt_sha256=RECEIPT_SHA&offset=0&limit=8192`。沿返回的 `artifact.next_offset` 手动续读，null 表示末尾。offset/limit 按 Unicode 字符计数（非 UTF-8 字节），默认 8,192 字符、上限 16,384，保留原全文 SHA、字节数与字符数。回执或产物字节发生变化时显式失败，避免将不同版本片段拼成同一日志。产物名称仅匹配所选原作业回执中的条目，不解析用户路径。

读取仍固定统一任务的原提交/run/spec/memo，核对至所选调度事件的连续历史前缀，仅解码该事件的原上下文，再核验可信目录中发布的原请求信封与回执。支持事件 ID 1–10000，更晚事件显式拒绝且不证明无作业。运行中与闭合原运行均可读；`runtime_status: not_found` 表示原历史当前未知，`receipt_status: missing` 表示尚无可验证已发布回执，无回执不提供日志，也不把请求目录存在当作执行完成。

`receipt_status: published` 仅表示当前发布的回执通过本地可信文件适配器校验，`workflow_receipt_accepted: null` 与 `execution_success: null` 保留不确定性。即便回执状态为 `SUCCEEDED`，仍须通过原运行状态/结果、候选检查与外部对账核实实际验收、开发结果与清理事实。此功能不修改原意图、回执、claim 或 Git 引用，不提交、重发或自动重试。

原生适配器每份产物上限 16 MiB，先核完整摘要再严格解码完整 UTF-8 文本并拒绝 NUL，然后返回窗口；缺失、损坏、非 UTF-8、含 NUL、超限或不安全路径均显式失败。每次回执校验都会重读其所有产物摘要，所选文本还需完整读取解码；窗口与 1 MiB JSON 响应上限不限制 SDK 物理页或总文件读取内存，且无隐藏缓存。`timeout` 为 1–60 秒，协程内网络操作受 20 秒 RPC 上限与请求预算约束，同步文件读取在 timeout+5 秒由父进程兜底回收。该入口复用现有 Linux/WSL2 参考运行时；基础 Web 本身不需要 Temporal SDK，但原生查询需要已登记的完整执行环境及其 SDK，环境不完整按工具诊断页配置，不会自动安装或启动服务。

在页面先读取原运行与事件，再于 Activity 为 `dev_submit` 的调度事件行点击“原作业证据”。对话框读取作业目录并展示原回执、候选与摘要，缺失或失败可手动重试。选中材料不立即发起文本请求，仅点击“读取所选材料第一段”读取 8,192 字符窗口，随后手动读取下一段。每次读取固定首次回执 SHA，页面只保留当前窗口与完整产物摘要。材料错误或原运行未知时保留已读窗口与原偏移以支持“重试原位置”；回执变化须关闭并重核目录，不可拼接旧窗口。切换材料清空窗口并归零，读至末尾停止；关闭重开不恢复文本且无后台轮询。编辑运行、切换任务/项目、替换弹窗或离开页面均使先前迟到响应失效。

## 提交正式任务与恢复未知结果

在 Linux/WSL2 上安装参考运行时所需依赖并初始化已登记配置；准入使用该运行时的 `.venv/bin/python`，控制面无需安装全部执行依赖。v1–v6 使用原安装级 doctor，v7 来源任务按[冻结选择](../projects/issues.md#从工单快照创建来源任务)核对实际依赖。实际提交仍会校验可信检查、策略与工单占用，所选服务与模型须就绪。此入口仅接受通过统一入口完整创建的任务并保留其原 spec 与角色快照。

```bash
# CREATION_SHA 取自 task creation 的 intent_sha256；revision 取自 project show。
ergora run development start my-project TASK_ID --revision 1 --creation-sha256 CREATION_SHA --timeout 20
ergora run development submission my-project TASK_ID
# 中断后先读取 submission，再用其原 intent_sha256 与当前项目修订显式恢复：
ergora run development resume-start my-project TASK_ID --revision 1 --intent-sha256 SUBMISSION_SHA --timeout 20
```

在正式任务页输入原任务 ID 即可查看提交记录与下一步。初始视图与 `task submission` 仅读取本地证据而不连接 Temporal，展示任务与工作流 ID、经提交回执核验的原 run ID，以及各已核验意图、尝试、回执与拒绝记录的规范 JSON SHA256 摘要（null 表示本地读取未见该记录）。

| 提交状态 | 下一步 |
| --- | --- |
| `not_recorded` | 审阅冻结任务。首次提交时使用当前项目修订与 `creation_sha256` 运行 `task start`。 |
| `prepared` | 使用原 `intent_sha256` 运行 `task resume-start`，继续首次派发的准入。 |
| `unknown` | 使用原 `intent_sha256` 运行 `task resume-start`，查询原工作流是否存在匹配输入与提交 memo。查询失败或返回 `not_found` 时保留原身份与尝试记录。 |
| `rejected` | 核对原拒绝摘要与冲突原因；返回的冲突 run ID 归属该冲突记录。 |
| `submitted` | 用保存的原 run ID 运行 `task status --run-id RUN_ID`。闭合后按[显式终态对账与工单租约释放](#显式终态对账与工单租约释放)核对清理。 |

变更命令仅在 `submitted` 时返回 CLI 成功。回执仅记录投递事实，执行与清理各有独立观察。

先保存不可变意图，再执行原准入与 claim；实际启动前保存 attempt，最后保存原生回执。`prepared` 可经显式 resume 复用同一租约继续准入；`unknown` 仅可按原 workflow ID 查询原输入并补齐回执，即便 `NOT_FOUND` 也不允许重发。写入检查点后、实际 RPC 前崩溃同样保持 `unknown` 并需人工对账。发现已有运行会拒绝而非接管，后续历史消失也不会自动重启。原始 start 在 Temporal memo 中写入本次提交意图摘要，`unknown` 恢复会核对该标记，缺失或不符均拒绝采用。提交竞态返回 `AlreadyStarted` 会持久拒绝而不接管其他入口的运行。原输入按规范 JSON 摘要精确比对（区分 true/1/1.0），不匹配、RPC 失败及合同/登记漂移均显式报错。切勿更换任务 ID 绕过 `unknown` 或擅自释放租约。已有回执上的重复操作继续返回原 run ID。

意图、派发检查点、回执及所有权拒绝记录存于执行状态目录 `ergora/task-submissions/TASK_ID.{intent,attempt,result,rejection}.json`，须与创建记录、任务目录及原运行状态一同保留。准备阶段保留当前项目修订并无阻塞获取原同 ID 锁，仅保存意图后释放控制库写锁；发送方在查询 Temporal 和启动工作流时释放任务锁，在登记尝试和保存已核实的运行标识时分别获取任务锁。1–60 秒超时分别适用于准备与网络阶段，父进程各另留 5 秒，预检另计。超时仅回收提交客户端，持久执行器拥有实际 Agent，因此客户端超时不证明停止。不完整环境会显式失败，不自动启动服务或修改执行权限。

API：`POST .../tasks/TASK_ID/start`（正文 `revision`/`creation_sha256`/`timeout`）、`GET .../tasks/TASK_ID/submission`、`POST .../tasks/TASK_ID/resume-start`（正文 `revision`/`intent_sha256`/`timeout`），写请求保留同源保护与 `X-Ergora-Request: 1`。同任务并发准备或创建/恢复遇活跃锁时及时返回 busy；并发读可返回 `prepared`/`unknown` 快照而不等待另一请求完成。操作结束后先读 submission 与当前项目修订再决定是否显式恢复；重复 start 不会隐式重试未派发准入，`unknown` 不重发。其他项目不会因本次网络等待被阻塞控制库写锁。HTTP 成功响应仍须核查状态，`unknown`/`rejected` 不是提交成功。

## 固定验证证据与恢复

对于声明了[固定 CPU 文本检查](../projects/registration.md#固定-cpu-文本检查)的项目，原 verify 作业运行冻结脚本并在 `check-results` 中发布完整观察与对比结果。轮询与审查各自对照原准入、创建、候选与进程记录独立读取该产物。检查通过仅证明已声明用例与材料义务，审查者仍可提出修改请求。

每项检查的墙钟额度取声明上限、原验证阶段截止与原任务工作预算三者的最小值。作业所有者在构造执行器前冻结阶段截止；环境搭建、物化、Git 读取、解析与发布均消耗该额度。原生监控在启动前即刻及执行期间核对同一截止（含小数剩余时间），恢复保留已存截止。取消或到达截止会阻止下一次准入，现有预算所有者与受监督进程树保留清理责任；仅进程终止本身不证明整树清理完成。

缺少已确认终态的原进程请求/启动记录保持 `unknown`，即使外层所有者确认已回收其子进程亦然。原作业保留占用，不能重跑脚本补齐缺失证据。无关未完成进程发布不阻塞本作业恢复。当收集从未尝试过时，恢复可收集完整已存待决证据；不确定的收集保持 `unknown`。请将原进程记录、输出/源码/输入字节、范围与基线证据及完整检查产物连同任务既有预算与创建记录一起保留，切勿替换缺失输出、续期时钟或更换 ID 以换取通过结果。

## 对已导出候选运行已登记的固定检查

在 Linux/WSL2 上全程使用已登记参考运行时与同一控制目录。读取 `task export-status PROJECT SOURCE_TASK_ID` 获取已保存的 `exported` 回执、源 run ID、完整 SHA-1 候选与导出意图摘要；以同一候选为 head 准备本地审查包并保留 `packet_sha256`；从 `project registration PROJECT` 获取当前 `revision` 与 `verification.snapshot_sha256`。见[导出精确候选](evidence-and-export.md#导出精确候选与恢复回执) · [准备本地审查包](../review/materials.md)。

冻结完整审查 manifest 并保留其 `digest`。选择直接位于固定 `ergora-correctness-review@1.0.4` 子工作流下的只读审查者叶（内置 `engineering-review` preset 在 `ergora-delivery-review@1.2.9` 中提供 `root/correctness/review`）；该叶须直接接收根任务并对审查包路径具备读权限。见[保存和分享完整组合](../definitions/workflows/compose.md#保存和分享完整组合)。

将以下字段保存为 `candidate-check.json`，替换占位符为原值及审查包和 manifest 的绝对目录路径；设置整数额度满足 `1 <= cleanup_seconds < wall_seconds <= 3600`（清理预留包含在总墙钟内）：

```json
{
  "task_id": "SOURCE_TASK_ID",
  "run_id": "SOURCE_RUN_ID",
  "candidate_sha": "CANDIDATE_SHA",
  "export_intent_sha256": "EXPORT_INTENT_SHA256",
  "verification_sha256": "VERIFICATION_SHA256",
  "packet": "/absolute/path/to/review-packet",
  "packet_sha256": "PACKET_SHA256",
  "manifest": "/absolute/path/to/review-manifest",
  "manifest_digest": "MANIFEST_DIGEST",
  "instance": "root/correctness/review",
  "wall_seconds": 300,
  "cleanup_seconds": 20
}
```

审阅精确请求字节、计算该文件哈希，并以一个稳定操作 ID 显式确认：

```bash
REQUEST_SHA256=$(sha256sum ./candidate-check.json | cut -d ' ' -f 1)
ergora run development candidate-check PROJECT OPERATION_ID --request ./candidate-check.json \
  --request-sha256 "$REQUEST_SHA256" --revision CURRENT_REVISION --confirm
ergora run development candidate-check-status PROJECT OPERATION_ID
```

已登记执行器监听器可消费已保存请求；直接执行使用同一执行器锁。单请求模式可将 `JOB_ID` 设为返回的 `job_id`，将 `EXECUTION_STATE` 设为 `project show PROJECT` 中的 `registration.definition.execution.state_directory`，就地使用保存的信封：

```bash
ergora ops reference executor --project PROJECT \
  --request "$EXECUTION_STATE/requests/fixed-candidate-check/${JOB_ID%-*}/$JOB_ID.json"
```

回复丢失后，用同一操作 ID 运行 `candidate-check-status` 读取原作业，传入返回的 SHA256 固定后续读取或请求停止：

```bash
ergora run development candidate-check-status PROJECT OPERATION_ID --job-sha256 JOB_SHA256
ergora run development candidate-check-stop PROJECT OPERATION_ID --job-sha256 JOB_SHA256 --confirm
```

停止仅围栏该检查作业，`stop_requested` 记录该围栏。最终检查器启动与成功终态发布共用同一作用域准入门禁。若原时钟在工作前不可用，持久的 `body_started: false` 观察支持直接终结该原拒绝，无需重派检查器或宣称子进程清理。若原检查器终态缺失，即便 `outer_cleanup_confirmed: true`，作业仍可保持 `unknown`。以完全相同授权重复既有操作 ID 仅读取原记录（包括已存许可无可见请求时的 `request_not_observed`），原尝试与时钟仍生效。

已核验终态回执提供 `receipt_sha256`；存在时，`fixed_results_sha256` 标识该候选已登记固定检查的观察与对比报告。该独立作业仅覆盖固定检查；源任务的正式验证、审查与候选发布保留其原有证据与权限。

## 请求取消与恢复未知投递

统一入口创建且已保存原提交回执的任务可固定原运行请求协作取消。与批准相同，使用当前项目修订、稳定请求 ID 与显式确认；原因非空且最多 1,000 字符：

```bash
ergora run development cancel my-project TASK_ID --request-id stop-one --revision 1 --run-id RUN_ID --reason 'Owner requested stop' --confirm --timeout 20
ergora run development cancellation my-project TASK_ID stop-one
# 中断后先读取 cancellation，再用其原 intent_sha256 恢复同一请求：
ergora run development resume-cancel my-project TASK_ID stop-one --revision 1 --intent-sha256 CANCELLATION_SHA --confirm --timeout 20
ergora run development status my-project TASK_ID --run-id RUN_ID --timeout 20
```

`cancellation` 仅检查本地记录而不连接 Temporal。`prepared` 尚无派发检查点，显式恢复可继续原取消；`unknown` 已有检查点但投递未确认，只能在原运行历史中核对包含本次操作 SHA 的完整信号，不能仅因原因匹配就认领其他请求，且不重发。重复同一 ID 保留原原因与 actor，不生成第二个请求；切勿换 ID 绕过不确定性，先核对原运行与外部作业事实。

`requested` 与 `cancel_requested: true` 仅表示信号已被确认或原历史存在对应事件。`already_closed` 表示检查时原运行已闭合，`cancel_requested: false` 与 `signal_delivery: not_sent` 明确表明未发新信号；重复读取返回已保存事实而非新实时查询。两种状态的 CLI 变更均返回 0，但仍须核对状态字段。`cancellation_confirmed: null` 与 `execution_success: null` 不证明执行已停止，须用 `task status --run-id` 检查原阶段与结果，并继续沿原围栏与外部作业对账 `CANCEL_UNCONFIRMED`/`NEEDS_RECONCILIATION`，不得删账本、强行终止或自动释放未确认租约。

意图/尝试/结果记录存于执行状态目录 `ergora/task-cancellations/TASK_ID/REQUEST_ID.*.json`，须与原任务、创建与提交记录一同保留。准备阶段在当前修订下无阻塞获取原任务锁，远程阶段释放控制库写锁；每阶段 1–60 秒预算，父进程各另加 5 秒，本地预检另计。Windows 使用已登记的完整 Linux/WSL2 运行时。该本地入口不是团队权限系统。

API：`GET/POST .../tasks/TASK_ID/cancellations/REQUEST_ID`，POST 正文含 `revision`/`run_id`/`reason`/`confirm`/`timeout`；同路径 `/resume` 的 POST 使用 `revision`/`intent_sha256`/`confirm`/`timeout`，严格确认必须为 true，写请求保留同源保护与 `X-Ergora-Request: 1`。旧入口任务仍由原 CLI 管理。

## 正常任务完成后的关闭

`REVIEW_READY` 表示原候选通过了工作流要求的验证与审查，但关闭工作流不会自动释放工单租约。若采用候选，按[导出精确候选](evidence-and-export.md#导出精确候选与恢复回执)显式导出并检查回执，该入口按原规则释放适用租约。若暂不导出或只需结束本任务，先核查证据再显式对账：

```bash
ergora run development external-status my-project TASK_ID --run-id RUN_ID --timeout 20
ergora run development reconcile my-project TASK_ID --revision CURRENT_REVISION --run-id RUN_ID --confirm --timeout 20
ergora run development reconciliation my-project TASK_ID
```

先确认原运行闭合、原作业与可信终态回执/产物完整且无额外或未决作业。缺少正确围栏时，初次只读检查的 `external_confirmed` 仍可能为 false，且它既不发布围栏也不释放租约。仅显式 reconcile 建立原执行围栏、重核事实并释放精确 claim；缺证据保持 unknown。外部进程停止与否仍须通过实际执行器核实，可信文件回执不能替代操作系统检查。

对账保留正常 `REVIEW_READY` 与精确候选，不合并或删除分支，之后仍可显式导出同一候选。仅 `reconciled` 表示租约释放及回执已保存，中断按下方原意图恢复。下载交接包、关闭浏览器/HTTP 或停止服务均不释放租约；停止共享栈前须逐一核对各项目的在途任务与外部作业，再按[显式服务管理](../operations/services.md)退出并备份持久目录。

## 显式终态对账与工单租约释放

原运行闭合后，使用当前项目修订与固定原运行显式授权围栏与外部清理核对：

```bash
ergora run development reconcile my-project TASK_ID --revision 1 --run-id RUN_ID --confirm --timeout 20
ergora run development reconciliation my-project TASK_ID
# 中断或补齐原可信回执后，用上条返回的原 intent_sha256 恢复：
ergora run development resume-reconcile my-project TASK_ID --revision 1 --intent-sha256 RECONCILIATION_SHA --confirm --timeout 20
```

仅对本控制目录统一入口创建、保留原提交回执且维持原 `local-cli` 工单归属的任务负责。对账前后均校验原运行仍为当前运行、完整原历史与已登记适配器目录；额外请求或孤立回执会阻塞接管该范围。发布原不可变围栏后，逐一确认全部历史作业的原请求、可信终态回执与哈希产物；缺失或损坏证据保持 unknown 并保留租约。可信执行器仍须遵守围栏与独立 walltime，文件协议证据不能替代系统进程扫描。所有协调者必须保持任务 ID 不可复用，不得在协议外为同一任务启动新运行。

`reconciliation` 只读本地记录，不远端查询、不发围栏也不释放租约。`prepared` 尚无写前检查点；`unknown` 已存原结果/历史身份但缺完整清理证据；`confirmed` 已存清理证据但尚未保存释放回执；仅 `reconciled` 表示已为精确原 claim 释放租约并保存回执。恢复会重验原事实并以同一围栏/证据摘要幂等推进。重复 reconcile 返回已存状态，仅显式 `resume-reconcile` 继续未完成操作。已完成回执为历史事实，实时外部状态请用 `external-status`。

`original_outcome` 保留真实原结果：即使原结果是 `CANCEL_UNCONFIRMED`，确认清理也不会将其改为 `BLOCKED` 或开发成功；`execution_success: null` 不对候选验收作任何宣称。适用原生释放时保留原结果摘要，其他闭合清理使用独立清理证据摘要，切勿手工编辑所有者/账本或删证据绕过冲突。变更 CLI 仅在 `reconciled` 时返回 0，HTTP 成功亦须核查状态。

API：`GET .../tasks/TASK_ID/reconciliation`、`POST .../tasks/TASK_ID/reconcile`（`revision`/`run_id`/`confirm`/`timeout`）、`POST .../tasks/TASK_ID/resume-reconcile`（`revision`/`intent_sha256`/`confirm`/`timeout`），`confirm` 须严格为 true，写请求保留同源保护与 `X-Ergora-Request: 1`。Linux/WSL2 使用已登记完整运行时；每阶段 1–60 秒，父进程另加 5 秒，本地预检另计。原任务锁保护围栏检查点、清理证据及租约释放。Temporal 读取和适配器轮询在锁外进行。

请将执行状态中的 `ergora/task-reconciliations/TASK_ID.{intent,attempt,evidence,result}.json` 连同原任务/创建/提交、requests/receipts/artifacts/fence 及 `ingress/leases.sqlite3` 一同备份。缺失证据或数据库时保持未知状态，不得通过新建账本重建所有权。

继续阅读：[审阅设计材料并批准精确计划](design-and-approval.md) · [读取原始证据与导出候选](evidence-and-export.md)。
