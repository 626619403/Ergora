# 目标模式与故障恢复

[English](../../concepts/goal-mode-and-recovery.md) · 简体中文 · [文档索引](../../README.zh-CN.md)

长周期多 Agent 任务需要两项基础保护：锁定目标前的显式二次确认，以及进程或网络异常时的确定性恢复。

## 两步锁定契约

Ergora 所有会产生状态变更的操作都遵循同一模式：**先预览计算精确摘要，再凭该摘要显式确认**。

- 静态清单通过 `--preview-sha256` 锁定。
- 叶节点准入与调用通过 `--input-digest` 锁定。
- 正式开发计划在编码启动前按精确计划 SHA 锁定。
- 训练基线、运行器与实验分别按 `baseline_sha256`、`runner_sha256` 与 `manifest_sha256` 锁定。

```mermaid
flowchart LR
  Preview["1. 预览（计算精确 SHA-256）"] --> Confirm["2. 显式确认（传入精确摘要）"]
  Confirm --> Run["3. 按原始 ID 与预算执行"]
  Run -->|"成功"| Inspect["读取原始回执（run graph leaf / 归档）"]
  Run -->|"超时 / 中断 / 失败"| Recover["按原始 ID 或 intent_sha256 对账恢复"]
```

## Goal Mode 当前诚实边界

目标模式（Goal Mode）将上述两步锁定契约延伸到顶层目标监管。请明确区分已落地的 Campaign 固定检查合同、TUI 本地会话锁定与剩余后端工作：

- **`ergora run graph` 与 Obsidian 控制台中的固定检查 Goal Mode**：
  - 操作员沿用 Campaign 命令创建、确认、观测并记录一个固定检查目标的验收决策（`campaign preview`、`campaign create --confirm`、`campaign observe-check --confirm`、`campaign record-acceptance --confirm`、`campaign status --online`），详见[用固定检查记录目标](https://github.com/inferiorMouse/Ergora/blob/24188dbd/docs/zh-CN/improvement/campaigns.md#用固定检查记录目标)。
  - 在 Web 控制台目标抽屉中输入原 Campaign ID，可只读查询 `GET /api/projects/{project_id}/campaigns/{campaign_id}/goal?online=true`，由后端返回保存的目标以及可见的原运行与 Workflow 状态（`status`、`parent_task_id`、`task_id`、`receipt_sha256`、`state_source`）。
- **TUI 本地会话范围与剩余后端工作**：
  - `ergora ui terminal` 中的 `/goal <目标>` 与 `/goal confirm` 保持**本地会话级**草稿与锁定契约（`scope: local_session`、`enforcement: local_session_only`），锁定期间保护 `/exit` 退出。
  - 更广泛的模板目标传播与外部已认证验收发布方仍在[活动计划](../PLAN.md)跟踪。TUI 与浏览器控制台绝不伪造后端 Goal Mode 状态。

## 原身份恢复

当运行超时、崩溃或返回不确定外部状态时，Ergora 会在 `$ERGORA_HOME` 中保留原始任务 ID、运行 ID、`intent_sha256` 与保存的 `runs/` 文件。

- **单叶运行**：离线执行 `ergora run graph leaf PROJECT RUN_ID`。即使 `run.status` 为 `failed`，`run graph leaf` 仍返回退出码 `0`，便于核查 `input.available`、`prompt.available` 与 `result.available`。
- **正式任务与训练运行**：按原记录 ID 或 `intent_sha256` 对账外部状态并恢复，避免重复发起新运行。
- **未成功训练实验**：先用只读归档读取器检查保留的本地归档，再决定是否调整代码或预算。

## 离线全栈备份

先停止所有写入方。使用 `ergora ops state backup "$BACKUP/control" --offline` 备份 `$ERGORA_HOME`，再用 `ergora ops state verify-backup "$BACKUP/control"` 校验备份包。完整任务恢复还须在同一离线窗口归档外部 `STATE`、Temporal 数据库与业务 Git 仓库。

## 延伸阅读

- [提交并观察原运行](../development/run-and-recover.md)
- [提交、执行并恢复训练实验](../training/execution.md)
- [授权并监管有限训练控制器](../training/controllers.md)
- [备份与恢复本地任务栈](../operations/backup-recovery.md)
