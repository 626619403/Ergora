# 当前架构与支持范围

[English](../../architecture/current.md) · 简体中文 · [文档索引](../../README.zh-CN.md)

Ergora `0.2.0` 连接项目契约、可组合专家 Agent、受控执行与可核验证据。CLI、TUI 与 Web 控制台调用同一套领域用例。[框架导览](framework-tour.md)展示四条执行路径以及一条从 CLI 到协议的端到端示例。

[源码所有权地图](module-map.md)定位 14 个代码子包中的全部代码所有者。定义继承、控制依赖与具名数据保持为[彼此独立的契约](../definitions/workflows/contracts.md)。新增资源不会扩大[权限边界](../definitions/workflows/permissions.md)。原始证据、预算、未知状态对账与进程清理保留在其执行所有者手中。编辑任何组件前，先阅读[组件变更协议](component-change-protocols.md)及该目录的 `AGENTS.md`。

## 核心运行能力

Ergora `0.2.0` 在核心控制平面之上交付以下能力：

- **离线工作流包**：36 个随包预设、不可变 `DefinitionLibrary` 发布包、精确的 `workflow lock` 与 `workflow sync`（`workflow-requirements.json`）、冻结清单（`composition-manifest.json`）以及已准备的单叶输入包（`composition-input.json`）。
- **只读叶节点执行模式**：`text-only` 内联模式、面向声明 Skill 附件的 Linux `task-mcp`（`task-mcp-scope.json`）、面向工作区只读检查的 Linux Landlock `readonly-tools`，以及面向独立 Antigravity 审查者的冻结 `--original-evidence` 输入。
- **Autopilot 与交互界面**：`ergora workflow autopilot` 运行配置驱动的 DAG，支持滑窗调度、可插拔检查点、有界 HTTP 事件尾部与精确历史专家覆盖，并导出不授权执行的交接包（`execution_authorized: false`）。交互式 TUI（`ergora ui terminal`）与 Obsidian 暗色 Web 控制台（`ergora ui web`）共享同一状态。
- **正式交付与代码审查**：六阶段 Temporal 开发（`ergora run development`）、独立授权的固定检查作业、离线 Git 审查包（`ergora run review prepare`）以及纯标准库 Python 差异块 AST 分支热点分析（`ergora run review hotspots`，`authority_effect: "none"`）。
- **训练、资源、Campaign 与持续改进**：`ergora run training` 管理训练实验与有限控制器，配套本地 GPU 池（`ergora ops gpu-pool`）与只读集群观测（`ergora ops cluster`）。`ergora run campaign` 运行持久 Temporal Campaign，`ergora project memory shared` 读取共享 Markdown 案例，`ergora run evaluation` 离线比较 Skill 套件。

## 发布、CI 与治理门禁

Ergora 以包版本 `0.2.0` 发布。仓库独立管理控制平面 SQLite 架构版本（单一基线版本 `1`）与结构化格式模式。架构演进规则见[状态迁移](state-migrations.md)。

四套 GitHub Actions 工作流核验每次仓库变更：

- **Portability CI**（`.github/workflows/portability.yml`）：在 Linux（`scripts/ci/linux-groups.json`）与 Windows（含 PowerShell 5.1 校验）上构建并安装 wheel，同时运行 `ergora ops reference verify` 核验全部 283 个随包参考文件。
- **Quality Gates**（`.github/workflows/quality-gates.yml`）：运行静态代码检查、复杂度目标、Pyright、架构边界与仓库治理测试。
- **Campaign Temporal CI**（`.github/workflows/campaign-temporal.yml`）：基于经 SHA-256 固定的 Temporal CLI 二进制，运行真实 Temporal Campaign Worker 替换回归测试。
- **Docs CI**（`.github/workflows/docs.yml`）：执行严格双语 MkDocs Material 站点构建（`mkdocs build --strict`），并从 `main` 部署 GitHub Pages。

`tests/test_repo_governance.py` 与 `tests/test_architecture_boundaries.py` 中的确定性测试（见 [ADR 0007](decisions/0007-agent-harness-and-two-tier-documentation.md) 与 [ADR 0008](decisions/0008-subpackage-topology-and-write-ownership-gates.md)）强制执行六类门禁：

