# 图决策与持久等待

[English](../../improvement/campaigns.md) · 简体中文 · [文档索引](../../README.zh-CN.md)

使用 `ergora workflow run` 执行一份冻结的图，或使用 `ergora workflow autopilot start` 运行带检查点的工作流。每个已授权工具沿用原操作标识。结果未确认时，后续执行前需要核对原操作。

任务合同把决策绑定到原始证据、必需工作单元、后继任务和资源释放。启动前检查停止、授权撤回、过期与暂停。签名的 GitHub Actions 通知可触发对所选作业的重新读取，最终验收仍需核对原始证据。

在 Temporal 工作流中，可将 `ergora.graph.durable_temporal` 的 `wait_for_next_round` 传给 `LoopNode.wait`。工作流保存绝对截止时间、停止条件、首次执行标识与轮次检查点，待处理程序结束后再延续为新运行。此功能依赖可选 SDK。

使用 `ergora run graph receipts PROJECT ID --online` 核对原运行并读取历史。通过 `ergora run graph recheck-notice PROJECT ID PAYLOAD --signature SIGNATURE` 验证已签名的来源，并在原授权窗口内重新读取选定作业。

[配置有界轮次](../training/controllers.md) · [原活动操作指南](https://github.com/inferiorMouse/Ergora/blob/24188dbd/docs/zh-CN/improvement/campaigns.md)
