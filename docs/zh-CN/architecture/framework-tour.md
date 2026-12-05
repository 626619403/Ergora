# 从定义追踪工作流到回执

[English](../../architecture/framework-tour.md) · 简体中文 · [文档索引](../../README.zh-CN.md) · [架构合同](current.md)

## 冻结输入

用 `ergora workflow presets` 从五个预设中选择。安装会解析版本化根定义、嵌套工作流、Agent 及共享 Skill。按授权生成预览，检查展开路径，再冻结该预览摘要。后续准入使用清单固定的输入。[快速上手](../getting-started.md)

## 分派就绪叶节点

独立运行器 `agents.graphs` 和 Autopilot 调度器均调用 `graph.kernel.run_window`。所有者先处理已完成工作，再按剩余全局及祖先并发限额预留依赖已满足的节点。原始预留先于发送。`RENDER_POLICY_V3` 将共享资源和任务上下文置于本次分派文本之前。`resource_meter` 为该次尝试记录字节数、剩余容量、耗时毫秒数及轮次。

## 决定下一轮

`graph.loop.LoopNode` 检查 STOP 并执行原始轮次上限。配置指标目标时，按指定方向比较有限观测值。实验卡与已证伪约束承载经过校验的反馈。Temporal 调用方可在原截止时间内保存检查点、等待或接续运行。[有界轮次](../training/controllers.md)

## 观测作业或实验

作业节点需要明确选择的请求、shell 权限及工具授权。`runtime.jobs` 返回用于观测、取消及读取产物的提供方句柄。本地运行器监督进程，Kubernetes 运行器核对作业 UID、Pod 身份与删除状态。`experiments` 还负责实验准备、运行器绑定、配对比较与证据归档。提交回执缺失时须回查原操作。[模块地图](module-map.md)
