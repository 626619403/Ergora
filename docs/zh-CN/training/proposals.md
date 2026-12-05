# 将专家提案转化为实验合同

[English](../../training/proposals.md) · 简体中文 · [文档索引](../../README.zh-CN.md)

## 将专家提案映射到原实验合同

保存完整清单、所选叶输入、原结果与实际后端记录。将审阅后的提案映射到登记基线、运行器与实验字段。[实验准备](prepare-experiments.md)

1. 明确真实项目、优化目标与允许的语义变更，然后分别指定基线 owner、候选作者、可信 runner、独立评估者和采用 owner。将公共设计与剖析原件交给全局算子评估；将方向专家与设计原件交给对应测量审查，其中低精度方向须先传入其自身的算子前驱结果。最终测量审查接收全部相关原结果和实际实验材料。
2. 按下表填写合同，为每个值记录真实来源与人工决策。先补齐缺失的实际提交、配置、数据、初始状态或验收方法，未核验项保持未勾选状态。提案中的示例数字、估算搜索开销或自生成 `PASS` 都不能当作真实测量。
3. 经人工审阅范围、检查项、质量与资源预算后，才可将 `contract_approved` 设为 `true`。登记真实基线与 runner，再运行 `prepare`。它会校验规范提交与别名、仓库提交、当前基线和比较器，补充原 runner/窗口字段并冻结原字节。随后通过 `ergora run experiment show` 的 `experiment.binding.manifest_sha` 核对实际已发布清单；不要用提案、草稿或重排格式后 JSON 的 SHA 替代。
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

失败、`no_gain`、噪声、缺口和 `unknown` 均保留原身份与预算。只有满足合同的可信执行、独立正确性/质量和统计结果才能进入原采用流程。原生工具运行完毕、生成器自报 `PASS` 或偏乐观的测量建议都不能闭合这一步。字段定义见[实验准备](prepare-experiments.md)。

记录实际运行环境、进程和资源清理；使用目标项目的实际多进程测架验证进程、IPC、Tensor 文件描述符和 DataLoader 变更，保留首个失败。

## 交接实验候选

向项目提供候选提交、基线、准备回执、配对测量、质量观测和绑定确切证据摘要的决策。集成与重新验证由项目负责。[证据与批准](evidence-and-approval.md)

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

安装 `training-optimization-specialists` 可运行只读的七叶四级提案图。运行时探针后并行筛选四个领域，随后进行跨域综合与独立测量审查。见[领域及叶节点](specialists.md)。设计专家 `ergora-experiment-designer@2.1.5` 与测量审查者 `ergora-measurement-reviewer@2.0.6` 保留定义中的实际后端与强度要求。

专家提案用于填写原工作负载、基线及实验合同。对每项干预注明源码或测量证据、不变量、预算、停止条件和回滚条件。未经测量的数据保持未知。将提案结构化后，交给原运行方按批准的完整合同执行。

## 源码锚定流图

```bash
ergora workflow install-preset training-flow-map
ergora workflow show ergora-training-flow-map 1.1.3 --material
```

该根提供独立只读叶节点 `root/map`，绑定 Agent `ergora-training-flow-analyst@1.1.2`。请通过[完整清单与单叶输入](../definitions/workflows/leaf-calls.md#准备完整的单叶输入)为根 `ergora-training-flow-map@1.1.3` 生成授权文件和清单，并提供完整训练入口、调用方、实际配置、要求及已有原报告。来自[精确本地材料包](../review/materials.md)的完整 `review read` 结果也可作为任务输入。该 Skill 自包含且无外部附件，支持已认证后端的 `text-only` 模式。

```bash
ergora workflow prepare-from-manifest ./flow-map-manifest root/map \
  --task ./full-training-source.json --directory ./flow-map-input --max-prompt-bytes 1000000
ergora workflow run-input my-project ./flow-map-input --backend codex \
  --mode text-only --timeout 600
```

原运行响应保留三份产物：源码锚定算法流图、执行/通信/并行依赖图以及关键状态生命周期表，同时给出必要依赖、可证伪的去冗余假设和最小补充证据请求。它严格区分已读源码、推断、配置声明与实际运行时；缺失外部模块或 trace 会显式将流图标为不完整。对于相同代码、数学零项或重复存储，移除前必须核查生产者/消费者、梯度与集合通信、版本与生命周期，不能仅凭表象判断。

先保留原参考与工作负载/语义，再由原 runner 固定可比基线和测量。流图本身不证明瓶颈、已实现并行度或性能收益。请显式将该叶节点的完整原结果交给设计与诊断专家；它绝不会自动调用后续节点。算子专家评估保留在下方新的整体路径中，并可得出无需算子改动的结论。应依据证据选择实际的解耦/去冗余、显存、通信、主机调度或算子干预。多轮执行归原 owner 负责；该叶节点既不替代训练，也不替代采用批准。

## 围绕瓶颈组织完整提案

在 `proposal-inputs.json` 的根 `task` 对象内提供完整需求、原始源码、实际配置和可比基线。按[完整清单流程](../definitions/workflows/compose.md#保存和分享完整组合)准备只读授权，使用清单回执中的摘要。

```bash
ergora workflow install-preset training-optimization-specialists
ergora workflow prepare-manifest ergora-training-specialist-proposal 1.0.4 \
  --grant ./proposal-grant.json --directory ./proposal-manifest
ergora workflow run PROJECT ./proposal-manifest --manifest-digest MANIFEST_SHA256 \
  --inputs ./proposal-inputs.json --directory ./original-proposal-run \
  --max-prompt-bytes 500000 --timeout 600 --recoverable
```

图按端口传递并核验原结果。使用 `ergora run graph inspect` 观察原图运行。单独调用某一叶节点时，请提供该叶所需的所有原始上游结果及其身份。测量审查区分提案准备度和实测采用条件，保留不增益、噪音、失败及未知情况。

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
