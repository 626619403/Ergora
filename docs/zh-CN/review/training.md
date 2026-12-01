# 审查预训练与后训练代码

[English](../../review/training.md) · 简体中文 · [文档索引](../../README.zh-CN.md)

`pretraining-review` 和 `posttraining-review` 各自在现有的结构、正确性与测试价值审查者之外新增了一名领域专家。两个根工作流均为只读，包含四个必选叶节点与显式 `all-join`，并为领域专家提供独立的子模板。它们复用现有的定义、权限继承、后端与正式 ReviewDAG，不安装额外的训练器或审查服务。

这些是基于固定 Bridge / slime 方法整理的 Ergora 审查配方。来源与具体适配说明随完整 Skill 一并提供；上游实现身份请参阅[当前指南](../../../src/ergora/data/presets/agents/ergora-pretraining-reviewer/skills/ergora-pretraining-review/SKILL.md)。它们不是官方 NVIDIA / slime Agent，也不代表 GPU、数值、分布式或收敛验收。结论的实际适用范围请参阅[解释审查结果](#解释审查结果)。

## 选择专家与后端

| 预设 / 根工作流 | 领域叶节点 | 主要关注点 |
|---|---|---|
| `pretraining-review` / `ergora-pretraining-review` | `root/domain/review` → `ergora-pretraining-reviewer` | 有效 token 与 loss / mask、梯度累积与更新时钟、数值精度、mesh / 集合通信操作、状态与恢复 |
| `posttraining-review` / `ergora-posttraining-review` | `root/domain/review` → `ergora-posttraining-reviewer` | 实际 SFT / 偏好优化 / RL 算法、样本 / 分组 / 反馈 / mask、policy / reference / reward、版本与异步恢复 |

两个根工作流还包含 `root/general/structure/review`、`root/general/correctness/review` 和 `root/general/test-value/review`。两个外层根向所有通用叶和领域叶提供完整原始材料、需求/规范审查维度、覆盖缺口以及后续任务交接合同。领域分支与通用分支互为同级节点，领域分支不继承通用分支的材料。协调者必须阅读完整回复；非空 schema 或 `approve` 决定不能补足缺失证据，实际结果和工具决定保持不变。后续提案可以分批提交，或在前一批尚未结束时追加；监督者按原始依赖、资源与预算处理这些提案，保持当前冻结图与原始时钟不变，对未知结果仅按原作业对账。

如需增加工程专项审查，请参照 [PR 选择示例](../../../examples/composition/pr-review-selected/README.md)：先发布新的 delivery-review 修订版本，再将其精确引用填入该根的 general 节点并递增外层版本。请保留领域分支以及传给两个分支的完整输入；来自其他 manifest 的结果不能替代联合审查。每个实例仅从自身结构祖先继承材料与权限上限；领域专家的 Skill 归属其自身的 Agent 定义。如需修改专业方向，请导出并派生新版本，再按[定义手册](../definitions/workflows/compose.md)在新的根工作流中引用；保留原版本以及进行中的任务。

默认使用 Codex gpt-6.2-sol high；逐实例覆盖必须满足[定义最低要求](../definitions/agents.md)。建议执行者与审查者使用不同后端；回退至同一后端时，须记录原因、独立会话与覆盖情况。模型之间的一致意见不能替代可信检查。

使用对应预设安装返回的完整 `root` 引用准备 manifest。根工作流共享的[审查后端 Skill](../../../src/ergora/data/presets/workflows/ergora-pretraining-review/skills/ergora-review-backends/SKILL.md) 会被全部四个叶节点继承，用于区分 Ergora 结构化调用、原生 Codex / Claude Code 命令、公开插件 / 自定义 CI 以及厂商托管审查。选择后端或安装预设不会自动安装 CLI、开通订阅服务或发布 PR / MR 评论。

## 准备完整的本地输入

首先按[本地审查材料包手册](materials.md)保存原始需求、精确的 base / head、全部变更以及显式指定的调用方、配置和原始检查，然后校验该材料包。优先使用其[来源绑定入口](invoke-and-aggregate.md)，将完整的本地或外部来源绑定到所选 manifest 与审查叶节点；该入口不会自动运行其余分支。通用组合输入方式见下方示例：将完整的 `review read` 输出作为任务传入，而不仅仅是回执、作者摘要或 diff。

```bash
ergora review read ./candidate-packet --sha256 PACKET_SHA256 > ./review-task.json
ergora composition install-preset pretraining-review
```

以下 Python 代码从当前定义库读取原始根工作流的权限与限额以生成新的 manifest，不预填任何机器路径或凭据。若用于后训练审查，将预设名称改为 `posttraining-review`。

```python
from pathlib import Path
from ergora.definitions import workflows
from ergora.storage.state import State

state = State()
selected = workflows.install_preset(state, "pretraining-review")
root = workflows.get(state, selected["root"]["id"], selected["root"]["version"])["definition"]
grant = {"schema_version": 1, "permissions": root["permissions"], "limits": root["limits"]}
workflows.prepare_manifest(state.root, root["id"], root["version"], grant, Path("pretraining-review-manifest"))
```

为目标仓库登记项目后，显式准备并调用一个领域叶节点。以下示例使用 Codex；如果已有可用的 Claude 认证，可改选 `claude-code`。请在 `--backend-reason` 中填写实际选择原因。

```bash
ergora project add training-review --repo /path/to/project
ergora composition prepare-from-manifest ./pretraining-review-manifest root/domain/review \
  --task ./review-task.json --directory ./domain-review-input --max-prompt-bytes 1000000
ergora composition check-input training-review ./domain-review-input --backend codex --mode text-only
ergora composition run-input training-review ./domain-review-input --backend codex \
  --backend-reason '在独立会话中使用已配置的审查后端' --mode text-only --timeout 600
```

超出上限的完整输入会被拒绝；请调整所选材料或预算后重新准备，不要静默抽取摘要并称之为完整输入。`text-only` 模式会将声明的完整资源放入 prompt 中，不提供任意 shell、文件系统或网络工具。返回的记录包含原始运行、输入摘要与结果路径；结果回复中保留发现与覆盖缺口。

独立的 `run-input` **只调用指定的单个叶节点**；根工作流的 `all-join` 不会自动运行其他三个分支。如需补充多角度意见，请针对三个通用路径分别用同一份完整任务准备并显式调用，同时保留每份结果和任何缺失分支。通过来源绑定入口准备的运行可使用[完整多分支报告](invoke-and-aggregate.md)：显式选择来源、manifest 以及四个实例的原始 run ID，生成 JSON / Markdown 报告。缺失叶节点或失败运行会保持“未完成”状态，且每一条经核验的反对意见都会保留。通过通用组合输入方式准备的任务缺少该来源绑定合同，不能自动替代来源报告。正式开发任务则可以在现有 `review_protocol: dag-v1` 下选择整个根工作流，由原六阶段执行四个分支与 `all-join`，并保留精确候选、必选分支、批准与恢复机制；参阅[原始模板旅程](../development/templates.md)。

## 一步生成 CPU 合同示例

在包含该脚本的源码检出目录中，使用已安装 Ergora 的解释器运行：

```bash
python examples/review/training_domains.py --directory ./training-review-demo
```

目标目录必须尚不存在。该脚本只创建两个新的示例 Git 仓库，执行**该脚本内编写的 CPU 算术函数**，保存手工推导的真值（oracle）以及基线 / 回归 / 合法提交，并生成四个精确的审查材料包：

- `pretraining/regression-packet`：在各 microbatch 有效 token 数不等时直接对 microbatch 均值取平均，改变了全 token 均值目标；`valid-packet` 改变分组方式但保持同一目标不变。
- `posttraining/regression-packet`：丢失固定 response-token 贡献的 mask，使 prompt / padding 进入目标函数；`valid-packet` 改变被屏蔽项的值、位置与数量但保持 response 目标不变。

`examples.json` 包含完整提交、标量结果、材料包回执与 SHA256 值；每个材料包都包含原始需求、完整源码 / 调用方 / 配置 / 规范以及原始检查结果。请使用上文的 read / prepare / run-input 流程逐个审查。这些示例不涉及模型或数据下载、GPU、真实训练、PPO / GRPO 实现或多卡证明；它们仅检验输入投递与这些特定算术问题，不代表整体检出率。材料包采集器本身仍然不会执行项目检查。

## 解释审查结果

每条已确认的问题都应包含提交与源码位置、在实际配置下可达的触发场景、后果以及最小修复方案；假设、缺失材料和未运行检查须单列。预训练审查应防止静默改变平均口径或更新时钟；后训练审查应先明确具体算法，再核对样本 / 权重 / 反馈关系。当前结果沿用原审查者的 `approve / request-changes` 合同，并在回复中保留覆盖范围与缺口；独立的外部审查意见不会发布平台评审、合并分支或授予采用权限。

继续阅读：[准备并校验精确的审查材料](materials.md) · [调用并汇总冻结的审查者](invoke-and-aggregate.md)。
