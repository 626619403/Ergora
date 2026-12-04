# 记录有限优化 Campaign

[English](../../improvement/campaigns.md) · 简体中文 · [文档索引](../../README.zh-CN.md)

本地 Unix 操作者可以记录一项 Campaign（有限优化活动）的目标、验收标准、基线提交、证据格式以及绝对到期时间。原 Temporal 工作流会记录该截止时刻的到来。常规计划仅做记录（record-only）。在启用定时回读的任务上显式配置 Codex 接手方（recipient），则可授权对某个已有原生会话发起一次续跑。

请使用已发布的项目，并将其调度器显式绑定到选定的可信 Temporal 服务。执行 `create`、`worker`、`stop`、`observe-check`、`rollover` 以及在线 `status` 前，须安装现有的 `ergora[temporal]` 可选依赖。相关操作依赖受保护控制主目录（control home）的所有者以及 CLI 进程的有效 UID，这属于本地进程保证。当前调度器使用已配置的地址与命名空间，并依赖所选服务自身的访问控制。[项目登记](../projects/registration.md) · [配置 Temporal](research-and-schedules.md)

保存包含以下字段的 UTF-8 JSON 文件。将 `baseline_commit` 设为你计划使用的完整 Git 对象 ID，并将 `expires_at` 替换为未来的整数 UTC Unix 秒级时间戳。

```json
{
  "schema_version": 1,
  "goal": "将候选版本与已记录基线进行对比",
  "acceptance": "记录精确候选及其匹配的验证结果",
  "baseline_commit": "0123456789abcdef0123456789abcdef01234567",
  "evidence_format": "候选摘要与原始验证回执",
  "limits": {"expires_at": 1795590000}
}
```

请提供已发布的项目修订版本以及该精确计划文件的 SHA-256。`preview` 会报告经核验的计划、项目登记信息、已配置的调度器、到期时间以及任何已校验的原生接手方绑定；对于托管训练任务指派，还会报告已校验的实时尝试与启动确认。`preview` 不保存任何 Campaign 记录，也不向 Temporal 发送请求。`local_checks_passed` 标识读取时刻的检查结果。如果该 ID 已有已保存的计划，`preview` 会核对其身份并报告原有的本地启动状态，`read_original_status` 会提示你在采取进一步操作前先检查原状态。

确认计划即可创建。`create` 命令会重新校验准入条件，并返回原 Workflow、首个 Run、计划 SHA-256 及已保存的调度器。所有 campaign 命令都必须使用相同的 `--home`。

```bash
ergora run campaign preview my-project first-plan campaign.json \
  --revision PROJECT_REVISION --plan-sha256 PLAN_FILE_SHA256

ergora run campaign create my-project first-plan campaign.json \
  --revision PROJECT_REVISION --plan-sha256 PLAN_FILE_SHA256 --confirm

ergora run campaign worker my-project first-plan
```

Worker 在前台监听该 Campaign 的专用队列。它会在同一队列上跟进经校验且已启用的 rollover（续跑），并在 Campaign 关闭时退出。如果被中断，重新运行 `worker` 命令即可继续处理原工作流。当 Temporal 在 Worker 就绪前就接受了启动请求，首个启动的 Worker 会处理原截止时间；即便截止时间已过，它也可以关闭原 Run。

```bash
ergora run campaign status my-project first-plan
ergora run campaign status my-project first-plan --online
```

离线 `status` 无需 Temporal SDK，仅读取已保存的启动、停止与任务尝试记录。已保存的任务条目包含其本地 Run ID 与 Update ID，并报告 `status: not_requested`。在线 `status` 会校验原始启动 History，并分别报告 Temporal Run 状态以及任何观察到的工作流状态。当 Worker 离线时，运行中的工作流可能无法返回工作流状态。仅当能够校验原始完成记录时，才会报告到期阶段。

如果启动结果不确定，请先执行 `status --online`，再使用相同的项目、Campaign ID、精确计划字节、修订版本与摘要重复执行 `create`，以保存经校验的原始启动记录。一旦分派尝试已保存，即使当前项目的调度器配置已更改，重复 `create` 仍只观察同一个原始启动。若服务不可用或原始 History 缺失，该尝试将保持不确定状态。 已保存启动回执时，重复调用直接返回原运行标识。

## 管理单个 Campaign Worker

在 Linux / WSL2 上，请使用该 Campaign 原始登记参考安装中的 Supervisor。在 `campaign create` 保存并校验首个 Run 之后，通过同一控制主目录管理其 Worker。

```bash
ergora run campaign worker-service my-project first-plan start
ergora run campaign worker-service my-project first-plan status
ergora run campaign worker-service my-project first-plan stop --confirm
```

该服务在已保存的 Campaign 队列上独占运行一个 Worker，启动命令退出后服务仍保持活动。若 Worker 在成功启动后意外退出，Supervisor 会自动拉起替代进程，且每次替换均受相同的 Campaign 与进程归属检查约束。在托管守护进程持有该队列期间，竞争性的前台 `worker` 调用会被拒绝。

Worker 会在启动窗口内重试瞬态连接失败与原 Run 校验读取；进入轮询后，会在现有完成截止时间内重试瞬态的原关闭状态读取及 rollover 后继校验。永久性错误会直接上报。Worker 状态持续沿用原始队列、Run 与 STOP 证据。

`worker` 字段报告 Supervisor 的进程状态，`queue` 字段从原调度器读取原 Workflow Task Queue。Temporal 可能会短暂保留已退出的轮询者信息：`queue.managed_poller_report` 将缓存报告与实际观察到的托管进程代次（generation）进行匹配；`queue.managed_polling: observed` 还要求对原 Run 完成一次有界查询，且读取全程保持同一存活进程代次。被挂起的进程可能仍出现在轮询者报告中，但其就绪状态为 `suspended`。`queue` 同时也会报告不可用或未知证据以及经校验的原始关闭状态。

如果 Task Queue 描述不可用，经校验的 Run 状态（包括关闭状态）仍会保留在 `queue.temporal_status` 中。如果轮询者报告可用但 Worker 就绪查询失败，该报告仍会可见并伴随 `original_worker_query_unavailable`；就绪认定依然以查询成功为前提。

