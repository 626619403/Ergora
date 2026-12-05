# Ergora

[![Portability CI](https://github.com/inferiorMouse/Ergora/actions/workflows/portability.yml/badge.svg)](https://github.com/inferiorMouse/Ergora/actions/workflows/portability.yml) [![Quality Gates](https://github.com/inferiorMouse/Ergora/actions/workflows/quality-gates.yml/badge.svg)](https://github.com/inferiorMouse/Ergora/actions/workflows/quality-gates.yml) [![Graph Temporal CI](https://github.com/inferiorMouse/Ergora/actions/workflows/graph-temporal.yml/badge.svg)](https://github.com/inferiorMouse/Ergora/actions/workflows/graph-temporal.yml) [![Version 0.2.0](https://img.shields.io/badge/version-0.2.0-blue.svg)](pyproject.toml) [![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml) [![License Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-green.svg)](LICENSE)

[English](README.md) · 简体中文

**面向仓库审查和训练实验的多 Agent 工作流、候选检查与执行证据。**

Ergora 将项目目标、角色、允许的变更、可信检查与独立审查绑定到原始执行证据。每个项目保留自己的 Git 仓库和工单命名空间。

通过 CLI 和本地控制台管理 Agent 与工作流定义、训练实验及其证据。[文档](docs/README.zh-CN.md)按任务组织。[当前计划](docs/zh-CN/PLAN.md)记录实现与验证范围。

五个随包预设共用 `src/ergora/data/presets/skills/` 中的共享 Skill 库。独立运行图与带检查点的 Autopilot 共用 `graph/` 内核，重复轮次受有界 `LoopNode` 控制。获得授权的作业使用 `local` 或 `k8s` 运行器。登记实验保留基线、运行器与原始证据。`RENDER_POLICY_V3` 将共享字节放在提示词开头，可供 KV 前缀缓存复用。每次测量通过 `resource_meter` 记录耗时、提示词字节数、剩余容量与轮次。[框架导览](docs/zh-CN/architecture/framework-tour.md)

## 快速开始

阅读[新手入门指南](docs/zh-CN/getting-started.md)，从当前源码安装 Ergora，用 `training-flow-map` 分析合成源码，并核验保存的输入与运行回执。

在 Linux 上使用 Git、Python 3.11+ 和 venv/pip。将当前源码克隆到新目录。

```bash
git clone https://github.com/inferiorMouse/Ergora.git "$HOME/Ergora"
cd "$HOME/Ergora"
bash scripts/install.sh
export PATH="$HOME/.local/bin:$PATH"

ergora workflow presets
ergora workflow install-preset engineering-review-orthogonal
ergora ui web
```

从 `ergora ui web` 显示的文件路径读取本地登录令牌，再打开控制台。随包控制台无需 Node 构建或运行时 CDN。已登记候选检查需要 Linux/WSL2 和明确受信任的容器。[控制台登录](docs/zh-CN/operations/services.md#登录本地控制台) · [Windows 安装](docs/zh-CN/install/windows.md)

默认 `control` profile 安装 Web 控制平面。`development` 增加 Temporal SDK；`research` 还增加 GEPA。[安装指南](docs/zh-CN/install/linux.md)介绍各 profile 和离线 wheel。Profile 不会认证 Agent、启动服务或运行训练。复现验收记录时应固定完整 Git 提交；仅凭包版本不能确定源码等价。

## 选择任务

|目标|从这里开始|
|---|---|
|定义专家或嵌套工作流|[Agent 定义](docs/zh-CN/definitions/agents.md)和[工作流组合](docs/zh-CN/definitions/workflows/compose.md)|
|采集和审查精确 PR/MR 材料|[审查材料](docs/zh-CN/review/materials.md)，然后[明确调用审查者并汇总](docs/zh-CN/review/invoke-and-aggregate.md)|
|准备和执行训练实验|[训练概览](docs/zh-CN/training/overview.md)|
|运行有界轮次并核对原始图回执|[图决策与持久等待](docs/zh-CN/improvement/campaigns.md)|
|根据原始证据撰写报告|[证据报告](docs/zh-CN/review/evidence-reports.md)|
|将复盘用于后续任务|[改进工作流](docs/zh-CN/improvement/workflow.md)|
|迁移或恢复本地任务栈|[联合备份与恢复](docs/zh-CN/operations/backup-recovery.md)|

运行图之前，先[配置并认证所选后端](docs/zh-CN/agents/configuration.md)、[登记已提交的业务仓库和可信检查](docs/zh-CN/projects/registration.md)，并冻结所选工作流清单。后端原生登录和可选自定义 API provider 配置沿各自实际支持的路径进行；Ergora 不会登录或复制账号状态。

## 原始候选与独立审查

`ergora run review` 根据固定提交生成审查材料。通过 `ergora run candidate-check` 授权与原导出记录绑定的固定检查，并读取作业回执。历史任务仍由原始安装环境管理。[候选检查流程](docs/zh-CN/development/run-and-recover.md)

定义沿结构父链累积祖先 Skill 和上下文，同时逐级收窄权限。有效定义或已保存 manifest 不会执行图。[工作流合同](docs/zh-CN/definitions/workflows/contracts.md)和[权限规则](docs/zh-CN/definitions/workflows/permissions.md)解释支持的投影与限制。

## 当前范围

Ergora `0.2.0` 适用于在单机上对可信项目进行小规模试用。Linux 和原生 Windows 支持控制平面；[Windows 指南](docs/zh-CN/install/windows.md)说明执行边界。固定检查执行器使用当前可信容器和 Unix 用户，没有逐 Agent 的操作系统隔离。

训练提案、kernel 建议和证据索引不能证明实际训练质量或性能。明确授权的[有限控制器](docs/zh-CN/training/controllers.md)在同一原始预算下使用冻结候选。自适应候选生成、自动逐轮 profiling、一般 Repeat 和不支持的混合图仍有各自独立的实现与验收要求。

后端可用性、支持模式、认证、实际执行和业务质量是独立事实。不支持的操作会明确失败。源码检查、wheel 安装、真实服务、模型行为、GPU 结果及候选的 [GitHub Actions](https://github.com/inferiorMouse/Ergora/actions)（`portability.yml`、`quality-gates.yml` 与独立的 `graph-temporal.yml`）各自保留自己的证据。

## 理解与扩展

从[设计原理](docs/zh-CN/design/overview.md)、[架构](docs/zh-CN/architecture/current.md)、[源码所有权地图](docs/zh-CN/architecture/module-map.md)和[组件变更协议](docs/zh-CN/architecture/component-change-protocols.md)开始。[格式合同](docs/zh-CN/architecture/contracts/formats.md)和[内容身份](docs/zh-CN/architecture/contracts/identities.md)描述各自独立的持久输入与摘要。贡献者应阅读根[协作规则](AGENTS.md)和[当前计划](docs/zh-CN/PLAN.md)。

独立的[编辑器比较示例](examples/editor-comparison/README.md)有自己的 Node 构建要求。通过 `ergora run candidate-check --help` 查看独立固定检查命令。

Apache-2.0。参见 [LICENSE](LICENSE)、[NOTICE](NOTICE) 和[第三方声明](THIRD_PARTY_NOTICES.md)。
