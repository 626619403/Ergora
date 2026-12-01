# CLI 命令参考

[English](../../reference/cli.md) · 简体中文 · [文档目录](../../README.zh-CN.md)

本页汇总 Ergora `v0.1.0` 及 UI 扩展中的全部命令分组。运行 `ergora <分组> --help` 或 `ergora <分组> <子命令> --help` 可查看当前已安装二进制的完整参数。

## 1. 全局参数与输出契约

每次调用 `ergora` 均可在子命令之前传入以下顶层参数：

```bash
ergora [--version] [--home HOME] <command> [args...]
```

- `--version`：打印当前已安装包版本（`0.1.0`）并以退出码 `0` 结束。
- `--home HOME`：仅为本次命令覆盖 `ERGORA_HOME`（默认 `~/.local/share/ergora`）。

输出与退出码规则：

1. **非 TTY 洁净输出**：当标准输出不是 TTY 时，`ergora` 输出零条 ANSI 转义序列。
2. **结构化 JSON 回执**：面向机器解析的命令向 stdout 输出单个合法 JSON 对象，并将诊断信息写入 stderr。
3. **显式退出码**：
   - `0`：命令执行完成（注意 `ergora composition inspect-run` 等只读回查命令即使在被检查的历史运行为 `run.status: "failed"` 时仍返回 `0`）。
   - `2`：用法错误、非 TTY 下直接运行无参数的 `ergora` 或静态校验不通过。
   - 非零（`1` 或特定错误码）：运行时故障、准入拒绝、摘要不匹配或模型调用失败。

## 2. 安装校验、状态与诊断

| 命令 | 用途 | 关键参数 |
|---|---|---|
| `ergora doctor` | 检查 Python 版本、状态目录、已注册项目与可选扩展就绪度 | `--json` |
| `ergora status` | 显示当前项目摘要、运行数量与活动主题 | `--project`、`--json` |
| `ergora resume` | 列出指定项目的近期交互会话 | `--project`、`--json` |
| `ergora reference verify` | 离线校验内置 v2.2 参考归档（`283` 个文件） | — |
| `ergora tools list` | 列出内置 Agent 与支撑组件定义 | — |
| `ergora tools profiles` | 查看安装配置档配方（`control`、`development`、`research`） | — |
| `ergora tools routing-profiles` | 列出五套内置多提供商路由预设与模型目录 | — |
| `ergora tools doctor` | 检查指定已注册项目的工具绑定就绪状态 | 项目 ID |
| `ergora state info` | 在不修改状态前提下查看数据库结构版本（`6`） | — |
| `ergora state backup` | 对 `$ERGORA_HOME` 执行停写后的离线可校验备份 | `--offline` |
| `ergora state verify-backup` | 校验离线备份目录的摘要与结构完整性 | 备份路径 |
| `ergora state restore` | 将已校验备份恢复到空的原始 `$ERGORA_HOME` | `--offline` |
| `ergora state recovery-scope` | 查看某项正式任务的完整恢复范围 | `--task`、`--expected` |
| `ergora services` | 查看并管理本地控制面与参考服务 | 子命令 `--help` |

运维细节请参阅 [备份与恢复](../operations/backup-recovery.md) 与 [诊断与管理服务](../operations/services.md)。

## 3. 交互界面、TUI 与主题

