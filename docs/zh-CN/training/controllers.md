# 授权与监督有限训练控制器

[English](../../training/controllers.md) · 简体中文 · [文档索引](../../README.zh-CN.md)

请从[已准备好的原实验](prepare-experiments.md)开始。本页用于授权一组有限冻结候选及其原预算；[单实验执行](execution.md)与[证据验收](evidence-and-approval.md)仍各自独立。

## 冻结有限候选与预算策略

在 Linux/WSL2 上，将 1–32 个已准备、尚未提交的原实验保存为一份完整的 [schema2 输入](../../../src/ergora/data/schemas/training-cycle-v2.json)。下方示例选择完整执行；有界筛选搜索还需额外冻结其已准备好的搜索、诊断、分析师及受支持的 CPU 资源选择。先用 `training show` 获取每个实验的完整清单 SHA，将下方两处占位符替换为各自的 64 位小写十六进制 SHA，并保存为 `cycle-request.json`。实验 ID 也必须与已准备的原件一致：

```json
{
  "schema_version": 2,
  "execution_scope": "ordered-selected-native-once",
  "budget": {"wall_seconds": 900, "cleanup_seconds": 170, "control_timeout_seconds": 7},
  "candidates": [
    {"experiment_id": "trial-a", "manifest_sha256": "REPLACE_WITH_TRIAL_A_SHA256", "change": "解除已定位的重复计算", "next_bottleneck": "测量后重新确认"},
    {"experiment_id": "trial-b", "manifest_sha256": "REPLACE_WITH_TRIAL_B_SHA256", "change": "优化同一合同下的另一个候选", "next_bottleneck": "保留本轮原始证据"}
  ]
}
```

```bash
ergora run training cycle-create my-project --definition cycle-request.json --directory "$HOME/ergora-inputs/cycle-01"
ergora run training cycle-read "$HOME/ergora-inputs/cycle-01" --sha256 EXACT_CYCLE_SHA256
```

`cycle-create` 只读使用原登记和 `check-start`，保存完整的项目/登记快照、全部候选观察和策略，并返回整个 `cycle.json` 的 SHA。它绝不覆盖已有目录。候选顺序固定，试验次数上限即为列表长度。实验不能重复，也不能已存在 `prepared / unknown / submitted / rejected` 意图。所有候选必须共享同一初始基线、工作负载、数据/初始状态/环境/校验合同、质量要求与比较策略，每个候选、`track` 和 `allowed_changes` 均完整保留。若合同不一致，请修正真实选择，不要静默放宽阈值。

三个预算值均为严格整数。清理预留包含在总墙钟时间内，满足 `1 <= cleanup_seconds < wall_seconds`。`control_timeout_seconds` 是原用例超时的 1–60 秒上界；预算提交会在原剩余阶段内检查或终止调用，但它不是整个用例的硬截止时间。`cycle-create` 本身既不启动预算也不启动控制器；显式授权和提交必须遵循该原输入。本预算不提供费用或 GPU 卡时计量。

离线 `cycle-read` 不需要项目、SDK、服务或密钥。它校验所选完整 SHA、版本及内部绑定，完整保留原观察。`coverage` 显式说明已保存的本地观察边界：未查询运行时、未认证出处、未授权执行、预算未启动；旧的 `ready` 字段不确立当前准入。文件限制为 10,000,000 个 UTF-8 字节及 64 层嵌套 / 100,000 个值，超限输入会被拒绝而非截断。输入保留原控制目录、登记和执行路径，可跨机离线阅读；但真正执行必须在原受支持环境中重新核验身份，该文件既不能迁移活动运行，也不构成新启动授权。

## 启动本地训练预算并恢复原授权

在原 Linux/WSL2 环境和控制目录中，为这份有限输入启动一次不可续期的本地预算。先用 `project show my-project` 确认当前修订号，再选择项目内唯一的周期 ID 并显式确认：

```bash
ergora run training cycle-authorize my-project cycle-01 --directory "$HOME/ergora-inputs/cycle-01" --sha256 EXACT_CYCLE_SHA256 --revision REVISION --confirm
ergora run training cycle-status my-project cycle-01 --authorization-sha256 EXACT_AUTHORIZATION_SHA256
```

