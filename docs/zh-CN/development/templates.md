# 使用内置开发模板旅程

[English](../../development/templates.md) · 简体中文 · [文档目录](../../README.zh-CN.md)

本指南串联安装、专家组合、正式开发与训练实验。请先阅读[Linux 安装指南](../install/linux.md)或[Windows 安装指南](../install/windows.md)。基础控制面包含 CLI、SQLite 与本地页面；完整六阶段执行另需 Linux/WSL2 参考环境、所选服务与已认证 Agent。`development` 或 `research` 安装 profile 仅补充 SDK；服务、模型、项目检查与 GPU 需按需另行准备。

按[干净环境安装与源码选择](../install/linux.md#在干净环境中安装)安装当前主分支或固定提交；仅凭相同的包版本号不能保证包含下述 preset 与组合命令。

|模板/preset|当前随包根身份|专家关系与入口|
|---|---|---|
|repository-governance|`ergora-governance-template@1.1.11`|并行执行 knowledge-map / boundary-test，随后经可信集成/验证与结构、正确性、测试价值三路审查|
|large-change|`ergora-large-change-template@1.1.12`|contract → 并行 server/client → integration-tests，随后经可信集成/验证与三路审查|
|training-optimization|`ergora-training-proposal@4.2.18`|源码流图 → 规划/诊断 → kernel 实施规划 → 测量审查；全部五叶继承库/环境指导，实际实验由可信运行器执行|
|refactoring|`ergora-refactoring-template@1.3.11`|准备 → rewrite → compatibility → 原可信集成/验证 → 三路审查；普通父包引用一个原生 large-change 六阶段实例|

为每个获批工作单元指派具名负责人，明确写范围、依赖与验收标准；按工作与所需证据选择盘点、规划与审查成员。完成或受阻时记录下一步，并在既有阶段顺序、候选绑定与预算内重新评估就绪工作。详见[监督者派发与恢复规则](../definitions/workflows/compose.md#使用内置领域组合)。

聚焦的训练方向选择见[优化专家指南](../training/specialists.md)。运行 `ergora workflow presets` 可查看完整已安装目录及当前精确身份，版本由[随包目录](../../../src/ergora/data/presets/presets.json)维护。

每个 Agent 都是独立版本化的包，带有专长、初始指令、Skill 与后端。结构父链累积完整材料并收窄子权限；依赖边安排执行顺序；具名端口传递结果。可在“Agent 与组合库”中展开这三种关系，详见[组合与冻结工作流](../definitions/workflows/compose.md)。

重构使用[重构配方指南](preparation.md#使用重构配方)与[完整示例](../../../examples/composition/refactoring/README.md)。下方两域页面步骤涵盖独立盘点/规划与原工作/审查合同；重构可在同一表单选择“完整 manifest · 原生六阶段”，配置准备叶、原生实例、工作/审查子图与预算，显式授权准备后再预览创建。选用前先固定真实调用方、须保持的行为、迁移顺序与回退检查；沿用原任务/运行/候选身份与批准。如需纳入项目记忆或活动 Skill，通过[正式任务材料选择](preparation.md#为正式任务选择项目记忆与活动-skill)冻结精确当前来源。

Ergora 维护这些工程角色、初始指令与组合，详见[内置专家定义](../definitions/agents.md#内置专家)；它们与具体的 Codex/Claude Code 后端分别版本化与选择。开发、治理、重构与工程审查预设同时约束 `1 -> 2 -> N` 多态扩展时的文件/目录拓扑按比例协同演进（显式 fail-fast `__init__` 构造契约、单一 fail-closed 注册表/工厂、两步迁移以及跨成员共享契约测试）。完整优化方向表见[优化专家指南](../training/specialists.md)，并非每个模板都直接导入上游原生 Agent。

## 当前执行边界

Preset 与静态图不实现一般 Repeat、混合图调度器或统一 fixed/preset/planner/automatic 思考强度选择。当前显式后端字段仅请求受支持的模型选项，不证明实际生效强度；完整祖先材料与逐级收窄权限继续按受支持任务/叶输入冻结。边界说明见[当前配置证据与待交付能力](../agents/backends.md#当前配置证据与待交付能力)。

附带 `design_policy` 的项目登记仍仅存储且不支持执行。只读[设计来源日志存储](design-and-approval.md#保存完整设计来源与原答复)仅支持 Linux/WSL2 且要求合法原 design-packet，可信人类渠道与 F/J/G 仍不可用。有限训练控制器走独立的[显式授权与提交流程](../training/controllers.md)。导入定义或保存 manifest 均不授予上述执行权限。

## 1. 准备模板与完整组合

以下命令使用已安装 CLI，无需模型或后台服务。请将业务仓库、控制数据与完整 manifest 放在持久用户目录或持久卷中，避免使用临时目录。

```bash
export PATH="$HOME/.local/bin:$PATH"
export ERGORA_HOME="${ERGORA_HOME:-$HOME/.local/share/ergora}"
WALKTHROUGH_HOME="$HOME/.local/share/ergora-walkthrough"
mkdir -p "$WALKTHROUGH_HOME"
ergora workflow presets
ergora workflow install-preset repository-governance
ergora workflow install-preset large-change
ergora workflow install-preset training-optimization
ergora workflow templates copy repository-governance "$WALKTHROUGH_HOME/governance-template"
ergora workflow templates copy large-change "$WALKTHROUGH_HOME/development-template"
ergora workflow templates copy training-optimization "$WALKTHROUGH_HOME/training-template"
```

复制目标必须是新目录；重复导入同身份 preset 保留原版本。模板复制与 preset 导入分别准备领域输入与专家定义，不授予模型、文件写入或批准权限。

以治理组合为例，先读取原根声明，再将明确审阅后的权限与预算存为 grant：

```bash
ergora workflow show ergora-governance-template 1.1.11 --material > "$WALKTHROUGH_HOME/root.json"
python3 - "$WALKTHROUGH_HOME" <<'PY'
import json, pathlib, sys
directory = pathlib.Path(sys.argv[1])
definition = json.loads((directory / "root.json").read_text())["definition"]
grant = {"schema_version": 1, "permissions": definition["permissions"], "limits": definition["limits"]}
(directory / "grant.json").write_text(json.dumps(grant, indent=2) + "\n")
PY
ergora workflow preview ergora-governance-template 1.1.11 --grant "$WALKTHROUGH_HOME/grant.json"
```

审阅完整预览中的实例、祖先材料与授权上限，将实际返回的 `preview_sha256` 填入下方 `PREVIEW_SHA256`：

```bash
ergora workflow freeze-manifest ergora-governance-template 1.1.11 --grant "$WALKTHROUGH_HOME/grant.json" --preview-sha256 PREVIEW_SHA256
```

保留返回的完整包 `path`、包 `digest` 与 `manifest.preview_sha256`，再执行 `ergora workflow verify-manifest FULL_MANIFEST_DIRECTORY`。切换领域时使用上表对应根 ID 并重新获取审阅该根的 grant；训练根不请求 shell 或写权限。页面同样支持预览后“保存当前预览为完整 manifest”。下载的预览 JSON 仅供阅读，分享与备份须带上完整目录；详见[保存和分享完整组合](../definitions/workflows/compose.md#保存和分享完整组合)。

## 2. 登记自己的项目

每个业务项目使用各自的 Git 仓库与 tracker。先创建真实 Git 提交，再按[项目登记](../projects/registration.md)配置绝对执行路径、允许修改范围与真实可信检查，执行 `ergora project register project.json --revision 0`。不强制要求 GitHub/GitLab 仓库，可使用本地 tracker，每个任务导出独立本地分支。代码分支与工单记录拥有独立身份，无需用单个共享业务仓库容纳所有项目。

正式开发组合与训练 task-mcp 叶要求 Linux/WSL2 以及可选依赖 `task-mcp`；`control`/`development`/`research` 安装 profile 不会自动安装该 extra。静态导入/预览/冻结与合同创建不要求它，因此创建成功后仍须完成运行准备。在所安装版本的仓库根目录，于运行 Ergora 与执行器的同一 Python 环境中安装；默认 Bash 安装器对应命令为：

```bash
"$HOME/.local/share/ergora-app/venv/bin/python" -m pip install '.[task-mcp]'
```

自定义环境或安装目录请使用对应的 Ergora 解释器；装在其他 Python 环境中不能满足执行器依赖。原生 Windows 可先使用控制台、定义与 text-only 能力，固定任务 MCP 读取与完整开发执行请使用 Linux/WSL2。完成所选 Agent 的[安装与认证](../agents/configuration.md#安装与认证-agent-cli)，并将认证/推理配置提供给实际启动 Ergora 与执行器的环境；其他后端适用于未声明该模型下限的自定义定义，Claude task-mcp bare 模式须使用其支持的 API 环境变量认证。勿将凭据写入任务或定义。服务、角色与项目检查分别核验，版本/认证探测不替代实际任务。

治理模板要求 behavior/architecture/knowledge 检查，大型变更另需 integration/compatibility/migration-rollback；这些是调用项目实际命令的可执行验收检查。通过下方[三个模板与正式任务](#三个模板与正式任务)准备完整运行时、服务与模型认证。`doctor`、服务 `RUNNING` 与创建成功各自仅证明自身状态。

## 3. 在页面创建开发任务

运行 `ergora ui web`，登录本地控制台并打开“正式任务”。见[控制台登录](../operations/services.md#登录本地控制台)。

1. 打开“预览与创建”，选择已登记模板并点击“载入所选模板”，等待“模板输入已载入”后再输入任务 ID、工单与真实输入；切换模板会使旧预览失效。
2. 选择“完整 manifest · 组合执行与审查”，输入第 1 步的 `manifest.preview_sha256` 并点击“读取完整 manifest”。审查选 `root/review`，执行选 `root/work`；在“盘点与规划”下选择 `root/preparation/inventory` 与 `root/preparation/plan`，填写覆盖工作单元的仓库读路径。两位准备专家默认使用 `gpt-6.2-sol` `max`。
3. 点击“从当前输入载入工作单元”，将每个单元分配至完整路径：治理使用 `knowledge-map`、`boundary-test`；大型变更使用 `contract`、`server`、`client`、`integration-tests`，位于 `root/work/UNIT_ID`。
4. 为每位写者显式选择受支持后端、执行边界与覆盖理由。当前可写组合为 Codex 预填模板模型/强度，须显式选择“已信任的当前容器 / 用户”并运行于受信任 Linux；这允许访问当前用户文件，权限路径检查不提供逐次文件访问的操作系统隔离。
5. 审查保留 `gpt-6.2-sol` `high`（覆盖须满足定义下限）；同后端分离会话须记录原因并选定对应多样性策略。认证在启动 Ergora 的环境中配置，密钥留在外部环境或工具认证配置中。
6. 使用“预览所选执行路线”核对所选阶段。原生六阶段任务须先授权准备并预览冻结结果，再确认创建。核对分配、后端、策略、祖先材料、路径与输入；页面一并冻结盘点、规划、工作与审查成员，遗漏准备阶段会显式拒绝。创建仅发布合同，不启动模型或任务。

同一模板可含多个同职责专家实例。新增或替换专家前须先发布独立 Agent 并沿父链发布精确工作流版本，再预览冻结新任务。关系图展示已发布版本，拖动布局不修订合同。完整 CLI 配置见[专长写者与原工作单元](../definitions/workflows/contracts.md#专长写者与原工作单元)。

## 4. 执行、批准、验收与恢复

按[正式任务操作顺序](tasks.md#正式任务的操作顺序与恢复)启动所选服务并提交原任务，保留任务 ID、创建/提交意图 SHA 与原 workflow/run ID。完成 plan 后阅读实际计划，以稳定决策 ID 显式批准其精确 SHA，继续 work → integrate → verify → review。

`REVIEW_READY` 标识可供维护者检查的精确候选。核查候选、实际检查、所有必需审查与原产物后，导出逐任务本地分支，独立复验并走项目自身的 PR/MR 与集成流程。模型批准、进程退出码 0 与工单关闭均不能替代该流程。

若新任务使用工单来源 v7，导出后可按[候选远端核对](../projects/candidate-actions.md#核对候选与当前远端分支)比对本地/远端 head 与 base；该操作仅观察当前事实，不推送、不关联 PR，也不替代人工审查。无来源任务沿用原有导出与项目发布流程。

回复丢失时按原 ID 查询：创建查 `task creation`，提交查 `task submission`，批准查 `task approval`，导出查 `task export-status`，再将返回的原意图用于对应 `resume` 命令。先对账未知状态，切勿换 ID 重发。闭合后核对外部作业与租约。将控制目录、执行 CONFIG/STATE、Git 仓库与 Temporal 持久数据联合备份；见[恢复表](tasks.md#正式任务的操作顺序与恢复)与[联合备份与恢复](../operations/backup-recovery.md)。

## 5. 训练提案与实际实验

先准备真实工作负载、基线、精确实验 manifest 与正确性标准。若仅需专家提案，使用轻量项目 `ergora project add PROJECT_ID --repo ABSOLUTE_REPO` 即可。按第 1 步保存完整训练 manifest，并准备包含所选叶所需全部前驱材料的 UTF-8 任务正文。

先完成[第 2 步的共享运行准备](#2-登记自己的项目)：Linux/WSL2、同一 Ergora 解释器中的 `task-mcp` 依赖以及所选后端认证。

完成所选后端支持的认证。Codex 可附带 `--codex-config ABSOLUTE_CONFIG_PATH`（其中引用外部凭据环境变量）；Claude bare 模式需受支持的 API 环境变量认证。在任务中明确要求通过固定任务 MCP 完整读取叶自身与全部结构祖先的 Skill/上下文，并将长 UTF-8 附件连续分页至 `next_offset: null`。依赖、认证与任务正文就绪后执行：

```bash
ergora workflow prepare-from-manifest TRAINING_MANIFEST_DIRECTORY root/analysis/design --task experiment-task.txt --directory ./prepared-design --max-prompt-bytes 50000
ergora workflow check-input PROJECT_ID ./prepared-design --mode task-mcp --backend codex --backend-reason "Explicit experiment-design backend"
ergora workflow run-input PROJECT_ID ./prepared-design --mode task-mcp --backend codex --backend-reason "Explicit experiment-design backend" --timeout 300
```

`check-input` 检查能力与输入而不调用模型。完整流程见[调用与检查冻结的工作流叶](../definitions/workflows/leaf-calls.md#调用准备好的叶)。

其他叶为 `root/analysis/profile`、`root/kernel/assess` 与 `root/measurement/review`。单叶调用不会自动执行前驱，须在新任务正文中显式附入完整来源与前驱回复。内置叶覆盖须满足模型下限，审查使用独立会话；失败保留原运行，不自动切换后端或降档（其他后端回退示例仅适用于无此下限的自定义定义）。认证成功后仍需实际小调用确认推理可用；放宽工具权限不能证明上游 API 错误已修复。

如需细分方向知识，从[优化专家指南](../training/specialists.md)选择可用方向：各方向读取完整定向上下文并复用 v2 专家，多数保留 design/profile/measurement 三叶（手动将前两份完整原结果交给 measurement），低精度与 kernel 方向还包含 kernel 叶（接收两份完整分析，再将三份完整原结果交给 measurement）。安装提案包不会安装 GPU 工具、开启原生搜索或执行整张图。

提案与模型审查用于辅助操作员准备实验。实际执行路径为：固定工作负载/基线/实验 → 可信运行器 → 独立正确性/性能复验 → 人工批准原证据 SHA → 在该项目开发任务中进行集成验证。可选 ForgeKernel 生成具有独立版本、模型与设备要求，生成器完成不等于性能验收或采用。CPU/GPU、数据与 ML 依赖按项目自行安装，控制台不配置 CUDA 或申请设备。详见[训练概览](../training/overview.md)。

完整 Linux 参考发行保留两份冻结 v2.2 参考手册：[部署与日常使用参考](../../../src/ergora/data/reference/platform/README.zh-CN.md)与[训练优化参考](../../../src/ergora/data/reference/platform/docs/TRAINING.md)；当前控制台与组合用法以本文档链接的现行指南为准。

## 三个模板与正式任务

```bash
ergora workflow templates list
ergora workflow templates copy repository-governance ./governance-task
ergora workflow templates copy large-change ./development-task
ergora workflow templates copy training-optimization ./training-task
ergora workflow --help
ergora ops reference verify
ergora ops reference info
```

复制目标必须是新目录。模板定义任务与证据要求；示例中的 PASS、SHA 与指标并非真实结果。治理与大型开发保留 `inventory → plan → work → integrate → verify → review`，计划批准与最终证据仍由完整参考运行时负责。

需要 Temporal、MLflow、Symphony、A2A、Supervisor 与完整执行器时，使用随包参考入口提供的安装器（`ergora ops reference info` / `ergora ops reference prepare-training`）。该安装器面向 Ubuntu 24.04 / Linux x86_64，要求目标系统具备网络访问与包管理权限。

- [完整部署与日常使用参考手册](../../../src/ergora/data/reference/platform/README.zh-CN.md)
- [完整训练优化参考手册](../../../src/ergora/data/reference/platform/docs/TRAINING.md)
- [新入口训练概览](../training/overview.md)

随包参考文件通过 `ergora ops reference verify` 核验清单身份。使用本地参考任务 CLI 前请在当前 shell 配置 Temporal 连接，详见[创建正式开发任务](tasks.md)。

继续阅读：[准备任务的冻结组合](preparation.md) · [创建正式开发任务](tasks.md)。
