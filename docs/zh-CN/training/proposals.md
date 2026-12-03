# 将专家提案转化为实验合同

[English](../../training/proposals.md) · 简体中文 · [文档索引](../../README.zh-CN.md)

## 将专家提案映射到原实验合同

先完成下文的[专家提案与手动交接](#可选实验专家提案)，保存完整清单、所选叶输入、原结果及实际后端记录。原结果中的自由文本仅供人工审阅，不能直接当作 `experiment.json` 使用。以下步骤适用于每个优化方向。实际文件仍来自 `ergora workflow templates copy training-optimization` 的原模板；执行命令遵循[完整训练优化参考手册](../../../src/ergora/data/reference/platform/docs/TRAINING.md)。

1. 明确真实项目、优化目标与允许的语义变更，然后分别指定基线 owner、候选作者、可信 runner、独立评估者和采用 owner。将公共设计与剖析原件交给全局算子评估；将方向专家与设计原件交给对应测量审查，其中低精度方向须先传入其自身的算子前驱结果。最终测量审查接收全部相关原结果和实际实验材料。
2. 按下表填写合同，为每个值记录真实来源与人工决策。先补齐缺失的实际提交、配置、数据、初始状态或验收方法，未核验项保持未勾选状态。提案中的示例数字、估算搜索开销或自生成 `PASS` 都不能当作真实测量。
3. 经人工审阅范围、检查项、质量与资源预算后，才可将 `contract_approved` 设为 `true`。登记真实基线与 runner，再运行 `prepare`。它会校验规范提交与别名、仓库提交、当前基线和比较器，补充原 runner/窗口字段并冻结原字节。随后通过 `ergora run training show` 的 `experiment.binding.manifest_sha` 核对实际已发布清单；不要用提案、草稿或重排格式后 JSON 的 SHA 替代。
4. 由原 runner 执行精确清单，生成可信证据、独立检查/审阅/质量记录与配对比较。测量审查可解读这些原件并指出缺口；其 `approve` 意见既不替代实验门禁，也不替代人工采用。最终按原 `evidence SHA` 批准，再交接给该项目的开发集成与复验任务。

| 目标文件/字段 | 来源与决策 |
| --- | --- |
| `workload-contract.md` 中的目标、硬件、数据、更新、测量、停止/恢复与资源授权 | 真实项目描述及原配置/报告。剖析指出缺口，设计给出有界建议；操作者确认有效源样本、rank 范围与实际优化器更新语义。Markdown 不会自动变成工作负载指纹。 |
| `baseline.json` 中的 `baseline_id / commit / config_sha256 / workload_fingerprint / evidence_uri / quality_scope` | 由基线 owner 确认的精确提交、最终生效配置、工作负载身份、原证据位置和质量范围。`baseline_ok` 会对照实验核对前四项；证据 URI 和质量说明仍需人工核验。 |
| `experiment.json` 中的 `schema_version / experiment_id / baseline_id` | 按原 schema 1 登记唯一实验身份与同一基线。不确定结果须先按原 ID 核对。变更已绑定内容须走原流程留痕修订。 |
| `execution` 及配置/参考字段 | 通过[操作选择](prepare-experiments.md#选择完整验证或轻量筛选)指定所需操作，核验所选源码能力及完整输入/参考身份。筛选提案既不替代完整验证，也不替代采用。 |
| `track / allowed_changes` | 按实际变更选择 `E / N / A` 并写明精确边界。kernel、packing、低精度等方向名称不能自动决定分类。提案建议不授予修改 oracle、阈值或可信 runner 的权限。 |
| `owner / author / contract_approved` | 真实的 owner、候选作者与人工合同决策，而不是模型后端名称。独立审阅 `reviewer_id` 必须不同于作者；由可信流程负责真实身份校验。 |
| `baseline_commit / candidate_commit` | 真实 runner 仓库中的完整 Git 提交。`prepare` 会补齐相同的 `baseline_sha / candidate_sha`，冲突别名会被拒绝。设计公式、生成的代码片段或原结果摘要都不是候选提交。 |
| `workload_fingerprint / environment_fingerprint` | 项目固定的工作负载与真实环境身份，包含实际有效 batch/token、精度、软硬件与拓扑网格条件。保留原指纹输入。内容与规范化规则由项目定义，平台不会自动发现或证明其真实性。 |
| `dataset_manifest_sha256 / initial_checkpoint_sha256` | 真实数据清单与初始状态产物摘要，保留可复现出处与内容范围。切勿使用示例值、文件名 SHA 或未实际消费的检查点。 |
| `base_config_sha256 / candidate_config_sha256` | 按 runner 定义的材料角色冻结双臂输入。可信配置驱动使用 Git 配置源码或 `prepared-json` 材料的原字节 SHA（含 BOM 和原始换行符），绝不使用观察快照 SHA。实际构造、完整快照和语义身份会单独保存在本次回执中。普通完整运行通过项目合同证实实际配置；可解析配置或提案参数不能证明运行时确实使用。 |
| `validation_contract_sha256 / checks_required` | 项目的独立 oracle、容差以及必需的形状/步幅/梯度/RNG/全 rank/恢复覆盖率（附冻结合同）。检查列表必须非空且无重复。模板中的 JVP 等项仅作示例；请为真实任务挑选充分检查，绝不能为凑 `PASS` 删除必需项。 |
| `quality_required` | 显式布尔值；`N / A` 轨道必须为 `true`。项目合同同时决定 `E` 轨道是否需要任务质量证据。短程 loss、单算子误差或单次前向不能自动替代训练或服务质量。 |
| `comparison_tool_sha256 / performance_policy` | 核验实际固定 `compare_runs.py` 的原字节 SHA；批准实际归一化单位、配对重复次数、统计方法与阈值。原门禁会重新计算并检查双臂的代码、配置、环境、数据与初始状态。局部算子加速或 Amdahl 估算不能替代整步配对测量。 |
| runner 的 `schema_version / runner_template_id / project / repo / command / timeout_seconds / configuration_readback` | 当前 runner schema2 精确包含七个字段；须使用真实项目 Git 根与可信 `argv`。`null` readback 为普通完整运行提供 `{manifest} / {output} / {baseline_repo} / {candidate_repo}`；驱动对象使用固定三个 `argv`、清单所选 `source-bytes` 输入及原托管执行；`prepared-json` 要求 `prepared_json_format=json`。须使用经核验的环境与资源权限，并保持唯一的 job/rank/取消归属。 |
| `prepare --max-run-seconds` 及补充字段 | 该排队加执行窗口至少应覆盖 runner 执行墙钟时间；请分别核对两项预算。`prepare` 还会补充 `runner_template_id / max_run_seconds / local_project`。总搜索、模型调用与原生重试成本须分别与原 owner 对账；单个墙钟时间无法代表整个预算受控。 |
| `notes` 与人工追溯表 | 记录提案清单/输入/结果身份、包含完整前驱结果摘要的位置、决策及缺口。若 `notes` 记录了追溯表 SHA，人工可对照追溯表与原件复核。现有校验器不会自动校验该关联；追溯表不构成新的执行或批准凭据。 |

可在项目持久材料目录中保存一份普通 Markdown 追溯表，格式由项目自定，无需新建数据库或转换服务。记录以下对应关系，并在实际清单产出后补充其位置和 SHA：

```text
原组合根 id / version / digest；完整清单摘要
所选实例路径；输入摘要；原 run ID / 实际后端 / 模型 / 回退原因
每份完整原结果的位置 / SHA，以及算子评估与测量审查接收到的原前驱记录
原合同字段 → 实际来源 / SHA → 人工决策 / owner → 未核验项
原准备意图 / 实际已发布清单 SHA → 原 runner / job → 证据 SHA / 原批准记录
```

这些身份各有独立用途：组合清单冻结模板与材料，叶输入冻结本次任务，结果冻结原模型输出，实验清单绑定真实候选与合同，证据 SHA 绑定执行证据。它们不可互换，也不会因为出现在同一张表中就获得自动执行权限。

失败、`no_gain`、噪声、缺口和 `unknown` 均保留原身份与预算。只有满足合同的可信执行、独立正确性/质量和统计结果才能进入原采用流程。原生工具运行完毕、生成器自报 `PASS` 或偏乐观的测量建议都不能闭合这一步。字段定义见[原证据格式说明](../../../src/ergora/data/reference/platform/upstream/docs/evidence-format.md)。

继承自公共根的[原生测架预检策略](../../../src/ergora/data/presets/workflows/ergora-training-proposal/skills/ergora-library-environment-optimization/SKILL.md#native-harness-preflight-and-failure-reporting)记录了进程集主机核算、自有短 IPC/临时路径、显式可选流哨兵以及主失败保留规则。涉及 Tensor 文件描述符（FD）/socket 的变更必须在匹配运行时与多进程设置下，通过目标项目的现有测架与 DataLoader 构造进行真实回归测试；仅检查路径名或配置不匹配的 CPU 对照仍限于其自身范围。请在既有环境变更记录中如实记载实际可用性、原失败与清理情况。

## 将实验候选交接给开发任务

训练证据经原证据 SHA 批准后，可在同一业务项目中使用 `repository-governance` 或 `large-change` 创建集成/复验任务。请先用 `project register` 登记对应的开发模板、路径和可信检查，再按[正式任务旅程](../development/templates.md)预览、创建、提交并批准精确计划，对照原运行结果核验验证、审查与候选，并导出本地分支。训练批准、开发计划批准与业务合并各自保留独立原证据，不能相互替代。

开发集成/复验任务闭合后，参照[交接包收集与核对](../development/evidence-and-export.md#收集与离线核对交接包)收集其冻结索引及回执指定材料，以便离线做字节校验而无需启动服务。该交接包不会自动收集独立的训练实验数据、检查点或完整统计源码；请继续通过本指南保留训练证据、原批准 SHA 和可复现实验记录。

`ergora run development cancel/reconcile` 仅处理统一创建并提交的开发任务。训练实验、Forge campaign 和远端作业仍沿用各自的原生 ID、取消与恢复协议。开发任务的外部确认不证明 GPU 或远端实验已停止。如果正式开发与训练共用执行状态，停止 Worker 或执行栈前请先检查全部在途作业。仅关闭控制台不代表外部作业已被取消。

## 记忆、Skill 与来源

- 将经核验的项目约定保存为带出处和修订号的记忆。`ergora run agent run --recall QUERY` 会把选中的项目记忆作为可核验观察传入。
- 将操作性知识保存在标准 Skill 目录中。手动编写或由 GEPA 生成候选后，须在固定的 `train / validation / holdout` 切分上评估正确性、报告成本与泛化边界，再显式采用。这只优化文本资产，不更新模型权重。
- 可为明确的官方文档或论文来源配置有界 URL 观察；内容变化会生成待审阅提案。Temporal Schedule 可持久触发，默认暂停，且每次调用拥有独立预算。

JSON 输入输出与采用流程见[Skill 评价](../improvement/skills-and-evaluation.md)、[记忆与 ReMe](../improvement/memory.md)以及[调研与调度](../improvement/research-and-schedules.md)。基础[安装](../install/linux.md)、[控制台操作](../operations/console.md)与[备份恢复](../operations/backup-recovery.md)由各自独立指南负责。

## 集成专长 Agent

模板在 `agent-contract.json` 中声明 `experiment-planner`、`performance-analyst` 与 `kernel-tuner` 的能力与产物；由项目角色绑定选择实际 Agent。项目 runner 可将参数搜索对接到 Optuna 等既有工具。可信实验执行以及数值/质量/性能复验始终保留在生成器之外。

[OpenBMB/ForgeKernel](https://github.com/OpenBMB/ForgeKernel) 提供可选的固定版本原生 campaign 适配。请先安装独立工具环境并配置本地任务与设备，再使用 `ergora tools native forgekernel plan/prepare/status/run` 或训练页面。固定版本仅支持 Claude 后端；计划检查与 campaign 创建不调用模型或 GPU。完整配置、续跑与不确定结果核对见 [ForgeKernel 指南](../agents/forgekernel.md)。

生成器原生报告仅属于候选材料。请提交候选代码、冻结实验清单并运行[可信证据门禁](evidence-and-approval.md)。KDA、ForgeKernel 与 mini-swe-agent 的对比及许可证见[后端指南](../agents/backends.md)。CPU 接口校验不能证明 GPU 性能提升。

## 可选实验专家提案

`ergora workflow install-preset training-optimization` 会导入当前公共根 `ergora-training-proposal@4.2.19`，涵盖源码映射、跨领域实验设计、纯性能诊断、算子实现方案评估与独立测量审查。五个叶节点均继承库/环境选择策略、面向已指派执行专家的[委派执行策略](../../../src/ergora/data/presets/workflows/ergora-training-proposal/skills/ergora-bottleneck-optimization/SKILL.md#specialist-execution-and-supervision)以及原证据合同。实验设计（`ergora-experiment-designer`）与测量审查（`ergora-measurement-reviewer`）默认使用 `antigravity-cli` `gemini-4-neon-xhigh`（`effort: xhigh`），源码映射、性能诊断与算子规划继续使用 Codex `gpt-6.2-sol`（诊断与算子规划为 `max`，源码映射为 `high`）。选定方向专家会作为该公共根的实际结构后代进入完整优化流程。它们协助操作者填写原工作负载、基线与实验合同，既不执行搜索，也不授予采用权限；真实 CPU/GPU 执行仍归原 runner 与证据门禁负责。

| 叶节点路径 | 主要职责与必需材料 | 结果边界 |
| --- | --- | --- |
| `root/analysis/design` | 冻结工作负载/基线、目标单位与质量门禁；按瓶颈选择有界动作；列出组合干预、预算、停止与回滚方案 | 面向原 runner 的实验提案；不分配资源，也不执行搜索 |
| `root/analysis/profile` | 分析所提供的 trace、显存/内存、rank/拓扑与数据路径，区分采集条件、关键路径与不确定性 | 基于已有报告的分析与可证伪假设；不编造新剖析数据 |
| `root/kernel/assess` | 冻结形状、步幅、精度、别名、RNG、求导与真实包装器，评估融合、图捕获、内存与通信 | 文本/设计仅作候选；未经编译或未独立验证的输出不是可用算子 |
| `root/measurement/review` | 核对精确候选、独立正确性/质量、配对窗口/rank/方差与总成本，区分算子、包装器、整步与服务指标 | 有界审查意见；缺失、失败、`no_gain`、噪声或 `unknown` 绝不变成收益或采用批准 |

请先为该精确根生成授权文件与完整清单，再通过[单叶调用](../definitions/workflows/leaf-calls.md#调用准备好的叶)准备叶输入。带有 Skill 附件时，须在 Linux/WSL2 上选择 `task-mcp` 并确保完整冻结资源被实际读取。单次 `run-input` 不会执行图中的前驱节点。操作者须显式将完整设计与剖析原件及摘要交给算子评估，再把全部相关输入与实际实验材料交给测量审查。缺失的报告、硬件或实验数据保持未核验状态；占位数字绝不计作测量。请按实际叶路径记录后端覆盖原因；测量审查默认优先使用不同于执行端的后端，若不可用则显式记录经授权的同后端回退。

公共设计与测量审查保留其全局职责；十九个方法专家角色覆盖十六个优化方向和三个证据支持角色。性能剖析与性能诊断复用 `performance-analyst`；算子专题复用 `kernel-designer`。方向知识与原生执行能力分开集成。安装当前提案不会集成完整的内部 Forge/KDA 工作流或任意外部 MCP。真实实验继续沿用原清单、可信 runner、独立评估与精确证据 SHA 批准。

如需在不改动五叶 `training-optimization` 历史版本的前提下直接运行多领域专家并发筛选，可安装 `training-optimization-specialists`（`ergora-training-specialist-proposal@1.0.1`）。该七叶四级只读 DAG 先执行 `root/probe/inventory`（`ergora-runtime-probe-analyst@1.0.0`，前缀 `R1..Rn` / `F1..Fn`，覆盖 `profiling`、`performance-diagnosis`、`memory-snapshot`、`sequence-packing`），再并行扇出至四个领域筛选叶（`root/specialists/kernels-compile` `K1..Kn`、`root/specialists/moe-comm` `C1..Cn`、`root/specialists/parallel-memory` `P1..Pn` 与 `root/specialists/pipeline-schedule` `S1..Sn`），随后由 `root/design/synthesize`（`ergora-experiment-designer@2.1.3`，`D1..Dn`）完成跨域综合，最后由 `root/measurement/review`（`ergora-measurement-reviewer@2.0.4`，`M1..Mn`，覆盖 `model-verification` 与 `cluster-resiliency`）完成独立审查。全部十九个规范方向在该预设经类型校验的 `coverage` 契约（`ergora workflow presets`）中实现 1 对 1 无损映射，并内置紧凑自包含 `text-only` Skill、无权限副作用的 `advisory_blocker_handoffs`（`authority_effect: "none"`）、内环三类语义原信息合同与外环毕业门禁。

## 源码锚定流图

```bash
ergora workflow install-preset training-flow-map
ergora workflow show ergora-training-flow-map 1.1.2 --material
```

该根提供独立只读叶节点 `root/map`，绑定 Agent `ergora-training-flow-analyst@1.1.1`。请通过[完整清单与单叶输入](../definitions/workflows/leaf-calls.md#准备完整的单叶输入)为根 `ergora-training-flow-map@1.1.2` 生成授权文件和清单，并提供完整训练入口、调用方、实际配置、要求及已有原报告。来自[精确本地材料包](../review/materials.md)的完整 `review read` 结果也可作为任务输入。该 Skill 自包含且无外部附件，支持已认证后端的 `text-only` 模式。

```bash
ergora workflow prepare-from-manifest ./flow-map-manifest root/map \
  --task ./full-training-source.json --directory ./flow-map-input --max-prompt-bytes 1000000
ergora workflow run-input my-project ./flow-map-input --backend codex \
  --mode text-only --timeout 600
```

原运行响应保留三份产物：源码锚定算法流图、执行/通信/并行依赖图以及关键状态生命周期表，同时给出必要依赖、可证伪的去冗余假设和最小补充证据请求。它严格区分已读源码、推断、配置声明与实际运行时；缺失外部模块或 trace 会显式将流图标为不完整。对于相同代码、数学零项或重复存储，移除前必须核查生产者/消费者、梯度与集合通信、版本与生命周期，不能仅凭表象判断。

先保留原参考与工作负载/语义，再由原 runner 固定可比基线和测量。流图本身不证明瓶颈、已实现并行度或性能收益。请显式将该叶节点的完整原结果交给设计与诊断专家；它绝不会自动调用后续节点。算子专家评估保留在下方新的整体路径中，并可得出无需算子改动的结论。应依据证据选择实际的解耦/去冗余、显存、通信、主机调度或算子干预。多轮执行归原 owner 负责；该叶节点既不替代训练，也不替代采用批准。

## 围绕瓶颈组织完整提案

```bash
ergora workflow install-preset training-optimization
ergora workflow show WORKFLOW_ID WORKFLOW_VERSION --material
```

将安装返回的 `root.id` 和 `root.version` 填入 `WORKFLOW_ID` 与 `WORKFLOW_VERSION`。当前 `ergora-training-proposal@4.2.19` 根将流图与四位跨领域专家组合在一起，其 Skill 负责证据、方向与库/环境选择。进行完整专题优化时，先修订该根以将精确的选定方向工作流纳入后代，再冻结清单。该图向设计节点提供原任务，向剖析节点提供原任务连同经核验的 `FlowMap` 及其原生产者。选定 MoE 组合示例提供了当前的 18 叶原生开发图及其固定正式根（`ergora-selected-moe-development@1.1.15`）。[选定 MoE 示例](../../../examples/composition/optimization-selected-moe/README.md) · [发布身份](../../../examples/composition/optimization-selected-moe/publication.json)

```mermaid
flowchart LR
  F["flow/map 源码流图"] -.->|执行顺序| D["analysis/design 实验设计"]
  F -->|经核验 FlowMap| P["analysis/profile 性能诊断"]
  D --> K["kernel/assess 保留的专家评估"]
  P --> K
  K --> M["measurement/review 测量审查"]
```

要运行[独立只读工作流图](../definitions/workflows/compose.md#运行独立工作流图)，请准备精确清单和仅包含单一根 `task` 的 `proposal-inputs.json`。在该对象内填入完整的原请求、源码与基线材料，将精确基线 SHA-256 填入 `baseline.raw_sha256`，将源码 SHA-256 填入 `source.source_sha256`。将下方占位符替换为所选原清单对应的项目、授权与摘要：

```bash
ergora workflow prepare-manifest WORKFLOW_ID WORKFLOW_VERSION \
  --grant ./proposal-grant.json --directory ./proposal-manifest
ergora workflow run PROJECT ./proposal-manifest --manifest-digest MANIFEST_SHA256 \
  --inputs ./proposal-inputs.json --directory ./original-proposal-run \
  --max-prompt-bytes 500000 --timeout 600 --recoverable
```

`FlowMap` 使用必需响应字段，证据不可用时为 `null`。缺失、不匹配或超限的 `FlowMap` 会在预留前阻断 `root/analysis/profile`，而独立的设计叶仍保留其原结果。可对同一清单和原运行目录运行 `ergora run graph inspect`：当原输入与生产者结果均可用且与回执匹配时，`FlowMap` 诊断标为 `corroborated`（已佐证）；无法重建该证据时标为 `receipt-reported`（仅回执报告）。

在独立工作流图中，算子评估接收 `task`（含原请求、源码、基线及已提供证据）和 `analysis`（按精确实例路径索引的完整设计与剖析结果）；测量审查接收这些相同字段，另加表示已完成源码流图结果的 `flow` 以及表示算子评估结果的 `kernel`。图执行器在使用每份原结果前都会先做校验，若必需证据不可用、不匹配或超出完整输入/提示词上限，则拒绝预留下游消费者。如果原本成功的剖析运行结果文件缺失或与记录摘要不符，图执行器会记录该证据阻断，同时允许独立设计叶在原截止时间与 STOP 控制内完成。可恢复图会将该阻断保留在原尝试上，即使文件稍后重新出现也不会改变原判断。若执行显式单叶调用，请自行提供完整任务与必需的前驱证据。

继承策略要求每个方向保持一位 owner，并依据最新可信剖析为 4–8 位活跃专家分配工作。专家完成或遇到阻断时，记录结果并检查哪些已授权独立工作已就绪。该内置图在流图之后包含两个独立分析叶，每次显式单叶调用运行一名成员。请在冻结前通过精确修订选定独立专题分工、使用受支持的执行能力，并如实报告实际活跃人数和阻断项。

当显著的剖析变化可能重排共享资源上的工作顺序时，协调者会安排对同一份冻结证据进行两次独立读取，调和重叠提案，并为每个候选指定唯一 owner 直至首个受支持决策。调用方应在可用授权范围内安排这些读取。[整步排序策略](../../../src/ergora/data/presets/workflows/ergora-training-proposal/skills/ergora-bottleneck-optimization/SKILL.md#rank-whole-step-opportunities)

[剖析驱动的方向选择与交接策略](../../../src/ergora/data/presets/workflows/ergora-training-proposal/skills/ergora-bottleneck-optimization/SKILL.md#profile-driven-direction-selection-and-handoff)根据可信剖析与源码流图证据挑选每轮相关子集。须在原边界内完成当前方向已约定的工作、测量与清理，再调整优先级。切换方向时使用该方向的另一位 owner，原专家继续保留其原方向与结果。后续选择须在冻结前做精确修订，并保持原测量、质量、时钟与停止 owner 不变。

| 叶节点路径 | 调用时必需的完整材料 |
| --- | --- |
| `root/flow/map` | 原需求、精确源码、调用方、配置及已有原报告 |
| `root/analysis/design` | 原任务与源码（不以 `FlowMap` 作为数据输入；在独立图中按顺序等待流图完成） |
| `root/analysis/profile` | 相同原任务/源码，外加经核验的完整原流图结果 |
| `root/kernel/assess` | 原任务/源码，外加完整原设计与剖析结果（手动交接时可一并附带流图上下文） |
| `root/measurement/review` | 原任务/源码，外加上述四个叶节点的全部完整原结果，以及实际候选、实验和独立检查原件；显式标出缺口 |

每个根阶段都绑定原根任务，依赖边仅表达顺序。`prepare-input / run-input` 仍只准备或调用所选单个叶节点，不会执行前驱节点，也不会收集端口内容。请按上表由调用方将原 JSON 结果信封与输入/结果身份填入任务，完整保留每次响应、失败和未覆盖范围；摘要不能替代原件。最终 `all-join` 保留全部阶段，而不是只保留最后一份正面意见。授权和清单沿用现有[共享与单叶入口](../definitions/workflows/leaf-calls.md#准备完整的单叶输入)。例如，可从检出仓库中的公开小任务起步：

```bash
ergora workflow prepare-from-manifest ./training-manifest root/flow/map \
  --task examples/training/host-redundancy.md --directory ./flow-input \
  --max-prompt-bytes 1000000
ergora workflow run-input my-project ./flow-input \
  --mode text-only --backend codex --timeout 600
```

[CPU 去冗余任务](../../../examples/training/host-redundancy.md)用于演示算子专家显式得出“无需算子修改”的结论；[条件算子设计任务](../../../examples/training/kernel-hypothesis.md)演示在显式诊断假设下进行候选设计。两者均为编写的提案练习，不提供任何实际训练、trace、质量或收益证据，测量审查必须如实保留这些缺口。调用其他叶节点时请使用上表路径，并传入补齐了缺失原件的新任务，不要把仅含初始源码的输入当作完整交接。

在默认内置根 `ergora-training-proposal@4.2.19` 中，方向选择不跳过算子评估（且经证据支撑的“无需算子修改”结论本身合法）。由于完整的 `ergora-kernel-designer` 评估以最高推理档位和完整算子契约串行位于关键路径上，当本轮仅调整并行度、通信顺序、重计算或框架配置而不改算子时，可通过对应方向的专题预设，或在显式修订后的工作流定义中采用轻量快退 / `choose-agent` 条件分支避免空转，而将完整的 `ergora-kernel-designer` 审查集中用于自定义算子、融合、layout/dtype/CUDA Graph 变更或 NCU/NSYS 指向的算子瓶颈。实际干预可能涉及去冗余/依赖、显存、并行、通信、调度或算子；根 Skill 列出了现有方向预设的适用问题。请显式安装、冻结并调用所选子模板，返回完整结果。该根不会动态运行或挂载全部方向。原合同继续保留真实实验、取消、未知恢复、配对比较、独立质量与 owner 采用流程。本配方尚未实现自动分支、连续周期或跨轮预算。

## 跨轮证据节奏与三平面闭环

在多轮优化中，应严格隔离只读提案平面、人工审批冻结平面与可信执行验证平面，并按证据按需刷新 trace 与计算流图：

| 证据产物 | 采集或刷新时机 |
| --- | --- |
| 基线与候选的配对测量 | 每轮必做：记录无 profiler 干扰的整步耗时、吞吐、显存及必需的正确性/质量门禁，再决定是否采用。 |
| NSYS / NCU 剖析 | 首轮采一次可信基线；后续仅在并行拓扑、输入形状或执行路径变化、瓶颈排序可能改变，或已有证据无法解释实测差异时，在显式预算下定向补采。 |
| 源码锚定 FlowMap | 首轮画清主路径；若仅是同一调用点的实现变更，只更新受影响段落；改了通信路径、重计算或张量生命周期时，再重画受影响部分。 |

```mermaid
flowchart LR
  subgraph P1["只读提案平面（不跑 GPU / 无批准权限）"]
    A["冻结源码、基线与已有 trace"] --> B["FlowMap 与瓶颈剖析"]
    B --> C["实验设计与 A/B 方案"]
    C --> D{"涉及算子或融合改动？"}
    D -->|需要| E["完整 kernel/assess 契约审查"]
    D -->|不需要| F["轻量无算子改动快退或专题叶"]
    E --> G["measurement/review 证据审计"]
    F --> G
  end
  subgraph P2["人工审批与合同冻结平面"]
    G --> H["操作者确认 contract_approved 并 prepare 冻结 experiment.json"]
  end
  subgraph P3["可信执行与独立验证平面"]
    H --> I["已登记 runner 执行基线与候选配对运行"]
    I --> J["独立正确性、质量与配对统计门禁"]
    J --> K{"现有证据足以支撑下轮决策？"}
    K -->|需补证据| L["在显式预算下定向补采 NSYS / NCU"]
    L --> A
    K -->|证据充分| M["人工按 evidence SHA 采用、继续迭代或停止"]
  end
```

继续阅读：[准备精确训练实验](prepare-experiments.md) · [选择优化专家](specialists.md)。