`EXACT_CYCLE_SHA256` 是 `cycle-create` 返回的完整文件 SHA。`EXACT_AUTHORIZATION_SHA256` 是授权结果中的 `authorization_sha256`，用于锁定所选原授权的规范化内容，该选项在状态查询时可省略。授权会先检查本控制目录的原登记日志、匹配的已发布结果、完整项目和执行归属，再保存原输入和一次性 UTC / `boot` / `CLOCK_BOOTTIME` 时刻，随后检查全部候选的完整当前准入。记录存放在 `CONTROL_HOME/training-cycles/PROJECT/CYCLE_ID/`。文件/目录持久化、全部检查、中断等待与恢复均消耗同一截止时间。清理预留位于总墙钟时间内；一旦 `work_remaining_seconds` 归零，不再允许任何新准入。

`status=ready` 仅表示观察时刻全部本地准入与原输入匹配且仍有剩余计算预算；`coverage.execution_authorized` 仍为 `false`。它不会创建提交意图、工作流或 job，不会启动 runner，也不会为原手动 `run-local` 提供自动停止保护。下文的 `cycle-start` 会显式绑定原提交，随后由 `execute` 选择托管计算。本地 `ready` 本身既不授予运行权限，也不代表任何性能结果。

中断或回复丢失后，请重复执行**完全相同的授权命令**。同一 ID 会先读取本地保存的完整输入、原授权和 `ready`，不要求外部输入目录依然存在，也绝不重启计时。若缺失 `ready`，仅在原剩余时间内复查全部候选。同一 ID 绑定不同输入 SHA 会被拒绝。切勿删除授权或更换 ID 来绕过原限额。`cycle-status` 仅检查原源码、完整记录、当前项目与时钟，不执行实时准入、Temporal 查询或密钥读取。已存在 `ready` 时，仍需在释放原锁并检查剩余时间后刷盘原目录，以在回复丢失或目录 `fsync` 失败后补齐同一可见记录的持久性；原字节保持不变，刷盘失败显示 `unknown`。若原锁繁忙则保持 `pending`/`exhausted`；尚未落盘完成的 `ready` 不算完成。此操作不需要 `temporal` extra。

`pending` 表示原授权已保存但完整准入尚未结束；`exhausted` 表示计算截止时间已过；`project-changed` 表示完整当前项目已偏离原修订号；`unknown` 会给出跨重启/跨主机、时钟不连续或时钟源缺失等具体原因。后三者均无法继续推进，原件保持不变。登记、输入或 `ready` 缺失/损坏，符号链接/特殊文件、重复键或非有限 JSON 均显式失败，绝不伪造记录或重新授权。原输入沿用 10 MB 与树结构上限，授权与 `ready` 各限 1 MiB。跨机器仅支持用 `cycle-read` 离线阅读输入，当前不支持迁移正在运行的授权。

若要执行整组有限选择，须在创建新周期 ID 时显式选择控制器模式并确认完整原选择。已有手动授权既不能升级，也不能重启预算：

```bash
ergora run training cycle-authorize-controller my-project controlled-cycle-01 --directory "$HOME/ergora-inputs/cycle-01" --sha256 EXACT_CYCLE_SHA256 --revision REVISION --confirm --execute-selected
ergora run training cycle-controller-prepare my-project controlled-cycle-01 --authorization-sha256 EXACT_AUTHORIZATION_SHA256 --revision REVISION
ergora run training cycle-controller-submit my-project controlled-cycle-01 --authorization-sha256 EXACT_AUTHORIZATION_SHA256
ergora run training cycle-controller-status my-project controlled-cycle-01 --authorization-sha256 EXACT_AUTHORIZATION_SHA256
```

