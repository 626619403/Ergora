# 当前实现与交付计划

[English](../PLAN.md) · 简体中文 · [文档索引](../README.zh-CN.md)

修改仓库前，请先阅读根目录的[协作规则](../../AGENTS.md)、本页以及当前活动交付记录，并与实际分支、工作树和近期提交核对一致。历史决策与历史结果只保留其原始适用范围，不能用来证明当前功能或当前候选已通过验收。

## 当前交付

[站点与 wheel 交付记录](delivery/site-and-wheel.md)跟踪集成源码 `67e8f233` 及配套指南的本地验证。验证包标识两次构建及每个已安装 wheel 测试组使用的确切提交。站点检查已通过，本地 wheel 重跑包含并行恢复测试的命名修正。

[可移植性修复记录](delivery/site-and-wheel.md#图输入验证与-supervisor-关闭)记录了六个图用例的文件打开次数减少 56%，并验证了 Supervisor 清理套接字与 PID 文件期间的关闭确认。选定的八个 Linux 源码测试文件共通过 707 项，跳过一项原生平台测试。修复后源码在托管 Linux 和原生 Windows 上的结果仍待验证。

[专家基准测试](operations/autopilot.md)根据原始作业回执重算配对测量值。图内各叶节点按各自读取权限共享冻结附件。已完成的运行可用于[只读观察与独立工作流回放](improvement/retrospectives.md)。[源码地图](architecture/module-map.md)列出公开作业接口及无环子包图中的职责归属。

五项内置预设与共享技能库仍由[预设目录](delivery/bundled-presets.md)负责。独立审查与候选检查参见[开发执行变更记录](delivery/development-runtime-removal.md)。[作业运行器](delivery/job-runners.md)和[提示词度量](delivery/autopilot-prompts.md)保留先前验证的原范围。

## 必须保留的契约

历史开发记录保留原始运行的计划审批、候选、可信检查和独立审查。静态定义继续保留完整的祖先资源继承与逐层收紧的权限边界。原始任务、运行与意图标识、先记尝试后发送（attempt-before-send）、未知状态对账（unknown reconciliation）、不可续期的预算时钟以及自有进程树清理均归属各自的实际所有者。可选集成如实报告真实可用性与支持的操作；不支持的能力必须显式失败。

## 尚未跨越的边界

- 有限候选训练选择不同于自适应候选生成，也不同于每轮自动性能剖析。
- 持久化的设计策略与来源材料不同于可执行的可信人工门禁；通用 Repeat 与不受支持的混合图仍属独立演进范围。
- 真实服务恢复、原生平台行为、模型效果以及真实 GPU 负载与性能需要各自独立的实测证据。
- 源码检查、安装后 wheel、线上常驻服务、真实模型与实验表现以及候选自身触发的 CI 各自认证不同范围，不能互相替代。

请配合使用[任务索引](../README.zh-CN.md)、[源码所有权地图](architecture/module-map.md)和[组件变更协议](architecture/component-change-protocols.md)。当状态、校验结果、架构决策或模块所有权变化时，请同步更新本页与活动交付记录。切勿将凭据、运行期数据或特定机器路径写入公开文档。
