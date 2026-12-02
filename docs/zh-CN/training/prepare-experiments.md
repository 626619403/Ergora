# 准备精确训练实验

[English](../../training/prepare-experiments.md) · 简体中文 · [文档索引](../../README.zh-CN.md)

## 准备版本化原生源码

在 Linux/WSL2 上，使用已安装的 Ergora 和 Git，在尚不存在的持久目录中显式选择版本化源码。当前训练源码协议为 `training-executor-admission-v3`；它保留原有准入行为，并将 SDK 导入留在真正使用 CLI 的边界处：

```bash
ergora ops reference prepare-training \
  --protocol training-executor-admission-v3 \
  --directory "$HOME/.local/share/ergora/native/training-admission"
```

成功时返回 `status=source_prepared` 和规范化的 `installation`。该步骤只复制经校验的当前源码并同步描述符；`dependencies_installed`、`runtime_started` 和 `execution_authorized` 均为 `false`。它不会创建控制项目、实验或服务，也不会运行任何 runner。已有目录绝不会被覆盖。如果准备过程被中断，原目录会保留以供检查；如需重试，请另选一个新目录。

新源码保留原有 Git、双臂 runner、Sandbox、归档、MLflow 与结果处理逻辑，仅在原 `executor.lock` 内部新增一个窄准入接缝。当 `started.json` 已存在且尚无结果时，重入会被拒绝。不带该钩子的手动调用无法接管 `managed-execution/` 下的托管任务。已有结果仍以只读方式返回，且不能事后确立托管停止事实。当前源码会检查完整平台文件与固定描述符；空白、损坏、符号链接或遭篡改的声明会被直接拒绝。源码、示例与校验清单跟踪当前实现；公开 HTML/zip 仅记录原始出处。

源码准备仅复制当前源码并同步声明；它不会安装依赖、授予执行权限或启用自动多轮循环。原生准入与可信配置驱动不依赖 Temporal SDK；实际的 `run-local`/`approve` 控制面操作仍需要其原有依赖。训练安装必须与当前描述符匹配；已有运行仍受创建时固定的完整源码、owner、原时钟及单次启动约束。

