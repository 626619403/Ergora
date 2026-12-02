# 读取与冻结项目工单上下文

[English](../../projects/issues.md) · 简体中文 · [文档目录](../../README.zh-CN.md)

## 读取项目工单上下文

普通项目无需安装参考执行器、启动服务或配置模型，即可读取明确的工单。先用 `project add` 登记业务 Git 仓库，再保存 tracker 绑定，分别配置项目命名空间与 API 地址。下方文件仅保存环境变量名，真实密钥值设置在启动 CLI/Web 服务的同一环境中：

```json
{
  "tool": "gitlab",
  "project": "team/subgroup/repository",
  "api_url": "https://gitlab.com/api/v4",
  "token_env": "GITLAB_TOKEN"
}
```

保存为 `tracker.json` 后运行：

```bash
ergora project show PROJECT
ergora project bind PROJECT tracker --binding tracker.json --revision 1
ergora project issue show PROJECT 7
```

`--revision` 填写 `project show` 返回的当前值。GitHub 绑定使用 `"tool":"github"` 与 `"project":"owner/repository"`，默认 API 为 `https://api.github.com`，REST 版本默认固定为 `2022-11-28`（可用 `api_version` 显式选择受支持的日期版本）。GitLab 默认 API 为 `https://gitlab.com/api/v4` 并支持完整子组路径。自托管 API 必须使用 HTTPS（仅回环地址允许 HTTP）。公共工单可省略 `token_env` 匿名读取；若已配置变量名但环境中缺少值，操作会显式失败。未知字段与 URL 中的凭据会被拒绝，接口不跟随重定向。

`issue show` 参数为 GitHub 仓库 issue number 或 GitLab 项目 issue iid，响应另存全局 native ID，并返回完整标题/正文/标签、原生状态与更新时间、ETag（如有）、原始响应 SHA256、API 地址/命名空间、项目修订/配置摘要及观察时间。正文保持纯文本并标记 `context_only: true`。`show` 不持久化，保存请使用下文的 `capture`；它不扫描远端列表、不读评论、不派工也不回写。ETag、更新时间与摘要仅为观察线索，既不提供写 CAS，也不是任务批准。

