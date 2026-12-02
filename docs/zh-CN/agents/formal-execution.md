# 连接正式六阶段后端桥接

[English](../../agents/formal-execution.md) · 简体中文 · [文档目录](../../README.zh-CN.md)

请先[配置所选 Agent 后端](configuration.md)。该可选桥接沿用现有的六阶段所有者，不会新增图调度器或新的审批权限。

## 可选的正式六阶段执行桥接

默认 `agentflow` 执行器保持 v2.2 行为。要使项目角色选择作用于正式任务，先安装参考运行时并配置模型与可信执行边界，再通过[统一项目登记](../projects/registration.md)一次性登记 Git 根目录、角色、模板与可信检查，并运行 `ergora ops reference executor --project PROJECT_ID`。旧的两次登记方式继续兼容，同名项目必须指向同一 Git 根目录。仅对新任务启用，勿对已开始的参考任务中途切换。

已有参考项目可用 `ergora project import-reference import.json --revision N` 预览，审阅差异与文件身份后再加 `--apply --preview-sha256 SHA` 显式采用。兼容的旧文件保留原始字节，并保存前后项目与来源记录；该操作不迁移在途任务，也不导入模型密钥。完整规范与恢复命令见[项目登记](../projects/registration.md)。

先停止原 executor，保留 Temporal、worker 等服务：

```bash
"$HOME/multi-agent-platform/.venv/bin/supervisorctl" \
  -c "$HOME/.config/multi-agent-platform/supervisord.ini" stop executor
ergora ops reference executor --installation "$HOME/multi-agent-platform"
```

该命令在前台监听原 FileAdapter 队列，使用同一 executor 锁，保留原任务创建、审批、取消、恢复和导出命令。也可添加 `--request /ABSOLUTE/PATH/envelope.json` 精确处理一个已发布信封。执行器会校验参考 Python 源码身份，并拒绝未适配版本。

首次处理新任务时，将所选角色工具与项目修订写入原持久任务目录的 `agent-bindings.json`，恢复过程沿用该选择。实现者与审查者使用不同角色身份、新会话、精确候选提交及原有工作区变更检测。正式阶段结束前清理并回收派生子进程，再用参考配置的精确 Codex 可执行路径执行原监控的只读变更检查。参考监控继续负责对未知外部进程结果进行对账。能力缺失、结果结构无效、命令失败或只读阶段发生变更均无法通过。Agent 的 `model-log` 与 `agent-selection` 随原回执证据一并保留。

桥接模型阶段会核验本任务保存的 `compiled.json` 与阶段合同，从该快照加载完整模板说明，并将摘要记入 `agent-selection`。快照缺失、被改或属于其他任务时显式失败，不会回退使用活动包。删除源包不改变已有任务的说明；安装 profile 自身漂移仍按原规则拒绝。这属于 Ergora 桥接行为；直接调用 `agentflow` 保持原 v2.2 行为。

统一入口的[外部作业证据查询](../development/evidence-and-export.md)会将完整原运行历史中的 `dev_submit` 条目与可信 FileAdapter 请求/回执逐项对应。即使请求丢失，每个已知作业仍保留为未决状态。缺少正确 fence、存在额外请求/孤立回执、回执无效或产物摘要错误时，不会确认外部终止。只读查询不修改原 outcome、不发布 fence，也不释放租约；外部终止证据与六阶段质量结果相互独立。正常的 `REVIEW_READY` 也不会因工作流关闭而自动释放工单租约：导出沿用原规则，暂不导出时通过[正常任务关闭流程](../development/run-and-recover.md)处理。若需写入 fence 并释放精确原 claim，须显式使用[终态对账与租约释放](../development/run-and-recover.md)，它会保存原 outcome 与独立清理证据，保留原 `CANCEL_UNCONFIRMED`，并在证据缺失时拒绝释放。

原 v7 来源任务导出精确候选后，可按[候选工单操作](../projects/candidate-actions.md)准备并确认中性的 GitHub/GitLab 评论；该动作单独保存 intent 与原生回执，复用原任务身份，不改变后端、批准或导出结果。GitHub 按原生 ID 追加标签复用同一回写生命周期；GitLab 标签显式报告不支持。选择 tracker 不会隐式改变 Agent 授权。

新记录还会保存有效的 `configuration` 视图，包含每层来源、校验结果、项目修订与内容摘要；可通过 `ergora project config PROJECT_ID` 读取当前值。缺少该附加字段的旧任务继续沿用原绑定快照，不重建历史配置。该视图与独立调用上下文的范围区别见[有效绑定与运行快照](configuration.md#有效绑定与运行快照)。

长期运行的统一注册项目优先使用 `ergora ops services start PROJECT temporal worker executor a2a --revision N` 管理所选服务栈，无需手改 ini。以下仅适用于保留原 Supervisor 的旧部署：在 `~/.config/multi-agent-platform/supervisor.d/executor.ini` 中将 program 的 `command` 改为 Ergora 可执行文件绝对路径加 `reference executor --installation ...`，保留 `stopasgroup`/`killasgroup`，然后执行 `supervisorctl reread` / `update`。初始化参考发行可能重新生成此文件，升级后请核对；切勿同时运行新旧 executor。

桥接沿用参考配置中的 Codex TOML 与 API 变量。参考监控的凭据白名单不会转发任意 shell 变量；其他 provider 可使用自身持久登录或参考 `credentials.json` 的 0600 凭据映射。模板、绑定与仓库中只保存凭据变量名与元数据。独立调用的活动 Skill/记忆选项不会自动改写正式任务上下文。

继续阅读：[配置与认证 Agent](configuration.md) · [创建正式开发任务](../development/tasks.md)。