- **全仓 Ruff 深规则**：在 `src/ergora` 与 `tests` 上强制执行 `E/F/B/I/UP/SIM/RUF/S*/PLR*`（`max-statements = 100`）零违例，并维护单调收紧的 `CLEAN_COMPLEXITY_TARGETS`（`C901`、`PLR0911–0915`）。
- **Pyright 类型覆盖**：保持 `PYRIGHT_CLEAN_TARGETS`（`basic` 模式）零错误，并单调扩展 `PYRIGHT_STANDARD_TARGETS`（`standard` 模式）。
- **AST 权威写所有权门禁**：`_AUTHORITATIVE_WRITE_GATES` 将修改类 Temporal 更新、工作区运行、原生 RPC 与周期准入/停止见证绑定到声明的唯一网关模块，并将同一单所有者规则应用于外部工单回写、离线备份与服务控制。
- **子包拓扑与环路棘轮**：保持 `storage/` 与 `runtime/` 对其他 Ergora 包零出边，保持 `interfaces/` 为纯传输层。遗留环路边（`ALLOWED_LEGACY_PACKAGE_CYCLE_EDGES`）与 Tarjan SCC 成员（`ALLOWED_LEGACY_SCC_PACKAGES`）只减不增。跨包私有导入与跨测试 `from test_* import` 保持为 `0`。`GATE_SOURCES` 对封闭训练执行模块维护分级 AST 封印。
- **公共卫生、双语一致与保密扫描**：扫描普通 UTF-8 文件与嵌套 ZIP 归档中的宿主机路径，阻断 `docs/` 下超过 1 MiB 的 HTML 归档，校验中英标题一致与同语种链接，并支持通过 `ERGORA_CONFIDENTIAL_PATTERNS_FILE` 挂接外部正则规则。
- **界面、CLI 与极简依赖**：将核心 `[project].dependencies` 锁定为 `PyYAML` 与 `jsonschema`，保持非 TTY 与 JSON CLI 输出零 ANSI 转义。禁止在 `src/ergora/data/console/` 中放入第三方位图或视频素材、外部 CDN、不安全 DOM 注入面与内联 HTML 事件处理器，同时保留 Obsidian 控制台 DOM 挂钩。

## 当前边界与后续规划

以下规划能力尚未在 `0.2.0` 中交付：

- **Autopilot 哈希链提交日志**：Autopilot 控制目录中的跨轮选择权威性与崩溃边界重放仍处于规划阶段。
- **通用编译期组合规格**：无需手写派生工作流的声明式专家子集裁剪仍处于规划阶段。
- **声明式黑盒工具定义**：可移植工作流级工具声明仍处于规划阶段。
- **本地审查包 CAS 去重**：跨审查包的本地内容寻址去重存储仍处于规划阶段。
- **持久多轮外循环契约**：自动衔接 Autopilot 提案、正式执行运行与后续轮次的持久契约仍处于规划阶段。
- **其他图与审批扩展**：通用 Repeat 循环、任意混合阶段图与单任务多原生六阶段实例仍不在当前执行范围内。可执行的受保护人工设计批准通道亦不在当前范围内。

正式六阶段开发、可信检查、独立审查与恢复遵循[工作流契约](../definitions/workflows/contracts.md#专长写者与原工作单元)与[正式任务指南](../development/tasks.md#正式任务的操作顺序与恢复)。画布容量上限不代表已有对应数量的 Agent 运行。模型质量、真实 GPU 收益、外部集成与宿主机隔离均需实测证据，不能从定义、认证、CI 或文档推断。

## 指南与参考

- [Ergora 框架导览](framework-tour.md)：系统架构图、四条执行路径与从 CLI 到协议的端到端示例。
- [三模板实战指南](../development/templates.md)：完整组合示例、按实例配置后端、正式任务页面与训练提案流程。
- [Autopilot 指南](../operations/autopilot.md)与[交互式 TUI 指南](../operations/tui-and-themes.md)：配置化运行、检查点、交接包、TUI 快捷键与主题。
- [任务指南索引](../../README.zh-CN.md)与[训练总览](../training/overview.md)：统一 CLI/页面入口与原始 ID 恢复。
- [审查材料](../review/materials.md)与[Campaign 操作指南](../improvement/campaigns.md)：离线审查包、分支热点与持久 Temporal Campaign。
- [完整 Linux 部署参考（中文原件）](../../../src/ergora/data/reference/platform/README.zh-CN.md)与[完整训练参考（中文原件）](../../../src/ergora/data/reference/platform/docs/TRAINING.md)：保留原始命令标识的冻结随包参考手册。
- [Windows 指南](../install/windows.md)：区分原生 Windows 控制平面与 Linux `task-mcp`、Landlock `readonly-tools` 及完整原生执行。WSL2 执行验收不能从 Windows CI 推断。
- [持续改进工作流](../improvement/workflow.md)：分别采纳三类复盘产物，再在新任务中冻结材料。
- [换机与新项目重建](../install/upgrades.md#换机与新项目重建)与[联合备份](../operations/backup-recovery.md)：区分全新重建与同平台原始路径的历史恢复。
