# 维护测试与解读 CI 证据

[English](../../architecture/testing.md) · 简体中文 · [文档目录](../../README.zh-CN.md)

在仓库根目录使用 Python 3.11 或更新版本运行 Ergora `0.2.0` 的检查。日常检查可安装 `.[dev,web,gepa,temporal,task-mcp]` 后执行 `python -m pytest tests`。真实 Temporal 检查需通过 `ERGORA_TEMPORAL_TEST_ADDRESS` 指定隔离服务，或通过 `ERGORA_TEST_TEMPORAL_BIN` 指定固定版本的 Temporal CLI 二进制；未提供服务或可选能力时，原测试的 skip 保持不变。

## GitHub Actions 工作流

各套 GitHub Actions 工作流分别生成验证证据。分支与路径过滤条件见[工作流触发条件](current.md#发布ci-与治理门禁)。

1. **Portability CI**（`.github/workflows/portability.yml`）在 Ubuntu 上构建一个 wheel。各原生测试作业安装该 wheel，验证随包参考运行时身份（`python -m ergora ops reference verify`），并上传回归产物。第一个 Windows 分片还通过 PowerShell 5.1 校验安装与升级。
2. **Quality Gates**（`.github/workflows/quality-gates.yml`）：在 Ubuntu 上运行轻量高速的 lint、复杂度、类型检查、架构边界与仓库治理验证（`ruff`、`pyright`、`tests/test_architecture_boundaries.py` 与 `tests/test_repo_governance.py`）。
3. **Campaign Temporal CI**（`.github/workflows/campaign-temporal.yml`）：在 Linux 上独立运行真实 Temporal 环境下的 Campaign Worker 替换工作流，校验固定 Temporal CLI 归档 SHA-256（`src/ergora/data/reference/platform/downloads/temporal-cli.json`）并执行在线 Temporal Campaign Worker 替换与 History 对账测试。
4. **Docs CI**（`.github/workflows/docs.yml`）以严格模式构建双语 MkDocs 站点。

## 治理与静态架构门禁

无需安装重型可选依赖即可在本地快速运行治理套件：

```bash
python -m pytest tests/test_architecture_boundaries.py tests/test_repo_governance.py -v
```

这组测试强制执行 [ADR 0007](decisions/0007-agent-harness-and-two-tier-documentation.md) 与 [ADR 0008](decisions/0008-subpackage-topology-and-write-ownership-gates.md) 定义的确定性门禁：

- **全仓 Ruff 深度规则**：`ruff check src/ergora tests` 在 `E`、`F`、`B`、`I`、`UP`、`SIM`、`RUF`、精选安全规则（`S*`）与重构检查（`PLR*`，`max-statements = 100`）上必须保持 `0` 违规；`CLEAN_COMPLEXITY_TARGETS` 额外强制执行 `C901` 与 `PLR0911–0915`。
- **Pyright 类型覆盖**：`PYRIGHT_CLEAN_TARGETS`（`basic` 模式）与单调扩展的 `PYRIGHT_STANDARD_TARGETS`（`standard` 模式）均须保持 `0` 错误。
- **AST 权威写入所有权门禁**：`tests/test_architecture_boundaries.py` 中的 `_AUTHORITATIVE_WRITE_GATES` 将所有变更网关（Campaign 工作流更新、工作区运行、原生登记/任务/训练 RPC、周期容量/停止记录、工单回写、离线备份与服务控制）限定在单一声明所有者模块，拒绝直接导入、相对导入、别名、`getattr`、`importlib.import_module` 与通配符绕过。
- `tests/test_architecture_boundaries.py` 检查第一方模块导入图是否无环。在包级别，`tests/test_repo_governance.py` 依据 `ALLOWED_LEGACY_PACKAGE_CYCLE_EDGES` 检查强连通分量内的有向边，依据 `ALLOWED_LEGACY_SCC_PACKAGES` 检查分量成员。`storage/` 与 `runtime/` 对其他 Ergora 包的出向依赖为零，`interfaces/` 负责传输层，跨测试 `from test_* import` 边数保持为 `0`。
- **仓库公开卫生与外部保密门禁**：`test_repository_hygiene_and_external_confidentiality_gate` 递归扫描纯 UTF-8 文件与嵌套 ZIP 归档，阻断宿主机个人绝对路径，禁止在 `docs/` 下提交超过 1 MiB 的 HTML 归档，并支持通过仓库外的 `ERGORA_CONFIDENTIAL_PATTERNS_FILE` 加载外部保密正则规则。
- **Harness 与 CI 一致性校验**：校验 `.agents/manifest.json`、`.mcp.json.example`、`.contextive/definitions.glossary.yml`、`.vale.ini`、`.pre-commit-config.yaml`、`pyproject.toml` 与 `quality-gates.yml` 的 Ruff/Pyright 版本锁定同步性、CLI 解析器与处理器一致性，以及 `scripts/ci/linux-groups.json` 的完整测试登记。

## 已安装 wheel 边界与分组运行器

`portability.yml` 验证安装后的 wheel。要在独立虚拟环境中复现此边界，先安装 `build`，执行 `python -m build --wheel`，再从 `dist/` 安装生成的 wheel 及 `dev,web,gepa,temporal,task-mcp` extras；使用非 editable 安装，且不要将 `src/` 加入 `PYTHONPATH`。随后执行：

```bash
python -m ergora ops reference verify
python scripts/ci/run.py --collect-only --output .ergora/checks/collect-all
python scripts/ci/run.py --group 0 --collect-only --output .ergora/checks/collect-group-0
python scripts/ci/run.py --group 0 --output .ergora/checks/run-group-0
```

每次命令必须使用新的结果目录；运行器会拒绝复用已存在目录，防止把旧日志误认为本次结果。省略 `--group` 或指定 `all` 会选择本平台的完整范围。在 Windows 本地运行完整套件时，使用 `all`。Linux 覆盖 `tests`、冻结参考合同（contracts）、portable、workflow 的 `AdapterTests` 和 runtime；Windows 覆盖 `tests` 与 contracts。运行器仅将观测 plugin 和 Linux 参考导入路径加入 `PYTHONPATH`，应用本身仍从当前解释器安装的 wheel 导入。

Linux 分组使用显式[文件清单](../../../scripts/ci/linux-groups.json)，每个测试文件仅登记一次。新增测试文件时须将其加入一组，移动路径时须同步更新该清单。plugin 会先收集完整范围再筛选所请求的组，拒绝未登记文件、重复分配、缺失路径、无效组号和空选择。整文件执行保留文件内的 fixture 与用例顺序，各组使用独立运行器。对所有组执行 `--collect-only` 后，应核对其 `collected.nodeids` 并集等于全量收集结果且交集为空；仅凭分组数量不足以证明完整覆盖。

`portability.yml` 从同一 JSON 生成 Linux 分组。常规矩阵中每个 Linux 组的时限为 20 分钟，三个 Windows 分片各为 55 分钟。调整分组前应依据实际阶段耗时评估最慢整文件及安装/上传余量，不得通过删除故障或恢复检查掩盖超时。

结果目录保留 `request.json`、完整 `stdout.txt`、`phases.jsonl`、JUnit XML，以及运行器正常结束时的 `result.json`。JSONL 即时记录全量/选中 nodeid、阶段开始、setup/call/teardown 结果、耗时与失败正文、collection 跳过/失败以及 session 终态。子测试的 `report_type` 与父用例不同；其耗时已包含在父阶段内，不应重复累加。正常的 pytest exit 0 才证明该次选择通过；`--collect-only` 仅证明收集与选择本身。

中断可能导致缺少 session 的 `finish`、JUnit 或运行器 `result.json`。最后一个阶段起点仅定位中断时处于在途状态的范围，不能证明死锁。CI 会通过 `always()` 尝试上传已写入的文件，但 job 硬截止或 runner 丢失仍可能阻止上传。缺失原件、取消和未完成结果均须保留其实际范围。请通过 `python -m pytest` 调用观测入口，不要在自定义驱动脚本顶层调用 `pytest.main()`，以免进程 spawn 重新执行驱动。

继续阅读：[架构概览](current.md) · [源码所有权地图](module-map.md) · [组件变更协议](component-change-protocols.md)。
