# 审阅设计材料并批准精确计划

[English](../../development/design-and-approval.md) · 简体中文 · [文档目录](../../README.zh-CN.md)

## 读取待批计划材料

本节仅适用于通过统一入口创建且已保存原提交回执的任务，使用与提交相同的运行环境。先用 `task status --run-id RUN_ID` 查询原状态，从 `AWAITING_PLAN_APPROVAL` 取得实际 plan SHA，再读取其材料：

```bash
ergora run development status my-project TASK_ID --run-id RUN_ID
ergora run development plan my-project TASK_ID --run-id RUN_ID --plan-sha256 PLAN_SHA --timeout 20
```

`plan` 核对原提交 run/spec/memo、当前待批阶段与所选 plan SHA，从原历史定位 plan 作业并核对请求信封和已接受回执。plan SHA 是整个回执的规范 JSON 摘要，不是 execution-plan 文件摘要。`materials` 按冻结 profile 返回完整 UTF-8 文本及各材料的 `name`/`sha256`/`bytes`；两个开发模板均提供 execution-plan、ownership-map 与 rollback-plan。响应同时保留原 run、请求、profile、回执与历史事件身份，便于审阅工作单元、范围、风险与回退措施。

每份材料上限为 256 KiB，总 JSON 响应上限为 1 MiB。缺材料、摘要不符、非 UTF-8、路径不安全或超限均会拒绝读取，而不会截断成貌似完整的计划。`--timeout` 为 1–60 秒，父进程另提供 5 秒启动/回收余量，本地预检另计。该操作不持有控制库写锁、不创建决策或所有者回执，也不发送信号。返回值是读取时刻的快照；批准前服务端仍会再次核对原运行当前状态。

API：`GET .../tasks/TASK_ID/plan?run_id=RUN_ID&plan_sha256=PLAN_SHA&timeout=20`。页面“审阅计划与批准”复用同一入口。网络失败或计划不再处于待批状态时，沿原 ID 重新查询状态，切勿创建替代任务。

## 在原检查点批准逐单元方法指导

对于当前带预算的原生运行，所有者可在初次计划批准时为已冻结的具名工作单元附带实施方法指导。使用将原单元 ID 映射到文本的 JSON 对象，例如 `{"parse":"在分配内存前先复用已有解析器。"}`。每段 UTF-8 文本最多 2,048 字节，完整规范映射最多 8,192 字节。方法指导沿用原目标、验收标准、检查、分配、权限、范围与预算；对这些字段的实质性修订走关联后续任务流程。

```bash
ergora run development plan my-project TASK_ID --run-id RUN_ID --plan-sha256 ORIGINAL_PLAN_SHA \
  --method-addendum methods.json
ergora run development approve my-project TASK_ID --decision-id owner-method --revision REVISION --run-id RUN_ID \
  --original-plan-sha256 ORIGINAL_PLAN_SHA --plan-sha256 APPROVAL_PLAN_SHA \
  --method-addendum methods.json --confirm
```

阅读完整原计划与方法预览，并将其返回的 `approval_plan_sha256` 用作 `APPROVAL_PLAN_SHA`。该复合摘要绑定原计划回执、完整规范补充映射（含精确单元文本）与原运行。预览为只读，且预览与批准均要求具备该检查点能力的 Worker。已待决或已消费的批准、取消或过期都会关闭方法检查点；原 Worker 在工作预留任何单元前依据原历史裁决竞争。

投递不确定时，使用同一决策 ID 并运行 `task approval` 或 `task resume-approve`；恢复会核对原信号（含精确方法内容）。工作流在派发前须校验所有者回执。工作单元只见自身获批方法文本，审查者可见完整获批补充文档、原计划与独立候选证据。全程须使用受支持的 Worker 与 Executor。状态会暴露方法批准工作的复合审批摘要（亦用于工作优先级调整）。证据索引与后续修订检查点均在校验原所有者回执后才报告已生效复合摘要；回执缺失或变更会使权限审计标记为不完整。

## 保存完整设计来源与原答复

**已发布开发候选：** 本节描述包含于已核验公开提交 `9f3e693498834f071cf20d0f25c18555554765f1` 中的源码 `2ae107b`。该来源存取切片的独立 CI 验证已闭合。下述 source 命令仍仅支持 Linux/WSL2，不新增原生 Windows source 支持；旧安装可能不含这些命令。本节仅为只读检查式存储，不是新增的默认设计/批准工作流。

使用 Linux/WSL2、项目原登记的原生解释器/运行时、匹配 SDK 及原创建/提交/状态文件。统一入口任务必须已可核验地提交，且真实待批计划的已接受原回执中包含有效 `design-packet` 产物。**此处未添加默认 seed 生成器**，普通模板创建本身不生成该产物。若缺少原 packet，应立即停止，切勿伪造产物、编辑旧回执或降级登记绕过准入。首次检查/锚点建立会核查实际原在线运行、历史与回执，调用方不能自行提供可信预检。