针对基于当前运行时源码授权的单次周期无人值守本地交接，可带 `--wait-ready` 运行 `cycle-controller-submit`。调用方会等待原持久 `ready` 记录落盘、准备同一控制器意图，并通过其绑定队列提交。当监督轮次处于非活动状态时，请保持一个已授权进程可用于运行该命令。等待过程受原计算窗口限制；可见停止或不可用准入会报告原状态和原因。回复丢失或重启后，重复完全相同的等待命令即可核对已保存尝试。原控制器 Worker 与执行器各自拥有独立的运行时和资源证据。

配合原授权运行 `cycle-controller-reconcile`，可同时读取提交回执与 `worker_delivery`。`scheduled` 记录原历史中已调度的 Workflow Task；`started` 包含确立 Worker 已接收的 `scheduled` 与 `started` 事件 ID。有界读取也可能返回 `unobserved` 或 `unconfirmed`。候选 Job 执行与资源释放各自有独立记录。

当原运行处于运行中且 Worker 投递为 `scheduled` 时，`queue_polling` 会报告绑定命名空间内原 Workflow Task Queue 的 poller 数量。该计数反映服务端的轮询报告，实际领取仍以原 History 为准；轮询读取失败不会掩盖已取得的 `scheduled` 证据。

当前控制器同意采用 schema5，输入会显式冻结强完整验收链或 `bounded-screen-profile-skip`。当前仅有一套工作流/Worker 接口，没有 `--program-version` 选择器。手动 schema1 仍是独立的显式模式。旧 schema2/3/4 记录保留只读证据范围，不会被升级、重放或赋予新时钟。准备、排队、执行、核对与清理共用原截止时间。状态查询为只读；回复丢失时须核查同一批原身份；仅靠停止否决本身不证明执行器清理已完成。

## 有界 CPU 搜索与逐轮诊断

当前源码实现了 D1 合同；完整的 D1 运行时、服务/模型、匹配与真实收益验收仍属独立门禁。当前搜索和周期输入采用 schema2。搜索准备会为每个逻辑候选派生互不相同的筛选 ID 与完整验证 ID，并冻结两阶段真实准备、源码/配置/参考/策略关系以及完整源码材料。已准备的完整验证角色不授予 D1 完整执行权限。逻辑候选受原族投影和容量上限约束。

D1 启动仅显式授予选定筛选、剖析和无效应已知失败跳过操作。只有完整且经认证的 `SCREEN_COMPLETED` 或 `SCREEN_REJECTED` 试验（连同其必需诊断与清理）才能推进。普通失败/OOM/取消、部分结果、错误出处或未知清理会停止新启动，并保留原 ID 以供核对。跳过操作与最早的启动/原生机会保持原子性，并复用原合资格负结果证据；它不会创建任何工作、检查、捕获或分析师调用。

CPU 合同 C 是经操作者准入的源码/输入一致性合同。A 是原精确预览准备验收，并非效果授权；预览正文哈希与含确认意图哈希互不相同。缺失的历史 C/A/FD 事实不会被事后补填。普通有效的 C/A 与本地数据范围仍可能不支持分配；匹配要求双方都提供独立真实的主体、命名空间、根、祖先与窗口证明。不支持的匹配会显式可见，未接入真实租约/guard 的自动 GPU 模式仍不可用。

恢复操作复用最初捕获的 CPU 上下文引用与完整源码身份；缺失或已变更的原件不能用新观察或新时钟替代。owner、持久引用和已存数据边界见[训练执行合同](../architecture/execution/training.md)。

剖析使用独立的源码自有诊断窗口和固定严格读取器；剖析测得数值不进入非剖析计时或独立完整配对。捕获、派生与同步共用原 runner 与工作上限。必需项缺失、未知或回读失败会阻断继续推进；可选项不可用或未运行须给出实际原因；首败场景不能再获得一次额外捕获。基线和每次已执行筛选各自拥有一次固定只读分析师机会；跳过轮次仅使用历史诊断。模型调用机会之前须先持久化尝试记录，回复丢失时核查同一运行并执行原进程/MCP 清理。

状态会分别统计序列数、跳过数、已执行筛选数、`promising` 数与完整验收数。已知完整前缀的预算/停止截断可记为 `partial`；存在未决效果时优先记为 `needs-reconciliation`。D1 保持已验证收益数与完整验收数为零，不提升基线、不重排或扩展冻结空间，也不对目标 GPU 或模型质量做任何声明。源码、包、受控端口、真实服务与实际实验结果各自保持独立的证据范围。

