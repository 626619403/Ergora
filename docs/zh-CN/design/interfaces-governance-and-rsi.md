# 源码边界与改进

[English](../../design/interfaces-governance-and-rsi.md) · 简体中文 · [文档索引](../../README.zh-CN.md) · [设计哲学与第一性原理](overview.md)

## 依赖规则

[模块地图](../architecture/module-map.md)列出全部 15 个职责子包。共享图内核负责调度。项目策略、Agent 调用、实验执行与证据解释分别由对应模块负责。CLI 和 HTTP 处理器调用这些模块。runtime 和 storage 对其他 Ergora 子包的出向依赖为零。治理门禁允许 agents、development、improvement 之间的四条有向循环边。

## 采纳改动

复盘可依据原始证据生成候选 Skill、工作流、记忆或文档改动。使用选定输入检查候选、审阅结果，并在支持的入口显式采纳。后续运行冻结新的资源身份。恢复已有运行时沿用原输入和预算。[改进工作流](../improvement/workflow.md)