```bash
ergora run development design inspect my-project TASK_ID --run-id RUN_ID --plan-sha256 SEED_PLAN_SHA --timeout 20 > design-current.json
ergora project show my-project
```

`SEED_PLAN_SHA` 始终是原计划回执的规范 SHA，而非报告文件或后续 packet SHA。完整读取 `design.source_journal`：其 `source_chain_sha256` 是下一次的 `PARENT_SHA`，`current_packet` 是要复制到独立本地下一修订草稿的完整 packet。须保留所有未改字段及原任务/请求/profile/准入/manifest/seed-job/design-profile/声明所有者绑定与工作单元映射。发布要求 packet revision+1 且 `previous_packet_sha256` 等于当前 packet 规范 SHA。本指南不提供缩略 packet 模板，请使用完整 [packet schema](../../../src/ergora/data/schemas/task-design.json) 与 [来源提交 schema](../../../src/ergora/data/schemas/task-design-source.json)。

创建 `publish-round-1.json`，包含 `schema_version: 1`、**完整**下一 `packet` 对象以及为每个 `access: full` 来源提供完整描述符的 `bodies`。每个描述符含 `path`、`sha256`、`bytes`、`media_type`、`text`；SHA 与字节数按 `text` 的精确 UTF-8 字节计算，不裁剪、不规范化换行或 BOM。JSON 路径相对 artifacts 目录，格式为 `TASK_ID/design/RAW_BODY_SHA/body.SUFFIX`（纯文本 → `txt`、Markdown → `md`、HTML → `html`、JSON → `json`），服务端发布于执行状态的 `artifacts/` 下，拒绝任意宿主机路径。packet 中每个正文引用必须匹配其描述符；reference-only 来源无正文且不会被抓取。`report_ref` 指向完整 Markdown 报告，声明的 `html_ref` 指向完整 HTML 报告。须包含全部完整正文而非摘要或本地文件名；publish 最多允许 32 个 body 条目，并拒绝重复 source ID 或未引用正文。body-file 仅为封闭提交形态，不是原生信封、已存意图或记录器元数据。

```bash
ergora run development design publish my-project TASK_ID --run-id RUN_ID --plan-sha256 SEED_PLAN_SHA --operation-id design-round-1 --parent-record-sha256 PARENT_SHA --revision CURRENT_PROJECT_REVISION --body-file publish-round-1.json --timeout 20
```

下一次操作前重读检查结果与当前项目修订。对 `respond`，根据**当前** packet 的真实 ID 与精确答复填写完整外层结构（下方大写 SHA/ID/文本为占位符）：

```json
{"schema_version":1,"response":{"id":"RESPONSE_ID","question_ids":["QUESTION_ID"],"packet_content_sha256":"CURRENT_PACKET_SHA","choice_ids":[],"source_refs":[],"authored_by":"REPORTED_AUTHOR_ID","origin":"reported-human","supersedes_response_id":null},"body":{"media_type":"text/plain","text":"FULL_EXACT_ANSWER"}}
```

`origin` 仅允许 `agent` 或 `reported-human`，`authored_by` 为报告元数据；question/choice/source ID 须来自当前 packet。packet SHA 按不转义 Unicode（`ensure_ascii=False`）、排序键、`separators=(',', ':')`、`allow_nan=False` 且无尾换行的 UTF-8 JSON 计算，不是缩进文件字节 SHA，也不是修订推进后的旧 seed packet SHA。不要提交 owner-channel、recorder、actor、role、attestation 或 server-time 字段：可信人类渠道不可用，服务端仅记录本地进程身份。答复正文仅允许纯文本或 Markdown。将填写好的对象保存为 `answer-round-1.json`：

```bash
ergora run development design respond my-project TASK_ID --run-id RUN_ID --plan-sha256 SEED_PLAN_SHA --operation-id answer-round-1 --parent-record-sha256 CURRENT_PARENT_SHA --revision CURRENT_PROJECT_REVISION --body-file answer-round-1.json --timeout 20
ergora run development design operation my-project TASK_ID answer-round-1 --timeout 20
ergora run development design resume my-project TASK_ID answer-round-1 --revision CURRENT_PROJECT_REVISION --intent-sha256 ORIGINAL_INTENT_SHA --timeout 20
```

`resume` 仅用于检查已保存原操作后的显式恢复，成功写入无需再次 resume。保留 task/run/operation ID、原 intent SHA 与记录器身份。超时或回复丢失时，先检查再恢复同一 ID，切勿换 ID、修改提交内容或重发未知操作。resume 读取完整已保存的 intent/正文，不需要原始 body-file。挂起尾部会阻塞新 ID，直到精确恢复挂起操作；既有 schema1 批准与来源操作共享同一 ID 命名空间。缺失的受管正文只能通过显式恢复补齐，冲突字节或坏链会阻塞，GET 永不自动修复。