## 在原预算内提交并持续监督截止时间

针对已授权选择中的单个实验，在同一系统启动周期内的原 Linux/WSL2 环境和控制目录中执行：

```bash
python -m pip install 'ergora[temporal]'
ergora ops services start my-project temporal training-budget-worker --revision REVISION --timeout 30
ergora run training cycle-start my-project cycle-01 trial-a --authorization-sha256 EXACT_AUTHORIZATION_SHA256 --revision REVISION
ergora run training submission my-project trial-a
```

`training-budget-worker` 是一个可选的独立服务，运行在已安装 Ergora 与 `temporal` extra 的应用 Python 环境中。它只消费 `ergora-training-budget-v1` 队列，在写入请求前先在原生注册表锁下核验完整原授权、当前项目、原 Experiment、存活 owner 和计算截止时间。原 `training-worker` 与旧队列仍独立运行。如果预算 Worker 未运行，请求会留在新队列中，同时截止时间 owner 仍会建立原围栏，不会回退到旧队列。Supervisor 显示 `RUNNING` 仅表示服务进程存活；`submission.status=submitted` 仅表示已取得原控制面 `run_id`。

`cycle-start` 通过原 `training start` 保存不可变意图与预算引用，在首次尝试前确认独立监督进程就绪。原尝试会消耗该实验的一次性启动机会；失败、回复丢失、`NOT_FOUND`、取消、更换周期或重启绝不退还。随后对同一意图的普通 `start`/`resume` 会自动保留预算绑定；已有无预算意图不能被接管。未绑定的旧启动和手动 `run-local` 不获得自动保护。

无论调用是否已返回，或提交 RPC 是否仍在途，owner 都独立承担截止时间监督责任。发生计算时间到期、原项目漂移或可捕获取消时，它会在原清理预留内凭完整原绑定建立本地围栏，再使用稳定取消 ID 核对原运行。其受监督辅助进程会为阻塞探测、注册表锁和目录同步设置边界。即使源码消失，先前经校验的缓存仍可尝试建立同一围栏，但不能延长授权。尚未创建的匹配请求会被围栏拒绝；已完成的原生结果保留原证据与人工发布流程。