依赖仍属于该原生安装自身的 `.venv` 和固定的 `requirements.lock`；基础 Ergora 或 `temporal` extra 均不能替代它们。源码准备不会初始化这些依赖。请先满足[当前原生环境配置门禁](../install/linux.md)、所选依赖/服务及显式可信容器边界。原参考手册描述的是其自身发行版，不会配置当前兼容的安装环境。[托管执行](execution.md#显式托管执行与离线停止观察)要求独立的新状态目录，且所有参与执行器必须使用相同协议；它不能接管旧的启动记录或仍在运行的旧 owner。模板提案和算子专家仅提供建议；执行仍需原预算与显式确认。有限候选控制器须[单独授权并提交](controllers.md#启动本地训练预算并恢复原授权)。

## 预览与初始化基线

首先登记一个选择了 `training-optimization` 及其参考安装的真实 Git 项目，然后填写模板中的 `baseline.json`。`commit` 必须是该仓库中完整存在的提交，配置与工作负载摘要必须真实。登记操作不代表这些测量或质量检查已经通过。

```bash
ergora run training baseline-preview my-project --baseline ./training-task/baseline.json
# 核对返回的完整 baseline、project_revision 和 baseline_sha256
ergora run training init-baseline my-project --baseline ./training-task/baseline.json \
  --revision REVISION --baseline-sha256 PREVIEW_BASELINE_CONTENT_SHA256
ergora run training list my-project
```

控制台的“训练实验” → “当前基线” → “预览与初始化基线”支持相同流程：粘贴完整 JSON、预览、核对完整材料和项目修订号，然后粘贴预览返回的内容 SHA 并确认。编辑 JSON 或切换项目会使旧预览失效。CLI、页面、`POST /api/projects/{project}/training/baseline-preview`（`baseline` 对象）以及 `POST .../init-baseline`（额外带 `revision / baseline_sha256`）共享同一应用入口。

内容 SHA 根据完整对象的规范化 JSON 计算，保留额外说明字段，同时忽略键顺序和格式空白。请使用预览返回的值，而不是文件的 `sha256sum`。回执中的 `current_baseline_file_sha256` 则是原文件的字节 SHA。CLI 原始输入和原生序列化文件各限制为 1 MiB；HTTP 沿用控制台现有的 4 MB 请求上限，且解析后的基线同样必须满足原生 1 MiB 上限。预览与初始化不需要 Temporal SDK、服务或 GPU。实际原子初始化使用原 `perfctl` 锁，仅支持 Linux/WSL2；原生 Windows 支持预览。

预览状态 `not_initialized` 表示尚无原基线，`already_initialized` 表示已存在完全一致的内容，`conflict` 表示存在不同内容。初始化成功返回 `initialized` 或 `already_initialized` 且 CLI 退出码为 0；错误或冲突返回非零退出码。如果初始化响应丢失，请重读列表、重新预览相同 JSON 并显式重试。已发布的相同文件会保留其原字节；不会创建额外基线，也不会覆盖不同内容。已有不同基线时必须走经审阅的迁移流程；本入口不提供替换能力。

## 预览与登记可信 runner

在 Linux/WSL2 控制环境中填写训练模板的 `runner-template.example.json`。预览与登记无需 Temporal SDK、服务或 GPU。runner 是由可信操作者授权的逐实验命令。登记只会保存 `argv` 而不运行它；后续原生 `run-local` 在执行时替换其中的 `{manifest}`/`{output}` 占位符。

```bash
ergora run training runner-preview my-project --runner ./training-task/runner-template.example.json
# 核对完整规范化 runner、project_revision 和 runner_sha256
ergora run training register-runner my-project --runner ./training-task/runner-template.example.json \
  --revision REVISION --runner-sha256 PREVIEW_RUNNER_CONTENT_SHA256
```

`project` 必须是当前已登记项目，`repo` 必须指向其 Git 根目录；回执会显示解析后的规范路径。原 `agentflow training runner-add` 登记逻辑负责校验字段、`argv` 与超时设置。`schema_version` 必须为整数 `2`；精确七个字段中包含 `configuration_readback`；超时为 1–82800 秒。普通完整命令将 `configuration_readback` 设为 `null`。预览仅在带有临时配置目录的隔离子进程中运行原登记器，不触碰真实配置。确认后，原登记器不可变地写入真实的 `training-runners/RUNNER_ID.json`。在共享配置目录中 ID 全局唯一；请在 ID 中包含项目名称与版本。

可信配置驱动使用非空 `configuration_readback`，固定 `training-configuration-driver-v1`、经审阅的 Git 源码引用、`source-bytes` 材料角色、观察方案以及必需的能力声明：`prepared_json_format`（`null` 或 `json-v1`）、`baseline_reference_protocol`（`null` 或 `baseline-reference-v1`）和 `screen`。`screen: null` 表示仅支持完整验证；筛选需声明 `{"protocol":"training-screen-v1","scheme":"project-screen-v1"}` 并同时声明 `baseline-reference-v1`。命令必须精确包含三个 `argv`：绝对路径 Python、`{configuration_driver}`、`{configuration_request}`。源码实现 `prepare(request)`、`describe(context)` 和 `run(context, request, output)`。在构造和两次观察之后，同一上下文执行清单所选操作，通过原托管入口消耗授权；手动 `run-local` 不会授予该驱动任何执行权限。输入只能由清单 `configuration_inputs` 指定：`{kind:"git-source",path:"<checkout相对普通文件>"}`，或由原准备 owner 生成的 `prepared-json` 描述符。能力声明必须与实际源码支持一致；不得通过回调名称探测能力。通过接口校验也不代表已存在针对任意目标训练框架的适配器。

普通托管完整验证 runner 可声明 `configuration_readback.local_gpu_pool`。其中 `configuration` 提供完整的本机 GPU 池 JSON，`session_id` 提供精确的已打开会话，`ordered_device_uuids` 提供其已配置物理 UUID 的有序子集，`runtime_sha256` 提供由 `ergora ops gpu-pool inspect` 报告的原摘要。该选择属于经审阅的不可变 runner 及其原原生请求的一部分。如果池生命周期发生变化，请在新的经审阅 runner 中为后续工作选择新会话。

启用该能力时，可信源码需实现 `run(context, request, output, *, run_guarded)`。在该回调内，`run_guarded(argv, *, cwd=None, env=None)` 使用现有 guard、原托管授权及选定设备运行一个子进程。默认工作目录为可信驱动检出目录。返回值包含受保护进程结果和独立观察到的池响应。请在原输出目录下写入预期工作负载产物并使用现有归档合同。包装器要求原受保护子进程成功，runner 结果才能成功。筛选、剖析和类型化 CPU 执行合同各自使用其已登记的执行范围。

需要校验启动输入的受保护 runner 可以声明 `configuration_readback.guarded_launch_preflight`，其值为 `training-guarded-launch-preflight-v1`。对应可信源码须实现 `check_guarded_launch(context, request, command)`。该回调会检查实际 `argv`、`cwd` 和环境变量的副本，其中包括池分配的 `CUDA_VISIBLE_DEVICES`。请结合原清单与配置核验工作负载特定输入（例如恢复角色与初始检查点）。返回 `None` 表示放行，或抛出带拒绝原因的异常。包装器在连接池之前会再次复核原授权，并启动提交给检查的那条命令。工作负载自身仍须验证实际加载的内容。

控制台的“训练实验” → “可信 runner” → “预览与登记 runner”提供相同流程。HTTP 使用 `POST /api/projects/{project}/training/runner-preview`（`runner` 对象）和 `POST .../register-runner`（额外带 `revision / runner_sha256`）。编辑内容或切换项目会使旧预览失效。已确认的内容 SHA 与原文件字节 SHA 分开显示。CLI 原始输入和原生序列化文件各限制为 1 MiB；HTTP 沿用现有 4 MB 信封上限。

预览状态为 `not_registered / already_registered / conflict`；成功确认返回 `registered / already_registered`。相同内容的重试保留原文件字节；相同 ID 不同内容会被拒绝，修改命令必须使用新的经审阅 ID。属于其他项目的 ID 会被拒绝且不泄露其命令。回执丢失后，请重新预览完全相同的 JSON、读取当前原件并显式确认重试。登记既不会提交实验，也不会批准训练合同。接下来继续准备实验。

## 准备精确实验与恢复部分发布

在登记可信 runner 和基线之后，填写经项目 owner 审阅的完整真实 `experiment.json`。实验 ID 在共享执行状态中全局唯一，请包含项目名称。已有原生实验仍可通过 `list / show` 查看。这些 CLI/HTTP 入口可在 Linux/WSL2 上运行，无需 Temporal SDK 或运行中的服务。准备不会运行 runner、提交工作流或批准性能结果，也不会替你将 `contract_approved` 改为 `true`。

```bash
ergora run training experiment-preview my-project --experiment ./training-task/experiment.json \
  --runner my-project-training-v1 --max-run-seconds 25200
# 核对完整 plan、三目标文件、baseline/runner、project_revision 及 preview_sha256
ergora run training prepare my-project --experiment ./training-task/experiment.json \
  --runner my-project-training-v1 --max-run-seconds 25200 \
  --revision REVISION --preview-sha256 PREVIEW_SHA256
ergora run training preparation my-project EXPERIMENT_ID
```

省略 `--max-run-seconds` 时使用原 owner 的默认窗口。显式指定的值范围为 60–86400 秒且必须覆盖 runner 超时；`0` 或 `False` 不等同于省略。CLI 原始草稿和每个原生文件各限制为 1 MiB；完整恢复意图限制为 16 MiB。超限输入会显式失败。预览在临时配置/状态目录中调用原 prepare，绑定真实 Git 提交、基线和比较器。spec URI 会映射回已登记的真实清单路径；清单字节绑定保留原 owner 的结果。预览不会写入真实执行目录。

确认时会先不可变地保存原意图，将正式意图文件及目录链同步至已登记状态根目录，并核验同一 inode 与原字节回读；此后原 prepare 才发布正式输出——两者并非同一原子事务。普通完整验证/Git 输入仍产生三个输出：全局清单、项目清单和 spec；`prepared-json` 会额外生成两份原始配置。`preparation` 无需 SDK 或服务，其状态包括 `not_recorded / intent_saved / partially_prepared / prepared / conflict / native_files_without_intent`。`prepared` 表示同一原意图及全部输出均已同步且回读一致。读取该状态会在原锁下确认已有原件的持久性；它既不补齐文件，也不更改 ID。目录同步或回读失败绝不会返回 `prepared`。规范化内容确认摘要 `preview_sha256` 与原意图 `intent_sha256` 标识同一冻结对象。每个已发布文件的字节 SHA 单独列出；文件 `sha256sum` 不能替代意图摘要。

如果请求失败或回执丢失，请先读取原实验 ID 的准备记录。重复完全相同的 `prepare` 会同步并核对同一原意图与当前已有文件，不会自动补齐缺失文件。使用原意图 SHA 和当前项目修订号显式确认恢复：

```bash
ergora run training resume-prepare my-project EXPERIMENT_ID \
  --revision CURRENT_REVISION --intent-sha256 ORIGINAL_INTENT_SHA256
ergora run training show my-project EXPERIMENT_ID
```

恢复会重新检查原始源码字节、登记身份、精确文件计划和已有内容，然后才由原 owner 补齐缺失输出；绝不覆盖不同内容。即使全部输出已完整，只要已存在 job、围栏（fence）或启动记录，显式恢复就会拒绝执行。这种情况下，`preparation` 或完全相同的 `prepare` 仍可用于确认已有原件并读取准备状态。若出现源码漂移、已有 job/围栏/启动记录，或存在不带本工具意图的旧原生文件，必须先核查原记录。本入口不会自动接管、清理或换用其他 ID 重试。原意图存放在已登记执行状态的 `ergora/training-preparations/` 下，不存在第二套实验数据库。

HTTP 使用 `POST /api/projects/{project}/training/experiment-preview`，携带 `experiment / runner_template_id / max_run_seconds`（允许省略或 `null`）；`POST .../prepare` 额外携带 `revision / preview_sha256`。读取使用 `GET .../training/{experiment_id}/preparation`；恢复使用 `POST .../training/{experiment_id}/resume-prepare`，携带 `revision / intent_sha256`。这些接口与 CLI 共享同一应用入口。在训练页面中，展开“准备实验”下的“预览与准备实验”，填入完整实验 JSON、已登记 runner ID 及可选窗口，预览完整发布计划，然后粘贴预览 SHA 确认。准备完成后查看原实验；提交仍须在实验详情中单独确认。

请求失败或重新打开页面后，展开“读取与恢复原准备记录”并输入原实验 ID，即可读取各文件事实。`intent_saved / partially_prepared` 会展示完整原意图与逐文件状态；粘贴原意图 SHA 可显式恢复。`conflict / native_files_without_intent` 不提供覆盖或接管操作。编辑输入或切换项目会使旧预览和延迟回执失效。发送期间面板会禁用以防重复点击。准备完成仅表示原件已持久化且一致，不代表已启动、训练成功或已批准采用。

## 选择完整验证或轻量筛选

当前每份实验清单都必须显式指定 `execution`：完整验证为 `{"operation":"full-verify"}`；轻量筛选为 `training-screen-v1`，并在 `execution.plan` 中给出筛选计划。第一轮仍须冻结模型算法、架构、规模、精度与训练目标，并保留原有 `checks_required`、`quality_required` 与完整 `performance_policy`。筛选仅覆盖源码声明的低成本检查与候选窗口；它不会授予 `full_verified`、`accepted`、控制器执行或发布权限。

首先通过[基线参考读取](evidence-and-approval.md#读取归档证据与原集成工单)获取精确选择器，并登记支持同一方案的可信源码。将下列片段并入完整实验中。将 SHA 占位符替换为真实标识；所选源码必须支持该方案、计数、阈值和输入计划。示例数值并非默认策略：

```json
{
  "configuration_inputs": {"kind": "git-source", "path": "training/config.json"},
  "baseline_reference": {"experiment_id": "baseline-measurement",
    "evidence_sha256": "BASELINE_EVIDENCE_SHA256", "reference_sha256": "BASELINE_REFERENCE_SHA256"},
  "execution": {"operation": "training-screen-v1", "plan": {
    "scheme": "project-screen-v1", "requested_tier": "screened",
    "verification_experiment_id": "trial-a-full",
    "input_plan": {"scheme": "project-input-v1", "sha256": "INPUT_PLAN_SHA256"},
    "window": {"unit": "source_samples", "minimum_work": 256, "maximum_work": 256,
      "warmup_maximum_work": 0, "maximum_windows": 1, "maximum_seconds": 30},
    "checks": [
      {"id": "finite", "kind": "finite", "contract_sha256": "FINITE_SOURCE_SHA256", "source_entrypoint": "checks/finite.py"},
      {"id": "behavior", "kind": "behavior", "contract_sha256": "BEHAVIOR_SOURCE_SHA256", "source_entrypoint": "checks/behavior.py"}
    ],
    "resources": [],
    "screening": {"target": "throughput", "minimum_improvement_fraction": 0.03,
      "noise_fraction": 0.02, "comparison_scheme": "project-comparison-v1"}
  }}
}
```

`verification_experiment_id` 关联另一个完整验证实验 ID；该字段本身既不准备也不授权该实验。每个候选须分别冻结，且在同一次手动选择中这些 ID 必须互不相同。`input_plan` 绑定输入、初始化与顺序；仅靠随机种子不足以复现。`window.unit` 取 `source_samples` 或 `source_tokens`。两类检查均不可或缺；`contract_sha256` 是同一经审阅源码清单中某个普通文件的原字节 SHA。期望值与容差由可信源码提供。`comparison_scheme` 必须匹配其参考投影的适用关系。请根据实际源码支持声明 `metric / unit / scope / aggregation / required / limit`。缺失的可选测量会显式记为 `NOT_RUN`；缺失必需测量则会阻断完成。设备标称容量不能替代峰值实测。

源码还须实现 `screen(context, request, output, *, record_first_failure) -> report_data`，并复用与 `prepare`、`describe`、`baseline_reference_read` 相同的上下文。它只运行冻结的候选窗口，不运行基线训练臂，也不调用 `baseline_reference_record`。任何对象构造或模型驻留开销的减少都需独立证据。`report_data` 包含 `workload / windows / checks / checks_not_run / resources / artifacts / reasons`；原件引用使用相对普通路径格式 `{path,sha256,bytes}`。完整原始字段见[筛选报告校验源码](../../../src/ergora/training/runtime/evidence.py)。核心层根据实际有效工作量与正的有限耗时推导吞吐、层级与结论。一旦识别到首个 `finite` 或 `behavior` 的 `FAIL`，源码须立即停止追加训练工作或窗口，并同步调用 `record_first_failure`，其载荷包含 `check_id / rank / phase / window_id / work_index / observation_order / diagnostic_refs`。须先确认原首败记录已持久化，再做必要记录处理或继续抛出异常。非有限数值诊断请写入原始文本，切勿写出含 `NaN` 的 JSON，也不要被后续异常覆盖。

沿用上文的 `experiment-preview → prepare` 流程。若要通过下方 API 为每个实验传入预备好的 JSON 材料，请使用 `configuration_materials` 并省略草稿中的 `configuration_inputs`，由原 owner 生成，以保留每份完整配置和验证 ID。随后按[原手动预算](controllers.md#启动本地训练预算并恢复原授权)依次通过 schema1 授权、显式 `cycle-start` 和托管 `execute` 执行。同一批候选必须共享相同的操作与筛选合同；不得混用完整验证与筛选，也不得混用不同的资源策略。原时钟涵盖构造、参考读取、检查与清理全过程。`window.maximum_seconds` 接受 1–86400 秒（含该范围内小数）；0.5 秒会在准备前被拒绝，但实际测得耗时可以小于 1 秒。runner 或原剩余预算可能会更早截断。在请求进程或最终工作前剩余时间不足 1 秒将直接阻断；时间不会向上取整，时钟也不会重启。

完整检查通过可产出 `SCREEN_COMPLETED`；确证的 `finite`/`behavior` 失败或必需资源越限将产出 `SCREEN_REJECTED`（层级为 `none`）。当前必需 oracle 缺失、原始数据非法或运行时异常仍记为 `FAILED`；触发围栏按 `CANCELLED` 处理。如果参考清单完整可读，但基线质量、出处或计时证据缺失，已完成检查仍可能达到 `screened`，但性能判定保持不可用且无定论（`inconclusive`）。`promising` 仅代表冻结探索策略下的方向性判断。后续完整验证必须单独准备、执行与审阅；筛选不会自动推进基线，也不会自动触发深度验证、负结果/跳过周期或逐轮剖析。

## 将有界 JSON 配置材料送入托管执行

`training search-preview / search-prepare / search-read` 使用当前 [schema2 搜索请求](../../../src/ergora/data/schemas/training-search-v2.json)。该打包流程展开完整的基线 UTF-8 配置与有限标量选项，同时保留候选提交、六阶段导出/源码材料以及原族策略投影。第一轮的模型/目标/精度限制以及工作负载的完整质量合同依然具有约束力。

```bash
ergora run training search-preview my-project --request ./search-request.json
ergora run training search-prepare my-project --request ./search-request.json \
  --revision REVISION --preview-sha256 PREVIEW_SHA256 --directory ./search-inputs
ergora run training search-read ./search-inputs --sha256 SEARCH_JSON_RAW_SHA256
```

所选 runner 必须配置非空可信配置驱动且声明 `prepared_json_format="json-v1"`。能力缺失或不匹配会在打包与原生意图发布前被拒绝；能力发现不会导入该驱动。每个逻辑选项都拥有互不相同的筛选与完整验证实验 ID，以及两阶段各自的真实原生预览/准备绑定。每个阶段都在原准备意图下消费各自的完整基线/候选 JSON 材料与清单/spec。已准备好的完整验证角色只是事实记录，不构成 D1 完整执行许可。

配置副本保存在 `training/configurations/EXPERIMENT_ID/{baseline,candidate}.json`；描述符绑定格式以及完整的原始路径、SHA 与字节长度。公开准备 API 的 `configuration_materials` 携带完整 JSON 字节与标识，而非快照或 pickle 重建。包装器原有的原始文件、源码、围栏与时钟检查，以及相互独立的原始字节、规范快照和语义身份均保持不变。

独立执行搜索准备不会授予执行权、不会启动实验时钟，也不会启动任何循环。真正执行需要单独的原手动/完整验证同意，或显式创建选择了该完整已准备包的 schema5 D1 控制器。[有界 CPU 源码合同](controllers.md#有界-cpu-搜索与逐轮诊断)说明了 D1 经同意后的筛选、剖析与合资格无效应跳过行为；它不是准备步骤的自动结果，也不能证明该源码候选已通过运行时验收。自动升级为完整验证、采用与已验证收益仍属独立工作与门禁。

`search-read` 校验冻结包时不要求当前原生/源码准入、State 创建或 Temporal SDK。丢失回复或部分发布只能恢复同一个包、原意图和原 ID。已有 job、提交、围栏或未知已消耗机会不会被修复，也不会从包中重新生成缺失的原意图。原基线参考、类型化筛选、诊断与清理证据各自保留声明范围；JSON 能力声明不认证目标工作负载、GPU 性能、模型质量或收益。

继续阅读：[提交、执行与恢复训练实验](execution.md) · [授权与监督有限训练控制器](controllers.md)。
