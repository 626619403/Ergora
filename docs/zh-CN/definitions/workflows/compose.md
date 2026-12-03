# 组合与冻结工作流

[English](../../../definitions/workflows/compose.md) · 简体中文 · [文档目录](../../../README.zh-CN.md)

工作流包将精确版本的专家或子工作流组合成有界 DAG。结构审查模板可独立使用，也可将结构、正确性与测试价值模板并行组合并串接执行模板。结构父链决定继承；工作依赖只通过具名端口传递数据。

`composition` 提供静态检查、不可变版本库、完整预览、可携带的静态组合包与显式单叶调用。预览不调用模型；`run-input` 可将准备好的输入传给所选后端。正式开发沿用[六阶段流程](../../development/tasks.md)；审查阶段支持带显式 all-join 汇合屏障的嵌套只读串并行分支。配置方式见[正式任务的准备与冻结](../../development/preparation.md)，只读审查数据端口见[工作流合同](contracts.md#正式只读审查的数据端口)，专长写者分配见[专长写者与原工作单元](contracts.md#专长写者与原工作单元)。

Web 控制台的“Agent 与组合库”复用同一版本库、导入与预览用例，无需先登记项目。选择精确工作流版本，检查由根声明初始化的静态上限后显式预览，即可查看每个实例的结构父链、前序依赖、具名端口、完整资源来源与装配提示；见[在页面浏览与预览定义](#在页面浏览与预览定义)。静态上限不构成项目授权，后端字段仅为请求。页面下载的定义 JSON 与预览 JSON 用于阅读和比较；分享完整资源与精确依赖请使用下文的 `export`、`prepare-manifest` 或[固定当前预览到持久控制目录](#固定当前预览到持久控制目录)。标准正文可在页面[明确修订](revisions.md#在页面修订工作流)；嵌套画布与正式交接见[工作流修订指南](revisions.md#查看已发布的嵌套关系图)。

## 检查选定的执行路由

在定义控制台使用可选的**检查选定执行路由**字段，或向现有预览命令传入 `--admission execution.json`。下例选择独立图路由并提供实际的根端口值与提示容量：

```json
{
  "route": "standalone-graph",
  "project": "my-project",
  "inputs": {"task": "审查原始候选"},
  "max_prompt_bytes": 100000
}
```

```bash
ergora workflow preview structure-review 1.0.0 \
  --grant ./preview-grant.json --admission ./execution.json
```

对于 `standalone-graph`，使用与 `ergora workflow run` 相同的端口值和上限。同时提供 `manifest` 与 `manifest_digest` 可对照当前预览校验特定冻结目录。可选的 `timeout`、`recoverable`、`pause_before_route` 和 `codex_config` 选择对应图选项。图门禁检查已知后端配置，并编译叶输入直接由根转发的提示；依赖生产者或条件跳过的叶保留其执行期准入检查。报告展示精确静态阻塞点以及已准入叶请求的后端与模式。输出位置、模型认证与后端实时就绪属于实际执行路径。

要预览有界的 Python 固定审查跟进，提供包含 `branch`、`manifest`、`manifest_digest` 和 `inputs` 的 `fixed_follow_up`，并选择原 `pause_before_route` 与 `recoverable: true`。预览使用与 `run_graph` 相同的本地准入检查，报告所选分支、manifest 摘要、grant 摘要、inputs 摘要与输出投影。与子实例绑定的错误保留子路径。批准与原 Job 的实时检查仍属于执行所选跟进的步骤。

对于 `formal-task`，提供 `project`、其 `revision` 以及 `task preview` 使用的完整任务 `definition`，并在定义中使用同一图的 manifest。报告按正式任务的原资料校验规则检查所选工单快照、Skill 与记忆，展示选定的正式路由或精确受阻实例。准备、批准后工作、集成、验证与审查仍由原正式执行器承担。

对于 `single-leaf`，提供 `project`、准备好的输入 `directory` 及其经校验的 `input_digest`。可选的 `mode`、`backend`、`model`、`backend_reason` 和 `codex_config` 复用现有 `check-input` 选项。预览针对该精确输入运行这些本地准入检查。

响应分别展示必需绑定、所选能力与 `runtime_status`。缺少输入字段时报告可能显示 `not_checked`；`not_queried` 表示预览未联系运行中的服务或模型。`composition` 对象保留原精确图与预览摘要；留空该选项则直接返回原图响应。

导入、预览与 manifest 冻结提供静态图产物。[运行独立工作流图](#运行独立工作流图)显式运行受支持的只读图。一般 Repeat 与任意混合节点图执行尚未实现。已登记设计策略目前仅存储要求并显式拒绝不支持的执行；可信人类通道不可用。仅用于检查的[来源日志记录](../../development/design-and-approval.md)不授予执行权；有限训练控制器须经[明确授权](../../training/controllers.md)。参见[当前计划](../../PLAN.md)、[设计策略执行门禁](../../../../src/ergora/development/design.py)与[训练控制器门禁](../../../../src/ergora/training/cycles.py)。

## 运行独立工作流图

创建普通本地项目并使用完整 manifest 及其摘要。提供键名与根输入端口完全一致的 JSON 对象；声明了 `task` 的根可使用 `{"task":"阅读提供的结构并总结依赖关系。"}`。

```bash
ergora workflow run my-project ./complete-manifest --manifest-digest MANIFEST_DIGEST \
  --inputs ./graph-inputs.json --directory ./original-graph-run --max-prompt-bytes 150000 --timeout 300
```

命令在声明的依赖满足且冻结的项目、根及祖先并发上限允许新调用时，调度只读、纯文本 Agent 叶。存在空闲槽位时，后继节点可在无关分支仍在运行时启动。嵌套工作流通过声明端口传递数据。每个 Agent 叶以完整结构化答复作为 `result`，all-join 按精确实例路径映射全部声明前序的输出。

图协调器在启动前将每次原 Agent 尝试及 run ID 记录到 `run.json`，然后再次核对当前停止信号、已完成调用与结果容量。在 Agent 运行器启动前被停止的尝试记录为 `not_dispatched`。整张图共用一个截止时间。默认情况下失败会围栏新派发；全局取消或超时也会围栏派发。围栏生效后，协调器等待原进程所有者回收在途调用。Ctrl+C 通过这些所有者请求取消；Linux/WSL2 上的 SIGTERM 沿同一路径处理。

在所选目录读取 `run.json` 可查看原 manifest、输入、已尝试 Agent run ID 与具名输出。用 `ergora run graph leaf` 读取每个原叶，包括失败或中断图中已完成的叶。整图最多保留 8 MiB 完整校验过的叶结果，最终输出上限也为 8 MiB；超过任一上限会使图失败，同时保留原叶记录。`ergora workflow run` 要求尚未使用的新目录；失败、取消或超时的图返回非零退出码。

在图中读取 Python 评审热点时，声明能力为 `review.hotspots` 的 `tool` 节点，将其 `request` 端口绑定到根输入，并传入 `ergora run review prepare` 返回的绝对 `directory` 与 `packet_sha256`。启动 `workflow run` 时传入 `--allow-tool review.hotspots`。`result` 端口返回与 `ergora run review hotspots` 相同的有界报告，`authority_effect` 为 `none`。评审包移走后仍可用 `ergora run graph inspect` 核对原始已保存报告。工具节点走未启用 `--recoverable` 的独立图路径。 [ForgeKernel 能力](../../agents/forgekernel.md#在工作流中生成候选)

### 在声明的分支失败后继续独立工作

仅使用 Agent、子工作流与 all-join 且不含 FlowMap 门控的独立 Workflow 根可包含以下声明。示例中根有直接 Agent `dependency`，以及依赖它的 all-join 输出 `review`；其余根输出 `structure` 为必需项。

```json
{
  "completion": {
    "continue_after_failure": ["dependency"],
    "optional_outputs": ["review"]
  }
}
```

对具名 Agent，协调器在核实其原进程正常退出且退出码在 1 至 255 之间后可以继续；失败尝试保留在记录中，退出码与原运行摘要记入 `original_failure`。对该 Agent 的硬依赖会阻塞消费者，独立分支在原截止时间内收尾。其他失败（包括无效结果或无法确认原身份）仍会围栏新工作；STOP 与到期适用于整张图。

若所有必需输出均可用，图返回 `succeeded` 并发布每个可用的具名输出。被原失败阻塞的可选端口不出现在 `outputs` 中，其生产者与失败实例列在 `unavailable_outputs` 中。本例中 `structure` 可用而配对的 `review` 未完成。若 `review` 是必需端口，图返回 `failed`，但原结构结果仍可按其 Agent run ID 读取。正式审查沿用其候选绑定的职责；详见[工作流合同](contracts.md#静态必需与建议审查声明)。

### 观察原图运行

运行中断或回复丢失后，使用原控制目录、项目、运行目录和 manifest 摘要进行只读检查。命令以只读模式打开现有控制数据库；SQLite 在共享读取期间可能创建或更新 WAL 协调边车文件，但命令不会向项目记录或图回执写入数据，也不会迁移数据库。

```bash
ergora --home ROOT run graph inspect PROJECT DIRECTORY --manifest-digest SHA256
```

读取器校验冻结 manifest，并按预留顺序报告根身份、已保存的 `run.json` 状态与摘要、记录的输出端口名以及 Agent 尝试。每条尝试包含预留输入身份以及对原 Agent 运行、输入、提示与结果的独立观察（例如已保存的 `attempted` 条目可能对应已观察到的 `succeeded` Agent 运行，而图回执仍为 `incomplete`）。对省略的可选输出，读取器对照冻结依赖图检查生产者与已记录失败，报告原尝试是否佐证原因。完整结果正文请按原 Agent run ID 读取；见[叶调用指南](leaf-calls.md#按精确-id-读取原组合运行)。

在 `route_decisions` 中，`corroborated` 的自动选择匹配冻结分支列表与原分析器的经校验结果；经佐证的监督选择还会对照该建议与检查点核对原操作员决定。对 `verify-evidence`，报告展示图记录的定位器与证据状态，原原生回执标记为 `not_queried`。逐叶的 `original_run.process_start` 展示原 Agent 运行的历史直接子进程观察；图级 `process_start` 与 `stop_and_cleanup` 报告 `unknown`。检查仅用于观察；当更多证据可用时使用相同标识重复读取。

对可恢复运行，`recovery.authorization.state: corroborated` 表示保存的授权与所选图、原目录、控制目录及锁文件身份一致。`recovery` 段还报告原/当前项目修订、时钟与停止观察，以及已保存的终态。无效时钟数据报告 `recovery.clock.state: invalid`，无法比较当前启动周期时报告 `unknown`。即使无法比较启动周期、已到期或已完成，有效的已保存证据仍可读取。

`recovery.fixed_check` 检查本地尝试与完成见证身份，并报告已保存的 `read_cutoff`。若协调器在无锁读取的两次观察之间推进，其 `recorded_complete` 状态可能与捕获的 `attempted` 进度同时出现。原原生回执为 `not_queried`，`recovery.owner_activity` 保持 `unknown`。`run graph recover` 会在原锁保护下重新检查准入；见[恢复中断的图](#恢复中断的图)。

### 恢复中断的图

在 Linux/WSL2 上首次启动时传入 `--recoverable`。该模式支持只读纯文本 Agent 叶、嵌套工作流、all-join、类型化 `choose-agent` 路由以及[固定检查门控审查图](#恢复固定检查门控的审查)。使用 manifest 中的后端绑定并省略 `--codex-config`。首次启动会保存原图输入、manifest 与同启动周期预算，并持有协调器锁。

```bash
ergora workflow run PROJECT ./complete-manifest --manifest-digest MANIFEST_DIGEST \
  --inputs ./graph-inputs.json --directory ./original-graph-run --max-prompt-bytes 150000 \
  --timeout 300 --recoverable
```

若协调器中断并留下 `incomplete` 状态，先检查原目录，再用相同的控制目录、项目、目录与 manifest 摘要继续；见[观察原图运行](#观察原图运行)。

```bash
ergora run graph recover PROJECT ./original-graph-run --manifest-digest MANIFEST_DIGEST
```

恢复先获取原协调器锁并校验控制目录，再以可写方式打开 State。它会核对已保存的项目修订、manifest、输入、剩余预算与原叶证据，并将每项预留与持久的发送前记录相互佐证。已验证成功的叶输出由其原尝试和 Agent run ID 重建。对[声明的分支失败](#在声明的分支失败后继续独立工作)，恢复对照原运行、输入与提示核验预留叶，并在图已观察到失败时比对记录摘要。只有此前未预留的叶可以启动，原截止时间与结果上限仍生效。

对自动 `choose-agent` 路由，恢复从分析器经校验的原结果推导所选分支或 `none`；对[监督路由](#决定是否采用建议的后续专家)，还会核验原检查点并应用已保存的操作员决定。任何不匹配都会阻止恢复。恢复会在准备或派发所选分支前保存有效决定；若依赖工作已被准备或预留但缺少决定，恢复会被阻止。条件分支仅在被选中且此前未预留时才可启动；all-join 保留未选分支的跳过状态。详见[条件 Agent 路由合同](contracts.md#条件-agent-路由)。

命令会拒绝仍在运行中的协调器、已终态或已显式停止的图、已过期或无效的原时钟，以及存在未决或不一致证据的预留叶。请保留原目录与 ID 用于回读。

### 决定是否采用建议的后续专家

在 Linux/WSL2 上，向原 `ergora workflow run --recoverable` 命令添加 `--pause-before-route root/choose`，使用冻结图中某个 `choose-agent` 节点的精确实例路径。当分析器建议启动某位专家时，图会暂停该路由，同时在原权限、并发与截止时间下继续运行独立工作；可运行工作收尾后以退出码 0 返回 `awaiting_route_decision`。若分析器建议 `none`，选择器自动完成。

用 `run graph inspect` 获取 `recovery.route_checkpoint.sha256` 与原建议，按原 run ID 读取分析器结果后，在原图上记录决定：

```bash
ergora run graph recover PROJECT ./original-graph-run --manifest-digest MANIFEST_SHA256 \
  --route-checkpoint CHECKPOINT_SHA256 --route-action follow-up
```

选择 `follow-up` 采用原建议，选择 `finish` 跳过条件专家；若改选检查点 `eligible` 列表中的其他冻结专家，使用 `--route-action select --route-branch root/structure`。固定的固定检查审查子图仍要求原建议与 `follow-up`。决定沿用原项目、manifest、输入、权限与截止时间；等待期间原时钟持续计时。

回复丢失后先检查原目录。只要原图仍可恢复，`awaiting` 检查点接受相同的动作、分支（若选中）与摘要。`decided` 检查点携带已保存的动作与摘要；若原图仍可恢复，普通 `run graph recover` 可继续恢复该动作。终态图继续通过 `run graph inspect` 读取。

对于有界的 Python 跟进，可在初次准入时向 `ergora.agents.graphs.run_graph` 传入 `fixed_follow_up=PinnedFixedReview(branch, manifest, manifest_digest, inputs)`，并配合 `recoverable=True` 与原 `pause_before_route` 实例。选择一个预声明分支、一个精确的固定检查审查 manifest 及其匹配的 `task` 与 `check` 输入；该检查必须已有通过的原回执。同一监督者决定在原授权、截止时间与停止权威下选择该子图。恢复原父图即可找回经佐证的终态子图及其具名输出；用 `run graph inspect` 读取子回执、编译后的输出投影与原 Agent 尝试。已核验的终态失败保留状态，未完成子图保持未决。

#### 确认一次打包咨询

配合 `--recoverable` 与原 `--pause-before-route` 实例使用 `--packaging-consultation`。冻结一张根 `task` 输入结构审查者的图，为一个依赖审查者配置一条 `choose-agent` 分支，并将其 `task` 端口绑定到结构审查者的原结果；在对应角色中选用完整随包引用 `ergora-structure-reviewer@1.0.4` 和 `ergora-dependency-reviewer@1.0.2`。根任务以字符串提供原 `input_id`、`candidate_id`、`candidate_import` 和 `pyproject_excerpt`。该咨询核实一次急切导入是否会使独立 CLI 安装强制依赖 `temporalio`。

通过 `run graph recover` 批准原路由检查点。图对照冻结问题核验请求并确认原输入、提示与结果，再记录请求并预留专家；专家接收所选字段与稳定请求 ID。图确认匹配的原专家证据并记录决定后，才使依赖输出可用。在 `run graph inspect` 的 `packaging_consultation` 中可连同原叶回执一并读取发出的请求与已核验的答复决定。若已完成图的答复回执缺失，检查会将咨询报告为缺失，同时仍展示历史图与叶结果。原专家结果也可通过 `run graph leaf` 读取。原图截止时间与 STOP 覆盖请求、专家与依赖输出。

### 读取原始固定验证证据

对于包含 `verify-evidence` 节点的 Workflow 图，使用已登记项目运行同一命令，并通过声明的根输入提供原固定验证定位器，填入原 verify 作业的 Activity 调度事件 ID、候选 SHA 与回执 SHA256。下例假定图声明了 `source` 端口；见[读取原作业回执与文本证据](../../development/run-and-recover.md)。

```json
{
  "source": {
    "task_id": "TASK_ID",
    "run_id": "RUN_ID",
    "event_id": 42,
    "candidate_sha": "CANDIDATE_SHA",
    "receipt_sha256": "RECEIPT_SHA256"
  }
}
```

将占位符和示例事件 ID 替换为原运行的实际值。读取需要该项目的原 Linux/WSL2 参考安装、Temporal 历史与作业文件。一次候选证据读取可在原图截止时间内与依赖就绪的 Agent 调用并行等待。协调器先记录经核验的证据再将其输出到 `result` 端口；停止时会等待原读取器收尾再返回。图回执在 `verification_reads` 中记录每个原定位器及读取结果。正式验证、批准与候选发布继续由原所有者负责；节点与端口合同见[原始固定验证证据](contracts.md#原始固定验证证据)。

### 用已完成的固定检查门控建议性审查

在 Linux/WSL2 上创建一个包含 `verify-fixed-check` 门控与恰好一个随包 `ergora-correctness-review@1.0.4` 子节点的 Workflow 根。子节点依赖该门控并原样转发根 `task`。将该片段加入带自身身份、描述、资源、只读权限与上限的根定义中；`engineering-review` preset 会安装该固定子节点。见[保存和分享完整组合](#保存和分享完整组合)。

```json
{
  "schema_version": 1,
  "inputs": ["task", "check"],
  "outputs": {
    "proof": {"node": "verify", "output": "result"},
    "result": {"node": "correctness", "output": "result"}
  },
  "nodes": [
    {"id": "verify", "operation": "verify-fixed-check", "depends_on": [],
     "inputs": {"source": {"input": "check"}}},
    {"id": "correctness", "ref": {
       "kind": "workflow", "id": "ergora-correctness-review", "version": "1.0.4",
       "digest": "79bc931c3be6088a0ae48feceb4204058b98826808f5f6b5361a99e4bb0677e4"
     }, "depends_on": ["verify"], "inputs": {"task": {"input": "task"}}}
  ]
}
```

使用该门控 manifest 的精确路径与摘要、叶 `root/correctness/review` 以及已导出候选的本地审查包授权固定检查，通过 `task candidate-check` 与已登记执行器单独运行。用同一审查包和 manifest 准备图任务，再按操作 ID 读取原检查状态；见[运行已登记固定检查](../../development/run-and-recover.md)。

```bash
ergora run review prepare-graph-task ./review-packet --source-sha256 PACKET_SHA256 \
  --manifest ./gated-review-manifest --manifest-digest MANIFEST_DIGEST > ./review-task.json
ergora run development candidate-check-status PROJECT OPERATION_ID > ./fixed-check-status.json
```

创建恰好包含两个字段的 `graph-inputs.json`：将返回的 `task` 对象原样写入 `task`；在 `check` 中复制检查状态的原 `operation_id`、`request_file_sha256`、`job_sha256` 与 `candidate_sha`。对于已完成检查，要求 `succeeded`、`cleanup_confirmed: true` 且 `stop_requested: false`，并填入精确的 `receipt_sha256` 与 `fixed_results_sha256`。

对于处于 `queued` 或 `attempted` 状态的已授权检查，使用同一 `check` 对象的等待形式，以 1 至 3600 的整数 `wait_seconds` 替代两个终态摘要：

```json
{
  "operation_id": "OPERATION_ID",
  "request_file_sha256": "REQUEST_FILE_SHA256",
  "job_sha256": "JOB_SHA256",
  "candidate_sha": "CANDIDATE_SHA",
  "wait_seconds": 120
}
```

已登记执行器监听器运行原 Job，门控在原图截止时间与请求等待窗口的较早者前持续观察。该 Job 保留原授权、尝试与时钟；若要停止它，须使用原操作 ID、Job 摘要和 `--confirm` 显式调用 `task candidate-check-stop`。

```bash
ergora workflow run PROJECT ./gated-review-manifest --manifest-digest MANIFEST_DIGEST \
  --inputs ./graph-inputs.json --directory ./gated-review-run --max-prompt-bytes 1000000 --timeout 300
```

门控对照精确候选、回执、已授权项目修订、manifest、叶以及从保存审查包重建的任务校验原终态证明。超时、停止、未知结果以及缺失或不匹配证据都会阻塞审查者。图的 `proof` 输出记录已核验的回执与固定结果摘要以及审查输入身份；独立的 `result` 输出承载对未改任务的单次建议性审查。用 `ergora run graph leaf` 检查其保存的 Agent 证据。检查启动与恢复权仍归原检查所有者；见[观察原图运行](#观察原图运行)。

#### 恢复固定检查门控的审查

使用上述精确门控 manifest 并以 `--recoverable` 启动，提供含两个终态摘要的已完成 `check` 对象或已授权 Job 的等待定位器。若协调器丢失，可在满足以下条件时于同一控制目录与运行目录中恢复：

```bash
ergora run graph recover PROJECT ./gated-review-run --manifest-digest MANIFEST_DIGEST
```

若已保存通过证明，恢复会在首次门控观察记录的截止时间与原图截止时间约束下，通过原原生读取器重新校验原 Job、回执、报告、已确认清理以及它们与已授权项目修订、候选、审查包、manifest 与审查任务的绑定。随后未预留的审查者可在剩余原图预算内启动；此前已预留的审查者则须有经校验成功的原结果。

若该证明来自等待过程，恢复会使用同一 Job 的已完成查询，并固定到证明中捕获的回执与报告摘要；图保留原等待定位器与已保存的 `proof` 值。

原生证明读取器可能在协调器退出后继续存活并持有原图锁，此时恢复可能在该读取器退出前被拒绝，且原截止时间仍然有效。若图进度仍显示 `attempted`，仅当不存在已准备的依赖输入或预留时，恢复才可依据匹配的持久完成见证进行对账。

未完成的等待可在 `run graph recover` 获取原锁后继续。原持久等待尝试必须匹配已保存的 `attempted` 进度，且目录中不得存在完成记录、已准备的依赖输入或预留。恢复在首次观察截止时间与原图截止时间约束下以只读方式观察同一已授权 Job，并在准备审查者前持久记录通过证明。缺失或不匹配的尝试、部分或不匹配的证明、停止或截止时间到期均会阻塞恢复。

原执行器保留固定检查 Job 的执行、停止与清理权。正式 `verify-evidence` 使用普通独立执行。见[观察原图运行](#观察原图运行)。

### 选择后续 Agent

在 ID 为 `conditional-review`、版本为 `1.0.0` 的 `workflow.json`（`schema_version: 1`）中使用以下片段，并保留常规根描述、资源、只读权限与上限。将每个示例 `ref` 替换为已导入 Agent 的精确 ID、版本与包摘要；在分析器指令中说明如何在 `artifacts.route` 中选择 `structure`、`dependency` 或 `none`。两位审查者均以根任务为输入。见[创建与修改 Agent 定义](../agents.md#创建与修改定义) · [条件 Agent 路由合同](contracts.md#条件-agent-路由)。

```json
{
  "schema_version": 1,
  "inputs": ["task"],
  "outputs": {"findings": {"node": "gather", "output": "result"}},
  "nodes": [
    {
      "id": "analyze", "depends_on": [],
      "ref": {"kind": "agent", "id": "route-analyzer", "version": "1.0.0", "digest": "ANALYZER_DIGEST"},
      "role": "inspector", "permissions": {"read": ["definitions"], "write": [], "shell": false, "network": []},
      "inputs": {"task": {"input": "task"}}
    },
    {
      "id": "select", "operation": "choose-agent", "depends_on": ["analyze"],
      "inputs": {"source": {"node": "analyze", "output": "result"}},
      "branches": ["structure", "dependency"]
    },
    {
      "id": "structure", "depends_on": ["select"],
      "ref": {"kind": "agent", "id": "structure-reviewer", "version": "1.0.0", "digest": "STRUCTURE_DIGEST"},
      "role": "reviewer", "review_requirement": "required",
      "permissions": {"read": ["definitions"], "write": [], "shell": false, "network": []},
      "inputs": {"task": {"input": "task"}}
    },
    {
      "id": "dependency", "depends_on": ["select"],
      "ref": {"kind": "agent", "id": "dependency-reviewer", "version": "1.0.0", "digest": "DEPENDENCY_DIGEST"},
      "role": "reviewer", "review_requirement": "required",
      "permissions": {"read": ["definitions"], "write": [], "shell": false, "network": []},
      "inputs": {"task": {"input": "task"}}
    },
    {"id": "gather", "join": "all", "depends_on": ["structure", "dependency"]}
  ]
}
```

在 `./preview-grant.json` 中提供预览授权后，导入、预览精确定义并冻结完整 manifest，将 `verify-manifest` 返回的 `digest` 填入 `MANIFEST_DIGEST`，并在 `./graph-inputs.json` 中于 `"task"` 键下提供任务正文：

```bash
ergora workflow import ./conditional-review
ergora workflow preview conditional-review 1.0.0 --grant ./preview-grant.json
ergora workflow prepare-manifest conditional-review 1.0.0 --grant ./preview-grant.json --directory ./conditional-review-manifest
ergora workflow verify-manifest ./conditional-review-manifest
ergora workflow run my-project ./conditional-review-manifest --manifest-digest MANIFEST_DIGEST \
  --inputs ./graph-inputs.json --directory ./conditional-review-run --max-prompt-bytes 150000 --timeout 300
```

在原 `run.json` 中读取 `route_decisions` 与汇合后的 `findings`；`none` 决定将两条分支均标记为跳过。此操作通过独立图路由执行；详见[条件 Agent 路由合同](contracts.md#条件-agent-路由)。

## 使用内置领域组合

仅安装 wheel 即可导入默认专家及其全部子工作流，无需下载仓库示例、调用模型或启动服务：

```bash
ergora workflow presets
ergora workflow install-preset repository-governance
ergora workflow install-preset large-change
ergora workflow install-preset training-optimization
ergora workflow install-preset training-optimization-specialists
ergora workflow install-preset refactoring
ergora workflow install-preset optimization-performance-diagnosis
ergora workflow install-preset training-flow-map
ergora workflow install-preset evidence-report
ergora workflow install-preset optimization-report
ergora workflow install-preset pretraining-review
ergora workflow install-preset posttraining-review
ergora workflow install-preset engineering-review
ergora workflow show ergora-large-change-template 1.1.12 --material
ergora workflow agents show ergora-server-implementer 2.0.3 --material
```

[训练代码审查](../../review/training.md)在通用三路审查基础上增加领域专家，并将独立叶调用与正式 all-join 审查分开说明。

[证据报告作者](../../review/evidence-reports.md)提供独立只读 `root/author`，依据完整提供的材料生成 Markdown 与静态自包含 HTML 阅读视图；它复用 manifest 以及[单叶输入与原运行读取器](leaf-calls.md)，不采集证据、不执行前驱，也不授予批准。

`presets` 读取随包内容而不创建 State。`install-preset` 按依赖顺序导入精确版本；重复安装保持同一身份，并拒绝在已有 ID/版本处写入不同内容。每个定义原子发布，但整套安装不是跨库事务，中断后可重试。安装不修改项目绑定或权限，不安装或认证 Agent CLI，也不授予执行或批准权限。默认库的权威资源位于 [data/presets](../../../../src/ergora/data/presets/presets.json)；替换专家与子模板沿既有 export/new-version/import 流程执行。已发布对象与冻结示例保留原身份，当前源码修订发布为新版本。

|组合|根 ID/版本|默认关系与支持用途|
|---|---|---|
|repository-governance|`ergora-governance-template@1.1.11`|共享模块/校验/协调者盘点与规划 → 并行知识地图与架构回归工作 → 可信集成/验证与三路审查；11 个模型槽位|
|large-change|`ergora-large-change-template@1.1.12`|共享模块/校验/协调者盘点与规划 → 当前契约 → 并行服务端/客户端工作 → 集成验证 → 可信集成/验证与三路审查；13 个模型槽位|
|training-optimization|`ergora-training-proposal@4.2.19`|只读五叶通用基线提案（`coverage.kind: generic-base`，`active_specialist_leaves: 0`，`recommended_preset: training-optimization-specialists`），包含经校验的 FlowMap 交付至性能诊断、独立实验设计、kernel 评估与测量审查；支持独立交接与显式单叶调用，详见[专家提案](../../training/proposals.md)|
|training-optimization-specialists|`ergora-training-specialist-proposal@1.0.1`|只读七叶四级专项提案（`coverage.kind: specialist-fanout`，`active_specialist_leaves: 4`）：运行时探针（`root/probe/inventory`）、四个并行领域筛选叶（`root/specialists/{kernels-compile,moe-comm,parallel-memory,pipeline-schedule}`）、跨域实验综合（`root/design/synthesize`）与独立测量审查（`root/measurement/review`），无损覆盖全部十九个规范方向，详见[可选实验专家提案](../../training/proposals.md#可选实验专家提案)|
|refactoring|`ergora-refactoring-template@1.3.11`|共享模块/校验/协调者盘点与规划 → 串行重写/兼容工作 → 可信集成/验证与三路审查；11 个模型槽位，正式任务类型沿用 large-change，组合任务定义（`schema_version: 1`）|
|optimization-performance-diagnosis|`ergora-opt-performance-diagnosis-proposal@1.2.4`|受限症状/兼容读取专家与本地测试设计及测量提案；实际 profile 采集仍归原所有者|
|training-flow-map|`ergora-training-flow-map`|只读 `root/map` 独立产出算法/执行依赖图谱、状态生命周期与可证伪冗余假设；不自动触发下游专家或训练执行|
|evidence-report|`ergora-evidence-report`|只读 `root/author` 生成绑定来源的 Markdown/静态 HTML 报告；保留原证据、运行记录与独立审查/放行|
|optimization-report|`ergora-optimization-report`|同一只读作者接口，附专用优化 Skill 与完整模板上下文：源码流程/冗余 → 可比结果 → 诊断/决定；仅使用明确提供的证据|
|pretraining-review|`ergora-pretraining-review` 1.1.10|原通用三路审查并列预训练专家，required/all-join；四叶共同继承共享报告与完成前核验合同；领域叶可独立调用|
|posttraining-review|`ergora-posttraining-review` 1.1.10|原通用三路审查并列后训练专家，required/all-join；四叶共同继承共享报告与完成前核验合同；领域叶可独立调用|
|engineering-review-orthogonal|`ergora-orthogonal-review@1.0.0`|只读四叶正交工程审查（`architecture`、`code-quality`、`correctness`、`test-quality`），required/all-join，内置自包含 `text-only` 审查 Skill|

`engineering-review` 目录导入 `ergora-delivery-review@1.2.9` 以及可选的性能、资源生命周期、依赖、安全与测量审查者，默认仍保留三支核心分支。[五成员修订示例](../../../../examples/composition/pr-review-selected/README.md)在冻结前选入性能与资源生命周期审查者，将全部所选成员保持为 required，并记录完整源码输入、只读权限、模型下限与监督者后续交接。独立源码调用每次运行单个叶；源码报告要求包含全部已声明叶。正式开发继续使用既有 ReviewDAG、候选、固定调用槽位、原时钟与清理所有者。训练根的所有领域与通用叶均继承各自外层根的报告合同；回复合规性与 schema/决定覆盖率分别核对。

冻结前，监督者按任务选择成员与依赖。在开发中，为每个已批准工作单元指派具名负责人、写入范围、依赖与验收标准；在 PR 审查中，按适用范围与所需证据选择审查者。派发已授权的就绪工作，在现有写权限范围内将负责人、状态、受影响文件、阻塞点、下一步以及原 Job 或运行 ID 写入持久任务清单。会话丢失后须按原身份对账外部 Job，保留正式所有者批准、冻结候选、授权、预算、截止时间、STOP 与清理约束。训练优化的人员配置见[优化 Skill](../../../../src/ergora/data/presets/workflows/ergora-training-proposal/skills/ergora-bottleneck-optimization/SKILL.md#specialist-execution-and-supervision)。

[AI 助手委派上限](../../../../src/ergora/data/presets/workflows/ergora-training-proposal/skills/ergora-bottleneck-optimization/SKILL.md#ai-helper-delegation-limit)保留原监督者的相关并行专家阵容；其余每个 AI Agent 在其原协作周期内最多创建一名不同的直接助手，且该助手不得再创建 AI 子代理。续接同一助手仍消耗原预算；新的任务 ID、别名、重试或已完成助手均不重置该上限，进一步需求回交监督者处理。该规则约束 AI 发起的委派，而非操作系统/训练进程或对已冻结图的可信调度，也不新增任何子进程派发能力或运行时强制接口。

请遵循[审查范围与粒度指南](../../review/invoke-and-aggregate.md)：日常专家按当前目标所需自检，独立代码质量审查覆盖连贯的集成/合并批次。准备、环境绑定、文档和小修不各自配备常驻或独立审查者。所选原 FinalReviewDAG 即该批次的审查安排，避免叠加同轴外部层；保留实际必需的测试、证据与门禁，在同一批次内解决发现并释放审查者。

开发组合共享 `ergora-delivery-review`，引用结构、正确性与测试价值三份可独立使用的子模板。每位专家拥有独立初始指令、专长与 Skill，沿各自结构父链装载完整材料。内置专家默认使用 Codex `gpt-6.2-sol` 并强制检查[定义下限](../agents.md)，逐实例覆盖必须满足下限。调用准入仍核验可用性与认证；同后端选择遵循多样性策略并记录原因。

交付祖先提供语义所有权、当前接口、暴露失败的检查、最小提交范围与候选绑定证据等开发规则，每位写者在返回前自检所负责改动。三个开发 preset 共享同一准备默认阵容：`ergora-refactoring-engineer` 担任模块专家，`ergora-compatibility-validator` 担任兼容校验专家，以及各组标准协调者；每组含 3 个实际模型叶。其 Agent 级规划下限为 `gpt-6.2-sol/max`，同样适用于这些可复用 Agent 的工作调用。任务特定的专家选择须在冻结前显式修订，仅凭任务类型名不会切换共享图。[开发专家示例](../../../../examples/composition/development-specialists/README.md)通过真实回执发布跨端修订，共 5 盘点 + 5 规划 + 4 工作 + 3 审查 = 17 槽位。新增必需或建议审查叶会按实际数量增加有限预算。

在显式预览授权下，按[保存和分享完整组合](#保存和分享完整组合)执行 `prepare-manifest` 并代入上述根 ID/版本。正式开发选择沿用[work-units](contracts.md#专长写者与原工作单元)，在所选原生实例内使用 `root/development/work` 与 `root/development/review`；单元 ID 直接映射到同名叶（如 `contract` → `root/development/work/contract`）。通过 `templates copy` 获取的领域输入包含对应单元 ID、路径与依赖；更改单元关系时须同步修订对应工作子模板。工作区写调用仍要求每位写者显式选择受信任的 `current-container`，导入组合不会自动选择该边界。

`refactoring` 使用[原生六阶段选择](../../development/preparation.md#使用重构配方)：实例为 `root/development`，内部包含 work/review，准备阶段也由独立专家会话执行。其[完整任务示例](../../../../examples/composition/refactoring/task.example.json)提供任务定义、单元分配、预算与显式写者信任，需替换为真实基线、调用方、范围、验收标准与 manifest。父 Skill 提供仓库约定、真实调用方与测试接缝指导；原任务类型保持不变。目录中的 `development` 类别标签表示原生六阶段开发预设，实际执行合同由任务定义决定。图形化任务向导可选择原生六阶段以及[准备与预算](../../development/preparation.md)。

训练组合的 `root/analysis/design`、`root/analysis/profile`、`root/kernel/assess` 与 `root/measurement/review` 支持[单叶调用](leaf-calls.md#调用准备好的叶)；操作员须在任务文件中提供完整工作负载、基线及前驱输出。独立 `run-input` 不执行图前驱。生成的提案/代码文本及模型审查既非实验结果，也非采用批准。真实 CPU/GPU 工作、Forge 候选与测量仍使用[训练概览](../../training/overview.md)所述的原可信运行器与门禁。目录中的 `runtime` 描述本发行支持的使用范围，不证明后端、服务或硬件已就绪。

当前训练根包含源码流图、跨域规划与诊断、kernel 实施评估、独立测量审查以及库/环境选择。所有叶保持只读且 `shell=false`、`network=[]`；带 Skill 附件的调用需使用受支持的 task-MCP。[独立提案路由](../../training/proposals.md)在派发诊断前检查原 FlowMap 并保留独立设计结果，将原始任务与完成分析传给 kernel，再将原始任务、流图、分析与 kernel 评估传给测量审查。提案将异构验证、环境兼容性与实测收益留给各自的原证据所有者。

如需在不改动五叶 `training-optimization` 基线的前提下开展多领域并发筛选，`training-optimization-specialists`（`ergora-training-specialist-proposal@1.0.1`）提供了面向 `text-only` 模式自包含且紧凑的七叶四级工作流，并通过 `ergora workflow presets`（`workflows.presets()` 与只读辅助 `workflows.preset_coverage()`）透出经类型校验的 `coverage` 声明。其中 `training-optimization` 声明 `coverage.kind: "generic-base"`（`active_specialist_leaves: 0`，`recommended_preset: "training-optimization-specialists"`），`training-optimization-specialists` 声明 `coverage.kind: "specialist-fanout"`（`active_specialist_leaves: 4`，`min_specialists: 1`），将全部十九个规范方向 1 对 1 无损映射至 `root/probe/inventory`（`4`）、四个并行 `root/specialists/*` 领域叶（`3 + 3 + 6 + 1`）与 `root/measurement/review`（`2`）。全图采用互不碰撞的人读前缀（`R/F/K/C/P/S/D/M`，机器权威引用绑定 `producer leaf/run/round + local ID`）、无权限副作用的 `advisory_blocker_handoffs`（`authority_effect: "none"`）以及显式 `proposal-readiness` 与 `measured-adoption` 两阶段审查边界，全部七叶严格只读。

面向[十六个优化方向与三个支持角色](../../../../src/ergora/data/presets/workflows/ergora-training-proposal/skills/ergora-bottleneck-optimization/SKILL.md#sixteen-optimization-directions-and-three-support-roles)的十九个 `optimization-*` 方法 preset 在 `root/specialist` 选择定向专家，并配备 `root/design` 与 `root/measurement/review`。Profiling 与性能诊断复用同一证据分析专家但配以不同主题指令，kernel 复用 kernel 设计者，其余方向使用各自的专家定义与完整方法。低精度方向在分析与测量之间保留 `root/kernel`，且测量要求其完整结果。

单独的方向根仅构成定向主题提案。[所选 MoE 示例](../../../../examples/composition/optimization-selected-moe/README.md)使用固定 18 叶原生树，在原六阶段所有者上执行自动阶段扇出/汇合，并显式固定其修订基准与完整资源文件绑定。所有叶从同一开发祖先继承两份公共 Skill 与环境记录，没有第二套策略源树。独立 `run-input` 仍只执行所选单叶并要求调用方提供完整前驱材料。

共享优化 Skill 在分配的资源、预算与实际工具授权内定义了[专家执行与监督规则](../../../../src/ergora/data/presets/workflows/ergora-training-proposal/skills/ergora-bottleneck-optimization/SKILL.md#specialist-execution-and-supervision)以及[GPU 对比与池校验指南](../../../../src/ergora/data/presets/workflows/ergora-training-proposal/skills/ergora-bottleneck-optimization/SKILL.md#gpu-comparisons-and-pool-validation)。只读叶保留声明能力。该配方提供指导与显式交接，未实现自动实验调度或外部集群调度器后端。

## 运行示例

先按[Linux 安装指南](../../install/linux.md)安装基础 Ergora；以下命令不要求模型凭据、Web、工单或 Temporal 服务。示例文件位于仓库 [examples/composition](../../../../examples/composition/README.md)。在仓库根目录执行，先导入依赖再导入引用它的工作流：

```bash
ergora workflow agents import examples/agents/kernel-implementer
ergora workflow agents import examples/agents/architecture-reviewer
ergora workflow agents import examples/composition/agents/correctness-reviewer
ergora workflow agents import examples/composition/agents/test-value-reviewer
ergora workflow check examples/composition/parallel-review --material
ergora workflow import examples/composition/structure-review
ergora workflow import examples/composition/correctness-review
ergora workflow import examples/composition/test-value-review
ergora workflow import examples/composition/parallel-review
ergora workflow import examples/composition/kernel-delivery
ergora workflow list
ergora workflow show kernel-delivery 1.0.0 --material
ergora workflow preview kernel-delivery 1.0.0 --grant examples/composition/preview-grant.json
ergora workflow export kernel-delivery 1.0.0 ./shared-kernel-delivery
```

`check` 校验单个包的 schema、资源、路径和本地图，不解析库依赖也不创建 State。`import` 同时解析完整依赖树并校验端口、继承、权限与本定义预算；引用缺失或摘要漂移会失败。`preview` 额外应用显式提供的项目授权上限，读取库但不创建或迁移 State。`show` 展示本包材料；预览中的叶 `resources` 与 `prompt` 才包含整条祖先链的完整静态材料。

示例展开为 10 个实例：一个根、一个实现 Agent、一个总审查工作流、三个审查子工作流、三个审查 Agent 与一个 all-join。`root/implement` 先于 `root/review` 完成；总审查内三支就绪分支可并行，`root/review/gather` 等待三支全部完成。重复引用同一子工作流会产生路径不同的实例。

示例 Agent 使用 Codex 与 Claude Code；预览仅展示请求的后端，不检查安装或认证，也不承诺模型质量或错误独立性。持久切换后端须创建新 Agent 版本并沿链更新引用；单叶调用也支持显式记录的本次覆盖。项目角色调用见[Agent 后端指南](../../agents/backends.md)。

## 保存和分享完整组合

导入示例后，可将根工作流及所有递归依赖一并保存：

```bash
ergora workflow prepare-manifest kernel-delivery 1.0.0 --grant examples/composition/preview-grant.json --directory ./kernel-delivery-manifest
ergora workflow verify-manifest ./kernel-delivery-manifest
ergora workflow verify-manifest ./kernel-delivery-manifest --material
```

分享整个输出目录后，接收方仅需安装基础 Ergora 即可运行 `verify-manifest`，无需预先导入同一组定义、创建项目或启动服务。包内 `manifest.json` 记录根精确版本、所供授权与完整图摘要；`composition.json` 保存全部稳定实例、具名端口、依赖/汇合关系、祖先资源来源、完整静态提示、权限与预算；`assets/` 携带每份精确引用的定义、Skill 目录与上下文。重复引用仅复制一份定义，实例状态仍按路径区分。

核验会从包内资源重建完整图并逐字节核对身份，拒绝缺失、修改或多余文件及未引用定义，且不依赖原库位置或当前后端目录。新准备仍校验当前定义准入且不覆盖已有目录，与单叶输入共享完整资产/容量校验与原子发布，显式拒绝超过 10 MB 或 500 文件的完整包。

要使用其中的叶，准备 UTF-8 任务文件后直接从完整包生成输入：

```bash
ergora workflow prepare-from-manifest ./kernel-delivery-manifest root/review/structure/review --task ./review-task.txt --directory ./prepared-review --max-prompt-bytes 30000
```

此步骤重新检查当前定义准入与整图身份；历史包可通过核验并不表示今天仍可调用。生成的输入通过[显式 check-input/run-input](leaf-calls.md#调用准备好的叶)使用，不执行图前驱或端口，也不创建 State 或依赖接收方的原定义库。

这是完整的**静态**材料，`execution_authorized` 为 false；它不含操作员任务正文、未来父结果、候选批准或运行会话。正式任务仍须经过创建、原所有者批准与运行准入；当前支持形状见[正式审查组合](../../development/preparation.md#为正式任务冻结审查组合)。若希望完整 State 备份同时包含此包，请将输出目录置于 State 数据目录内，否则须单独保存或复制整个目录，切勿仅保留 `manifest.json`。`--material` 返回全部叶的完整静态材料，省略时仅返回身份与清单。

### 固定当前预览到持久控制目录

在页面的“Agent 与组合库”中，先预览精确工作流与显式上限，再点击“保存当前预览为完整 manifest”。页面保存当前所选根，不含编辑缓冲与比较目标。成功返回完整包绝对路径、`digest` 与原 `preview_sha256`；正式任务定义使用此 `path` 与 `digest`。页面的“下载 composition-preview.json”仅作阅读辅助，不能替代完整目录。

CLI 使用同一用例，并要求显式提交已审阅的预览摘要：

```bash
ergora workflow preview kernel-delivery 1.0.0 --grant examples/composition/preview-grant.json
# 填入上一步实际返回的 preview_sha256；切勿使用示例占位符创建任务。
ergora workflow freeze-manifest kernel-delivery 1.0.0 --grant examples/composition/preview-grant.json --preview-sha256 PREVIEW_SHA256
ergora workflow show-manifest PREVIEW_SHA256 --material
```

完整包保存于当前控制目录的 `composition-manifests/PREVIEW_SHA256/`，沿用 `--home`/`ERGORA_HOME` 与平台默认持久目录，控制目录完整备份会将其一并包含。首次保存重新执行原准入并核验预览摘要；上限或定义身份变动须重新审阅。以相同摘要重试会校验原完整包而不覆盖已有目录；未通过完整核验的文件/定义/材料身份会被显式拒绝。空目录按原合同复制保留但不计入 digest，增删空目录不改变身份。

若保存回复丢失，保留原摘要并调用“按当前摘要读取已保存包”或 `show-manifest`；刷新后可重新预览同一精确版本与上限再读取。读取不要求源库或当前后端可用，可独立使用 `show-manifest` 或 `verify-manifest`，但不得将历史可读等同于当前可执行。HTTP 入口为 `POST /api/composition/manifests`（原 preview 请求附加 `preview_sha256`）与 `GET /api/composition/manifests/PREVIEW_SHA256?material=true`，写入继续要求本地同源与原请求头。保存不创建项目、任务、批准或 Agent 调用。

## 在正式任务页面选择组合

先完成[项目登记](../../projects/registration.md)，再打开“正式任务”→“预览与创建”。原“项目角色”入口继续沿用项目绑定，不自动套用定义库中的组合。

1. 载入已登记开发模板或兼容草稿，填写任务 ID、工单与完整输入。选择“本任务 Agent 来源”：仅组合审查、组合执行与审查，或原生六阶段（Linux/WSL2）。训练优化保留独立入口。
2. 粘贴上文保存包返回的 `manifest.preview_sha256` 并点击“读取完整 manifest”。此摘要并非 manifest 目录 digest；页面从当前控制目录读取并校验原完整包，随后展示根身份与 manifest digest。读取历史包不代表允许今天的正式调用。
3. 按完整实例路径选择审查子树。执行与审查组合还须选择执行子树，点击“从当前输入载入工作单元”并为每个单元选择实现 Agent。内置开发组合通常使用 `root/work` 与 `root/review`，单元 ID 对应同名 work 叶。修改 work 子树后须重新载入分配；载入失败保留旧输入与分配，原任务预览会核验全部单元与依赖。
4. 审查者可保留精确定义的后端请求；若覆盖，须选择后端、配置模型等字段并说明理由。写者须逐一显式覆盖；按现有后端合同，可写模式要求可信 Linux 绑定，当前在 Codex 的“执行边界”选择“已信任的当前容器 / 用户”。页面不会从静态定义自动推断该信任。认证仍由外部工具配置提供，勿在此输入密钥。服务端显式拒绝其他后端或不支持的模式。
5. 默认优先使用不同的执行与审查后端；同后端回退须给出策略说明。可按现有多样性合同显式要求不同后端或允许相同后端。仅凭不同名称或模型选择不能证明独立错误概率。
6. 原生六阶段可选择根工作流或嵌套六阶段调用，再选择盘点与规划 Agent、准备模式、仓库相对路径（每行一个）以及总时间/预留清理时间/模型调用次数。准备成员同样支持逐实例覆盖后端。内置 `refactoring` 选择 `root/development`、`root/development/preparation/inventory` 与 `root/development/preparation/plan`，执行/审查位于 `root/development/work` 与 `root/development/review`，可参照[完整示例](../../../../examples/composition/refactoring/task.example.json)适配真实输入与工作单元。在“本任务资料来源”中可按需追加[精确项目记忆与活动 Skill](../../development/preparation.md#为正式任务选择项目记忆与活动-skill)：显式读取目录、输入新根版本并勾选条目；默认仅继承全部祖先材料，不自动召回。点击“准备原生六阶段”，核对完整输入后明确点击“确认授权准备（开始预算计时）”，进入 `prepared` 后方可预览。预算此时已开始计时，读取与预览不续期；修改已授权输入须更换新任务 ID。授权前以及准备结果或未知结果页面均提供“下载完整授权输入”。关闭或刷新页面会释放表单；按 ID 查询只读状态不重装原表单，可用下载文件通过原 CLI 的 `task preview --definition ... --revision ...` 与双摘要 `task create` 继续。回复丢失时先“读取原准备记录”或重新打开“按 ID 读取准备记录”，切勿自动重发授权。
7. 点击“预览冻结合同”，审阅服务端完整冻结文件、全部准备/执行/审查成员、六阶段父链与原预算期限，再点击“确认创建冻结合同”。页面保留原准备与预览双摘要；可选来源快照与六阶段组合可并用。创建仅发布合同，不启动、批准或执行。后续按[正式任务操作顺序](../../development/tasks.md)启动并批准原计划。早期的仅审查或执行组合无需准备授权步骤。

任何字段变更均使旧任务预览失效，迟到的 manifest 或预览回复无法恢复旧选择。读取/预览失败保留输入；发出创建请求后锁定原合同。创建回复丢失时，使用页面保留的原任务 ID 只读查询原创建记录后再决定是否恢复，不得更换 ID 重发。组合、后端覆盖与理由仅归属本次冻结任务，不改变模板或项目默认绑定；原所有者继续核验所有祖先材料、权限及候选/批准证据。对话框关闭即释放表单，关闭前请另存任务输入；定义库中的完整 manifest 持久保存。

## 可嵌套工作流定义

基础安装即可使用 `ergora workflow` 检查、导入、分享与预览版本化 Agent/子工作流 DAG。叶预览包含全部祖先静态材料、权限链、具名端口与全局预算；示例、操作顺序及范围见上文。静态预览不启动 Agent；正式执行保留原六阶段审批工作流。

### 在页面浏览与预览定义

启动 `ergora ui web` 后打开“Agent 与组合库”，无需先登记项目。这些库归属当前持久控制目录，切换项目不会更改它们。

1. 在“内置领域组合”中显式导入所需组合；重复导入同一版本保持同一身份。治理、大型开发与训练提案可分别独立导入。
2. 在 Agent/子工作流列表中选择精确版本。详情展示标准定义、自身完整资源、包文件身份与默认后端请求。包含 Skill 附件的完整包请通过 CLI `export` 分享；页面下载的“定义 JSON”仅含定义正文，不能替代完整包。
3. 选中工作流后检查“静态预览上限 JSON”，再点击“预览完整组合”。初始值取自根定义；修改仅影响本次静态校验，不授予项目权限。错误会直接展示，编辑中的文本保持可继续修改。
4. 在已发布嵌套关系图中选择实例，或用键盘操作实例表按钮，查看完整祖先资源、来源、权限、端口、预算与装配提示。嵌套框、虚线依赖与蓝色具名数据分别表示三种关系，完整路径区分重复引用。“打开所选精确定义”和“打开结构父定义”回到对应编辑器。可下载精确预览 JSON 用于检查与比较。
5. 审阅后点击“保存当前预览为完整 manifest”，将当前根与全部定义/Skill 附件保存到持久控制目录。返回的 `path` 与 `digest` 可作为正式任务定义输入；保存不创建或启动任务。回复丢失时先“按当前摘要读取已保存包”；源库不可用时可用 `ergora workflow show-manifest PREVIEW_SHA256` 独立核验，详见[固定当前预览到持久控制目录](#固定当前预览到持久控制目录)。

导入不安装/认证后端，也不启动任务或服务。预览中的后端字段仅为请求；实际调用仍需通过能力准入与认证。选中精确版本后，可在“编辑定义并派生新版本”中编辑字段或 JSON/YAML，再显式应用、检查并发布修订；原附件与旧版本保持不变。完整步骤与浏览器缓冲边界见[在控制台编辑专长 Agent](../agents.md#在控制台编辑专长-agent)与[在页面修订工作流](revisions.md#在页面修订工作流)。关系图只展示已发布版本，草稿不自动进入；可独立折叠子工作流、按职责/专长/后端搜索并展开祖先定位，汇总边可回溯完整原端点。布局、折叠与搜索独立于合同且刷新后重置；图形组件缺失时表格仍可用，见[查看已发布的嵌套关系图](revisions.md#查看已发布的嵌套关系图)。选择比较目标后，可用同一显式上限[比较两个已发布组合](revisions.md#比较两个已发布组合)，逐路径核对引用/权限/材料差异并下载两份完整预览。在此页保存完整 manifest 后，按[在正式任务页面选择组合](#在正式任务页面选择组合)读取原摘要、分配工作单元并设置逐实例后端；原生六阶段入口还可配置盘点/规划 Agent 与预算，显式授权准备后再预览与创建。原项目角色入口继续可用。

修改 instructions/context、完整 Skill 目录与普通附件可使用[CLI 资源修订](../resources.md#修订完整资源文件)：固定原包、预览完整差异与建议摘要、显式接受同一候选，再检查并发布新版本。两类定义共享此合同；二进制文件、可执行位与空目录保持明确，历史文件支持按字节窗口读取。页面的“资源与附件编辑”也支持完整读取/上传、暂存文件操作、预览差异与显式采用摘要，再检查与发布；见[在页面编辑资源与附件](../resources.md#在页面编辑资源与附件)。正文、操作与已接受身份共同进入历史，未应用字节独立保留；下载编辑缓冲不含未编辑原包内容。

修改嵌套组合时，按[依赖链发布步骤](revisions.md#沿完整依赖链发布资源修订)先发布专家与子工作流，再发布新根；从新根重新准备输入，旧快照继续保留旧材料。要确认附件实际送达模型，按[核验附件完整读取](leaf-calls.md#核验附件完整读取)检查本次原生 list/read 证据。

## 导入领域专家组合

基础安装随附治理、大型开发与训练提案的默认专家/子工作流包。运行 `ergora workflow presets` 查看实际支持范围，运行 `ergora workflow install-preset large-change` 导入全部精确依赖。详情、节点关系、独立后端选择与分享见[使用内置领域组合](#使用内置领域组合)。静态导入不选择可信容器、不启动服务，也不批准任务。正式开发沿用[原任务操作顺序](../../development/tasks.md)；训练提案与[可信实验执行](../../training/overview.md)彼此独立。

修改父子权限时，按[联合修订父子权限](revisions.md#联合修订父子权限)由内层向根逐版本发布，再提供显式 grant 并检查实际调用能力。并行增加同一专家的多个实例须使用不同节点 ID 与完整 all-join；不同审查职责须另发子模板版本，见[重复实例、职责与后端选择](revisions.md#重复实例职责与后端选择)。

### 在页面导入完整工作流目录

在“Agent 与组合库”中点击“导入工作流目录”，填写控制台机器上包含 `workflow.json` 及全部自身资源的目录（下节复盘候选的导出目录同样适用），核对显示的控制目录后显式提交。此库在同一控制目录内共享，不依赖当前项目。回执包含原 ID/版本/digest、定义与资源文件身份；请保留回执，关闭窗口并点击本页的“刷新定义库”，再选择回执中的精确版本。顶部全局“刷新”不重新读取定义列表。

相同内容与版本保持同一身份；同版本不同内容会被拒绝，须改用新版本。导入仅发布该根包，Agent 与子工作流依赖须提前导入；原导入与预览都会检查完整引用、祖先资源与权限。选中新版本后按上文上限预览，再显式保存新 manifest；回退只需重新选择原版本/manifest，旧任务保留原材料。导入不会自动选中新版本、预览、保存或执行。

异常请求可能已经执行。请先刷新定义库并选中原 ID/版本核对 digest，或用 `ergora workflow show WORKFLOW_ID VERSION --material` 读取原包；切勿通过删除原记录强制重试。关闭窗口或离开来源页面后，迟到回复不会操控后续窗口；重新打开须再次核对原记录。HTTP 等价入口为 `POST /api/workflow-definitions/import`，请求体为 `{"directory":"/path/to/workflow-bundle"}`，保留同源保护与 `X-Ergora-Request: 1`。

继续阅读：[工作流数据与执行合同](contracts.md) · [继承资源、权限与静态预算](permissions.md) · [调用与检查冻结的工作流叶](leaf-calls.md)。