读取 `submission.budget` 时，请区分 `authorization_status`、`owner_status`、`final` 与 `local_fence`。`unknown` 表示部分完成事实无法确认，绝不是重发许可。owner 结束后，原观察可对同步失败的同一可见围栏补齐目录同步与绑定复核；原 `final`、时钟与尝试字节保持不变，既不重启 owner 也不发布新启动。`SIGKILL`、owner 身份丢失、跨系统重启或原件缺失均不触发自动重启或接管。新托管执行的历史停止结果记录在 `budget.final.execution` 和 `budget.final.executor_stop_confirmed`；对当前原链路的持久停止观察请见[原链路观察](execution.md#显式托管执行与离线停止观察)。`executor_stop_confirmed=null` 的旧控制观察、围栏创建或取消投递均不能确立训练已停止。

新 owner 为监控、围栏、清理和发布分别使用独立监督器，避免某一阶段误回收另一阶段的子进程。`final.phases` 保留阶段 ID、业务状态、监督器返回码以及 `stopped` 观察；`stopped=true` 仅表示该阶段的辅助子树确实已被回收。即使后续围栏成功，较早的未知阶段仍保持 `unknown`。终态记录使用 2 MiB 有界读写，辅助进程与普通记录仍限 1 MiB；绝不会为塞入额外阶段元数据而截断原结果。

清理预留还包含这些进程的启动、同步和控制面调用时间。预留不足可能只留下同一围栏而没有 `final`。已经启动的安全清理会等待完成；操作系统回收延迟可能导致超过总截止时间，因此不构成硬实时保证。`overrun_seconds` 记录生成该终态观察时已经产生的超时。到期后不再启动新阶段，已到期阶段返回 `unknown`。升级会保留正在运行的旧 owner 身份与能力；新创建的 owner 使用新实现。

恢复时使用原意图的完整 SHA，不要更换周期 ID 或实验 ID：

```bash
ergora run training resume-start my-project trial-a --revision REVISION --intent-sha256 EXACT_START_INTENT_SHA256
ergora ops services logs my-project training-budget-worker --bytes 4096
```

上述流程为单个候选提供有预算提交与持续控制责任。手动逐候选路径上的托管计算仍需下一步显式选择；有限控制器则消费创建时显式冻结的执行同意。GPU、质量与性能收益仍需各自独立验收。

## 独立周期服务的集成入口

`training-cycle-worker` 在应用环境和所选原生安装下提供当前唯一的控制器接口，与预算 Worker 保持分离。现有常规队列为 `ergora-training-cycle-v3`，停止队列为 `ergora-training-cycle-stop-v3`；它们是当前不透明标识，并非版本选择项。

```bash
ergora ops services start my-project temporal training-budget-worker training-cycle-worker --revision REVISION --timeout 60
ergora ops services status my-project
ergora ops services logs my-project training-cycle-worker --bytes 4096
```

| 当前 Activity 名称 | 职责 |
| --- | --- |
| `ergora.training_cycle.start.v4` | 仅消耗冻结的当前候选机会。 |
| `ergora.training_cycle.reconcile.v4` | 在回复丢失后观察该原机会。 |
| `ergora.training_cycle.request-execution-or-observe.v4` | 请求或观察原托管执行。 |
| `ergora.training_cycle.observe-candidate.v4` | 读取原候选事实。 |
| `ergora.training_cycle.collect-round.v4` | 收集原完整验证/试验证据及固定诊断。 |
| `ergora.training_cycle.reconcile-round.v4` | 核对同一收集操作。 |
| `ergora.training_cycle.stop.v4` | 发布原停止否决、排空许可并观察清理。 |

业务输入不能自行声称工作流、运行、命名空间或尝试权限；仍须依赖 SDK 自有上下文与完整原绑定。控制器启动采用 schema5，而 `cycle-authorize` 仍是手动 schema1 入口。启动服务不会创建实验或 runner；历史记录也不会经由该 Worker 分发旧运行时。

控制器操作按原始字节数和 SHA 引用完整的原 `cycle.json` 与 `authorization.json`，并保留原时钟、策略与所选数量以供监督。授权内容 SHA 与其原始文件 SHA 保持分离。完整角色、源码固定版本及有序候选身份留在这些原文件中；变更或缺失的原件不能授予新工作。已知体量超过必需控制或根信封上限的输入会在首个预算时钟启动前被拒绝。后续 SDK 元数据、owner/前驱事实和操作者停止文本仍须通过各自的完整 32 KiB 检查；选择 32 个候选并不会豁免这些上限。

Activity 结果保留原操作身份，以及指向经校验标准输出的字节数和 SHA 引用。若无法取得完整原件，则保存完整内联 `unknown`。32 KiB 上限包含 SDK 元数据，超限显式失败。停止通知、持久停止、已排空父许可与执行子树停止分别报告。服务关闭时会先停止普通领取并等待真实资源清理，然后才关闭停止队列。已完全交接的预算根继续承担原有截止时间责任。停止整个周期请走其完整原停止协议：

```bash
ergora ops services stop my-project training-cycle-worker --revision REVISION --confirm --timeout 60
```

Supervisor 为周期服务预留 70 秒停止观察时间。CLI 控制最多等待 60 秒，首次可能返回 `unconfirmed`；请继续检查 `services status` 和日志，并保留原操作材料。强制终止或 PID 消失只是操作系统事实，实际业务停止仍需原停止链路。应用升级后或旧守护进程缺少新程序时，请通过[服务管理](../operations/services.md#显式服务管理)显式停止/关闭托管栈，再用新应用环境启动；新命令不会静默重载正在运行的旧守护进程。本地 Supervisor 需要 Linux/WSL2。

继续阅读：[提交、执行与恢复训练实验](execution.md) · [读取训练证据与批准精确结果](evidence-and-approval.md)。
