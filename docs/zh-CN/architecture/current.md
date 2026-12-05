# 当前架构与支持范围

[English](../../architecture/current.md) · 简体中文 · [文档索引](../../README.zh-CN.md)

Ergora 在项目授权范围内编译不可变的 Agent 和工作流定义。wheel 内含五个预设，共用 `src/ergora/data/presets/skills/` 中的 Skill 库。可以先安装预设，查看展开的叶节点及其权限，再冻结已接受的预览。[工作流组合](../definitions/workflows/compose.md)

## 执行与观测

单次图与带检查点的 Autopilot 共用 `graph/kernel.py` 中的就绪节点调度窗口。各调用方保存自己的预留、授权、时钟和回执。有界 `LoopNode` 可以重复无环图体，将有限数值指标与目标比较，并在 STOP 围栏或轮次上限处停止。Temporal 工作流可在已保存的边界等待或接续为新运行。[图决策](../improvement/campaigns.md)

获准的作业节点使用 `JobRunner` 的 `local` 或 `k8s` 实现。登记实验绑定基线、候选和运行器输入，保留用于比较、取消及显式批准的证据。[实验执行](../training/execution.md)

新运行冻结 `RENDER_POLICY_V3`，使兄弟节点的提示词具备复用供应商 KV 缓存前缀的条件。每次尝试的 `resource_meter` 记录耗时、编译后提示词大小、剩余容量和轮次索引。实际缓存命中率需要供应商侧测量。[提示词测量](../delivery/autopilot-prompts.md)

## 发布、CI 与治理门禁

源码包含 15 个顶层 Python 子包及打包数据。循环依赖允许四条有向边。静态检查、已安装 wheel 验证、真实 Temporal 作业和双语站点构建各有独立证据。[模块地图](module-map.md) · [测试](testing.md)

## 候选检查与审查

独立审查针对确切提交准备材料。登记的固定检查需要原始导出、验证配置、材料包及清单。回复不确定时使用原操作 ID 回查。[候选检查](../development/run-and-recover.md)
