# 在 Linux 或 WSL2 上安装

[English](../../install/linux.md) · 简体中文 · [文档目录](../../README.zh-CN.md)

Ergora（`0.1.0` 首个开源版本，托管于 `https://github.com/inferiorMouse/Ergora`）为 Linux 和 Windows 提供本地 CLI 与图形控制平面，同时保留 v2.2 的完整六阶段 Linux 参考发行。你可以先独立使用控制平面，再按需接入项目工具、工单、服务与实验环境。PowerShell 安装、Agent 与 WSL2 支持见[Windows 安装指南](windows.md)；已实现能力与实际验收范围见[当前计划](../PLAN.md)；三套 GitHub Actions 工作流（`portability.yml`、`quality-gates.yml` 与独立的 `campaign-temporal.yml`）见[测试与 CI 维护](../architecture/testing.md)。

首次选择模板时，可沿[内置开发模板旅程](../development/templates.md)完成专家组合、逐实例后端选择、页面创建、按原 ID 恢复与训练提案，再回到本指南查阅具体命令。

若已有本地候选，可直接从[审查材料包](../review/materials.md)起步：无需登记项目或登录模型，即可冻结完整 Git 对象、原需求、显式调用方与祖先规则；也可用 `review collect` 通过只读访问绑定明确的 GitHub/GitLab 来源，再离线核验包。自动领域审查与远端发表反馈分别独立实施。

## 在干净环境中安装

基础依赖为 Linux、Git、Python 3.11+ 和 venv / pip。在 Ubuntu 24.04 上可先安装系统基础包：

本指南使用包含当前组合与执行能力的 `main` 分支。在已有克隆中，请先切换到 `main` 或固定所需验收记录的完整提交，再从该源码运行安装器；仅凭相同包版本号（如 `0.1.0`）不能确认源码等价。

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl git python3 python3-venv
git clone --branch main https://github.com/inferiorMouse/Ergora.git
cd Ergora
bash scripts/install.sh
export PATH="$HOME/.local/bin:$PATH"
ergora ui web
```

在本地登录控制台。网页资源与图组件已随 Python 包分发，无需 Node、运行时 CDN 或前端构建。安装脚本将应用装入 `~/.local/share/ergora-app/venv`，并将命令链接至 `~/.local/bin/ergora`。运行数据默认存放在独立的 `~/.local/share/ergora/` 目录；可通过 `ERGORA_HOME` 或全局 `--home` 选项指定持久目录。容器部署应持久化这些目录及业务仓库。详见[控制台登录](../operations/services.md#登录本地控制台)。

若已有 Python 环境，也可安装至自定义虚拟环境：

```bash
python3 -m venv .venv
.venv/bin/pip install '.[web]'
.venv/bin/ergora ui web
```

在已有虚拟环境中切换到同一版本号 `0.1.0` 的新提交，或从预发布旧版 `0.2.0` 切换至 `0.1.0` 时，应先确保依赖已满足，再使用 `--force-reinstall --no-deps` 重新安装主包，以免 pip 因版本号未递增而跳过替换：

```bash
.venv/bin/pip install --force-reinstall --no-deps .
```

### 选择安装 profile

默认 profile 为 `control`。在源码目录中运行 `bash scripts/install.sh --profile development` 或 `--profile research`；Windows 使用 `-Profile`，见[Windows 安装指南](windows.md)。

|Profile|已安装的 SDK|额外准备|
|---|---|---|
|`control`|Web 控制台|所选 Agent CLI 与认证；本地项目可先使用 SQLite 与手动操作|
|`development`|Web、Temporal|完整六阶段需要 Linux/WSL2 参考运行时、服务与 Agent|
|`research`|Web、Temporal、GEPA|评价器、提案器与所选资料/实验服务；按任务需要另装 GPU 工具|

安装后运行 `ergora tools profiles` 查看同源配方（本地 API：`GET /api/installation-profiles`）。该描述仅是安装配方，实际状态需另行通过 `ergora tools check PROJECT` 与任务验收核查。安装 profile 不会启动服务、登录模型或运行训练；SDK 已安装不证明服务连通、工具已认证或结果已验证。

原有的 `--with-gepa` 与 `--with-temporal` 选项继续可用，并以集合形式追加到所选 profile（如 `bash scripts/install.sh --profile development --with-gepa`）。在同一目录重跑安装器可升级或补充依赖；改回较小 profile 不会自动卸载已有 SDK。若某源码特性尚未发布，先切换到维护者提供的功能分支。

### 准备离线依赖

在联网环境中为目标操作系统、Python 版本和架构准备好全部构建与运行 wheel，再在匹配环境中离线安装。以下命令在源码根目录执行，缓存目录可按需调整：

```bash
mkdir -p "$HOME/.local/share/ergora-tools/wheels"
python3 -m pip wheel --wheel-dir "$HOME/.local/share/ergora-tools/wheels" \
  '.[web,temporal,gepa]' setuptools wheel
PIP_NO_INDEX=1 PIP_FIND_LINKS="$HOME/.local/share/ergora-tools/wheels" \
  bash scripts/install.sh --profile research
```

安装器继续通过 pip 读取本地源码与缓存。若缺少兼容 wheel 或构建依赖，pip 会显式报错，补齐缓存后重试即可。离线缓存不包含外部 Agent、参考服务二进制、系统包或模型，须按各自指南另行准备。Windows 同样使用 pip 的 `PIP_NO_INDEX`/`PIP_FIND_LINKS` 环境变量及对应的 Windows wheel。

## 准备正式参考运行时

控制平面安装器不会部署完整原生执行栈。当前执行需要单独部署的安装目录，其本地/上游源码须匹配当前包的校验合同，并已安装所需 Python/SDK/工具依赖且初始化配置与状态。项目登记、受信任容器接受度以及实际服务/后端可用性均属于独立前置条件。

当前受支持的源码准备命令为：

```bash
ergora ops reference prepare-training --directory "$HOME/ergora-native/current-source" \
  --protocol training-executor-admission-v3
```

该命令物化一份新的当前训练原生源码树与描述符，校验其完整源码身份，并明确报告 `dependencies_installed: false`、`runtime_started: false` 与 `execution_authorized: false`。它不会建立完整原生环境、初始化所有配置/服务，也不安装全部引导前置依赖。Ergora CLI 未提供通用的当前原生自动部署命令，仅完成源码准备并不构成可运行安装。缺失或不匹配的前置条件会在实际准入检查中显式失败，不会回退到旧源码。

请在完成所选当前安装部署后再执行[配置正式参考执行](../agents/configuration.md#配置正式参考执行)。[项目登记](../projects/registration.md)、[显式服务管理](../operations/services.md)与任务准入各自校验自身真实前置条件。控制平面安装成功或资源核验通过均不认证运行环境、账号认证、模型执行或进程停止。

继续阅读：[配置与认证 Agent](../agents/configuration.md) · [登记项目](../projects/registration.md)。
