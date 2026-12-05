# 提交、执行与恢复训练实验

[English](../../training/execution.md) · 简体中文 · [文档索引](../../README.zh-CN.md)

请基于[已准备好的实验](prepare-experiments.md)及其原登记上下文操作。恢复不确定的提交前应先读取已有记录；不要新建实验 ID 来绕过不确定状态。

## 在控制台查看原实验

先按照[项目登记](../projects/registration.md)中的说明使用 `project register` 登记已有 Git 项目，选择 `training-optimization`，并指定原生参考安装、配置和执行状态目录。已有原实验保留各自目录和身份，无需导入第二套实验数据库。基础安装下的列表与详情查询无需运行中的 Temporal、MLflow 或 GPU。请先配置[当前原生源码](prepare-experiments.md#准备训练安装目录)；在线状态查询和显式执行使用本页各自的独立操作。

```bash
ergora run experiment list my-project --limit 20
ergora run experiment list my-project --limit 20 --after CURSOR_FROM_PREVIOUS_PAGE
ergora run experiment show my-project EXPERIMENT_ID
```

在控制台打开“训练实验”页面，可查看当前基线、分页原实验、完整清单/spec、当前 runner 与冻结的 job 请求、执行结果、门禁报告摘要、取消围栏、负结果以及已有 MLflow run ID。完整原件附带文件 SHA；当前基线不匹配会显式标出。该页面也会列出本项目的已有 Forge 候选记录；原生候选操作仍位于工作流设计器的训练模板中。

CLI、页面和 `GET /api/projects/{project}/training[/{experiment_id}]` 共享同一只读查询。列表的 `limit` 是每页实际检查的条目数。损坏条目会附带独立错误并推进游标，不会隐藏后续实验。每个 JSON 文件读取上限为 1 MiB；越界路径和符号链接会被拒绝。正在发布中的文件可能暂时缺失或不一致，请重新读取核对。查询绝不会修复原件。

原 job 请求中的冻结 runner 与当前 runner 至少须保留其一，以核验项目与 Git 根归属。若两者都缺失，会显式报告无法核验归属。配置目录和状态目录可以共用同一文件夹，但两类来源角色仍分开标注。

这些离线列表和详情始终保持 `runtime_status: not_queried`。存在启动文件不代表作业仍在运行，缺失结果也不代表失败。`recorded_result_state: SUCCEEDED` 仅描述原执行结果，其门禁仍可能失败。门禁摘要只核对原结果引用的报告 SHA 以及清单/job 绑定，不会重跑统计、正确性或质量评估。取消操作须在下方独立面板中显式确认。精确证据 SHA 批准仍沿用原 `agentflow training` 协议。

### 显式查询原运行状态

在运行 Ergora 的环境中安装 `temporal` extra（从仓库安装时执行 `python -m pip install ".[web,temporal]"`），再参照完整参考手册启动同一套原生 Temporal 服务和训练控制 Worker。已有实验无需重新提交；连接配置跟随已登记的参考安装。

```bash
ergora run experiment status my-project EXPERIMENT_ID --timeout 20
ergora run experiment status my-project EXPERIMENT_ID --run-id ORIGINAL_RUN_ID
```

在页面选中某个实验，然后点击“查询原运行状态”。`GET /api/projects/{project}/training/{experiment_id}/status` 语义相同，支持可选 `run_id` 和 1–60 秒 `timeout`。不存在自动轮询。查询会先检查原清单/spec 和仓库归属，再检查原工作流首个历史事件中的完整 Experiment 输入，并锁定实际 `run_id` 读取原 Status 或 Outcome。SDK 与新使用的原生源码必须匹配受支持版本。

`runtime_status: queried` 仅证明本次查询获得了已绑定的原运行事实。只有原运行时显式返回该运行不存在时才会得到 `not_found`。历史缺失、输入/绑定不匹配、网络错误和超时均直接失败，绝不回退为本地“运行成功”或自动重新提交。`GATE_FAILED`、`CANCEL_UNCONFIRMED` 等原始终态保持原样。控制工作流结束不代表外部作业已停止；生成集成工单不代表自动合并。列表/详情中的本地已存证据仍单独展示。在线查询不会重算门禁、批准结果或修改训练原件。

### 按原 ID 提交已准备实验并核对

先使用原 `init / runner-add / prepare` 冻结真实实验，并启动同一套原生 Temporal 与训练控制 Worker。`ergora run experiment show` 会返回当前 `project_revision` 和 `experiment.binding.manifest_sha`。核对完整原清单与可信 runner 后，按精确身份提交：

```bash
ergora run experiment submission my-project EXPERIMENT_ID
ergora run experiment check-start my-project EXPERIMENT_ID --manifest-sha256 EXACT_MANIFEST_SHA256
ergora run experiment start my-project EXPERIMENT_ID --revision REVISION --manifest-sha256 EXACT_MANIFEST_SHA256
ergora run experiment submission my-project EXPERIMENT_ID
# 已有意图：使用上一步返回的完整 intent_sha256
ergora run experiment resume-start my-project EXPERIMENT_ID --revision REVISION --intent-sha256 ORIGINAL_INTENT_SHA256
```

`check-start` 只读复用原 Linux/WSL2 启动前检查，核验当前基线、runner/时长限制、Git 根与完整提交、比较器以及原 job/围栏记录。它不需要 Temporal SDK/服务或密钥，不写提交意图，也不启动训练。当不存在原意图且本地检查通过时，返回 `ready_for_new_start=true` 且退出码为 0；若已存在 `prepared / unknown / submitted / rejected` 意图，则返回 `false`、退出码 1，`submission` 保留原状态且 `observation` 为 `null`，不会重新准入或重发。错误 SHA 或原准入失败走错误退出码 2。该检查既不是预留也不是执行授权，也不能证明服务端不存在旧运行；后续真正 `start` 仍会按原身份查询服务并重做原检查。

控制台在实验详情中仅读取本地提交记录。首次提交须粘贴完整清单 SHA；继续或核对须提供原意图 SHA。项目修订号变化后请重新读取。HTTP 共享同一应用入口：`GET .../training/{experiment}/submission`、`POST .../start`（`revision / manifest_sha256 / timeout`）与 `POST .../resume-start`（`revision / intent_sha256 / timeout`）。在线操作超时范围为 1–60 秒。默认页面浏览不会触发提交、轮询或自动重试。

CLI `start`/`resume-start` 仅在状态为 `submitted` 时退出码为 0；`prepared`/`unknown`/`rejected` 返回退出码 1 并打印原 JSON，不能据此继续推进训练。`submission` 是只读观察，读取成功即退出 0，其退出码不代表提交成功。`submitted` 仅表示原控制工作流确认收到请求，不代表训练已执行或通过门禁。

提交前检查要求合同已准备、当前基线匹配、可信 runner 来自同一仓库、原 Git 提交存在且原比较器有效，并拒绝已存在 job/执行/围栏记录的情况。意图会将原合同、基线/runner 与文件摘要保存在已登记原执行状态的 `ergora/training-submissions/` 下。它只是运维检查点；实验、job、统计、批准与调度仍归原 owner 所有。切勿删除这些记录来绕过 `unknown` 状态。

| 本地提交状态 | 含义与下一步操作 |
| --- | --- |
| `not_recorded` | 不存在控制面意图。须在确认精确清单后再提交；不会认领已有原生运行。 |
| `prepared` | 意图已保存但尚未发起发送尝试。可通过显式 `resume-start` 继续原提交一次，并在发送前复核原源码。 |
| `unknown` | 发送尝试已持久化但未收到回执。`resume-start` 只按原工作流 ID 查询、锁定实际运行并校验完整输入与意图 memo。即使收到显式 `NOT_FOUND` 也不会清除该尝试或重发。 |
| `submitted` | 原提交返回了 `run_id`，或通过原历史与 memo 核验恢复了运行回执。不代表训练已执行、门禁通过或已采用。 |
| `rejected` | 存在不属于本意图的运行，或原客户端拒绝了同 ID 竞争。保留冲突记录，不认领也不重发。 |

遇到回复丢失、超时或进程中断后，先读取 `submission`。不要更换实验 ID、重复 `prepare` 或直接调用原 `start` 绕过记录。尝试之后的核对始终遵循该意图的原规格；后续基线或 runner 变更不会将其重新解释为新的发送许可。输入/memo 冲突、历史缺失和 RPC 错误都会保持 `unknown` 并显式失败。如果登记或执行目录发生变更，请通过[原登记上下文恢复](#在原登记上下文中恢复)显式选择原已发布记录，切勿将旧记录搬移到新目录强行认领。

提交将原始控制工作流入队。确认受管执行时核对原请求，采纳结果时按确切证据摘要批准。

### 显式托管执行与离线停止观察

使用[当前原生源码](prepare-experiments.md#准备训练安装目录)、其独立的完整依赖以及可信 Linux 容器。请先为[独立配置的当前安装](../install/linux.md)完成显式可信执行配置；冻结的原安装器或源码准备回执本身不构成该环境。此配置允许同用户下的 Agent 访问当前用户文件，不在 Agent 之间提供操作系统级隔离。启动原 `temporal`、`training-budget-worker` 及所需 `mlflow` 服务。在单独完成[原预算授权与启动](https://github.com/inferiorMouse/Ergora/blob/24188dbd/docs/zh-CN/training/controllers.md#启动本地训练预算并恢复原授权)后，等待原运行进入 `QUEUED` 且同一 job 的 `request.json` 生成。owner 在创建时冻结当前 `ergora-training-execution` 能力、完整源码与上下文。源码缺失或漂移会拒绝执行；不能重新采样源码，也不能通过重启或续期 owner 来接管。

```bash
ergora run experiment execute my-project trial-a --revision REVISION \
  --intent-sha256 EXACT_START_INTENT_SHA256 --run-id EXACT_ORIGINAL_RUN_ID \
  --request-sha256 EXACT_NATIVE_REQUEST_BYTES_SHA256 --confirm
ergora run experiment execution my-project trial-a
```

`run-id` 和启动意图 SHA 来自原 `submission`。请求 SHA 是已登记原生状态下 `training/jobs/trial-a/request.json` 的完整文件字节 SHA，可用 `sha256sum` 获取；清单 SHA 或规范内容 SHA 不能替代它。该命令会核验同一运行的完整初始历史/memo、同一 job 状态、当前原源码与剩余计算时间，然后保存一次显式请求。`requested` 仅表示该请求已保存。普通 `start`、`status`、`resume-start`、`execution` 以及 Worker 重启绝不会创建该请求。

存活的原 owner 仅消耗一次启动机会，并在进入原 Git、runner、归档和追踪处理前，在同一个原 `executor.lock` 内写入 `attempt` 与 `ack`。已有或部分启动、回复丢失、`Popen` 失败或钩子中断均不会退还该机会。遇到 `unknown` 时，请先读取 `execution` 和原服务日志，保留 `request / launch / attempt / ack`。不要删除记录、更换周期或用手动 `run-local` 绕过。重复确认相同请求至多观察已有记录，不能授权重新启动。

计算预算到期或显式原取消会通知执行子树停止，同时独立处理原围栏与控制面取消。注册表或围栏同步等待不会阻塞执行回收。每个执行体 S 使用原 subreaper 回收新会话中的全部后代进程，随后发送匹配的停止帧，再由同一 S 直接持久化发布停止记录，此后不再创建任何子进程。安全清理可能超出总时长，超出时间会如实保留。若缺少匹配的停止记录，仅凭结果文件、PID 消失或控制流结束均不能确立已停止。

| `execution` 字段 | 含义 |
| --- | --- |
| `status=not_requested` | 尚无显式请求；读取不会创建请求。 |
| `status=pending` | 存在请求或部分链路但尚无完整停止记录；保留 `unknown`，不授予重跑许可。 |
| `reap_record_observed=true` | 已读取到匹配完整身份的停止记录；持久性仍需确认。 |
| `executor_stop_confirmed=true` | 同一完整链路已同步已有文件与目录并回读一致，确认该执行子树已持久停止。 |
| `execution_success=null` | 停止观察既不评判训练、质量、收益，也不代表采用；须另行读取原结果、门禁与批准记录。 |
| `current_sources` | 当前原生安装与门禁是否仍然匹配；独立于历史读取，不产生事后执行授权。 |

`execution` 使用随包提供的独立标准库读取器，不需要 Temporal SDK/服务、GPU，也不要求所选原生安装仍然存在。它仅读取已有原链路并确认同一原件的持久性，不创建任何记录，也不修改文件内容。同步失败保持 `unknown`，稍后可再次观察同一批原件。当前源码检查有独立限制；安装丢失或升级漂移会单独显示。该读取器既不选择也不执行候选。有限控制器需要[单独显式授权](https://github.com/inferiorMouse/Ergora/blob/24188dbd/docs/zh-CN/training/controllers.md#启动本地训练预算并恢复原授权)。真实训练质量与性能仍需走原证据流程；算子专家仍位于提案路径中。

### 观察托管运行的本地 GPU 租约

对于配置了[经审阅本地 GPU 选择](prepare-experiments.md#预览与登记可信-runner)的 runner，继续使用同一命令 `ergora run experiment execution PROJECT EXPERIMENT_ID`。托管 runner 会在向池请求准入前先保存精确资源请求与租约绑定。`local_gpu_lease` 字段将池证据与原托管尝试的原始 SHA-256 匹配。它可以直接读取处于打开状态的原 owner（不请求也不调和租约），也可以在后继会话接管后从原已关闭日志中恢复已接受的回执。

| 资源观察状态 | 含义 |
| --- | --- |
| `pending`、`granted`、`consumed` | 原请求处于所报告的 owner 状态。受保护输出或执行器停止可能已经可见。 |
| `released` | 原池已接受已停止 guard 的证明，并独立观察到所分配设备已清空。响应包含精确释放引用。 |
| `cancelled`、`expired` | 原池在未消耗前结束了待处理请求。 |
| `unknown` | 无法确立原绑定、owner 或完整匹配证明。请保留原请求并检查其证据。 |

发生可捕获 STOP 或计算时间到期时，原执行监督进程会通知精确的已准入 guard，让其在原清理预留与总预算内自行完成清理，随后再回收托管子树。guard 丢失可能导致原资源状态保持 `unknown`。托管停止回执与资源释放彼此独立。

原生结果与质量仍通过现有训练观察和证据命令读取。当前可用容量由当前池 owner 决定。

### 池关闭后读取原本地 GPU 释放记录

池关闭并释放哨兵文件后，可使用原池配置、会话 ID 和租约 ID 读取释放记录。该命令核验已接受的释放、精确停止证明以及所分配设备的观察记录。即使后继会话使用相同协调目录与哨兵路径但管理不同设备集合，仍可读取原记录。

```bash
ergora ops gpu-pool inspect --config POOL_CONFIG --session-id ORIGINAL_SESSION_ID --lease-id ORIGINAL_LEASE_ID
```

响应包含原尝试摘要和释放引用。当前设备可用性与新准入请查询当前资源 owner；实验结果仍通过训练证据命令读取。

此前记录的 `release_ref.owner_decision_clock` 样本仍可读取。它们记录了原本地池在日志发布前的决策时刻：`observed_at` 为 UTC，`boot_id` 与 `boottime_ns` 标识 Linux 经过时钟样本。新的释放记录仅保留满足必需资源证据的有界日志，并省略该可选样本。比较已记录的决策需要经校验的原源码、相同的 `boot_id` 以及有序的 `boottime_ns` 样本。日志发布、恢复以及后续载荷启动属于彼此独立的事件。

### 无运行 ID 时显式设置本地围栏

当原 `start` 停留在 `prepared`/`unknown` 且没有完整可取消的 `run_id`，或实验已准备但尚未提交时，可确认其原本地围栏。该操作需要 Linux/WSL2、`temporal` extra 以及未漂移的原登记，不要求运行中的 Temporal 服务，不读密钥，也不启动 runner：

```bash
ergora run experiment fence-start my-project EXPERIMENT_ID --revision REVISION --manifest-sha256 EXACT_MANIFEST_SHA256 --confirm
```

确认前请先检查 `training submission` 和原清单。若存在启动意图，请使用其完整清单 SHA；同名当前 spec 的修改不会重新绑定它。若不存在启动意图，则通过原准备记录校验身份，不会伪造启动意图。`--confirm` 授权为所选实验写入原本地围栏：阻止新的本地 job、可能向 runner/归档暴露取消状态，并阻止尚未创建的发布工单。已有工单保留不变；该命令不处理其他已完成实验的人工发布。这不是可逆暂停；请勿删除围栏或更换实验 ID 来绕过原记录。

退出码 0 仅确认同一绑定的本地围栏已保存且回读匹配。结果包含原绑定、`fence.path / sha256` 和加锁读取的 `existing_job`；`runtime_status=not_queried`，且 `executor_stop_confirmed` 与 `execution_success` 均为 `null`。不存在 job 不代表没有工作流或后代进程；存在 job 也不代表它已停止。`submission_status_observed` 只是读取时刻的快照，回执或拒绝记录可能在读取之后才持久化。如果在没有围栏的情况下观察到 `submitted` 或 `rejected`，则拒绝新建围栏，应分别改用精确运行取消或归属核对。在这些终态之后，已有的同绑定围栏仍可匹配和读取，但不会发起启动、信号或运行归属认证。

围栏持久化之后仍可能发生超时、中断或回复丢失。请保留原确认信息并用相同命令幂等回读。报错既不代表“未阻断”，也不代表“已停止”。本入口会拒绝登记或执行目录漂移。旧上下文恢复、整周期停止和自动周期由各自独立入口提供。该功能当前仅提供 CLI。

### 取消原运行并独立观察停止事实

请先确认 `training submission` 返回 `submitted` 及完整的原 `run_id`。未知启动必须先按上文完成恢复。实际取消和原执行器观察需要 Linux/WSL2、`temporal` extra 以及同一原服务与训练控制 Worker。取消请求使用稳定 ID；失败后请保留该 ID 并继续查询或恢复同一请求。

```bash
ergora run experiment cancellation my-project EXPERIMENT_ID stop-one
ergora run experiment cancel my-project EXPERIMENT_ID stop-one --revision REVISION --run-id ORIGINAL_RUN_ID --reason '停止本次实验'
ergora run experiment cancellation my-project EXPERIMENT_ID stop-one
# 使用取消记录中的原 intent_sha256；不要使用 start 的意图 SHA
ergora run experiment resume-cancel my-project EXPERIMENT_ID stop-one --revision REVISION --intent-sha256 ORIGINAL_CANCEL_INTENT_SHA256
ergora run experiment stop-status my-project EXPERIMENT_ID --timeout 20
```

页面会先读取原提交回执。输入请求 ID 并点击“读取本地取消记录”。首次取消需提供完整原 `run_id` 与原因；已有意图需提供原取消意图 SHA。取消和“读取停止事实”均为显式操作，不自动轮询。即使当前清单、基线、runner 或 spec 缺失，已有提交和取消记录仍可基于冻结原输入恢复。详情读取失败不会隐藏这些操作。

| 取消记录状态 | 含义与下一步操作 |
| --- | --- |
| `not_recorded` | 该请求 ID 尚无意图；确认原运行和原因后再创建。 |
| `prepared` | 意图已保存但无发送记录；可通过 `resume-cancel` 显式继续原请求一次。 |
| `unknown` | 发送前尝试已保存，但投递未确认。恢复只核查所锁定原运行的完整信号历史，不会重发。事件缺失、`NOT_FOUND` 或 RPC 错误绝不清除原尝试。 |
| `requested` | 原信号已获发送回执，或历史匹配完整绑定、原因与独立操作 SHA。仅证明投递。 |
| `already_closed` | 原控制工作流已结束，记录 `signal_delivery: not_sent`。未发送取消信号，且不确立已停止。 |

本地 `cancellation` 读取无需 SDK 或运行中的服务，成功即退出 0。`cancel`/`resume-cancel` 仅在状态为 `requested`/`already_closed` 时退出 0，其他记录状态退出 1；该退出码不是外部作业已停止的证明。原客户端在发送信号前会核验绑定。记录锁定原启动意图、运行、原因与操作者；同一请求不能更改原因或冒充操作者。意图、发送尝试与回执存放在原执行状态的 `ergora/training-cancellations/EXPERIMENT/REQUEST_ID.*.json`，须与 `ergora/training-submissions/`、原 job/围栏及 Temporal 历史一并保留。不要更换 ID 或删除检查点以绕过未知投递。

`stop-status` 是一次只读观察，分别返回 `control`（原 Status/Outcome）、`executor_observation`（原适配器作业观察）和 `fence_recorded`，读取成功即退出 0。原 `CANCEL_UNCONFIRMED` 与稍后的本地 `CANCELLED` 可能并存并分别显示。`QUEUED`/`RUNNING`、缺失 job、未读到围栏或控制工作流已结束都不能合并推论为“已经停止”。该查询不发信号、不写围栏、不运行 runner，也不重评或批准候选。操作者仍须核查实际设备与远端作业。

HTTP 共享同一入口：`GET .../training/{experiment}/cancellations/{request_id}`、`POST .../cancel`（`revision / request_id / run_id / reason / timeout`）、`POST .../resume-cancel`（`revision / request_id / intent_sha256 / timeout`）以及 `GET .../stop-status?timeout=20`。实际操作超时为 1–60 秒。原生 Windows 仅读取本地取消记录；实际取消和执行器观察使用已登记的 Linux/WSL2 环境。

### 在原登记上下文中恢复

如果项目登记或其四份配置文件后续发生变更，CLI 可以显式选择**同一控制目录中曾成功发布的原登记记录**，在原执行目录中执行读取、核对、取消或围栏操作。当前项目必须仍然存在；默认命令仍按当前登记校验。请保留旧目录、参考安装、原启动意图和检查点。选择旧记录既不会把运行迁移到新目录，也不会改写当前项目或原日志。

根据原回执中的 `registration.operation_id` 或原 `project registration` 输出中的 `recovery_record`，定位 `CONTROL_HOME/registrations/PROJECT/OPERATION_ID.json`。同目录下的 `OPERATION_ID.result.json` 必须存在且 `status` 为 `published`；取其中的完整 `intent_sha256`。它是完整原日志的**规范内容摘要**，而非原文件的 `sha256sum` 字节摘要或周期摘要。请先核对日志 `after` 中的项目、仓库、执行目录与四份已发布配置。缺失结果或原安装会显式失败，绝不伪造记录。

用 `project show` 读取当前修订号。下方命令中的操作 ID 和 SHA 均取自那份原已发布结果，每次恢复命令都须显式确认：

```bash
ergora project show my-project
ERGORA_ORIGINAL_OPERATION=REPLACE_WITH_ORIGINAL_32_HEX_OPERATION_ID
ERGORA_REGISTRATION_INTENT=REPLACE_WITH_ORIGINAL_64_HEX_INTENT_SHA256
ergora run experiment submission my-project EXPERIMENT_ID \
  --original-registration "$ERGORA_ORIGINAL_OPERATION" \
  --registration-intent-sha256 "$ERGORA_REGISTRATION_INTENT" --confirm
ergora run experiment resume-start my-project EXPERIMENT_ID \
  --revision CURRENT_REVISION --intent-sha256 ORIGINAL_START_INTENT_SHA256 \
  --original-registration "$ERGORA_ORIGINAL_OPERATION" \
  --registration-intent-sha256 "$ERGORA_REGISTRATION_INTENT" --confirm
ergora run experiment cancel my-project EXPERIMENT_ID stop-original \
  --revision CURRENT_REVISION --run-id ORIGINAL_RUN_ID --reason '停止原运行' \
  --original-registration "$ERGORA_ORIGINAL_OPERATION" \
  --registration-intent-sha256 "$ERGORA_REGISTRATION_INTENT" --confirm
```

相同选项也适用于 `cancellation`、`resume-cancel`、`stop-status` 和 `fence-start`，并各自保留对应的请求 ID、清单/意图 SHA 与当前修订号确认。结果中的 `project_revision` 是本次选择时的当前修订号，`original_registration.registration_project_revision` 是原登记时的修订号，`submitted_revision` 或围栏 `intent_project_revision` 是原启动冻结时的修订号；若登记后绑定发生变更，三者可能互不相同。原登记摘要和目录会单独列出。

恢复模式要求已存在匹配的原启动意图。`prepared` 可读取或显式设置围栏；`resume-start` 要求已存在发送尝试，且仅查询完整原输入、memo 与历史，遇到 `NOT_FOUND` 或服务不可达仍保持 `unknown` 而不重发。`cancel` 仍针对精确原运行冻结一个取消请求；回复丢失后使用同 ID 的 `resume-cancel` 核对，不要新建请求 ID 绕过 `unknown`。旧上下文模式不提供新启动、新检查、新准备、runner 或批准/发布能力；相应 CLI 命令不带这些旧登记选项，页面也绝不会自动进入恢复模式。

父进程在选择旧执行目录前会核对原源码，原训练进程还会再次核对。日志上限为 32 MiB、已发布结果上限为 1 MiB，均严格解析，拒绝符号链接/重解析点、重复键、缺失或冲突来源，超限记录绝不截断。成功导入所保留的等价执行白名单顺序仍可读取。这保留了当前用户对可信控制目录的管理边界；摘要集合不是跨用户、跨机器或外部导入的出处认证。

本地 `submission / cancellation` 读取无需 SDK 或服务。实际核对、取消、围栏和执行器观察需要 `temporal` extra；实际执行入口仍要求 Linux/WSL2。连接遵循受支持的原本地运行时，固定为 `127.0.0.1:7233`、命名空间 `default`，其他服务不能替代原历史。在读取原生适配器记录前，`stop-status` 会校验 `request / started / result / fence` 路径、job ID 与绑定。其控制面、适配器和围栏结果保持各自独立观察，不能证明操作系统级或后代进程已经停止。

继续阅读：[授权与监督有限训练控制器](controllers.md) · [读取训练证据与批准精确结果](evidence-and-approval.md)。
