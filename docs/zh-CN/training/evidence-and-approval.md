# 读取训练证据与批准精确结果

[English](../../training/evidence-and-approval.md) · 简体中文 · [文档索引](../../README.zh-CN.md)

请按精确摘要读取原归档和观察记录。[执行与停止](execution.md)拥有各自的独立记录；可读证据或批准投递均不确立实验已执行、测量已验收或候选已采用。

## 读取归档证据与原集成工单

`show` 展示原 job 与门禁；`evidence` 进一步读取绑定到同一项目和清单的内容寻址归档，无需 Temporal SDK 或运行中的服务：

```bash
ergora run training evidence my-project EXPERIMENT_ID
ergora run training evidence my-project EXPERIMENT_ID \
  --artifact checks/forward.json --evidence-sha256 EVIDENCE_SHA256 \
  --offset 0 --limit 12000
# screen 先读索引，路径取 report.artifacts，摘要取 screen.result_sha256
ergora run training evidence my-project SCREEN_EXPERIMENT_ID
ergora run training evidence my-project SCREEN_EXPERIMENT_ID \
  --artifact checks/finite.json --screen-result-sha256 SCREEN_RESULT_SHA256 \
  --offset 0 --limit 12000
```

当存在类型化筛选（screen）原件时，结果包含 `archive_status: no_accepted_archive`、`recorded_gate_report: null` 和 `screen={result_sha256,report,cleanup}`。`screen_status` 取 `complete` 或 `cleanup_unavailable`；后者表示原停止证据不完整，因此已有报告不能替代清理确认。若不存在类型化原件，则为 `not_recorded` 且 `screen: null`。报告保留实际范围、检查项、资源、结论以及原始索引。完整归档仍使用 `evidence_sha256`；筛选原件只接受与本次 `screen.result_sha256` 匹配的 `screen_result_sha256`。两类摘要互斥。Python 的 `training.application.evidence` 使用相同关键字参数。不指定 `artifact` 时仅读取索引且不要传入摘要。窗口与容量规则与下文完整原件读取一致。

读取时会先检查完整门禁、原 `evidence.json` 及其字节 SHA、归档的 `gate-result.json`、清单/基线/比较器摘要以及当前基线适用性。无门禁或门禁失败时返回 `archive_status: no_accepted_archive`，不会创建归档或批准记录。门禁通过但记录不完整或冲突时会显式失败。归档门禁 JSON 会对照 job 的 `archive_report` 校验；带 SHA 的证据、清单、基线和比较器按原字节校验。已有的原本地 `integration-ticket` 会对照完整项目、绑定与证据读取。`automatic_merge: false` 并不代表实际复验已完成、当前回执仍有效或 Temporal 终态已确认。

`archive.evidence.artifacts` 保留原路径和声明摘要。`artifact_content_status: not_read` 显式表明尚未核验全部文件内容。选择单个产物和本次完整证据 SHA 后，入口会读取整个文件、校验原 SHA，然后返回 UTF-8 文本的 Unicode 字符窗口，并可从 `next_offset` 继续翻页。每个 JSON 上限 1 MiB，所选产物上限 16 MiB，单次返回窗口上限 65,536 字符，总响应上限 8 MiB。超限、二进制、含 NUL 字节、摘要漂移、符号链接或越界输入会被显式拒绝，绝不截断后声称完整。大文件或二进制剖析数据请按原索引位置使用合适工具查看，不要经由本文字入口解码。

HTTP 同样使用 `GET /api/projects/{project}/training/{experiment}/evidence`，支持可选参数 `artifact / evidence_sha256 / screen_result_sha256 / offset / limit`，并遵循与 CLI 相同的摘要类型与互斥规则。该接口不发 RPC、不重跑比较器或 runner、不生成 owner 回执，也不执行批准或采用，只为人工审阅核对已保存材料的身份。真实质量、作者可信度、当前批准资格和实际集成效果仍须走各自独立的原有流程。精确 owner 批准的 CLI/HTTP 见后文，图形界面步骤见本页末尾。