HTTP 入口为 `GET /api/projects/PROJECT/issues/7`，与 CLI 共用用例。工具绑定页按 schema 展示 tracker 配置；页面操作见[在页面读取与保存工单](#在页面读取与保存工单)。已正式登记的项目只能读取其登记的 kind/namespace；变更来源绑定会生成新项目修订而不影响旧任务或参考登记。正式登记暂不含 API host，后续跨 host 派工须另行核准身份，不能直接复用旧 claim。

仅接受普通 GitHub issue 与 GitLab 项目 issue；GitHub PR、GitLab 非 issue 类型与不兼容响应会被显式拒绝。每次操作发一次 GET，socket I/O 超时 20 秒、完整响应上限 1 MiB、无自动重试（不保证整次调用墙钟 20 秒）。认证、不可用、重定向、超限与截断失败不会伪装为空工单。详细接口取舍与未验证自托管范围见[项目工单来源](#项目工单来源)。

## 保存工单与关联任务上下文

`capture` 显式读取并保存一份完整、不可变的工单上下文。后续读取已保存快照不要求当前 tracker 或凭据可用，所有命令使用同一控制目录 `--home`。先查当前项目修订，再执行：

```bash
ergora project issue capture PROJECT 7 --revision 2
ergora project issue snapshots PROJECT --limit 20
ergora project issue snapshot PROJECT SNAPSHOT_SHA
```

`capture` 返回 `snapshot.sha256`、`snapshot.first_observed_at` 与本次 `observed_at`。SHA 绑定完整观察与当次 tracker 配置（含 API 基地址、命名空间、工单 number/iid、native ID、正文、响应摘要与项目修订，配置仅保存凭据变量名），首次保存时间不参与内容 SHA。内容与配置相同时重读返回原快照，工单更新产生新快照。GET 期间修改配置仍会保存明确标注原修订的观察。原始 HTTP 响应体不保存，`response.sha256` 仅为其字节摘要。

要将快照关联到已有任务，先通过 `task preview → task create` 发布合同，再运行 `task creation PROJECT TASK` 获取其 `intent_sha256`，然后显式提供该 SHA、快照 SHA、任务 ID 与理由：

```bash
ergora project issue link-task PROJECT SNAPSHOT_SHA TASK --creation-sha256 CREATION_SHA --revision 2 --reason "本次工作参考的来源"
ergora project issue links PROJECT --snapshot SNAPSHOT_SHA --limit 20
ergora project issue links PROJECT --task TASK --limit 20
```

一份快照可关联多个任务，一个任务也可显式关联后续快照。重复同一关系会返回原理由与时间（即使原请求的项目修订已过期）；新增关系则要求当前项目修订、目标 creation 已 published 且 SHA 精确匹配（`pending` 先走 `resume-create`，`conflict` 先核原文件）。`created_revision` 为创建时的项目修订；新工作版本须沿原合同使用新任务 ID。旧任务输入与批准不会被改写，关联不启动任务，也不会自动让运行中的 Agent 读取材料。输出的 `operator_asserted_context` / `context_only` / `execution_authorized: false` 表明这是操作员声明的上下文关系；旧正式来源不含 API host，因此关联不能证明原生来源归属或替代派工准入。

两个列表仅返回有界元数据，完整正文通过单份 snapshot 读取。`--limit` 范围为 1–100；`next_cursor` 非空时原样传入 `--after` 并保持相同项目与过滤条件。分页期间新增且排在游标前的记录须从首页重读；列表查询用于发现已存记录，既不是固定视图，也不是派工去重。capture 响应丢失后可查询本地列表，再次 capture 可能观察到更新内容。

HTTP 与 CLI 共用同一用例，POST 保留本地 Origin 与 `X-Ergora-Request: 1` 保护：

|操作|HTTP 入口与正文|
|---|---|
|保存|`POST /api/projects/PROJECT/issues/7/snapshots`，`{"revision":2}`|
|快照元数据列表|`GET /api/projects/PROJECT/issue-snapshots?limit=20&after=CURSOR`|
|完整快照|`GET /api/projects/PROJECT/issue-snapshots/SNAPSHOT_SHA`|
|关联|`POST /api/projects/PROJECT/issue-links`，`{"snapshot_sha256":"…","task_id":"TASK","creation_sha256":"…","revision":2,"reason":"…"}`|
|关联列表|`GET /api/projects/PROJECT/issue-links?task_id=TASK&snapshot_sha256=SNAPSHOT_SHA&limit=20`（两过滤条件可选，支持 `after`）|

快照与关联存于控制面 SQLite 数据库，随既有 `state backup / verify-backup / restore` 完整离线备份与恢复。当前数据库采用单一基线 schema 1：升级前须停止旧进程并留存旧库备份，旧客户端无法写入新基线库，见[记忆有效期与检索](../improvement/memory.md#记忆有效期与检索)。完整备份仍要求停写、同平台与原目录；外置执行目录须单独保存，上下文关联无法重建任务。来源派工见下文，候选评论见[观察与回写精确候选](candidate-actions.md#为已导出的候选发布工单评论)，页面读取见下节，其余工单动作见[项目工单来源](#项目工单来源)。

## 在页面读取与保存工单

在“工具绑定”中为当前项目选定 GitHub 或 GitLab 来源后，打开“工单来源”，输入工单 number/iid 并点击“读取当前工单”。访问平台必须显式点击，进入页面仅读取本地快照列表。标题、完整正文、native ID、API 来源、项目修订与响应摘要以纯文本展示，并可展开完整记录。

点击“重新读取并保存快照”会重新访问平台并按页面当前项目修订保存；平台内容可能已变化，请核对返回的完整快照。保存不创建或启动任务，也不发送评论、标签或 PR/MR。若项目修订变化，先点击顶部“刷新”再操作。保存结果未确认时先“重新读取列表”核查，不要把响应失败当作未保存。

历史记录每页最多 20 条，“上一页/下一页”沿原游标翻页，“查看快照”离线读取完整快照。列表按内容摘要排序，新内容可能出现在前面页，必要时请重读首页。历史快照保留当时来源，即使项目切换来源或改为 `manual` 仍可阅读，但不再代表平台当前内容或当前工具绑定；`manual` 禁用外部工单读取。正文不执行 HTML/Markdown，工单文本也不能扩大 Agent 权限。在已保存快照上点击“以此快照准备正式任务”会打开正式任务表单并临时带入该摘要；刷新后需从快照重新进入或手动粘贴 SHA。来源页本身仅负责读取，候选动作请使用 CLI 或任务页导出入口。

## 从工单快照创建来源任务

页面入口：在“工单来源”查看已保存快照，点击“以此快照准备正式任务”→“从所选快照预览与创建”；也可在“正式任务”→“预览与创建”中手动填入可选来源 SHA。点击“读取来源快照”即可离线校验完整正文与来源并固定工单号；修改摘要须重新读取，“清除来源选择”恢复无来源入口。读取失败不会自动退回无来源任务。

选择已登记开发模板并编辑完整输入，在“本任务 Agent 来源”选择“完整 manifest · 组合执行与审查”，按[在正式任务页面选择组合](../definitions/workflows/compose.md#在正式任务页面选择组合)核验包、分配工作单元、选择逐叶后端与执行信任。预览展示来源 SHA 与完整冻结文件，审阅后显式创建。服务端会重核当前绑定、登记来源与项目修订；历史快照可读不代表当前允许创建。预览与创建不连接工单平台、不启动 Agent 也不回写工单，须另行提交运行。若创建结果未知，沿原 ID 读取与恢复，切勿重新捕获或换 ID 重发。

用完整的组合任务定义（`schema_version: 1`）冻结工单正文。包含 `budget`、`composition.preparation` 与 `composition.native`。选择治理或大型变更模板。指定明确的 `work-units` 执行与审查组合。先按[专长写者与原工作单元](../definitions/workflows/contracts.md#专长写者与原工作单元)准备包含实际 manifest、摘要、工作分配与逐实例后端的 `task-definition.json`，再捕获快照并将下列命令中的项目、编号与修订替换为当前值：

```bash
ergora project issue capture my-project 7 --revision 2 > issue-capture.json
python - <<'PY'
import json
from pathlib import Path
definition = json.loads(Path('task-definition.json').read_text(encoding='utf-8'))
saved = json.loads(Path('issue-capture.json').read_text(encoding='utf-8'))['snapshot']
definition.update(schema_version=1, task_id='issue-7-r1',
    issue_id=saved['payload']['observation']['source']['issue_id'],
    source={'snapshot_sha256': saved['sha256']})
Path('issue-task.json').write_text(json.dumps(definition, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
PY
ergora run development preview my-project --definition issue-task.json --revision 2
ergora run development prepare my-project --definition issue-task.json --revision 2
ergora run development preparation my-project issue-7-r1
ergora run development preview my-project --definition issue-task.json --revision 2
ergora run development create my-project --definition issue-task.json --revision 2 --prepare-sha256 PREPARE_SHA --preview-sha256 PREVIEW_SHA
ergora run development creation my-project issue-7-r1
ergora run development show my-project issue-7-r1
```

快照与当前执行配置必须同属一个项目、provider、完整 API 地址与命名空间，且 number/iid 一致。只要来源未变，捕获后更换 Agent 或 token 变量引用不会强制重读工单，捕获修订与本次创建修订分开保存。读取快照与预览不要求 tracker 在线或提供 token，但仍要求已登记项目与所选完整组合。变更 API 主机/路径或项目后须重新捕获，不得从网页 URL 或无主机的旧登记推断来源身份。

先审阅静态预览，再授权准备。准备完成后重新预览，从原回执取得两个摘要。组合正式准入信封（`schema_version: 1`，`kind: "composition-task-admission"`）保存完整来源。工作与审查阶段使用该来源和原组合的祖先 Skill 与权限。发布后任务不再依赖控制库中的该快照、当前绑定或外部正文；`resume-create` 按原意图 SHA 恢复而不重选来源。若工单更新需开启新工作，使用新任务 ID 重新预览，旧任务、批准与上下文关联保持不变。

来源任务按冻结选择准入：仅检查实际盘点/规划角色、工作/审查叶程序与配置、所选 MCP 模式，以及当前容器中的 Git、timeout、Python 与已确认执行条件；A2A、MLflow、LangGraph 与未选默认实现/审查角色不作为此入口必需依赖。先显式启动 `temporal worker executor`，再按[提交正式任务与恢复未知结果](../development/run-and-recover.md#提交正式任务与恢复未知结果)启动。可信检查、策略、Temporal 连通性与共享工单占用沿用原流程。程序可用不证明认证、配额或 Worker 就绪；实际失败保留具体依赖与原提交状态。`unknown` 恢复仅查询原 ID，不重发，也不因当前工具变动重跑准入。

安装本版并重启 Worker 与 Executor 后，再接收组合任务。以原调用材料和回执核对 Agent 实际读取的内容。请遵循[材料与传输上限](../architecture/contracts/formats.md)。静态材料超限时，预览拒绝。动态产物超限时，原阶段拒绝。校验后的组合正式准入交接包保留完整的 `contract.original_input`，并检查来源与原准入 SHA。交接包 manifest 上限为 4 MiB。用匹配的安装读取原有交接包。

## 项目工单来源

在 tracker 层，`manual` 保留本地流程，`github` / `gitlab` 通过各自适配器访问显式仓库编号或项目 iid。配置复用现有项目绑定与 schema 表单，CLI 与 HTTP 共用领域用例。API 主机与命名空间计入观察身份，凭据仅保存 `token_env` 引用。常规工单读取/快照与离线上下文不要求参考运行时或后台服务；正式来源任务与候选操作另需原正式创建/导出身份。配置与命令见[读取项目工单上下文](#读取项目工单上下文)。

本家族新增实现遵循 `IssueBackend` 接口：家族层负责原生路径、请求头、身份与字段投影，在映射表注册并补充组件描述，上层用例不按厂商分支派发。原生工单读取、仓库/精确引用与指定审查读取、评论操作各有明确合同；未实现操作显式拒绝，仅登记组件描述不会使其可用。标签属于可选原生能力，GitLab 严格追加目前仍不支持。

当前能力涵盖常规工单读取/不可变快照/离线列表与任务上下文关联、正式来源任务、原候选的中性评论与显式 GitHub 单标签回写、只读本地/远端引用检查，以及与同仓库已有 PR/MR 的本地不可变关联。格式分别由 [issue-observation](../../../src/ergora/data/schemas/issue-observation.json)、原任务合同、回写所有者与 [candidate-review-context](../../../src/ergora/data/schemas/candidate-review-context.json) 维护，不共享远端成功标记。关联既不确认原 attempt 也不构成批准；`unknown` 不触发重发，当前观察与 ETag 不能充当写 CAS。暂不支持自动工单拉取、远端工单搜索/列表或自动创建/合并 PR/MR。既有 Symphony 保持原配置与行为；页面操作见[在页面读取与保存工单](#在页面读取与保存工单)。

继续阅读：[创建正式开发任务](../development/tasks.md) · [观察与回写精确候选](candidate-actions.md)。
