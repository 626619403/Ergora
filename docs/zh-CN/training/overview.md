# 准备并测量训练实验

[English](../../training/overview.md) · 简体中文 · [文档索引](../../README.zh-CN.md)

## 准备工作

安装 `training-optimization-specialists` 可生成只读提案，也可先用 `training-flow-map` 梳理负载。登记项目与实验安装目录，预览并确认基线、可信运行器及实验规范。测量前冻结代码、数据集、并行布局、质量阈值、计时窗口和资源限额。[实验准备](prepare-experiments.md) · [专家选择](specialists.md)

## 配对测量

实验所有者比较独立的基线与候选配对。针对同一负载记录两种执行顺序、原始测量值与正确性证据。合成 CPU 观测可用于检查比较格式。性能门禁可返回 `ELIGIBLE_FOR_HUMAN_REVIEW`。采纳需要绑定 `evidence_sha256` 的显式决策。[证据与批准](evidence-and-approval.md)

## 执行与恢复

提交已准备的确切实验，并按原请求确认执行。回复不确定时保留首次尝试、原始 ID、时钟与停止观测。有界选择使用固定候选。CPU 剖析和 MLflow 读取器检查原始产物。[执行与取消](execution.md) · [有界轮次](controllers.md)