Python 的 `training.application.baseline_reference(state, project_id, experiment_id, evidence_sha256=...)` 会读取某个精确已接受归档的全部索引产物、传递引用、原托管链路与停止事实，并返回不可变的 `reference`、`reference_sha256` 和 `anchor_sha256`。其清单涵盖原归档及执行绑定的原件。当前登记认证守卫在同一次有界读取的开始记录初始身份并在结束时再次复核，但不计入不可变索引与哈希。它不会用当前基线头、runner 配置或集成工单重新解释原证据；围栏存在与否均在读取结束时确认。原回执和环境报告保留完整原始摘要；派生回执保留代码清单、提交、入口点及实际环境身份，省略原始检出和解释器安装位置。容量限制为单条目 16 MiB、最多 256 个条目、完整清单 64 MiB、每个元数据文件 1 MiB、完整响应 8 MiB。超限、缺文件或原件漂移均显式失败。该方法与 `evidence` 均使用当前包内无 SDK 依赖的读取器，保留登记、控制目录和规范路径检查；所选原生安装缺失不会扣留历史记录。这两个入口不支持原登记上下文恢复。若缺少基线专属的实际 oracle、原源码清单或停止确认，完整清单依然可读，但相应维度会显式标为不可用。通用候选检查、完整门禁 `PASS` 和历史计时均不能认证基线质量。

若要在托管完整验证中消费某份基线参考，请在实验清单中冻结唯一的 `baseline_reference={experiment_id,evidence_sha256,reference_sha256}`。所选驱动须声明 `baseline-reference-v1` 并实现 `baseline_reference_read(context, request, reference)` 与 `baseline_reference_record(context, request, output)`。前者在同一上下文中声明五项固定不变量、合法的批大小/分块/并行差异以及目标 oracle 适用性；核心层在准入原运行前会同步并回读 `baseline-reference-read.json`。后者仅收集已执行基线的实际输出、独立 oracle/期望值、环境和窗口报告；核心层将原源码与执行信息绑定入归档。资源的 `metric / unit / aggregation` 必须为非空文本；`scope` 必须为非空文本或有界有限 JSON 对象。格式非法的数据会被拒绝，合法但未知的单位则显式记为不可用。基线质量、历史计时与资源彼此独立。实测资源超过声明软上限时保留原报告并将 `resources` 记为 `invalid`；质量与历史计时仍依据各自证据保持可读。当前候选质量仍须遵循原完整合同。每次双臂都会执行真实独立的 AB/BA 配对；历史窗口绝不填补新配对，基线也绝不自动采用或推进。读取、回调与收集均共用原时钟和唯一回收器。

### 在执行未成功后读取保留的本地归档

当原托管完整作业在后续执行失败前已经写出通过的本地门禁时，可使用 `ergora run training evidence my-project EXPERIMENT_ID --retained-archive`。作用域由原 job 请求、启动记录、托管尝试和已保存的回收记录确定；固定报告提供原清单与内容地址。已保存的 `FAILED` 或 `CANCELLED` 结果保留原状态；缺失的原生结果保持 `null` 并要求存在未成功的执行器观察记录。该视图报告已保存的进程状态与返回码，不推断失败原因或实时状态。

`retained_archive.status: verified` 覆盖已归档的证据、门禁报告、原归档输出、清单、基线、比较器字节以及全部原索引产物。原归档输出开头的 JSON 必须与门禁的完整归档报告匹配。读取器在返回前会再次确认绑定记录与文件字节。上限为 256 个产物、单产物 16 MiB、完整读取 64 MiB。归属不完整、材料缺失、容量超限或源码漂移均返回 `unavailable` 及原因。

新的托管完整启动要求配备追踪检查点。在返回通过的本地门禁之前，归档命令会先同步经校验的索引主证据及其已发布目录项；原执行器随后在调用原生 MLflow 导出器前保存该检查点，绑定原始托管尝试、原时钟、门禁、归档输出和证据摘要。缺少必需检查点会使保留归档不可用。保留归档视图会报告 `returned`（附追踪 run ID）或 `raised`（附本地错误类型）；已校验检查点但未保存结果的保持 `unknown`；早于该要求的旧启动报告 `not_recorded`。该观察不对提供方当前状态或重试授权做任何声明。