`worker-service stop --confirm` 会关闭该 Campaign 的 Supervisor 并排空本地 Worker；之后可通过显式 `start` 重新轮询尚未关闭的原 Run。若要终止整个 Campaign，请在 Worker 可用时投递原 [Campaign STOP](#停止原-campaign-计划)。工作流关闭后 Worker 会退出，此时可执行 `worker-service stop` 释放剩余的服务所有者。原 Workflow、原生执行与资源回执各自保留对应的结果证据。

当原 Campaign 命令正持有其控制锁，或已保存的 STOP 仍需 Worker 处理时，维护操作会保留该 Worker。若在 STOP 能力检查期间开始关闭托管服务，请重复 STOP，在登记 Update 尝试前重新检查当前 Worker。未确认的停止会报告 `campaign_control_busy` 或 `campaign_stop_unresolved`；请重新读取原 STOP 与 Run，待关闭后再重试维护操作。如果 Campaign STOP 回复丢失，原命令会按同一 Update ID 对账。若在 STOP 尚未解决期间整个托管服务消失，请先对账原所有者与 History，再恢复轮询。未解决的 Update 始终保留其原始尝试身份。

服务控制在预检后使用 1–60 秒的等待窗口。`control_outcome` 报告本地效果，确认启动成功还要求原队列就绪。并发启动或停止遇到原控制锁时会报告 `worker_control_busy` 且结果未确认；重试前请先读取原服务状态。原 Campaign 所有者在启动 Worker 前会再次核查关闭状态与已保存的 STOP。Campaign 的截止时钟持续走动。托管 Unix socket 与日志位于控制主目录下的 `campaigns/PROJECT/CAMPAIGN/svc`。如果新建 Supervisor 守护进程的临时 Unix socket 路径没有为 PID 后缀留出足够长度，请使用更短的持久控制主目录路径，或在创建时选择更短的 Campaign ID。

## 续跑包含待完成固定检查的 Campaign

创建前，可在仅含一项待完成固定检查任务的 record-only 计划中设置 `"rollover": true`。该任务须使用手动 `observe-check`；配置了定时回读或接手方的计划不能启用此选项。请按[待完成固定检查说明](#观察仍处于待完成状态的原检查)冻结原 Job 并记录其等待回执。原 Job 仍由其自身的执行器与授权控制。

在 Campaign 尚未关闭期间，同一本地操作者可在原队列上提交一次 Continue-As-New：

```bash
ergora run campaign rollover my-project first-plan --confirm
ergora run campaign status my-project first-plan --online --task-id verify-candidate
```

续跑会保留原始目标、绝对截止时间、等待回执以及原生 Job 定位符。在线状态保持不可变的首个 `run_id`，并在核对两段 Temporal Run 历史及原等待与续跑 Update 决定后，暴露 `current_run_id` 与 `rollover.status: verified`。即使 Worker 暂不可用，经校验的续跑依然可以观察到。重启前台 Worker 或其既有服务所有者即可在同一队列上继续处理。

如果续跑回复丢失，请重复同一命令以按已保存的 Update ID 对账。未解决的续跑会阻塞新的 Campaign 观察与 STOP，直到原尝试得到核验。缺失或冲突的前驱证据会阻止任何新副作用。先前已保存的 STOP 或已保存的任务终态尝试也会阻止新的续跑。上述所有读取期间，原 Job 始终归其原执行器所有。

续跑校验完成后，继续使用 `observe-check` 记录同一 Job 的终态回执，并使用常规的 `stop --confirm` 停止当前 Campaign Run。任务时间线会为每个已接受的 Update 报告其原始 Run ID：等待 Update 保留在首个 Run 中，而新的终态观察与 STOP 绑定到经校验的后继 Run。

当两个 Run 的身份均已核验后，若读取其中某一个 Run 的任务 History 发生临时失败，该 Run 上已保存的尝试会被标记为 `unavailable`，而另一 Run 上已核验的任务回执仍保持可见。两次读取共用同一个原始状态截止时间。

## 停止原 Campaign 计划

请使用同一本地 Unix 操作者与控制主目录。确认停止会将单次请求绑定到已保存的调度器以及原始首个 Run（或其经校验的已启用续跑后继）。

请在原 Campaign 队列上运行当前版本的 `ergora run campaign worker`，以便向 Temporal 投递 STOP。如果旧版 Worker 缺少 STOP 处理器，请先正常关闭旧 Worker，再启动当前版本 Worker。若配置了已授权的 Codex 接手方并绑定了首个 Run，即使 Temporal 或其 Worker 暂时无法接收该 Update，同一确认操作也会保存本地原生 STOP 屏障。

```bash
ergora run campaign stop my-project first-plan --confirm
ergora run campaign status my-project first-plan --online
```

当 Worker 不可用时，预检返回退出码 1，且包含 `stop.remote_status: worker_unavailable` 与 `stop.retryable: true`。record-only Campaign 此时不会记录停止意图；启用了原生接手方的 Campaign 则可能显示 `stop.local_fence_saved: true`，表示已准备好意图但尚未发起 Update 尝试。待当前 Worker 运行起来后，重试同一命令即可发送该原意图。

若回复丢失，请读取在线状态并重复同一停止命令，以对账已保存的尝试并写入经校验的决定。一旦尝试记录存在，`stop.retryable` 即变为 `false`，命令只会观察原 `stop.update_id`。服务不可用或决定缺失会使该尝试保持不确定状态。如果预检时 Run 已关闭，则直接返回其原始终态。

查看 `stop.status` 了解进展，查看 `stop.receipt.decision` 了解经校验的 Update 结果：`accepted` 记录原工作流决定停止，`expired` 记录原截止时间生效。获得 `accepted` 回执后，即使关闭尚未最终确认，命令也可能返回退出码 0；请通过在线 `temporal_status` 与 `workflow_state.phase` 确认原始终态。对于选定的原生接手方，其 `recipient.native_receipt.run.execution_stopped` 记录确认后的进程清理。原 Job 与资源所有者各自提供自身的停止与释放证据。

## 为任务记录原固定检查

创建前，计划可在 `tasks` 中包含 1 到 8 个任务。每个固定检查任务声明唯一的 `task_id`、由互异任务 ID 组成的 `depends_on` 列表以及精确的固定检查 `source`。依赖关系必须位于冻结计划内部且构成有向无环图（DAG）。

在下面的示例中，先准备一份具有未来到期时间的 `campaign.json`，并在同一项目与受保护控制主目录下，将两个原 Job 的 `task candidate-check-status` JSON 输出分别保存为 `baseline-check.json` 和 `candidate-check.json`。请选用已授权、已成功、已确认清理且 `stop_requested: false` 的检查。`source` 保留原 Job 的 `project_revision`，它可以与 Campaign 的项目修订版本不同。[原固定检查状态](../development/run-and-recover.md)

```bash
python3 - <<'PY'
import json
from pathlib import Path

fields = (
    "operation_id", "request_file_sha256", "job_sha256", "candidate_sha",
    "receipt_sha256", "fixed_results_sha256", "project_revision", "job_id",
    "authorization_sha256", "verification_sha256",
)

def source(path):
    status = json.loads(Path(path).read_text(encoding="utf-8"))
    return {field: status[field] for field in fields}

plan = json.loads(Path("campaign.json").read_text(encoding="utf-8"))
plan["tasks"] = [
    {"task_id": "verify-baseline", "depends_on": [], "source": source("baseline-check.json")},
    {"task_id": "verify-candidate", "depends_on": ["verify-baseline"], "source": source("candidate-check.json")},
]
with Path("campaign-with-checks.json").open("x", encoding="utf-8") as output:
    json.dump(plan, output, indent=2)
    output.write("\n")
PY
```

使用上文的 `create` 命令，搭配新的 Campaign ID `fixed-check-plan`、当前项目修订版本以及 `campaign-with-checks.json` 精确字节的 SHA-256 进行创建，并在该 Campaign 的原队列上运行当前 Worker。

```bash
ergora run campaign observe-check my-project fixed-check-plan verify-baseline --confirm
ergora run campaign status my-project fixed-check-plan --online
```

在线状态会按 ID 报告 `tasks`。先确认 `verify-baseline` 为 `observed`，且 `verify-candidate` 为 `status: ready`、`eligible: true`，再提交依赖任务的观察：

```bash
ergora run campaign observe-check my-project fixed-check-plan verify-candidate --confirm
```

`observe-check` 在记录观察之前会校验原 Job 的通过结果、清理状态与来源身份，并在返回结果中分别报告 `campaign_project_revision` 和 `job_project_revision`。遇到不确定的回复后，请读取在线状态并查找已保存的 `update_id`。当任务状态可用时，已保存但未解决的尝试会显示 `attempt_status: unknown` 且 `eligible: false`。STOP 与到期会关闭新观察的准入，而原有回执（包括对已保存尝试的对账）仍保持可读。固定检查执行器始终保留 Job 的所有权与执行权限。

当实时任务状态不可用时，`status --online` 会在 `task_observation_history` 中按任务 ID 和阶段（`waiting` 或 `terminal`）报告已保存的尝试。`verified` 条目包含回执以及原 Run 上匹配的已接受与已完成 Update 事件 ID；`failed` 条目在已接受的 Update 以失败结束时包含这两个事件 ID，且不携带观察回执；`unresolved` 表示可读 History 未能确立该尝试的完成结果；`unavailable` 表示无法读取原始 History。每个条目都保留原 Run ID 与 Update ID。你可以借此在不重新提交观察的前提下恢复丢失的回复。任务是否具备执行资格（eligibility）仍取决于当前工作流状态。

无论离线还是工作流查询失败，`tasks` 视图都会保持冻结的任务 ID 与依赖关系可见：`state_source: history` 表示经核验的原始观察或等待回执，`state_source: frozen_plan` 表示状态为 `unknown` 的已声明任务，两者均将 `eligible` 设为 `false`。如果 History 存在矛盾且当前工作流状态不可用，任务视图仍会返回，但 CLI 以退出码 1 报错。控制台时间线在展示当前任务及其直属依赖时使用相同区分。在“正式任务”中打开 Campaign 时间线并将任务 ID 留空，即可列出原计划中的全部任务，列表展示原 Job、直属依赖、观察资格及其来源；释放任务还会显示其冻结的池会话与租约 ID。点选任意任务即可查看完整原证据；已声明的独立任务会链接到其原等待任务，并展示指派角色与已记录的槽位状态。

若在回复丢失后需要同时核对 Update 与原 Job，请显式指定冻结的任务 ID：

```bash
ergora run campaign status my-project fixed-check-plan --online --task-id verify-baseline
```

`task_observation_history` 标识原 Update 及其经校验的完成状态。`task_evidence.native_job` 携带已保存登记记录上原 Job 的状态、结果与清理字段，其 `native_observation_sha256` 是完整当前载荷的哈希。`correlation: matched` 要求该摘要等于经核验终态 Update 回执的 `observation_sha256`，且原 Job 身份与终态字段一致；`different_observation` 表示这些字段一致但完整载荷摘要不同；`pending` 表示 Job 可读但一致性尚未确立；`unavailable` 表示原 Job 证据缺失或未知；`contradictory` 表示原所有者拒绝了精确 Job 摘要，或原身份/终态字段不一致。

如果原任务 History 读取器拒绝了不一致的事件，`task_observation_history_status: contradictory` 会报告该失败，同时保留已保存的 Run ID 与 Update ID，并且命令仍会继续读取独立归属的 Job 状态。History 矛盾，或 Job 关联为 `unavailable`、`contradictory`、`different_observation` 时，命令均返回退出码 1。省略 `--online` 可在不访问 Temporal 的情况下读取 Job 与本地保存的 Update 身份。两种模式均为只读，且在 Campaign 到期或 STOP 后只要原证据仍可读即可继续使用。实际进程存活状态或资源释放请以原所有者为准。

如果当前应用报告不支持的参考运行时身份，独立校验的 History 依然可读。对于保留下来的旧运行，请从发布或退役清单中选用其精确的原始 Ergora 应用与已登记参考安装，使用相同的受保护控制主目录执行 `task candidate-check-status PROJECT OPERATION_ID --job-sha256 JOB_SHA256`（其中 `operation_id` 与 `job_sha256` 取自 `task_evidence.source`）。若原配对不可用，原生关联将保持不可用。[保留原应用与持久数据](../install/upgrades.md)

### 观察仍处于待完成状态的原检查

在冻结计划之前，先在同一项目和受保护控制主目录下用 `task candidate-check-status` 读取已授权的 Job。沿用上文示例中的来源字段，设置 `source.pending` 为 `true`，并省略 `receipt_sha256` 和 `fixed_results_sha256`，其余八个字段原样复制。如果需要配置 Campaign 调度器，请在授权尚未启动的 Job 之前完成，并在启动全程保持原 Job 的项目修订版本不变。

待该任务的依赖全部变为 `observed` 后，使用同样的确认 `observe-check` 命令。经核验为 `queued` 或 `attempted` 的 Job 会产生 `status: waiting_job`。即便历史 Job 状态仍显示 `queued` 或 `attempted`，原执行器的拒绝记录也会阻塞此观察。下游依赖任务会继续等待 `observed`。重复该命令可再次查询：在 Job 仍处于待完成期间，命令会返回已保存的等待回执与 `update_id`；当原 Job 通过且确认清理后，终态 Update 会产生 `status: observed`，其 `receipt.job` 包含原始 `receipt_sha256` 与 `fixed_results_sha256`，若此前记录过等待回执还会附带 `waiting_receipt_sha256`。首次观察时就已经通过的 Job 可直接进入 `observed`。在线任务状态会同时保留首个 `waiting_receipt` 以及任何终态 `receipt`。

回复不确定时，先通过在线 Campaign 状态读取已保存阶段。对于已核验处于等待状态的任务，再次执行确认命令可在实时工作流中重新读取原 Job 以推进状态。每次新的 Job 状态读取都受限于 Campaign 原截止时间；本地已保存、已接受的 STOP 或操作者取消会中断并回收本地状态读取器。STOP 与原截止时间会关闭新的等待与终态观察准入。后续的 Job 结果与清理请使用 `task candidate-check-status` 查看；原执行器始终保留 Job 控制权，任何资源释放均须由原资源所有者出具证据。

### 允许对等待中的检查执行一次定时回读

要启用定时回读，请在冻结计划中某个 `source` 带 `"pending": true` 的任务上添加 `"readback": {"due_at": DUE, "deadline_at": DEADLINE}`，使用正整数 Unix 秒并满足 `due_at < deadline_at <= limits.expires_at`。在原队列和控制主目录下运行当前版本的 Linux Campaign Worker。首个被接受的 `waiting_job` 回执会武装针对该精确 Job 的一次回读：如果 `due_at` 仍在未来，一个 Temporal Timer 会等待到该时刻；如果 `due_at` 已到且原窗口仍有足够清理余量，工作流会跳过 Timer 立即调度该 Activity。Worker 替换会完整保留原窗口与单次尝试限制。直接进入终态观察不会武装定时器。

在线状态会为该任务报告 `readback_observation`：初始为 `not_armed`；`armed` 标识已绑定的等待回执；`scheduled` 标识已发出 Activity 请求；`available` 将 `activity_id` 与 `waiting_receipt_sha256` 关联到原始 `receipt_sha256`、`fixed_results_sha256`、`observation_sha256` 和 `reader_cleanup_sha256`；`unknown` 会给出具体原因，例如原读取不可用或仍待完成、Campaign 已关闭或任务已被观察。

当 Worker 无法返回工作流状态时，`status --online` 仍可通过 `readback_completion` 展示原 Temporal History 中已记录的通过 Activity，包括原始调度与完成事件 ID、已接受的等待回执摘要以及回读证明摘要。在 Worker 恢复返回前，当前工作流状态保持不可用。

仍可使用确认的 `observe-check` 校验原 Job、记录通过终态回执并令下游依赖就绪。读取器清理仅覆盖本地状态读取器；迟到的 Job 结果请通过原固定检查状态读取，资源释放证据请向原资源所有者获取。

### 授权单个本地 Codex 接手方

在配置了定时回读的那个任务上添加 `recipient` 字段。选择同一已发布项目和修订版本下某个既有的持久原生 Codex 会话，以其最新一次已停止的轮次作为 `parent_run_id`，并指定一个新的稳定 `intent_id`。既有原生会话提供已批准的角色、设置与工作区策略。该入口使用选定的已安装 Linux Codex ELF 二进制及同一个受保护本地控制主目录；若会话对应的已安装可执行文件无法固定到该载荷，Campaign 创建时会直接拒绝。

```json
{
  "session_id": "SESSION_ID",
  "parent_run_id": "LATEST_STOPPED_RUN_ID",
  "intent_id": "read-original-check",
  "prompt": "使用原始验证结果总结该候选版本。",
  "timeout_seconds": 60
}
```

将上述字段作为 `recipient` 对象的值，并使用现有的 `campaign create` 命令确认精确计划字节。创建阶段会冻结原生接手方与原始 prompt。常规 `campaign worker` 会在原定时回读成功后调度一次已授权续跑。启动辅助器在 Linux 读租约（read lease）下校验已安装二进制，并在 `exec` 全程保持其常规安装路径名；任何打破该租约的写入尝试都会终止惰性辅助器。启动门禁在等待会话锁及 `exec` 之前持续观察原原生时钟与 Campaign 到期时间。原原生会话锁与进程所有者保留预留与清理控制权；本地 STOP 发布与受保护的 `exec` 移交串行化执行。运行中的原生所有者观察到已保存的 STOP 或原截止时刻后会回收整个进程树。

通过 Campaign 状态中的 `recipient` 读取本地尝试证据、可选的精确唤醒 History 以及原生续跑回执。经核验的预留前拒绝可能报告 `stale_parent` 或 `session_slot_timeout` 等阻塞项；`recipient_authority_revoked` 表示在校验原已停止父轮次之后、预留之前，冻结接手方的角色权限代次发生了推进（需要新的授权才能继续工作）。仅当原进程所有者观察到所选 Codex 载荷实际启动时，`native_start` 才会推进。独立核验的原生线程与结果请查看 `run.native_session`。若 Activity 回复或原生启动证据不完整，请保留原意图并重新读取状态。Worker 替换会继续处理固定的 Run；不确定的原始分派仍绑定在同一尝试上，不会获得替代授权。

当经核验的原回读至少有一个可用时间戳时，`readback_completion.timing` 会展示可用的 Activity 调度、Worker 启动与已接受完成事件，耗时跨度使用同一 History 时钟下的纳秒值；端点缺失、格式错误或倒置时对应跨度为 `null`。资源所有者的原始释放仍为独立回执。

当在线状态核验了原始唤醒 History 时，`recipient.history.timing` 会展示回读就绪、调度、Worker 启动与投递终止的事件 ID 及 Temporal 时间戳，间隔同样采用同一 History 时钟下的纳秒值；时间戳缺失或倒置时对应间隔为 `null`。实际载荷启动与清理请以原原生回执为准。

当原生续跑拥有经核验的最终回执且匹配宿主机启动与进程身份时，`native_start.payload_timing` 可展示从原始原生授权到进程所有者首次观察到所选可执行文件的时间间隔。该间隔使用 Linux `CLOCK_BOOTTIME`，包含授权之后的全部原始槽位等待时间。当两个原始端点均可用时，控制台会以毫秒展示该间隔。

### 准入受保护的回读结果或已确认的观察

在已冻结接手方并启用定时回读的那个任务上设置 `"wake_on_observe": true`，即可允许两种来源共同驱动同一任务及其原生续跑。先用 `observe-check --confirm` 记录原待完成 Job；随后已确认的通过观察会绑定该已接受的等待记录，并可在原到期时刻触发唤醒；受保护的 Activity 同样可以提供原通过结果并使下游依赖就绪。两条路径共用同一原始回读窗口、接手方、STOP 与 Campaign 截止时间。在原始等待回执之前记录的通过观察不会武装唤醒。

当受保护回读结果率先到达时，该任务即变为 `observed`，携带其 Activity 证明，且终态 Update 回执为 `null`。在 Campaign 仍能报告实时任务状态期间，后续 `observe-check` 可直接返回该原 Activity 完成结果。手动唤醒会记录其终态 Update，并在 `recipient.history.intent.source` 中标明。若受保护读取正在运行期间手动结果被接受，它可以先于读取器结束而驱动续跑；该 Activity 仍保留其原截止时间与清理所有者。

在 Campaign 关闭后或 Worker 不可用时，使用在线状态读取原 History：

```bash
ergora run campaign status my-project fixed-check-plan --online --task-id verify-baseline
```

在 `readback_completion` 中读取经校验的受保护结果。如果同一任务的手动 Update 在竞态中落败，其在 `task_observation_history` 中的终态条目会保留原 Run ID 与 Update ID、已接受和已完成事件 ID、`status: failed`、`reason: readback_already_admitted` 及 `receipt: null`，原结果仍由该 Activity 提供。无论是读取状态还是重复观察，都不会投递第二次续跑。

当工作流状态不可用时，如果 History 核验了关联唤醒或相同迟到 Update 的 `readback_already_admitted` 决定，任务视图会将该受保护结果标记为 `observed`；该历史任务仍保持不可执行（`eligible: false`），其终态 Update 回执仍为 `null`。

在已选定定时固定检查且配置了冻结接手方的任务上，将 `"wake_on_owner_notice": true` 与 `"wake_on_observe": true` 搭配使用：一旦原等待 Update 获得核验，标准 Worker 即可校验同一 Job 所有者已落盘的通过回执与清理，并在 `readback.due_at` 之前提前唤醒原接手方。若在 `readback.due_at` 前尚无任何通过来源被准入，受保护 Timer 会兜底触发。原 `readback.deadline_at` 与 STOP 对两条路径均有效。

对于无依赖的根任务，可增加 `"arm_wait_on_worker": true`，让标准 Worker 在 `readback.due_at` 之前自动记录首次等待观察。它会等待原授权请求、校验精确 Job 处于 `queued` 或 `attempted` 状态，并在发送前先保存原 Update 尝试；替代 Worker 会对同一尝试对账。如果该 Job 已到达终态，请直接读取其既有结果。Worker 不会伪造待完成观察，也不会启动该 Job。常规手动观察仍按原有规则可用。

在启用自动首次等待的新计划上，设置 `"owner_notice_through_deadline": true` 可允许 Worker 在已确认的读取截止点之前记录首次等待并接收原通过结果。该截止点等于读取截止时间减去既有清理预留；受保护读取仍可按原 `due_at` 启动。Worker 与读取 Activity 共用同一等待回执且最多准入一份结果。该所有者窗口过期后，指定任务的状态会报告 `original_wait_window_elapsed` 及精确的 `cutoff_at`。

在启用自动首次等待的新计划上，设置 `"admit_completed_before_first_wait": true` 可允许将已经通过的原 Job 直接作为首次所有者观察准入。Worker 会在所选所有者窗口内校验冻结的 Job 身份、通过回执与确认清理，随后为原接手方记录一条终态 Update。已保存或已观察到的等待记录仍保留其原有对账要求；独立任务指派仍须基于已接受的等待记录调度。直接终态唤醒具有 `kind: owner_update`、经核验的终态 Update ID 及其原始证据摘要。

使用 `campaign status --task-id TASK` 或控制台时间线选中该任务。在默认首次观察策略下，如果原登记 Job 已有经核验的通过结果、确认清理且无 Job STOP 屏障，而所选任务尚未保存或观察到任何等待或终态 Update，则 `task_evidence.first_wait_blocker` 会显示 `original_job_terminal` 及经核验 Job 观察的 SHA-256。该状态读取为操作者提供证据，准入权仍归原 Worker。在默认所有者窗口下，如果同一 Job 处于 `queued`、`attempted` 或满足已选直接终态观察条件，但开放中的 Campaign 已越过原自动等待到期时刻且仍无已保存或已观察到的 Update，则所选任务状态会报告 `original_wait_due_elapsed`、`due_at` 以及经核验观察的 SHA-256；只要受保护读取窗口仍有效，可使用原确认观察命令请求等待。

通过在线状态在 `task_observation_history[TASK].terminal` 中读取经校验的终态 Update ID 与回执。对于所有者唤醒，`recipient.history.intent.source.kind` 为 `owner_update` 且其 `update_id` 与该终态条目一致；原生执行结果见 `recipient.native_receipt`。重复通知会对同一已保存 Update 尝试对账。若回复不确定，请保留该 Update ID 并重读原 History，不要重发通知。

在同一固定检查任务（已启用 `"wake_on_observe": true`）上设置 `"recover_fixed_check_receipt": true`，可允许在原受保护 Activity 启动后发生心跳超时时执行一次仅核对回执（receipt-only）的恢复。Worker 会在同一等待回执、Job 与 Campaign Run 下，于原读取截止时间与 STOP 屏障内校验已保存的通过回执与原读取器清理；核验通过的恢复可提供那一次原始唤醒。

在线状态会将经校验的超时保留在 `readback_terminal` 中，并通过 `readback_completion.recovery_history.original_timeout_event_id` 将经校验的恢复与之关联。经校验但未成功的恢复显示在 `readback_followup_terminal` 中。如果无法读取 History，或 History 既未确认完成也未确认终态事件，`readback_history_status` 会分别报告 `unavailable` 或 `unresolved`。若回执无法校验，实时任务的 `readback_observation.status` 可能保持 `unknown`。

### 接收原固定检查的签名 CI 通知

启用自动首次等待的任务可以接入一个 GitHub Actions 通知源。请同时设置 `owner_notice_through_deadline: true` 与 `admit_completed_before_first_wait: true`，以便 Worker 在完成后首次轮询时也能观察到原 Job。确认范围覆盖冻结接手方及独立授权的固定检查 Job。在任务中指定原始仓库、工作流路径、Run、尝试次数与 head 提交：

```json
{
  "github_actions_notice": {
    "repository": "OWNER/REPOSITORY",
    "workflow_path": ".github/workflows/portability.yml",
    "run_id": 42,
    "run_attempt": 1,
    "head_sha": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "secret_env": "ERGORA_GITHUB_NOTICE_SECRET"
  }
}
```

发布方中继服务须提供一次成功且已完成的 `workflow_run` 原始 JSON 正文、`X-GitHub-Delivery` 和 `X-Hub-Signature-256`。CLI 最多接受 131,072 字节正文，并针对精确字节校验签名。接收端通过指定的环境变量引用获取匹配密钥。

```bash
ergora run campaign receive-notice PROJECT CAMPAIGN --payload BODY.json \
  --delivery-id "$GITHUB_DELIVERY_ID" --signature "$GITHUB_SIGNATURE_256"
```

成功响应会在 `external_notice` 中确认一条持久提示（hint）；重复投递同一 delivery 会返回已保存的记录。Worker 仍可照常记录待完成等待；在 `due_at` 之前，仅当该经认证的提示已落盘时，其自动所有者观察才能推进终态结果。如果提示缺席，到期后既有的 Timer 仍可读取已武装的等待，或由 Worker 在首次观察时直接观察已完成的原 Job。固定检查所有者始终对通过证据与确认清理负责；提示本身既不能提交 Job，也不能授权接手方。在到期时刻或 STOP 之后到达的新投递会被拒绝。使用 `campaign status` 读取已保存的提示以及独立核验的终态 Update 与原生结果。

该时间边界是在接收端、Worker 与 Temporal 共享同一宿主机时钟的前提下验证的；跨时钟部署需要自行开展到期时间验证。

所选任务的控制台时间线会展示提示回执与原到期时间，并与独立的 Job、History 和接手方证据并列显示。CLI `campaign status` 报告相同状态，并在可用时通过 `external_notice.receipt` 给出原始记录。即便已保存的提示不可读，两处视图仍会完整保留其余原始证据。

### 为同一指派角色安排一项独立任务

本地操作者可在同一份确认计划中包含一个可选的 `assignment`。通过 `waiting_task_id` 选中原定时固定检查任务，并为 `next_task` 指定一个不同的任务 ID。两个原生会话必须使用相同的已登记角色及权限代次（从 `ergora project show PROJECT` 的 `native_authority_revisions` 读取该角色代次；若该角色无单独值，则使用项目修订版本）。为独立任务选择一个独立授权的原生会话及其最新已停止父轮次；该轮次受自身的 prompt、超时、角色设置与已保存上下文约束。

```json
{
  "assignee": {"role": "performance-analyst", "generation": 7},
  "waiting_task_id": "existing-fixed-check",
  "next_task": {
    "task_id": "review-independent-input",
    "recipient": {
      "session_id": "independent-session",
      "parent_run_id": "independent-parent",
      "intent_id": "review-independent-input-once",
      "prompt": "审查已准备好的独立输入。",
      "timeout_seconds": 30
    }
  }
}
```

当原等待 Update 被接受且其回执经核验后，标准 Worker 会在校验原已停止父轮次并获取已释放的原生会话锁之后认领该独立任务。该独立授权轮次在所选会话上以其自身超时运行，并受限于整体 Campaign 截止时间。原 Job 保留其自身的授权、时钟与执行器，定时回读则独立推进。启用 `wake_on_observe` 后，首个经核验的通过来源可提供原结果唤醒；但原固定检查接手方仅在共享 Campaign 指派槽位释放可用后才会续跑，且依然要求匹配其精确的已停止父轮次。如果独立会话之后被另行使用，可能会暂时持有其原生锁；待该锁释放后，Campaign 会校验原指派轮次及其自身清理。

显式的固定检查试点可将 `assignment.next_task.successor` 绑定到某项已接受后继的 `parent_task_id`、`obligation_id` 与 `scope`。该试点选取归属冻结角色、且端点为 `native-turn://INTENT_ID`（与接手方意图匹配）的后继；显式指定的后继预算须与其超时一致。Worker 在保存原生预留之前会解析胜出认领与当前接受状态，并在执行前重新核查 STOP、权限、到期以及接受状态变更。该试点要求预先从经认证的接受记录生产者处取得决定。

通过 `assignment.claim` 读取独立任务的原等待与 A1 释放引用；在线状态通过 `assignment.history` 读取已接受的等待 Update 与精确的 A2 Activity；通过 `assignment.native_receipt` 查看 A2 的分派、载荷启动、用量与原进程结果；`assignment.release` 在可用时标识经确认释放的原生槽位。未完成的启动会继续占用共享指派槽位，直至原证据将其解决。Worker 替换与重复观察均对原尝试对账。STOP 与到期同时约束 Campaign 中的两个接手方。该指派仅在本地操作者权限下覆盖同一 Campaign 内这两项选定任务。

在只读的“正式任务”控制台中，选择正在等待的固定检查任务即可查看其独立指派。指派面板仅出现在该任务下，并将其证据关联到原等待回执；面板分别展示 Temporal Activity History、原生执行与槽位释放。即便原生轮次成功并释放了槽位，经核验的 Activity 超时仍会显示其原始终态事件 ID。[在正式任务中检查直属依赖](#在正式任务中检查直属依赖)

对于托管训练接手方唤醒或独立任务指派，控制台可展示来自同一原始 Temporal History 的三段毫秒耗时：从就绪到 Activity 调度、从调度到 Worker 启动、以及从 Worker 启动到 Activity 终态事件。原接手方（A1）以经核验的回读完成作为就绪起点；独立任务（A2）对于固定检查以经核验的等待 Update 完成作为起点，对于托管训练则以经核验的首个 Workflow 启动事件作为起点。若任一时间戳缺失、非法或倒置，控制台会省略对应间隔。请结合任何原始阻塞项或超时一同解读耗时；实际载荷启动与清理以原原生回执为准，资源释放以资源所有者回执为准。

对于托管训练任务指派，将 `assignment.waiting_task_id` 设为启用了 `wait_for_live: true` 且声明了接手方的 `training_full_result` 根任务。两个独立授权的原生会话须使用相同的已登记角色及权限代次，并选用原门禁来源与所选运行时匹配的待完成训练尝试。在首次 Temporal Start 之前，`campaign create` 会冻结并复核该精确已登记待完成尝试及其持久启动确认。Worker 会校验首个 `WorkflowExecutionStarted` 历史事件与原 A2 调度，并在 A2 认领前、拿到 A2 会话锁准备原生预留后以及载荷启动前一刻再次核查该待完成尝试。若待完成证明在预留前失效，将返回 `training_pending_unavailable`；预留后发生则由原原生所有者记录失败启动并确认清理。当共享槽位可用且原结果经核验通过时，A1 才会续跑。训练结果、槽位释放、进程清理与资源所有者的租约观察各自保留独立证据，原截止点与 STOP 屏障照常生效。在选中的 A1 时间线上，只要 A1 的唤醒调度、回读来源、已停止父轮次与角色权限仍全部核验通过且尚无 A1 预留，一条只读提示就会报告 A2 槽位释放尚未确认并建议重读原证据；当确认所有者释放、触发 STOP 或任一已核验证据失效时，该提示自动清除。[托管训练完整结果回读](#读取单次托管训练完整结果)

如需并行运行两个独立授权的角色，请将各自的原验证来源与回读窗口分别冻结在各自的计划中，为每个接手方绑定该角色独立授权的原生会话及精确已停止父轮次，以互异的 Campaign ID 确认创建，并在各自的专用队列上分别运行 `ergora run campaign worker PROJECT CAMPAIGN`。每个可选 `assignment` 在其所属 Campaign 内仅使用单一已登记角色与权限代次。对每个 Campaign 分别运行 `ergora run campaign status PROJECT CAMPAIGN --online --task-id TASK` 核验原 Run、回读与原生回执，选中等待任务查看指派证据。如需停止某个 Campaign，在其 Worker 可用时针对目标 Campaign 执行 `ergora run campaign stop PROJECT CAMPAIGN --confirm`，并在在线状态中核验其原 STOP 回执与关闭状态。[创建并运行 Campaign](#记录有限优化-campaign) · [停止原 Campaign](#停止原-campaign-计划)

### 读取单次托管训练完整结果

record-only 计划可包含一个根任务，其来源为 `{"kind":"training_full_result","locator":{...}}`，并在 `readback` 中指定 `due_at` 与 `deadline_at`。`locator` 须提供同一项目原托管完整验证的六个字段：`experiment_id`、`workflow_id`、`run_id`、`job_id`、`native_request_sha256` 和 `attempt_sha256`。请在授权该训练尝试之前先绑定 Temporal，使登记信息与项目修订版本同 Campaign 保持一致。

原 Run 根据确认计划武装这一次受保护读取。精确的成功原生结果与归档证据使该根任务变为 `observed`。回读会记录结果摘要以及原资源所有者独立的租约观察。固定检查任务可以依赖该结果，但仍须拥有其自身的原始授权与确认观察。

如果原托管尝试在 `due_at` 时可能仍在运行，可在 `full_result` 来源中与 `kind`、`locator` 并列添加 `"wait_for_live":true`。这样受保护读取器便可在原读取窗口内等待该精确已确认尝试的监督器发布执行器回收记录；剩余时间包含 Campaign 清理预留。经核验的终态结果沿用相同的证据校验；若缺少确认记录或监督器失联且无回收记录，结果将保持不可用。省略该字段则表示在 `due_at` 执行一次即时读取。

如需在观察到该精确结果后授权一次原生续跑，可向该训练根任务添加既有的 `recipient` 声明。同一已登记项目与修订版本提供已停止的原生 Codex 父轮次及其已批准 prompt。结果证据与租约观察保留在 Campaign 回执中，由原经核验的 Activity 结果触发那一次续跑。

使用 `campaign status PROJECT CAMPAIGN --online --task-id TASK` 查看原始经核验的结果、Activity 与任何接手方证据，即便 Worker 已退出亦可读。Campaign STOP 与读取截止点约束该读取器；原训练执行器与资源所有者各自保持其操作控制权。

当原完整结果读取 Activity 失败、超时或被取消时，在线 CLI 状态会在 `readback_terminal` 中给出其经校验的 History 事件 ID 及任何可用的类型化原因。对于已启用的完整结果后续处理，仅当 History 确认其失败、超时或取消时，在线状态才会报告 `readback_followup_terminal`，并将 `original_timeout_event_id` 关联到后续 Activity 自身的调度、终态事件 ID 以及（若存在）启动事件 ID。选中的训练时间线会分栏展示每条经校验的终态记录。这些记录仅描述读取 Activity 的结果，成功证据保留在 `readback_completion` 中。如果在线 History 不可用或没有经校验的终态读取，`readback_history_status` 分别报告 `unavailable` 或 `unresolved`；History 矛盾保留其原有状态。这些只读字段不改变实时任务资格。

在声明了接手方的完整结果任务上，于任务层级设置 `"recover_full_result_receipt": true` 可允许在原 Activity 心跳超时后执行一次只读回执恢复。恢复过程在同一读取窗口与 STOP 屏障内校验已保存的结果与原读取器清理。状态会在 `readback_terminal` 中保留原超时，并在 `readback_completion.recovery_history` 中标明这次独立恢复。原 Job、读取器与声明接手方均保持原始身份。

对于实时等待完整结果且声明了接手方的任务，可改选 `"reobserve_full_result_after_reader_loss": true`。原心跳超时后，允许一个不同的受监管读取器在原读取窗口内重新观察同一个原 Job。准入要求：原 Worker 与守卫进程均已退出、原读取器在中断后已被回收，且原结果、取消与 STOP 记录均不存在。重读复用同一六字段定位符，并可唤醒声明接手方一次；状态会标明其独立的 Activity 与中断证明。在选中的训练时间线上，经核验的重读完成显示为 **守卫重读 Activity 完成事件 ID**，经核验的仅回执恢复完成显示为 **回执核对 Activity 完成事件 ID**。若原读取器已成功但缺少回执，结果将保持不可用。

当工作流状态不可用时，经核验的托管训练回读仍会将原根任务显示为 `observed`，并带有 `state_source: history` 与 `eligible: false`（此规则同样适用于托管筛选与租约释放观察）。下游依赖任务的当前状态与执行资格仍需依赖实时工作流观察。

### 读取单次托管训练筛选结论

使用 `{"kind":"training_screen_result","locator":{...}}` 作为读取原托管筛选结果的根任务，提供相同的六个定位符字段以及 `due_at` 与 `deadline_at` 窗口。可选的 `recipient` 使用既有的冻结会话、父轮次与 prompt 唤醒一名已授权专家。

针对所选任务，`campaign status PROJECT CAMPAIGN --online --task-id TASK` 返回原始的 `SCREEN_COMPLETED` 或 `SCREEN_REJECTED` 状态、字面结论（decision）、诊断引用以及独立的租约观察。经核验的拒绝同样属于有效决策证据，可以唤醒所选接手方；任何后续完整对比仍须使用其独立准备的实验与原始执行授权。

在声明了 `recipient` 的该定时筛选任务上设置 `"wake_on_screen_owner_notice": true` 可允许提前读取。标准 Worker 会为原执行器回收保存一条通知，并向原 Run 发送 `ergora_campaign_screen_owner_notice` Signal。提前读取前，Worker 会核验该 Signal 与已保存通知、原始回收摘要及所选原生尝试的一致性；原受保护筛选读取器在校验类型化结论后方可唤醒声明的接手方。不可用的通知会让读取留在原 `due_at` Timer 上。原 `deadline_at` 与 STOP 屏障对两条路径均有效。回读 History 记录 Temporal 实际调度类型化读取的时刻——即使通知检查在 `due_at` 之前完成，实际调度仍可能落在 `due_at` 之后。

在 `readback_completion` 中读取经核验的类型化结果，包括 `native_result_state`、`decision` 与 `reap_record_sha256`。对于启用了该选项的筛选任务，结果中的 `original_trigger.kind` 标识 History 所核验的触发路径：`screen_owner_notice` 路径包含原 Signal 事件 ID 与通知检查完成事件 ID；`due_time` 路径标识在原 `due_at` 及之后发生的读取（包括在到期后才启动的 Worker）。控制台展示相同路径。独立租约观察见 `readback_completion.local_gpu_lease`，原原生轮次见 `recipient.native_receipt`。

对于启用了该选项的筛选任务，CLI 状态与所选控制台时间线会显示绑定的本地所有者通知是否已保存，并给出原到期时间以及（若可用）通知中记录的回收摘要。正在进行中的 Workflow Task 可能会将已确认的 Signal 暂存在缓冲中；最终由已提交的 History 与通知检查确立同一原 Run 上实际观察到的触发路径。

在声明了 `recipient` 的该定时筛选任务上设置 `"recover_screen_receipt": true`，可允许在原读取 Activity 启动后发生心跳超时时执行一次仅核对回执的恢复。恢复过程在同一读取截止时间与 STOP 屏障内，针对同一尝试与 Campaign Run 校验已保存的筛选结论与原读取器清理，并可依据原结论唤醒声明的接手方一次。新的训练启动仍需各自独立的执行授权。

在线状态在 `readback_terminal` 中保留经校验的原超时；经校验的恢复保留 `readback_completion.native_result_state` 和 `readback_completion.decision`，并通过 `readback_completion.recovery_history.original_timeout_event_id` 关联原超时。经校验但未成功的后续尝试显示在 `readback_followup_terminal` 中。

### 读取单次原始托管 GPU 租约释放

使用 `{"kind":"training_gpu_release","locator":{...}}` 作为观察原始托管训练租约的根任务。在上述六个训练定位符字段基础上补充原池的 `session_id` 与 `lease_id`，并声明原有的 `due_at` 与 `deadline_at` 窗口。可选的 `recipient` 在原资源所有者于该读取窗口内确认匹配释放后授权一次续跑。

使用 `campaign status PROJECT CAMPAIGN --online --task-id TASK` 读取独立核验的释放与守卫引用。该读取保留原清理、截止时间与 STOP 约束；原训练结果仍归训练所有者所有。当前池容量以及后续消耗资源的执行仍取决于当前资源池和后继任务各自的原始授权。

在声明了 `recipient` 的释放任务上设置 `"recover_release_receipt": true`，可允许在原读取器的 Activity 回复发生心跳超时后，对已持久化的回执执行一次本地校验。恢复过程在同一读取窗口与 STOP 屏障内校验原尝试与清理；状态保留原 Activity 超时，并在已保存回执被接受时单独展示 `readback_completion.recovery_history`。声明接手方沿用其原授权；回执恢复期间不会运行任何新的所有者操作或原生读取器。

### 用固定检查记录目标

使用此流程在本地 Campaign 中确认一个固定检查目标。

1. 在 Campaign 计划中使用 `goal_policy: {"parent_task_id":"candidate-goal"}` 启用该模式。计划须包含一个人工观测的固定检查任务和该父任务的一份冻结验收契约。将该任务 ID 同时填入 `task_ids` 和 `required_work_units`。
2. 运行现有 `campaign preview`。随后使用相同的修订号和计划摘要运行 `campaign create --confirm`。
3. 使用 `campaign observe-check --confirm` 记录原始检查。
4. 记录已批准的决策 JSON。
   `ergora run campaign record-acceptance PROJECT CAMPAIGN decision.json --command-id DECISION_ID --confirm`
   同一决策须复用相同的命令 ID。命令使用 `unix:<effective-user-id>` 作为执行者 ID。将其填入 `authorized_deciders` 和 `decision.decided_by`。
5. 运行 `campaign status --online`。读取 `goal_mode.status`。目标完成需要已接受的决策和匹配的原始检查回执。同一状态视图也会报告原 Campaign 的 STOP 或过期状态。

### 发布固定检查验收

在只要求通过一项固定检查的独立合同中设置 `fixed_check_publisher: {"name":"verify-candidate","secret_env":"CI_ACCEPTANCE_SECRET","task_id":"check"}`。签名端和接收进程共用该发布方的专用密钥。计划中只保存环境变量名称。发布方有专门权限，操作员使用 `authorized_deciders`。

`observe-check` 返回 `observed` 后，准备包含以下字段的 UTF-8 JSON：

| 字段 | 值 |
|---|---|
| `schema_version` | `1` |
| `project`、`campaign`、`attempt_sha256`、`run_id` | 原 Campaign 启动响应中的值 |
| `parent_task_id` | 冻结的验收合同 ID |
| `command_id` | 此次发布使用的稳定 ID |
| `check_update_id`、`receipt_sha256` | 原检查响应的 `update_id` 和 `receipt` 的规范 JSON SHA-256 |

计算回执摘要时，对 JSON 键排序，使用紧凑分隔符，直接保留 UTF-8 字符。将 `sha256=<小写十六进制>` 写入签名文件。HMAC-SHA256 的密钥使用 UTF-8 编码，签名内容为 `b"ergora:fixed-check-acceptance:v1\n"` 后接 JSON 文件的原始字节。

```bash
ergora run campaign publish-acceptance PROJECT CAMPAIGN publication.json --signature-file publication.sig
```

Campaign 核对原 Run 和固定检查的终态 Update。发布方可以验收尚无裁决的父任务。需要人工批准、CI 评审证据或验收后继的合同由操作员处理。需要恢复已记录的裁决时，复用同一请求和命令 ID。STOP 后拒绝新增验收写入。

## 在正式任务中检查直属依赖

在只读的 Campaign 时间线中输入原 Campaign ID 与任务 ID。**直属依赖** 表格会为所选任务冻结的 `depends_on` 中的每一项展示原任务 ID、可用状态与证据来源；对应接口响应在 `direct_dependencies` 中提供 `task_id`、`status` 和 `state_source`。来源为 `workflow` 表示经校验的工作流状态，`history` 表示经校验的原始 History 观察；不可用的行使用 `state_source: unavailable` 且 `status: null`。

检查实时准入请查看所选任务自身的 `eligible` 字段。STOP 之后前置任务仍可能保持 `observed`，而所选任务报告 `eligible: false`。当工作流状态不可用时，原始 History 依然可以在依赖表中核验处于 `observed` 状态的托管根任务；此时选中的下游依赖任务 `task_state` 为 `null`，其当前资格需等待实时工作流读取。

选中原固定检查任务即可在 **原接手唤醒** 中查看唤醒 History，在 **原接手原生回执** 中查看原生证据。对于所有者唤醒，可将 **原 Update 与 History** 中的终态 Update 与在线状态里的 `owner_update` 来源对照；查看原生回执中的 **原接手进程启动** 以确认载荷启动。这些面板会结合可用回执证据展示已记录的 STOP 阻塞项与未完成分派。当接手方处于 `awaiting_readback` 且尚无意图、History 或原生回执时，控制台会省略这两个面板。[读取原所有者 Update](#准入受保护的回读结果或已确认的观察)
