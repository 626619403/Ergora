# 设计原则

[English](../../design/overview.md) · 简体中文 · [文档索引](../../README.zh-CN.md) · [框架导览](../architecture/framework-tour.md)

## 从定义到决策

版本化定义声明指令、Skill、输入与权限。预览按授权展开工作流。冻结操作记录完整清单与摘要，后续准入须重新校验。叶节点可以提出实验，实际启动需要登记的运行器和显式请求。采纳结果时另行决策，并绑定对应的证据摘要。

## 如何追踪实现

|问题|指南|
|---|---|
|进程重启后保留哪些信息？|[存储与身份](storage-and-identity.md)|
|哪些资源和权限传到叶节点？|[组合与提示词渲染](composition-and-definitions.md)|
|如何运行就绪节点、作业与有界轮次？|[执行与数据](execution-and-data-plane.md)|
|回复丢失后如何判断执行权限？|[证据与恢复](authority-evidence-and-handoff.md)|
|哪个组件负责某项改动？|[源码边界与改进](interfaces-governance-and-rsi.md)|

[框架导览](../architecture/framework-tour.md)追踪冻结工作流进入共享执行内核的过程。
