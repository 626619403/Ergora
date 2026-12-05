# 托管训练执行与恢复

[English](../../../architecture/execution/training.md) · 简体中文 · [文档索引](../../../README.zh-CN.md)

## 原始训练预算提交与截止时间所有者

实验提交所有者在发送前保存原意图。`experiments.budget` 管理不可续期的额度与停止围栏。`experiments.execution` 将一次显式启动绑定到原请求与截止时间。`experiments.execution_records` 保留完整记录链供离线观测。终态、确认停止和执行器清理是三个独立事实。

有限选择器仅接纳冻结的候选，并遵守原父级许可和测量契约。`graph.loop.LoopNode` 限制无环图体的重复轮次。可选的 Temporal 工作进程可从原边界恢复。[训练执行](../../training/execution.md) · [有界轮次](../../training/controllers.md)
