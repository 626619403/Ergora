# 创建正式开发任务

[English](../../development/tasks.md) · 简体中文 · [文档目录](../../README.zh-CN.md)

## 选择任务入口

|目标|入口与结果|
|---|---|
|核对拟提交任务的输入与所选执行路线|运行[任务预览](#预览与创建正式任务)，查看摘要与静态准入结果后停止。使用已登记项目，无需运行服务。|
|对已提供材料做一次独立诊断|[准备单叶输入并以受支持只读模式调用](../definitions/workflows/leaf-calls.md#调用准备好的叶)。直接提供输入与前置证据，结果为叶回复及保存的调用记录。|
|交付小型可审查代码变更|若已登记的 `repository-governance` 模板与项目角色覆盖该变更，使用[单范围工作单元](#预览与创建正式任务)，审阅精确计划后沿[原六阶段任务](#正式任务的操作顺序与恢复)核查验证与独立审查证据。|

确有组合需求时，选择[已保存的组合](../definitions/workflows/compose.md#在正式任务页面选择组合)。将准备、工作与审查图精简到任务必需的角色与依赖，并检查所选路由的准入。所有正式交付均沿用已登记的可信检查与原批准、审查门禁。

## 当前设计流程的可用范围

首次统一登记（`schema_version: 1`）可保存可选的 `design_policy` 及其有效摘要，但报告 `execution_supported: false` 与 `human_channel_unavailable`；含 `design_policy` 项目的任务创建与受管原生执行均以 `design_policy_execution_unsupported` 拒绝。已有登记不能经该入口追加、替换或移除 `design_policy`，详见[设计策略登记限制](../projects/registration.md#设计策略登记的当前限制)。这些记录仅提供策略存储，不提供可执行设计批准。设计来源日志存储及可信所有者/材料/门禁处理仍在[当前计划](../PLAN.md)中推进，计划与调研不构成已交付支持。不含 `design_policy` 的登记保留原有任务合同。

逐 Agent 显式思考强度字段可请求所选后端/模型支持的等级；统一的 fixed/preset/planner/automatic 选择及其配置冻结合同仍是后续工作。请求等级不证明原生实际使用等级，也不授权切换模型、隐式降档或扩大预算。

## 正式任务的操作顺序与恢复

首次使用请先按[内置开发模板旅程](templates.md)与[项目登记](../projects/registration.md)备好真实 Git 基线、可信检查与已认证角色，再按以下顺序操作。正式开发要求已登记的完整 Linux/WSL2 执行器；页面中的工作流草稿尚未成为已创建的正式任务。

```text
project register → 选择角色/核对修订 → services start 启动所选栈
→ task preview → 审阅摘要 → task create → task start
→ inventory/plan → status 固定原运行 → 审阅实际计划 → approve 精确计划
→ work/integrate/verify/review → 原 outcome
→ REVIEW_READY：审阅精确候选/检查/审查 → export 本地分支并核对租约回执 → 独立复验/人工合入
   暂缓导出：external-status → 显式 reconcile（保留原结果与候选）
→ 阻塞或取消：确认原运行已闭合 → external-status → 显式 reconcile → 按原 intent 恢复
```

正式任务页面同样支持[选择已保存的完整组合](../definitions/workflows/compose.md#在正式任务页面选择组合)：可仅替换审查，或选择执行与审查子流并为每个工作单元指派专长实例及逐叶后端。先读取匹配原预览摘要的完整包，再预览并显式创建。用户显式选择可写信任与跨后端策略，失败时显示原所有者错误。

请保留任务 ID、创建/提交意图 SHA 与原 workflow/run ID。所有写命令均使用当前项目修订；批准另需稳定决策 ID 与精确计划 SHA，取消另需稳定请求 ID。HTTP 200、CLI 0 或 `requested` 仅是对应操作的回执，六阶段是否通过取决于原结果与候选证据。关闭页面或退出 CLI 后，使用相同 `--home` 与已登记执行目录继续查询，切勿复用任务 ID 绕过旧记录。

|中断位置|先读取|允许的下一步|
|---|---|---|
|任务合同发布|`task creation PROJECT TASK`|以原 intent SHA 运行 `resume-create`；先核对冲突文件|
|提交结果不明|`task submission PROJECT TASK`|`resume-start` 核对原 spec/memo/run；`unknown` 仅允许查询，不得重发|
|批准或取消投递不明|`task approval PROJECT TASK DECISION` / `task cancellation PROJECT TASK REQUEST`|`resume-approve`/`resume-cancel` 核对原操作 SHA 与历史；无匹配信号保持 `unknown`|
|已闭合但外部未确认|`task status --run-id` 与 `task external-status --run-id`|保留原结果/请求/回执/产物/围栏；显式 `reconcile`，未完成则 `resume-reconcile`|
|候选导出中断|`task export-status PROJECT TASK`|`resume-export` 核对原结果与实际分支引用；`unknown` 不重新 fetch 或复活已删分支|

联合备份须同时保留控制 `ERGORA_HOME`、已登记 CONFIG/STATE、业务 Git 仓库、Temporal 持久数据及实际工具认证；仅备份控制 SQLite 不含原任务/历史/候选/租约。执行 STATE 中的 `tasks/`、`ergora/task-*`、requests/receipts/artifacts/approvals/fences、workspaces、进程记录与账本均为恢复证据。先停止相关写者并检查在途外部作业，再按[升级与持久数据备份](../install/upgrades.md#升级与持久数据)操作；完整同平台原路径离线操作与启动前核对见[联合备份与恢复](../operations/backup-recovery.md)。

## 正式任务页面

选择通过统一入口登记的项目后，从左侧栏“正式任务”或项目总览“查看正式任务”进入。列表使用有界游标分页，无匹配页仍可能有下一页；不可读记录与无效合同分别展示。任务详情展示任务自身的冻结输入、角色快照、工作单元与本地提交回执，不会从当前项目绑定回填历史，也不把合同存在或 `submitted` 视为执行成功。

“原生运行”默认采用已保存选择或提交回执中的原 run ID，仅在点击“读取原运行”后才连接已登记 Temporal。结果保留 `REVIEW_READY`、`BLOCKED`、`CANCEL_UNCONFIRMED`、`NEEDS_RECONCILIATION` 等原事实；`not_found` 与查询失败分别展示。切换任务/项目、修改 run ID 或离开页面后，旧响应不会覆盖当前选择。在同一浏览器标签页刷新或返回控制台会保留项目、页面、任务与运行选择，但执行状态会重新查询；关闭标签页后的保留取决于浏览器自身会话恢复机制。

点击“预览与创建”，选择项目已登记的开发模板并载入模板输入或兼容草稿。输入新任务 ID、工单号或本地标识，编辑完整输入 JSON；可指定起始提交，留空使用登记基线。服务端预览展示修订、冻结角色、完整文件与摘要；修改任意字段或来源会立即使旧确认失效。审阅后点击“确认创建冻结合同”，仅发布合同而不自动提交运行。训练优化沿用独立入口。

对于带预算的原生六阶段任务，即使工作预算过期或原任务已创建，已准备的预览仍可能保持有效。控制台在提供首次创建前会对照双摘要核验原准备回执并读取原创建状态；CLI `task preview` 在标准错误输出该检查结果并保留其静态 JSON 与退出码。当原创建处于待决、已发布或不确定状态时，在控制台或通过 `task creation PROJECT TASK` 按原任务 ID 打开创建记录；当原准备预算阻塞发布时，在控制台或通过 `task preparation PROJECT TASK` 检查准备记录。已登记创建所有者在显式发布时会再次核验预算。

发送创建请求前，浏览器会将原任务 ID 存为本项目的任务选择。若响应失败或丢失，表单锁定，请先使用“按原 ID 读取创建记录”（也可随时在页顶按 ID 查询）。重载后若合同未完全发布，详情错误中仍保留原 ID 与查询入口。`pending` 展示原意图摘要与冻结修订，显式确认恢复将按原内容发布，后续项目绑定变更不替换旧角色；`published` 表示冻结合同已发布；`not_recorded` 不接管旧任务；`conflict` 保留冲突文件且不提供覆盖按钮。页面不自动重发创建、换 ID 或启动执行。

任务详情的“检查提交与恢复”会重读创建与本地提交记录。发布完成且无提交记录时，审阅冻结合同、角色、当前修订与摘要后可点击“确认提交此冻结任务”。`prepared` 或 `unknown` 仅提供原意图的显式恢复，由后端判断是继续未派发提交还是查询已不确定的派发；`not_found` 仍为未知，页面不重发启动；归属 `rejected` 无覆盖入口。响应失败先重读原记录，切勿更换 ID。`submitted` 会保存原运行选择，点击“查看原任务与运行”再单独读取状态；提交回执不代表六阶段完成。

原运行查询返回 `AWAITING_PLAN_APPROVAL` 时，点击“审阅计划与批准”读取完整 execution-plan、ownership-map、rollback-plan 及精确回执身份；材料读取失败则无批准入口。审阅后填写稳定“决策 ID（用于恢复）”（如 `owner-one`）并先点击“读取批准记录”，仅该 ID 无记录时提供“确认批准此计划”。确认绑定本次材料的 run/plan SHA，服务端再次校验当前状态。请保管该 ID，切勿用新 ID 绕过未知投递。

任务详情另提供“按原 ID 检查批准记录”，不要求任务仍处于待批状态。若浏览器决策选择缺失，点击“查找此运行的原批准记录”打开已存决策，或手动输入已知原 ID；查找仅读取该提交运行的本地回执，不连 Temporal 也不发送信号。`prepared` 允许显式恢复原意图，`unknown` 允许显式对账原信号，`requested` 展示已保存投递事实。已有决策须与当前计划材料分开审阅。回复丢失后重读原记录，实际采用与进度通过“读取原运行”核查。

原运行仍在运行期间，可点击“请求取消此运行”、输入稳定“取消请求 ID（用于恢复）”并先“读取取消记录”；仅该 ID 无记录时提供原因输入与“确认请求取消此运行”。服务端固定原运行并再次核对状态。任务详情另提供“按原 ID 检查取消记录”：`prepared` 显式恢复原取消意图，`unknown` 仅对账原信号，`requested`/`already_closed` 不再重发。当前编辑不可覆盖原原因或意图；`already_closed` 表示发送前原运行已闭合且未发新信号。

保留原取消请求 ID；回复丢失先读原记录，浏览器选择清空后可手动输入原 ID 恢复查询。取消是协作请求，`requested` 不确认停止。返回原任务再次点击“读取原运行”检查阶段与终态，并单独对账外部作业清理与租约释放。

原运行闭合后，点击“外部证据与对账”只读查看作业、请求/回执/产物校验结果、围栏与原结果；读取不改执行围栏或租约。即便部分作业已终态，仍须检查 `external_confirmed`；工作流闭合或取消投递均不证明清理完成。

在同一工作区读取原对账记录。仅当本轮外部证据读取成功且记录为 `not_recorded` 时才提供“确认外部对账并释放原租约”，操作会重验原运行、建立或复用同一围栏并在全部外部作业确认后释放原 claim。任务详情另提供“检查原对账记录与恢复”（仅读本地持久记录）：`prepared`/`unknown`/`confirmed` 允许“确认恢复原对账意图”，绑定原 intent SHA 而不替换为当前编辑的运行；`confirmed` 尚未保存释放回执，仅 `reconciled` 表示原租约释放与回执已保存且不再提供写操作。

回复丢失后重载或重选原任务读取原对账记录，无需新建对账 ID。实时外部证据与历史对账回执分开读取。原 `CANCEL_UNCONFIRMED` 结果保留，清理完成不代表开发成功。外部证据读取失败会阻止新对账，但已存原意图仍可单独查看并显式恢复。

原运行以 `REVIEW_READY` 闭合后，点击“导出精确候选”。页面固定本次原运行与完整候选 SHA 并先读取原导出记录，仅 `not_recorded` 提供本地目标分支输入与“确认导出此候选至本地分支”。服务端 Git 与原结果校验决定分支是否有效及候选能否导出，页面不覆盖已有分支，也不 checkout、merge 或 push。

任务详情另提供“检查原导出记录与恢复”（仅读本地记录，不连 Temporal 或查询当前 Git 引用）：`prepared` 允许“确认恢复原导出意图”并可能首次创建目标分支；`unknown` 允许“确认核对原导出分支”且仅核对原分支，`branch_not_found` 保持未知而不重建；恢复绑定原 intent SHA，仓库/运行/候选/分支均不可变；`exported` 仅展示历史回执与原租约释放事实，不证明当前引用未变、开发成功或已合并。回复丢失后重选原任务读取同一记录，切勿重发导出；采用前维护者仍须复验实际分支与证据。

未通过统一入口登记的项目会展示登记指引；服务不可用时本地合同仍可查看。关闭对话框或页面不会撤销已发操作，也不取消外部任务；终态不等于外部作业清理已确认。浏览器仅保存选择项，创建与执行事实每次从服务端读取。

## 读取正式任务合同

先完成[统一项目登记](../projects/registration.md)，即可从主入口直接读取执行目录中已有的开发任务：

```bash
ergora run development list my-project --limit 50
ergora run development show my-project TASK_ID
```

同源 API 为 `GET /api/projects/ID/tasks?limit=50&after=CURSOR` 与 `GET /api/projects/ID/tasks/TASK_ID`。每页默认校验 50 个候选目录项（可设 1–100）；原样传入返回的不透明 ASCII 游标 `next_after` 续读直至 null（游标既非任务 ID 也非文件路径）。每页先流式枚举所有目录名再取窗口，枚举时间随任务数增长，`inspected_entries` 仅计本页校验数。其他项目或损坏目录可能导致空页，仍应沿游标前进。`items` 仅含匹配项目/Git 根/tracker 且通过合同结构与摘要校验的任务；归属确认但合同损坏的条目进入 `errors`，无法确定归属的条目计入 `unreadable_count`。

详情返回原 spec、冻结项目、可选 `agent_bindings` 及各文件 SHA256。`project_revision` 为当前控制项目修订，冻结绑定中的 `project_revision` 属于创建或首次执行快照。`runtime_status: not_queried` 表示未访问 Temporal；本地文件存在不代表已启动、完成或验收通过。合同查询不安装 SDK、不启动服务、不提交任务也不回写旧记录。统一入口创建/提交的任务使用显式[计划批准](design-and-approval.md)、[取消](run-and-recover.md#请求取消与恢复未知投递)与[导出](evidence-and-export.md#导出精确候选与恢复回执)操作；旧入口任务沿用[Agent 后端指南](../agents/backends.md)。Linux 与 Windows 均可读取本地可访问执行目录，完整六阶段执行需 Linux/WSL2。

## 预览与创建正式任务

统一登记项目在基础安装下（无需 Temporal/Web SDK）即可编译与保存两种开发模板。先保存 `task-definition.json`，其中 `input` 沿用模板原始输入格式，仍由原编译器校验字段与 DAG：

```json
{
  "schema_version": 1,
  "task_id": "example-change",
  "task_type": "repository-governance",
  "issue_id": "1",
  "input": {
    "goal": "检查并整理 src 内的模块边界",
    "allowed_paths": ["src"],
    "acceptance": ["保持已有行为和可信检查"],
    "constraints": [],
    "risk": "standard",
    "work_units": [{"id": "inspect", "depends_on": [], "paths": ["src"], "instructions": "完成模块边界整理"}]
  }
}
```

模板可选 `repository-governance` 或 `large-change`（须已在项目登记）；大型开发按原模板设置风险与输入。可选 `starting_sha` 为 40 位小写 Git 提交 SHA，默认使用已登记基线。将下方修订替换为 `project show` 的当前值：

```bash
ergora run development preview my-project --definition task-definition.json --revision 1
# 审阅 files 中返回的完整 spec、可信策略、冻结项目与 agent-bindings。
# 将本次输出的 preview_sha256 填入下方 PREVIEW_SHA：
ergora run development create my-project --definition task-definition.json --revision 1 --preview-sha256 PREVIEW_SHA
ergora run development creation my-project example-change
# 中断后用 creation 返回的 intent_sha256 与当前项目修订恢复：
ergora run development resume-create my-project example-change --revision 1 --intent-sha256 INTENT_SHA
```

`preview` 仅在自动清理的临时目录调用原编译器，不写入真实任务目录。摘要绑定控制目录、项目修订、登记身份、全部编译合同与角色快照；定义或绑定变动后须重新审阅预览。`create` 在发布任何原生任务文件前先保存完整意图，再发布七份不可变合同，最后保存结果回执；相同请求可幂等重试。任务 ID 在同一执行状态目录内全局唯一，`create` 与 `resume-create` 不能接管不含本工具意图的旧任务。

使用创建摘要前先检查预览中的 `route_admission`。有效图也可能在所选路由受阻，阻塞信息会指明具体实例与原因。遇到 `route_admission.status: blocked`，CLI 输出预览并以状态码 1 退出，`create` 在保存意图前直接拒绝。定义库仍支持单独图预览与 manifest 保存；独立叶使用自身准入检查与操作员输入。

`creation.status` 取值 `not_recorded / pending / published / conflict`，仅描述本地文件发布。`runtime_status: not_queried` 与 `execution_started_by_operation: false` 表示本操作既未查询也未启动工作流，不证明任务实际运行态。单份合同上限 1 MiB，意图上限 16 MiB。比较基于原生规范 JSON 内容摘要，等价既有文件保留原始字节。意图与回执存于登记执行状态目录的 `ergora/task-creations/TASK_ID.intent.json` 与 `.result.json`，须连同原任务目录保存，仅备份控制数据库不包含执行状态目录。

中断后先查询 `creation`，再使用原意图摘要显式恢复；恢复不重新编译，即便项目绑定已变仍保留原角色快照。冲突文件原样保留并报错，不会自动覆盖或重建历史。若项目配置投影或执行目录漂移，先修复原登记；切换执行目录不自动迁移旧任务。写操作在保留项目修订下串行化并无阻塞获取同 ID 文件锁，忙任务显式返回 busy。单次原生进程预算为 30 秒，超时后先查询原意图而非自动重试。

对应 API 为 `POST /api/projects/ID/tasks/preview`（`definition`/`revision`）、`POST /api/projects/ID/tasks`（加 `preview_sha256`）、`GET .../tasks/TASK_ID/creation` 与 `POST .../tasks/TASK_ID/resume-create`（`revision`/`intent_sha256`），写请求保留本地同源限制与 `X-Ergora-Request: 1`。预览与创建在 Linux/Windows 上均支持本地文件合同；完整六阶段执行仍需 Linux/WSL2 与[Agent 后端指南](../agents/backends.md)。

继续阅读：[准备任务的冻结组合](preparation.md) · [提交、观察与恢复开发任务](run-and-recover.md)。