进入第二轮完整迭代时，再次 inspect、复制整个当前 packet、递增其修订号与前序 SHA、提供全部完整正文，再使用新 ID 与最新 parent 执行 publish/respond。每次提交递增 `material_revision`，respond 不递增 packet revision；packet、material 与 project revision 各自独立。旧 packet、报告与被取代的答复正文保持可读。建立锚点后，来源历史读取与恢复在本地执行并返回 `runtime_status: not_queried`，仍需原选定安装与文件，但不证明旧运行仍在等待；需要实时状态请单独查询 `task status`。

[存储 profile](../../../src/ergora/data/design-profiles/design-source-storage.json) 默认上限为：单产物/packet 262,144B、完整检查 1,048,576B、64 次操作（含待决）、32 次 packet 修订、intent 4,194,304B 及原始日志 16,777,216B。首次提交可选的 `storage_limits` 仅可收紧上述值；完整有效 profile 冻结后不得扩容或更改。实际完整 intent、历史与最终编码公开结果均须在容量内，默认值不保证必然装满 64 次操作或 32 次修订。完整已提交视图与结果不截断，也不将部分读取呈现为完整成功。意图发布前的校验/容量拒绝不新增来源意图；后续 I/O、fsync 或确认失败可能留下待决意图或可见但未确认持久化的结果，此时即便结果字节可见也应先检查原操作并以同一 ID/intent SHA 显式恢复，绝不删除、覆盖或换新 ID。冻结预算不足须另建合法的 seed 任务。CLI 读取 body-file 另有 16 MiB 上限。

这些记录不实现 Q/K 所有者裁决、封存/撤回、可信设计批准或执行：readiness 与能力标志保持 false，提供的知识不是所有者决策。既有 schema1 的 `task approve` 保持独立，**不消费**新讨论，也不将其传播到旧工作单元。来源发布与答复不授权执行、不修改冻结任务字段、不开启 schema3 效果，也不证明真实服务/人类/GPU 验收。

## 批准精确计划与恢复投递

先按上节完整阅读并审阅材料，再以当前项目修订、原 run ID 与精确 plan SHA 显式批准：

```bash
ergora run development approve my-project TASK_ID --decision-id owner-one --revision 1 --run-id RUN_ID --plan-sha256 PLAN_SHA --confirm --timeout 20
ergora run development approval my-project TASK_ID owner-one
# 中断后先读取 approval，再用原 intent_sha256 与当前项目修订恢复：
ergora run development resume-approve my-project TASK_ID owner-one --revision 1 --intent-sha256 APPROVAL_SHA --confirm --timeout 20
```

decision ID 是本次所有者决策的稳定标识。重复同一 ID 仅读取原记录，不会重发、更改计划或延长 24 小时有效期。计划更新、原决策过期或撤销后，须审阅当前计划并使用新 decision ID 显式作出新决策。项目绑定修改不会改变原角色快照。该本地入口使用当前 Linux 用户作为所有者身份，不提供团队身份认证。

`approval` 只读本地记录而不连接 Temporal。状态为 `not_recorded / prepared / unknown / requested`：`prepared` 尚无信号检查点，可显式恢复；`unknown` 已保存 attempt，恢复只能在原运行分页历史中核对精确请求/计划/回执，不会重发。未找到信号或原运行不可用时保持 unknown，应继续沿原 ID 对账。撤销或更改所有者回执会使原意图不可派发。

`requested` 仅表示 SDK 已确认信号或原历史存在对应事件；`approval_accepted: null` 与 `execution_success: null` 不代表批准被接受或六阶段成功。工作流仍按原授权规则检查所有者、有效期、撤销与精确计划，须用 `task status --run-id RUN_ID` 检查实际进度。CLI 变更仅在 requested 时返回 0；HTTP 成功响应同样必须检查状态字段。

审批操作记录存于执行状态目录 `ergora/task-approvals/TASK_ID/DECISION_ID.{intent,attempt,result}.json`，原所有者回执存于 `approvals/owner-UUID.json`，须与原任务、创建和提交记录一起保留。意图准备保留项目修订并无阻塞获取原任务锁；发送方在查询 Temporal 和发送信号时释放两把锁，在登记决策尝试和保存回执时分别获取任务锁。准备与网络阶段各有 1–60 秒预算，父进程各另加 5 秒，本地预检另计。超时后先读记录再决定是否恢复。

API：`GET/POST .../tasks/TASK_ID/approvals/DECISION_ID`，POST 正文含 `revision`/`run_id`/`plan_sha256`/`confirm`/`timeout`；同路径 `/resume` 的 POST 使用 `revision`/`intent_sha256`/`confirm`/`timeout`。`confirm` 必须为 true；写请求保留同源保护与 `X-Ergora-Request: 1`。旧参考入口创建/启动的任务继续由原 CLI 管理，本入口不接管旧运行。

继续阅读：[提交、观察与恢复开发任务](run-and-recover.md) · [读取原始证据与导出候选](evidence-and-export.md)。
