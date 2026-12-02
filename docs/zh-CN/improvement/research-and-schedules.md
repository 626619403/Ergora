# 使用有界调研与定时调度

[English](../../improvement/research-and-schedules.md) · 简体中文 · [文档索引](../../README.zh-CN.md)

## 有界来源检查与定时触发

默认调研层为 `{"tool":"urls"}`。它仅访问显式指定的 HTTP(S) 材料，保存原始快照 SHA 与来源，并仅在内容发生变化时提出新的候选。它只负责检查来源变更，不会自动写入模型调研结论、执行网页指令、写入活动记忆或修改 Skill。

```bash
ergora project research run my-project https://example.com/official-doc --id docs-check-r1 --max-bytes 1000000 --timeout 30
ergora project research list my-project
ergora project research show my-project docs-check-r1
ergora project research proposal my-project PROPOSAL_ID
ergora project research review my-project PROPOSAL_ID --status reviewed --revision 1 --reason '核对来源与适用版本'
ergora project research cancel my-project docs-check-r1
```

同一 ID 下的输入会被冻结；对已终止任务重复调用会直接返回原结果而不重新抓取。进程中断后，使用相同的 ID 和输入即可恢复已记录的来源，并保留累计字节与运行时间预算。上一次检查点之后无法证明的耗时会按保守口径计费，可能会耗尽剩余时间。未确认的传输会保留其剩余字节额度（`reserved_bytes`）且恢复会显式失败；如需重新抓取，请使用新的预算显式创建新任务。每个任务可指定 1–10 个来源；字节上限约束整个任务接收到的响应体总大小，且重定向响应体会立即关闭。抓取失败、超限、超时与取消均会保留状态。DNS 解析、响应头与响应体抓取均在可终止的 Linux 子进程中执行，且父进程退出时子进程也会随之终止。请求取消后，仍需检查确认后的实际终态。审阅材料不会自动采用它们；请将经你确认的摘要通过 `memory save` 保存，并以来源 URL 与快照 SHA 作为 source / revision。

默认会检查 DNS 解析结果并拒绝私有地址；重定向同样会接受相同检查。如需访问可信内网材料，请显式添加 `--allow-private`。这并非网络沙箱或 DNS 重绑定隔离；操作者必须信任来源并落实实际的网络策略。HTML 预览仅提取纯文本而不执行脚本；原始数据仅作为下载/证据文件留存。

### Temporal 持久化调度

安装 `.[temporal]` 以使用与参考发行版一致的 SDK `1.34.0`。请先提供一个可达的 Temporal 服务；本地开发可使用 `temporal server start-dev --db-filename "$HOME/.local/share/ergora/temporal.sqlite"`，生产部署请遵循 Temporal 官方文档。绑定示例：

```json
{"tool":"temporal","address":"127.0.0.1:7233","namespace":"default","task_queue":"ergora-my-project-research"}
```

```bash
ergora project bind my-project scheduler --binding scheduler-binding.json --revision CURRENT_PROJECT_REVISION
ergora project research worker my-project
# 另一个终端；创建时默认保持暂停
ergora project research schedule my-project create official-docs --url https://example.com/official-doc --interval 86400 --max-bytes 1000000 --timeout 30
ergora project research schedule my-project trigger official-docs
ergora project research schedule my-project status official-docs
ergora project research schedule my-project resume official-docs
ergora project research schedule my-project pause official-docs
ergora project research schedule my-project delete official-docs
```

Worker 使用相同的持久 `ERGORA_HOME` 和项目绑定；不同项目应使用不同的 `task_queue`。建议使用 Supervisor 管理该前台命令。Schedule 存储在 Temporal 中，Worker 可以重启；同一 Activity 的重试会使用同一个调研 ID 对账。每次定时触发都有独立预算；重叠策略为 `SKIP`，Schedule 创建时默认暂停并在失败后自动暂停，不会大规模补跑积压任务。调度频率与单次预算共同决定长期总消耗，操作者在启用前须先确认。

暂停 Schedule 不会取消已经启动的观察任务；请通过 `research cancel` 取消对应的调研记录并确认其终态。参考本地 Temporal 服务连接配置面向可信环境；该入口目前尚未封装生产级 TLS 或服务身份管理。调研 ID、快照与候选均可在 CLI / 控制台中查看，Temporal UI 则展示工作流历史；它们不依赖 GitHub / GitLab 工单或聊天频道。
