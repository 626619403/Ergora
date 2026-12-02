# 当前架构与支持范围

[English](../../architecture/current.md) · 简体中文 · [文档索引](../../README.zh-CN.md)

Ergora（`0.1.0` 初始开源版本）将项目契约、可组合专家 Agent、受控执行与可核验证据连接在一起。CLI 与 Web 共享同一套应用用例。独立工作流图 CLI 运行受支持的只读组合；正式交付使用随包参考实现的原始六阶段流程与 Temporal。[框架导览](framework-tour.md)将这些路径与单叶调用、原生项目会话、本地 Campaign 记录、训练和评测一并呈现。

[源码所有权地图](module-map.md)用于定位当前模块及其真实消费方。定义继承、控制依赖与命名数据保持为[彼此独立的契约](../definitions/workflows/contracts.md)；新增资源不会扩大[权限边界](../definitions/workflows/permissions.md)。原始候选证据、预算、未知状态对账与进程清理均保留在其执行所有者手中。修改任何组件前，请先阅读[组件变更协议](component-change-protocols.md)及该目录的协作指令。

## 发布、CI 与治理门禁

Ergora 以包版本 `0.1.0` 发布，同时独立管理控制平面 SQLite 架构版本（`v6`，保留对旧版预发布 `0.2.0` 数据库的迁移兼容性）以及结构化格式模式；详见[状态迁移](state-migrations.md)。仓库验证由三套 GitHub Actions 工作流分别承担：

- **Portability CI**（`.github/workflows/portability.yml`）：在 Linux（通过 `scripts/ci/linux-groups.json` 分片）与 Windows（`all` 全量，外加 PowerShell 5.1 安装与升级校验）上构建并安装 wheel，同时校验随包参考资产（`ergora ops reference verify`）。
- **Quality Gates**（`.github/workflows/quality-gates.yml`）：运行快速的静态代码检查、复杂度检查、Pyright 类型检查、架构边界门禁与仓库治理门禁。
- **Campaign Temporal CI**（`.github/workflows/campaign-temporal.yml`）：基于经 SHA-256 校验的固定版本 Temporal CLI 二进制文件，运行独立的真实 Temporal Campaign Worker 替换回归套件。

位于 `tests/test_repo_governance.py` 与 `tests/test_architecture_boundaries.py` 的确定性仓库门禁（参见 [ADR 0007](decisions/0007-agent-harness-and-two-tier-documentation.md) 与 [ADR 0008](decisions/0008-subpackage-topology-and-write-ownership-gates.md)）强制执行以下约束：

- **全仓 Ruff 深规则**（`E/F/B/I/UP/SIM/RUF/S*/PLR*`，`max-statements = 100`）：在 `src/ergora` 与 `tests` 中保持 0 违例，外加单调收紧的 `CLEAN_COMPLEXITY_TARGETS`（`C901`、`PLR0911–0915`）。
- **Pyright 类型检查覆盖**：`PYRIGHT_CLEAN_TARGETS`（`basic` 模式）保持 0 错误，且 `PYRIGHT_STANDARD_TARGETS`（`standard` 模式）单调递增。
- **AST 权威写所有权门禁**（`_AUTHORITATIVE_WRITE_GATES`）：静态约束修改类 Temporal 工作流更新、工作区运行、原生登记/任务/训练 RPC、周期准入/停止见证、外部工单回写、离线备份与服务控制只能由声明的唯一网关模块调用，阻断直接导入、相对导入、别名导入、`getattr`、`importlib.import_module` 与通配符绕过。
- **顶层包环与 SCC 棘轮**：`storage/` 与 `runtime/` 保持无环基础层且对其他 Ergora 包零出边；`interfaces/` 保持纯顶层传输层；历史遗留顶层包环（`ALLOWED_LEGACY_PACKAGE_CYCLE_PAIRS`）与 Tarjan 强连通分量成员（`ALLOWED_LEGACY_SCC_PACKAGES`）只减不增；跨测试 `from test_* import` 保持为 `0`。
- **公共卫生与外部保密规则门禁**：递归扫描普通 UTF-8 文件与嵌套 ZIP 归档中的个人或主机路径，禁止在 `docs/` 下提交超过 1 MiB 的大型 HTML 归档，并支持通过 `ERGORA_CONFIDENTIAL_PATTERNS_FILE` 挂接仓库外的外部正则扫描规则。
- **界面、CLI 与核心依赖极简门禁**：保持核心 `[project].dependencies` 极简（仅 `PyYAML` 与 `jsonschema`），要求非 TTY 与 JSON CLI 输出零 ANSI 转义污染，禁止在 `src/ergora/data/console/` 下提交第三方位图/视频素材或外部 CDN 链接，禁止 `innerHTML`/`outerHTML`/`document.write` 注入面与内联 HTML 事件处理器，并核验 Obsidian 暗色工作室外壳保留全部既有控制台 DOM 契约挂钩。

## 指南、平台与验收范围

- [三模板实战指南](../development/templates.md)：完整组合示例、按实例配置后端、当前正式任务页面以及训练提案流程。
- [当前任务指南索引](../../README.zh-CN.md)与[训练及持续改进指南](../training/overview.md)：统一 CLI/页面入口与原始 ID 恢复。
- [完整 Linux 部署与日常参考指南（随包中文原件）](../../../src/ergora/data/reference/platform/README.zh-CN.md)与[完整训练参考指南（随包中文原件）](../../../src/ergora/data/reference/platform/docs/TRAINING.md)：保留完整的冻结随包分发件，不改变原有命令标识。
- [Windows 指南](../install/windows.md)：区分原生控制平面与静态定义、以及 Linux 上的 task-MCP 与完整执行；WSL2 是一种部署路径，其真实执行验收不能从 Windows CI 推断。
- [完整持续改进旅程](../improvement/workflow.md)：分别采纳三类复盘产出，再在新任务中显式冻结材料。
- [Campaign 操作指南](../improvement/campaigns.md)涵盖只记录模式的 Unix CLI 与原始 Temporal 回读。
- [跨机重建](../install/upgrades.md)与[联合备份](../operations/backup-recovery.md)：区分在新机器上重建项目与在同平台原始路径上恢复历史状态。

正式六阶段开发、可信集成与验证、独立审查及恢复由[工作流契约](../definitions/workflows/contracts.md)与[任务使用指南](../development/tasks.md)定义。画布容量上限并不意味着已有同样数量的 Agent 执行完成；模型质量、真实 GPU 收益、完整外部平台集成与生产级隔离均需要实测验证，不能从静态定义、身份认证、CI 或文档中推断。
