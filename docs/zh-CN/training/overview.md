# 启动训练优化试验

[English](../../training/overview.md) · 简体中文 · [文档索引](../../README.zh-CN.md)

训练模板用于冻结工作负载、实验输入、正确性要求、基线与候选证据。实际训练、算子内核（kernel）生成与设备访问由所选工具和项目环境执行。Ergora 项目记忆、Skill 候选和源码观察可以先独立使用；它们并不代表模型训练或性能已经提升。

请参照[三模板入门旅程](../development/templates.md)安装专家组合、准备只读叶节点、选择后端并交接开发工作。真实实验使用[可信 runner](prepare-experiments.md#预览与登记可信-runner) 与[精确证据批准](evidence-and-approval.md#精确-owner-批准与投递恢复)。

训练组合仍提供只读提案叶节点，由操作者提供工作负载和前驱材料。开发任务的 `work-units-v2` 不会自动调度训练实验或批准候选。所有祖先 Skill 与上下文仍须完整交付。真实设备执行与结果采用继续通过本指南的 runner 与门禁流程完成。

| 当前目标 | 入口 |
| --- | --- |
| 先理解算法、执行依赖和状态驻留 | [源码锚定流图](proposals.md#源码锚定流图) |
| 组合映射、分析、算子评估与测量审查 | [围绕瓶颈组织完整提案](proposals.md#围绕瓶颈组织完整提案)，在公共根下显式完成叶节点间交接 |
| 先分析现有代码、trace 或显存/内存报告 | [通用性能诊断](specialists.md#通用性能诊断)或[独立优化方向子模板](specialists.md#独立优化方向子模板) |
| 将专家提案转化为可执行实验 | [将专家提案映射到原实验合同](proposals.md#将专家提案映射到原实验合同)，再预览并确认基线、runner 与实验 |
| 先在 CPU 上检查测量合同和原门禁 | [离线配对测量演示](#离线配对测量演示)，无需模型、密钥或训练服务 |
| 保留每轮原结果、失败和未知状态以供离线审阅 | [多轮证据索引](evidence-and-approval.md#多轮证据索引)，显式选择原实验并在新目录中追加 |
| 启动和停止原控制工作流 | [按原 ID 提交与核对](execution.md#按原-id-提交已准备实验并核对)、[取消与停止事实](execution.md#取消原运行并独立观察停止事实) |
| 在原预算内执行已提交实验并确认其子树已停止 | [显式托管执行与离线停止观察](execution.md#显式托管执行与离线停止观察) |
| 在决定单独完整验证前先筛选有界候选 | [选择完整验证或轻量筛选](prepare-experiments.md#选择完整验证或轻量筛选) |
| 登记或配置变更后继续处理旧运行 | [原登记上下文恢复](execution.md#在原登记上下文中恢复)，显式选择并确认原已发布记录 |
| 审阅实际结果并授权后续集成 | [归档证据](evidence-and-approval.md#读取归档证据与原集成工单)、[精确 owner 批准](evidence-and-approval.md#精确-owner-批准与投递恢复) |
| 将经验应用于下一次任务 | [完整改进工作流](../improvement/workflow.md)，先独立采用候选再显式冻结 |

要进行实际计算，请在同一预算下通过[显式托管执行](execution.md#显式托管执行与离线停止观察)显式选择 `training execute`；普通完整运行也可以在逐实验清单确认后使用可信 `run-local`。当前控制器通过[授权与提交](controllers.md#启动本地训练预算并恢复原授权)对冻结的完整范围或[有界筛选范围](controllers.md#有界-cpu-搜索与逐轮诊断)使用显式 schema5 同意。控制操作成功、CPU 生命周期验收以及真实 GPU 正确性/质量/性能收益各自需要独立证据。

原生 Windows 支持训练模板设计、普通提案角色调用以及记忆/Skill 管理。带有完整 Skill 附件的组合叶节点使用 Linux `task-mcp`，必须在 WSL2/Linux 下运行。ForgeKernel、mini driver 和完整参考实验执行同样使用 WSL2/Linux；可信参考执行器还额外需要 Linux 容器。原生安装不会配置 CUDA、GPU 或这些参考服务；参见 [Windows 指南](../install/windows.md)。

## 准备工作

```bash
ergora workflow templates copy training-optimization ./training-task
ergora project add my-project --repo "$HOME/projects/my-project"
```

也可以在控制台的“工作流设计”下选择“训练优化实验”来预览和下载文件。模板包含 `workload-contract.md`、`baseline.json`、`experiment.json`、runner 示例、假设、结果、证据、证明与负结果记录。在批准合同和精确实验前，请将占位符替换为真实配置。

冻结模型/代码版本、数据标识、随机种子、数值精度、并行布局、设备、计时区间、重复次数与正确性阈值。训练环境和数据由项目提供；安装控制台不会安装 CUDA 或 PyTorch，也不会申请 GPU。性能候选只有在同时满足项目正确性和质量约束之后，比较才有意义。

## 离线配对测量演示

在 Linux/WSL2 上安装 Ergora 后，可在尚不存在的持久目录中运行随包提供的原 CPU 合同演示。以下 Bash 命令仅操作该演示目录，不连接真实项目、服务或设备：

```bash
ERGORA_MEASUREMENT_TOOLS="$(python -c 'from ergora.native.resources import ROOT; print(ROOT / "platform/upstream")')"
python -B "$ERGORA_MEASUREMENT_TOOLS/demo.py" \
  --out "$HOME/ergora-examples/paired-measurement"
```

它会生成合成的基线/实验输入、八组 AB/BA 运行配对、独立检查格式的示例文件、比较输入/输出以及原内容寻址归档。每个耗时值和检查 `PASS` 均系构造，仅用于演示格式与绑定关系；不会发生实际训练或质量评估。如果新目录已存在，命令会停止以保留原件。如需重复演示，请另选一个新目录，不要覆盖已有记录。

重新计算原比较结果并再次通过原门禁：

```bash
python -B "$ERGORA_MEASUREMENT_TOOLS/compare_runs.py" \
  "$HOME/ergora-examples/paired-measurement/bundle/comparison-input.json" \
  --output "$HOME/ergora-examples/paired-measurement/recomputed-comparison.json"
cmp "$HOME/ergora-examples/paired-measurement/recomputed-comparison.json" \
  "$HOME/ergora-examples/paired-measurement/bundle/comparison-report.json"
python -B "$ERGORA_MEASUREMENT_TOOLS/perfctl.py" \
  --root "$HOME/ergora-examples/paired-measurement/state" gate synthetic-demo \
  --bundle "$HOME/ergora-examples/paired-measurement/bundle/evidence.json"
```

比较器 `PASS` 仅表示固定样本的配对性能筛选通过；`quality_assessment` 仍为 `NOT_EVALUATED`，`p99_assessment.certified` 为 `false`，`promotion_approved` 为 `false`。门禁最高只返回 `ELIGIBLE_FOR_HUMAN_REVIEW`。文件摘要、不同的审阅者字符串以及自报采样窗口仅检查内部一致性；它们无法证明执行器身份、独立性、真实输入/硬件、完成边界或训练质量。请勿将演示中的 `contract_approved: true` 移植到真实项目中。

真实项目仍须按照[原合同字段表](proposals.md#将专家提案映射到原实验合同)冻结语义、允许变更、质量与统计阈值。每组配对必须是独立重启、可比较的完整运行；可信 runner 须证实跨 rank 去重后的全局工作量、完成窗口以及实际使用的配置和初始状态。性能剖析（profile）须与稳态计时分开采集；多个窗口不能算作多组独立配对。当样本数或顺序交换不足，或置信区间无法区分预设阈值时，保留 `INCONCLUSIVE`。在预设的 all/any 规则下，仅当置信区间上界都无法严格超过阈值时才记录 `FAIL`。仅点估计低于阈值不足以判定失败；这两种结果都不会通过原性能门禁。切勿静默替换原参考基线。多轮初始锚点与当前参考基线之间的关系属于后续周期合同的范围。

## 参考实验执行

完整参考发行版提供 `agentflow training`、可信 runner 和 `perfctl` 门禁。相关参数见[完整训练优化参考手册](../../../src/ergora/data/reference/platform/docs/TRAINING.md)：

```text
init / runner-add → prepare → worker-start → start
→ 在同一预算内显式选择 execute，或使用旧的逐实验 run-local
→ 可信证据与统计复验 → 人工批准证据 SHA
→ 面向该项目的集成 / 复验任务
```

`run-local` 每次显式执行一个实验，不存在常驻训练队列消费者。批准、结果、取消与恢复均保留原实验身份。未知结果必须先核对，而不能用新 ID 重跑。候选模型或 Agent 的报告不能替代可信 runner 验证；实验失败和负结果也应同样保留。

继续阅读：[准备精确训练实验](prepare-experiments.md) · [选择优化专家](specialists.md)。