| 命令 | 用途 | 关键参数 |
|---|---|---|
| `ergora serve` | 在回环地址（`127.0.0.1`）启动本地 Obsidian 暗色 Web 控制台 | `--port` |
| `ergora console` | `ergora serve` 的命令别名 | `--port` |
| `ergora tui` | 启动内联流式终端交互界面 | `--project`、`-p`、`-c`、`-r`、`--mode`、`--model`、`--goal`、`--yes`、`--animation-mode`、`--banner`、`--allow-shell` |
| `ergora keymap` | 查看、覆盖或重置 `keybindings.json` 中的快捷键 | `--set`、`--reset`、`--json` |
| `ergora theme show` | 查看 Obsidian 色板与品牌元数据 | `--json` |
| `ergora theme animations` | 列出全部 26 套内置动画与本地自定义包 | `--scene`、`--json` |
| `ergora theme banner` | 预览单色或彩色启动横幅动画 | `--scene`、`--mode`、`--rate`、`--seed`、`--color`、`--json` |
| `ergora theme import-gif` | 将本地 GIF 转换为 `$ERGORA_HOME` 中的本地动画包 | `--scene`、`--id`、`--title`、`--cols`、`--max-frames`、`--fps` |
| `ergora pet catalog` | 列出精选的 `awesome-codex-pet` 宠物目录 | `--theme`、`--json` |
| `ergora pet install` | 通过精选目录标识或本地 `pet.json` 目录安装本地宠物包 | `target`、`--from-dir`、`--slug`、`--cols`、`--timeout` |
| `ergora pet list` / `preview` | 列出已安装的本地动画包或预览指定动画包 | `--id`、`--scene`、`--color`、`--json` |

交互用法请参阅 [交互式 TUI、控制台快捷键与主题](../operations/tui-and-themes.md)。

## 4. 项目与工单

| 命令 | 用途 | 关键参数 |
|---|---|---|
| `ergora project add` | 将本地 Git 仓库注册为 Ergora 项目 | `--repo` |
| `ergora project list` / `show` | 列出项目或查看当前修订号与工具绑定 | 项目 ID |
| `ergora project bind` | 为指定项目修订号保存类型化工具或工单来源绑定 | `--binding`、`--revision` |
| `ergora project role-bindings` | 查看项目逐角色后端、模型与推理强度矩阵 | `--template` |
| `ergora project bind-roles` | 按修订号与预览摘要原子预览或应用多角色绑定 | `--profile`、`--template`、`--set`、`--tool-model`、`--tool-effort`、`--revision`、`--dry-run`、`--preview-sha256` |
| `ergora issue show` | 以只读上下文方式读取单条 GitHub 或 GitLab 工单 | 项目 ID、工单编号 |
| `ergora issue capture` | 保存一条不可变的内容寻址工单快照 | `--revision` |
| `ergora issue snapshots` / `snapshot` | 列出已保存快照或按 SHA-256 读取单条快照 | `--limit`、`--after` |
| `ergora issue link-task` / `links` | 将已保存的工单快照显式关联到正式任务 | `--creation-sha256`、`--revision`、`--reason` |

详见 [注册项目](../projects/registration.md) 与 [项目工单](../projects/issues.md)。

## 5. 模板、工作流与组合

| 命令 | 用途 | 关键参数 |
|---|---|---|
| `ergora templates list` | 列出内置模板（`repository-governance`、`large-change`、`training-optimization`） | — |
| `ergora templates copy` | 将指定模板包及 `agent-contract.json` 复制到目标目录 | 模板 ID、目标目录 |
| `ergora templates agents` | 查看某模板所需的角色能力要求 | 模板 ID |
| `ergora composition presets` | 列出内置工作流组合预设 | — |
| `ergora composition install-preset` | 导入预设工作流及其版本化专家 Agent | 预设 ID |
| `ergora composition list` / `show` | 列出或查看已保存的工作流组合定义 | `--material` |
| `ergora composition preview` | 在授权上限下展开图结构与权限（输出 `preview_sha256`） | `--grant`、`--admission` |
| `ergora composition freeze-manifest` | 基于 `--preview-sha256` 冻结不可变静态清单 | `--grant`、`--preview-sha256` |
| `ergora composition verify-manifest` | 离线校验冻结清单的内容摘要 | 清单路径 |
| `ergora composition prepare-from-manifest` | 为单个专家叶节点装配输入包与摘要 | `--task FILE`、`--directory`、`--max-prompt-bytes` |
| `ergora composition verify-input` | 离线校验已装配的叶节点输入包 | 输入目录 |
| `ergora composition check-input` | 对项目与叶节点输入执行静态准入检查 | `--input-digest`、`--mode`、`--backend`、`--model`、`--effort`、`--use-project-bindings`、`--routing-profile`、`--allow-provider-switch`、`--backend-reason`、`--codex-config` |
| `ergora composition run-input` | 在严格只读策略下调用单个已准入叶节点 | `--input-digest`、`--mode`、`--backend`、`--model`、`--effort`、`--use-project-bindings`、`--routing-profile`、`--allow-provider-switch`、`--backend-reason`、`--codex-config`、`--timeout` |
| `ergora composition inspect-run` | 按运行 ID 离线核查原始输入、提示词与结果回执 | `--max-result-bytes` |
| `ergora composition revise` / `plan-revisions` | 修订版本化定义并评估下游影响 | `--base-digest`、`--document`、`--check`、`--impact` |

