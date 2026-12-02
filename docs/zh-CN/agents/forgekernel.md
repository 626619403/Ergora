# 运行 ForgeKernel 原生候选

[English](../../agents/forgekernel.md) · 简体中文 · [文档目录](../../README.zh-CN.md)

## ForgeKernel 原生候选

```bash
bash scripts/install-agent.sh forgekernel
```

默认源码路径为 `~/.local/share/ergora-tools/forgekernel`。安装会固定其版本，不安装 CUDA/PyTorch、不登录 Claude、也不启动 GPU 工作。按[官方说明](https://github.com/OpenBMB/ForgeKernel/tree/5030503d3ff71851aa34c14b9caf13ebfa9d9a78)配置原生任务与本地设备后绑定：

```json
{
  "tool": "forgekernel",
  "checkout": "/YOUR_HOME/.local/share/ergora-tools/forgekernel",
  "python": "/YOUR_HOME/.local/share/ergora-tools/forgekernel/.venv/bin/python",
  "task": "/YOUR_HOME/projects/my-project/kernel-task"
}
```

```bash
ergora project bind my-project kernel --binding kernel.json --revision CURRENT_REVISION
ergora tools native forgekernel plan my-project
ergora tools native forgekernel prepare my-project
ergora tools native forgekernel list my-project
ergora tools native forgekernel status my-project CAMPAIGN_ID
ergora tools native forgekernel run my-project CAMPAIGN_ID --timeout 3600
```

### 在工作流中生成候选

在 Workflow v2 编辑器增加 **生成内核候选**，或在 `workflow.json` 中声明工具节点。

```json
{
  "id": "generate",
  "operation": "tool",
  "capability": "kernel.generate",
  "depends_on": [],
  "inputs": {"request": {"input": "kernel-request"}}
}
```

声明根端口 `kernel-request`，并在输入文件写入 `{"kernel-request":{"campaign_id":"CAMPAIGN_ID"}}`。选择已准备的原 Campaign，并用 `ergora workflow run PROJECT MANIFEST --manifest-digest SHA256 --inputs FILE --directory RUN_DIR --max-prompt-bytes 100000 --allow-tool kernel.generate` 启动。下游审查可读取 `generate.result` 的候选路径、SHA-256 和 Campaign ID。导出该候选后，通过独立的正确性和性能流程验证。用 `ergora run graph inspect` 找到原回执。运行中断时，使用 `ergora tools native forgekernel status PROJECT CAMPAIGN_ID` 核对原 Campaign。节点沿用本地进程停止机制，清理未确认时显示原运行结果不确定。

同样操作位于“工作流设计 → 训练优化实验 → 原生 Kernel 候选”。`plan` 检查并展示原生计划；`prepare` 仅创建并冻结原生 campaign；`run` 才会调用模型/GPU，且显式调用也用于继续同一 campaign；`status` 核对原生状态。Ergora ID 与原生目录的映射持久保存；更改当前项目绑定不会影响已有 campaign。

固定版本仅支持 Claude 后端，Codex 登录不能替代。本适配器版本仅支持本地交付，显式拒绝 SSH 交付。超时或中断可能遗留原生子作业，记录为 `outcome_unknown`，不宣称远端或 GPU 已取消。应先核对原生目录及旧作业是否停止；需要继续时，提供 `--reconcile-reason '实际核对依据'`（页面也有对应输入）。若创建结果不确定，须先通过 status 从该 ID 的原生目录对账，而非创建替代 campaign。

固定源码检查同时覆盖 `src/forgekernel` 与实际使用的 `scripts`。相对 Git HEAD 存在修改、删除或未跟踪文件时，doctor 会报告 `version=unsupported`，并在启动原生驱动前拒绝操作。自定义包装脚本请放在 checkout 目录之外。固定源码检查不保证外部 Python 依赖、CLI 二进制、环境或操作系统隔离。

除原生任务快照外，campaign 还冻结 `models.toml`、`loop.toml` 与 `backends.toml` 的 SHA；后续配置漂移会显式拒绝执行，须恢复匹配配置。运行期间勿修改共享默认配置；备份与换机须同时保留工具源码、这些配置与 campaign。报告以及实际 `best/kernel.py` 或 `best/kernel.cu` 的身份都会被保存。`native_finished` 仅表示生成器完成，`native_failed` 保留上游失败信息。选定候选提交后，继续通过训练模板 manifest、可信 runner、正确性/质量与配对性能证据推进，再基于证据 SHA 人工放行。ForgeKernel 内部评判、`target_met` 或报告文字不等同于 perfctl PASS；GPU 与模型质量需要独立工作负载验收。

后端扩展复用 `agents/backends.py` 中的共享 `AgentBackend` 合同与本地映射。各实现负责自身命令、结果提取、专用配置与诊断；公开配置 schema 与能力仍只在 `components.json` 中声明。`agents`、正式阶段与 doctor 复用这些实现，`processes` 负责进程监控与取消。集成与调用路径见[源码所有权地图](../architecture/module-map.md)。新增专长定义、模板成员与嵌套资源继承遵循[继承与权限指南](../definitions/workflows/permissions.md)。

继续阅读：[开始训练优化试用](../training/overview.md) · [读取训练证据与精确批准](../training/evidence-and-approval.md)。