如果 MLflow 报告已存在绑定到同一清单的 Run（包括软删除的 Run），普通导出器在执行任何额外提供方写入前就会拒绝。请先对照原 Run 核对早期或不确定的写入，并在重试前另行取得授权。对于新执行，请准备与所选 Ergora 应用描述符匹配的原生源码；进行中的执行继续沿用其原应用与原生源码配对。已校验的历史保留归档仍可通过同一 `evidence` 命令读取。[准备匹配的原生源码](prepare-experiments.md#准备版本化原生源码)

托管归档进程必须返回通过的持久报告，或返回匹配的已评估负结果比较报告，追踪才能启动。超时、信号中断或进程结果缺失都会保留原归档失败以供检查。经校验的负结果保留其普通失败门禁与追踪记录，不生成通过归档或追踪检查点。

一旦 `retained_archive.status` 为 `verified`，即可重新运行 `ergora run training evidence my-project EXPERIMENT_ID --retained-archive` 并附加 `--artifact INDEXED_PATH --evidence-sha256 RETAINED_EVIDENCE_SHA256`。路径取自 `retained_archive.archive.evidence.artifacts`，摘要取自 `retained_archive.archive.evidence_sha256`。文本窗口继续遵循 `--offset` 与 `--limit` 的 UTF-8 规则，并从 `artifact.next_offset` 续读。响应会新增顶层 `artifact` 窗口，同时保留原原生结果状态、追踪状态、围栏观察和 `archive_status: no_accepted_archive`。不可用归档、未索引路径、摘要不匹配或损坏产物均显式失败。

在同一 GET 接口上，可将 `retained_archive=true` 与 `artifact`、`evidence_sha256`、`offset`、`limit` 组合使用。Python 的 `training.application.evidence` 接受相同关键字并传入 `retained_archive=True`。保留归档观察只读取已保存的本地文件；导出器调用、启动、重试与资源释放仍归各自原 owner 管理。基线参考、批准和轮次推进的输入依然是原已接受归档。

#### 观察原 MLflow Run 上的选定效果

当已校验的保留归档出现 `tracking.status` 为 `raised` 或 `unknown` 时，请使用原已登记 Linux 环境以及独立观察到的原 MLflow Run ID，并从保留归档响应中取出两个 SHA-256。仅凭清单匹配不能提供 Run ID。

```bash
ergora run training tracking-observe my-project EXPERIMENT_ID \
  --evidence-sha256 RETAINED_EVIDENCE_SHA256 \
  --tracking-attempt-sha256 ORIGINAL_TRACKING_ATTEMPT_SHA256 \
  --mlflow-run-id ORIGINAL_MLFLOW_RUN_ID \
  --metric gate_passed --artifact INDEXED_PATH
```

该命令通过原回环（loopback）MLflow 路由核验所锁定的 Run 是否匹配原实验、清单、提交与 Job 标签。外部、不匹配、非活跃或有歧义的选择会直接返回相应状态而不拉取效果。绑定响应最多展示所选原指标的 256 行记录（含每行的 step、时间戳、数值，以及 step 0 匹配冻结值的行数）；历史超出上限会显式失败。所选产物读取会在锁定 Run 的本地产物路由下校验最多 16 MiB，并报告其当前摘要及是否与归档字节一致。

指标行与当前产物是两次独立观察。校验原 Run 之后，若某一效果响应丢失回复或在长度定界传输中提前中断，该项报告 `unavailable`（原因为 `provider_transport_unavailable`），另一项已选观察仍保留其结果。匹配的指标行不能证明是哪一次尝试写入的，匹配的产物字节也可能在多次上传后留存；缺失数据也不能排除曾发生过写入。每次观察都保持重试授权为 `false`。

### 读取保留的 CPU 剖析捕获派生文本

原托管执行器被回收后，可选取其原 `managed-execution/attempt.json` 的原始 SHA-256 以及某次已捕获 CPU 剖析的 SHA-256。尝试摘要可在 `training execution` 输出的 `raw_sha256` 下获取；原 Job 的 `managed-execution/profile-captures` 目录按捕获摘要命名每个持久检查点。

```bash
ergora run training evidence my-project EXPERIMENT_ID \
  --profile-attempt-sha256 ORIGINAL_RAW_ATTEMPT_SHA256 \
  --profile-capture-sha256 ORIGINAL_RAW_CAPTURE_SHA256
```

该命令会校验原 Job、剖析策略、捕获检查点和精确原始捕获，然后使用固定的 cProfile 读取器以带摘要的有界文本窗口返回 `profile_recovery.derived`。后续窗口使用 `--offset` 与 `--limit` 翻页。当原生结果在完整归档或筛选产物索引中声明了原剖析回执时，`original_profile_receipt` 可用；若未声明，则为 `null`，但检查点仍支持渲染。渲染是只读操作，不会改变原失败、比较、清理或推进状态。缺失原检查点或原始字节的捕获返回不可用。

本地 HTTP 证据接口 `GET /api/projects/{project}/training/{experiment}/evidence` 通过 `profile_attempt_sha256` 和 `profile_capture_sha256` 接受同一选择。须同时提供两个摘要，并用 `offset` 与 `limit` 控制文本窗口。

## 多轮证据索引

先用 `ergora run training list my-project` 选择本项目已有的原实验。本入口只汇总原记录，既不运行实验也不推进基线。收集步骤调用原训练入口，需要已登记的训练项目和 `ergora[temporal]`，但不连接 Temporal 或模型。离线读取索引仅需核心安装。

将第一轮选择写入 `round-1.json`：

```json
{
  "schema_version": 1,
  "rounds": [{
    "experiment_id": "exp-001",
    "change": "本轮实际变化；只作操作者注释，不能代替原证据",
    "next_bottleneck": "未知；等待原报告支持后再选择下一干预"
  }]
}
```

```bash
ergora run training rounds-create my-project --definition round-1.json --directory ./rounds-1
ergora run training rounds-read ./rounds-1
```

输出的 `sha256` 锁定完整 `rounds.json`。再以同样格式在 `round-2.json` 中写入已有实验 `exp-002` 的第二轮选择，将下方的 `PREVIOUS_INDEX_SHA256` 替换为第一步的实际输出，然后在新目录中显式追加：

```bash
ergora run training rounds-create my-project --definition round-2.json --directory ./rounds-2 \
  --previous ./rounds-1 --previous-sha256 PREVIOUS_INDEX_SHA256
ergora run training rounds-read ./rounds-2 --sha256 NEW_INDEX_SHA256
```

旧轮次的原观察和前驱身份完整保留，不重采也不覆盖。同一个原实验不能重复计作两轮。初始 `initial_anchor` 与每轮 `comparison` 分开记录：其中 `baseline_commit` 是实际比较参考，`candidate_commit` 是本轮候选，均取自原清单。当前原注册表不支持隐式基线推进；第一版索引仅接受同一原基线、工作负载和已登记项目。当前基线是否匹配仍通过原观察单独记录；索引无法把历史不匹配变成批准资格。

每轮保留原 `inspect` / `evidence` / `submission` JSON 值、原文件 SHA 和归档索引。原批准投递记录仅在提交后读取。失败、门禁拒绝、未接受、待处理与未知状态均如实保留。批准投递不确立当前授权，多次收集的观察也不构成实时原子快照。若绑定、门禁或原件读取的身份发生冲突，发布会被拒绝；不能将不同观察拼凑成成功结论。

`change` 与 `next_bottleneck` 始终只是门禁之外的未验证注释。离线读取会核对完整预期 SHA、轮次内容和前驱链接，不连接服务、不做统计重评，也不提供出处认证。原日志、大体积 trace 和产物正文仍保留在原存储中；索引既不替代备份，也不代表已读完所有产物。每个索引限制为 32 轮与 10 MB，超限显式失败且不截断。扩展操作不会覆盖旧目录或已有目标目录。参见[原 JSON Schema](../../../src/ergora/data/schemas/training-rounds-v1.json)。

算子专家仍通过公共提案路径开展评估。该索引不会跳过它们，也不会自动启动下一轮、采用候选、改写阈值或计算累计收益。有界自动循环和跨基线迁移需要各自的独立合同。

## 精确 owner 批准与投递恢复

请先读取原归档证据，显式确认项目修订号、完整原 `submission` 的 `run_id` 以及完整证据 SHA：

```bash
ergora run training approve my-project EXPERIMENT_ID --revision REVISION \
  --run-id RUN_ID --evidence-sha256 EVIDENCE_SHA256 --confirm
ergora run training approval my-project EXPERIMENT_ID
ergora run training resume-approve my-project EXPERIMENT_ID --revision REVISION \
  --intent-sha256 ORIGINAL_INTENT_SHA256 --confirm
```

调用者以当前 Linux 用户身份做出 owner 决策；仍适用本地可信项目与当前用户边界，不提供团队多用户鉴权。原批准 CLI 会检查 `AWAITING_RELEASE`、绑定与证据，随后创建私有 owner 回执；原发布客户端将其发出；原适配器决定授权并生成本地集成复验工单。应用记录 `ergora/training-approvals/EXPERIMENT_ID.*.json` 须与原 `training/approvals/`、启动/job/归档及 Temporal 历史一并保留。

`prepared` 表示原意图已保存，可能已生成原回执但尚未发送；显式恢复会保留原字节与过期时间而不续期。`owner_receipt_status: unknown` 表示原回执创建尝试已保存但尚无就绪事实；若原件缺失，恢复会拒绝重新生成，须由 owner 核对。`unknown` 表示发送尝试已保存但投递未确认；恢复只核查所锁定原运行历史中的完整发布信号，未见信号则保持 `unknown` 且不重发。`requested` 表示收到发送确认或完整历史匹配，仅证明投递，且 `authorization_status: not_evaluated`——它不代表原 owner 已验收、工单已创建、真实集成成功或候选已采用。后续事实须通过原 `status` 与 `evidence` 单独核查。`approval` 无需 SDK 或服务，读取成功即退出 0；`approve`/`resume-approve` 仅在 `requested` 时退出 0，其他记录状态退出 1，输入或运行时错误返回通用退出码 2。

经由本入口，每个实验仅有一份批准意图，无法通过更换请求 ID 绕过 `unknown`。首次发送前，源码与基线须保持完整且不得存在围栏。过期、已撤销、非私有或已漂移的原回执会保留并被拒绝，不会自动续期，也不会批准另一份证据。再次人工决策前必须先显式完成原 owner 核对；本入口绝不自动覆盖。切勿删除检查点或更换实验 ID 绕过。发送后的恢复不再要求已变更或删除的清单、runner、基线或归档仍然存在，也不会因它们缺失而发送新信号。

HTTP 复用同一用例：`GET .../training/{experiment}/approval`、`POST .../approve`（`revision / run_id / evidence_sha256 / confirm: true / timeout`）、`POST .../resume-approve`（`revision / intent_sha256 / confirm: true / timeout`），超时为 1–60 秒。原生 Windows 可读取本地已存记录；批准与恢复须使用已登记的 Linux/WSL2 环境。

## 在控制台审阅证据并批准

在“训练实验”页面为原实验点击“查看原件”，然后打开“证据审阅与 owner 批准”。页面仅在点击后读取原归档和本地批准记录，绝不自动查询运行状态或发起批准。

1. 点击“读取原归档证据”，展开完整的门禁、绑定、证据、清单、基线与摘要，并核对当前基线。产物索引不等于正文已校验。展开文本窗口，选择原路径、粘贴本次完整证据 SHA 并填写字符偏移和长度后再读取；继续翻页点击“读取下一证据窗口”。二进制或超限材料请按原索引使用合适工具查看。
2. 点击“读取本地批准记录”。当尚无意图且当前归档可读时，核对完整原 `run_id` 和证据 SHA，填写确认项后点击“确认 owner 批准”。重新读取证据会重置确认字段，请先读完证据再填写确认。批准操作仅在 Linux/WSL2 上显示。
3. 若已存在 `prepared` 或 `unknown`，请确认原意图 SHA 并点击“恢复原批准意图”。存在发送尝试时，恢复只查询所锁定原运行的历史。即使原实验详情或当前归档不可读，已有意图仍可独立读取和恢复。未知凭据创建与未知信号投递会分开展示。
4. 若未收到回复，先点击“读取原批准记录恢复”，再对原意图显式操作；页面绝不自动重试。`requested` 仅表示投递。请读取原运行状态与工单，再使用“前往正式任务页”手动绑定原候选和证据，完成项目集成复验。该按钮不会创建任务、工单、合并或采用。

切换实验或项目后，请显式重读相应材料。发送期间面板控件会禁用。同一份证据的在途读取可以正常完成；切换选择或窗口会丢弃旧正文。

继续阅读：[创建正式开发任务](../development/tasks.md) · [从原证据生成报告](../review/evidence-reports.md)。