详见 [新手入门指南](../getting-started.md) 与 [单叶调用与回查](../definitions/workflows/leaf-calls.md)。

## 6. 正式任务、Agent、训练与活动编排

| 命令分组 | 主要子命令 | 用途 |
|---|---|---|
| `ergora task` | `prepare`、`preview`、`create`、`creation`、`start`、`status`、`approve`、`cancel`、`export` | 预览、创建、执行并恢复正式六阶段开发任务 |
| `ergora agent` | `definition`、`run`、`sessions`、`session`、`continue`、`stop`、`runs`、`output` | 管理专家 Agent 定义并按项目绑定调用后端（`--prompt FILE`） |
| `ergora training` | `baseline-preview`、`init-baseline`、`runner-preview`、`register-runner`、`prepare`、`start`、`execute`、`cancel`、`stop-status` | 管理版本化基线、可信运行器、配对实验与有限控制器 |
| `ergora kernel` | `plan`、`prepare`、`list`、`run`、`status` | 运行有界本地内核优化活动（`ForgeKernel`） |
| `ergora gpu-pool` | `inspect`、`request`、`cancel`、`release`、`reconcile`、`close` | 管理带子进程收割保护的显式本地 GPU 租约 |
| `ergora campaign` | `preview`、`create`、`status`、`observe-check`、`record-acceptance`、`receive-notice`、`rollover`、`stop`、`worker` | 运行基于 Temporal 的持久多任务活动与固定检查目标 |

详见 [训练总览](../training/overview.md)、[正式任务](../development/tasks.md) 与 [持久活动编排](../improvement/campaigns.md)。

## 7. 审查、交接、记忆、Skill 与研究

| 命令分组 | 主要子命令 | 用途 |
|---|---|---|
| `ergora review` | `prepare`、`collect`、`read-source`、`prepare-input`、`verify-input`、`prepare-finding`、`verify`、`read`、`report` | 构建离线 Git/PR 审查材料包、核验问题并导出证据报告 |
| `ergora handoff` | `verify`、`read` | 按 SHA-256 校验并读取结构化交接包 |
| `ergora retrospective` | `prepare`、`prepare-memory`、`prepare-workflow`、`prepare-document`、`check*`、`export*`、`apply-document` | 将经核验的结论转化为来源绑定的 Skill、记忆、工作流或文档候选 |
| `ergora memory` | `list`、`catalog`、`search`、`save`、`history`、`delete`、`restore`、`sync`、`shared` | 在 SQLite 或可选 ReMe HTTP 中存取与检索项目记忆 |
| `ergora skill` | `import`、`list`、`export`、`adopt`、`rollback`、`optimize`、`optimizations` | 管理版本化 Skill 与有界 GEPA 候选优化 |
| `ergora evaluation` | `register`、`run`、`list`、`show`、`compare` | 运行配对评测套件并对比候选指标 |
| `ergora research` | `run`、`list`、`show`、`cancel`、`proposal`、`review`、`schedule`、`worker` | 采集显式 URL 的有界资料快照并评审研究提案 |

详见 [审查材料包](../review/materials.md) 与 [改进工作流](../improvement/workflow.md)。
