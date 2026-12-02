# 在 Windows 上安装与使用 Ergora

[English](../../install/windows.md) · 简体中文 · [文档目录](../../README.zh-CN.md)

Ergora `0.1.0` 提供原生 Windows CLI 与本地图形控制台，与 Linux 共享同一套项目、角色、模板和评价代码。建议使用已更新的 Windows 11 x64、Python 3.11+ 和 Git for Windows；Windows 10 也可按以下步骤安装，实际兼容性取决于所选 Agent 与设备策略。GitHub Actions CI（`portability.yml`）在 Windows runner 上运行应用与 PowerShell 5.1 安装器检查，并与 Linux 上的 `quality-gates.yml` 及独立 `campaign-temporal.yml` 并行；CI 通过不代表已完成每种配置的模型或 GPU 质量验收。

## 选择运行环境

|能力|原生 Windows|WSL2 / Linux|
|---|---|---|
|CLI、Web 控制台、项目登记与分层工具选择|支持|支持|
|复制三个模板、角色合同、工作单元 DAG 与输入编译|支持|支持|
|独立 Agent / 嵌套 Workflow 定义、完整资源修订、预览 / manifest / 组合图|支持静态编辑、校验与分享；可导出完整包|支持；运行时准入仍独立核验|
|固定任务 MCP、带 Skill 附件的组合单叶与正式 v6 执行|使用 WSL2/Linux；原生环境创建 scope 会显式拒绝|任务 MCP 需在同一解释器安装可选 SDK；完整执行另需参考运行时与可信容器|
|离线交接包核验|基础 CLI 支持，无需在线服务或 SDK|支持|
|收集闭合原运行的证据索引、预算与交接包|在 WSL2/Linux 中使用 Ergora 入口|需要已登记完整参考运行时、Temporal 与原始材料|
|独立 Codex / Claude Code 角色调用|原生 `.exe`，由各工具负责认证|Linux CLI|
|自定义 Agent、评价器与 GEPA 提案器|原生程序或显式解释器；使用 argv 与 UTF-8 stdin|Linux 程序|
|SQLite 记忆、Skill 版本、评价、采用与回退|支持|支持|
|ReMe HTTP、GEPA、有界来源观察、Temporal SDK / Worker|可选集成；远端服务另行配置|可选集成|
|mini-swe-agent Bash 驱动、ForgeKernel 原生 campaign|使用 WSL2|支持 Linux 驱动；设备与模型另行准备|
|正式六阶段执行桥接、Supervisor、MLflow / Symphony / A2A 参考部署|使用 WSL2 内的 Linux 环境|完整参考执行器另需显式启用的可信 Linux 容器|

原生安装不会部署完整参考服务。查看或设计模板以及运行单个角色均不产生正式任务验收。请直接从本仓库安装 Windows 控制平面，并在 WSL2 中运行仅限 Linux 的正式执行路径。

“Agent 与组合库”中的结构继承、串并行依赖、具名端口与逐叶默认后端均属于跨平台静态数据，导入或冻结不会启动 Agent。普通 `agent run` 的原生后端调用不同于组合单叶的 `task-mcp` 模式：后者在 Linux 上通过不跟随符号链接的文件描述符读取固定 scope，在 Windows 上安装 MCP SDK 或完成模型认证不能解除该平台限制。完整祖先 Skill 读取与页面 v6 创建步骤见[内置开发模板旅程](../development/templates.md)，其中 Linux 步骤请在 WSL2 内执行。Windows CI 仅覆盖显式选中的安装与应用检查，不代表 WSL2、双后端或 GPU 执行结果。

## 安装控制平面

若已安装 Python 3.11+ 和 Git，在普通 PowerShell 会话中运行以下命令。本文所述能力随 `main` 分支发布，以下克隆与空环境 ZIP 步骤均选用该分支；已有克隆也请先切至 `main` 或固定验收记录要求的完整提交后再运行安装器。仅凭相同包版本号不能推断源码一致。

```powershell
New-Item -ItemType Directory -Force "$HOME\source" | Out-Null
git clone --branch main https://github.com/inferiorMouse/Ergora.git "$HOME\source\Ergora"
Set-Location "$HOME\source\Ergora"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\install.ps1 -AddToPath
& "$env:LOCALAPPDATA\Ergora\bin\ergora.exe" --version
& "$env:LOCALAPPDATA\Ergora\bin\ergora.exe" serve
```

登录本地控制台。控制台资源已随包提供，无需 Node 或前端构建。`-AddToPath` 将命令目录加入当前用户 PATH，新终端可直接使用 `ergora`，已有终端可使用上方绝对路径。此命令中的 ExecutionPolicy 仅作用于该 PowerShell 进程；组织策略仍可能要求签名脚本或管理员部署。详见[控制台登录](../operations/services.md#登录本地控制台)。

在空环境中，先下载[同一分支的源码 ZIP](https://github.com/inferiorMouse/Ergora/archive/refs/heads/main.zip)，解压到持久用户目录，并在包含 `pyproject.toml` 的目录打开 PowerShell：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\install.ps1 -InstallPrerequisites -AddToPath
```

该选项会调用现有 `winget` 为当前用户安装缺失的 Python 3.12 与 Git 并接受相应包协议，无需修改系统 PATH。若无 winget，请按 [App Installer / winget 官方说明](https://learn.microsoft.com/en-us/windows/package-manager/winget/)安装，或手动安装 [Python](https://www.python.org/downloads/windows/) 与 [Git](https://git-scm.com/downloads/win) 后新开终端再运行安装器。仅当软件源和设备策略允许用户级安装时才无需管理员权限。

可选参数：

```powershell
.\scripts\install.ps1 -Profile research -AddToPath
# 旧开关仍可向所选 profile 追加 SDK。
.\scripts\install.ps1 -WithGepa -WithTemporal -AddToPath
# 选择已有解释器与独立安装目录。
.\scripts\install.ps1 -Python 'C:\Path\To\python.exe' -InstallRoot "$HOME\Apps\Ergora" -BinDir "$HOME\bin"
```

`-Profile` 是 `-InstallationProfile` 的别名，可选 `control`（默认）、`development` 与 `research`。两个平台共用同一套[安装 profile](linux.md#选择安装-profile)，仅安装 SDK，完整六阶段仍在 Linux/WSL2 运行。重跑安装器会保留独立数据目录；切回较小 profile 不会卸载已有 SDK。安装后可用 `ergora tools profiles` 查看配方，认证、连接与任务前置条件须另行核验。

默认目录：

|内容|路径|
|---|---|
|应用虚拟环境|`%LOCALAPPDATA%\Ergora\app\venv`|
|原生命令与安装归属记录|`%LOCALAPPDATA%\Ergora\bin\ergora.exe`、`ergora-install.json`|
|项目配置、SQLite、记忆、候选与运行归档|`%LOCALAPPDATA%\Ergora\data`|

`ERGORA_INSTALL_ROOT`、`ERGORA_BIN_DIR` 与 `ERGORA_PYTHON` 可替代对应安装参数。运行数据独立于安装路径，可在启动前设置 `$env:ERGORA_HOME = "$HOME\ErgoraData"`，或使用 `ergora --home PATH ...`。安装器不启动后台服务、不登录 Agent、不调用模型，也不运行训练。

开发者也可自行使用 `py -3 -m venv .venv`，随后执行 `.\.venv\Scripts\python.exe -m pip install '.[dev,web,gepa,temporal]'` 和 `.\.venv\Scripts\ergora.exe ui web`，无需激活脚本。在自定义虚拟环境中于同版本 `0.1.0` 的提交间重装，或从预发布旧版 `0.2.0` 切换至 `0.1.0` 时，执行 `.\.venv\Scripts\python.exe -m pip install --force-reinstall --no-deps .` 以确保替换主包。

## 安装与认证 Agent

Codex 是默认的实现与审查后端。按 [OpenAI 官方 CLI 安装说明](https://learn.chatgpt.com/docs/codex/cli)安装 Windows 原生 CLI，在首次交互 `codex` 会话中完成账号或 API 认证。版本、权限与设备要求见 [Windows sandbox 官方文档](https://learn.chatgpt.com/docs/windows/windows-sandbox)。请保留 Codex 原生 sandbox，Linux 的 `current-container` 选项不可用于 Windows。

Claude Code 为可选角色实现，按[官方 Windows 安装与 Git Bash 要求](https://code.claude.com/docs/en/setup)安装并完成其自身认证。Ergora 不代理账号登录，也不把密钥写入项目 JSON 或仓库。

在将要启动 Ergora 的同一终端中检查：

```powershell
Get-Command codex.exe
codex.exe --version
# 选择 Claude Code 时：
Get-Command claude.exe
claude.exe --version
```

Ergora 优先匹配 `.exe`，并显式拒绝 Agent、评价器与提案器的 `.cmd`/`.bat` 入口，防止 Windows 隐式 shell 改写参数。若 npm 命令仅提供批处理 shim，请改用该工具的原生安装器。自定义脚本通过显式解释器启动，例如 `{"tool":"command","argv":["C:\\Python312\\python.exe","C:\\Agents\\review.py"]}`，相对脚本参数相对业务项目工作目录解析。完整结构化协议见[Agent 后端指南](../agents/backends.md)与[改进工作流](../improvement/workflow.md)。

命令输入、归档与应用自管文本文件均使用 UTF-8。CLI 对绑定 JSON、评价 manifest、prompt、记忆正文和 Skill frontmatter 接受 UTF-8 BOM，可用 PowerShell 5.1 的 `Set-Content -Encoding UTF8` 生成；但供原合同编译器消费的外部 JSON 请使用无 BOM UTF-8，以保持与冻结参考实现的兼容。

## 创建首个项目

先创建自己的 Git 仓库；工单归属该项目，无需集中管理仓库：

```powershell
git init "$HOME\source\my-project"
ergora project add my-project --repo "$HOME\source\my-project"
ergora workflow templates copy repository-governance "$HOME\source\my-project\workflow-governance"
ergora tools check my-project
ergora ui web
```

在 Web 控制台按角色选择工具、保存带来源记忆、导入 Skill 或编辑模板工作单元，页面与 CLI 共用状态。绑定修改中的修订号以 `ergora project show my-project` 返回的实际值为准：

```powershell
'{"tool":"codex"}' | Set-Content -Encoding UTF8 reviewer.json
'Review the repository and summarize risks.' | Set-Content -Encoding UTF8 review-request.md
ergora project show my-project
ergora project bind my-project reviewer --binding reviewer.json --revision 1
ergora run agent run my-project reviewer --prompt review-request.md --timeout 300
ergora run agent runs my-project
```

`agent run` 会调用已认证模型并可能产生费用；初次排查仅使用配置页面与 `doctor` 即可。成功调用只证明进程与所需输出结构通过，不构成正式工作流的候选验收。页面操作见[本地控制台使用指南](../operations/console.md)，训练边界见[训练概览](../training/overview.md)。

Windows 上命令与资料抓取使用 Job Object 管理生命周期：超时、取消或控制器关闭会终止其本地子进程，但不会限制该用户的文件/网络访问，也不为每个 Agent 提供安全沙箱；远端 API 请求与外部算力取消仍由对应服务负责。请以普通用户身份运行可信项目；前台 CLI 任务用 Ctrl+C 取消，资料观察也可在页面请求取消并核对终态。

本地 `training submission` / `training cancellation` 可在原生 Windows 读取已保存操作记录且无需 Temporal SDK。`training baseline-preview` 可预览完整基线，实际 `init-baseline` 使用原 fcntl 锁且需 Linux/WSL2（两者均不需 SDK 或服务，见[实验准备](../training/prepare-experiments.md)）。`training runner-preview` / `register-runner` 沿用原登记器且需 Linux/WSL2 与 `ergora[temporal]`（无需服务）；`training experiment-preview` / `prepare` / `resume-prepare` 同样需 Linux/WSL2 与 `ergora[temporal]`；`training preparation` 虽不需 SDK 但当前入口仍限定 Linux/WSL2。实际 `training start` / `resume-start` / `cancel` / `resume-cancel` 以及 `stop-status` 的原执行器观察均在 Linux/WSL2 运行，不由 Windows Job Object 管理远端或训练作业，步骤与结果语义见[训练执行与恢复](../training/execution.md)。

## 离线接收与核验交接包

将发送方导出的 ZIP 与通过独立渠道取得的预期 SHA 保存至本机，在 PowerShell 中运行：

```powershell
ergora run handoff verify .\task-handoff.zip --sha256 EXPECTED_PACKET_SHA256
```

基础安装即可离线核包，无需启动控制台、Temporal 或模型，也不解压或执行材料。`verified` 仅证明包字节符合声明的合同/回执/材料关系，不认证来源也不推断执行成功，原取消结果保持不变；包自带摘要不证明来源，候选代码与原历史须另行核查。格式、限额与 Linux 侧收集见[收集与离线核对交接包](../development/evidence-and-export.md#收集与离线核对交接包)。

## 在 WSL2 中运行完整工作流

通过 `ergora ops services status/start/stop/logs/shutdown` 进行的本地 Supervisor 管理仅运行于 Linux/WSL2；原生 Windows 会显式返回 WSL2 指引。安装控制平面或 Temporal SDK 不会自动启动这些服务，见[显式服务管理](../operations/services.md)。

需要完整参考执行器或 Linux 工具时，按 [Microsoft WSL 安装指南](https://learn.microsoft.com/en-us/windows/wsl/install)在 Windows 宿主机启用 WSL2（通常需管理员启用系统组件并重启；无权限时请管理员预置 WSL2 或使用现有 Linux 主机）。

在 WSL2 的 Linux 主目录中重新克隆仓库，并按[Linux 干净环境安装](linux.md#在干净环境中安装)完成安装。完整参考发行仍要求其受支持的可信 Linux 容器；仅进入 WSL2 既不满足容器准入，也不会自动启用执行。部署、Docker 与执行准入步骤见两本随包参考手册。

请在 Windows 与 WSL2 中分别安装解释器、Agent 与依赖，并分别登记各平台的业务仓库路径。切勿互拷虚拟环境，或在活跃写入期间共享同一 SQLite 状态目录。跨系统迁移前先停止写入并保留备份，再重新核对绝对路径与工具绑定。Skill 的可执行位与换行可能改变摘要，须在新系统重新导入与评价，不可直接复用旧机证据。GPU 训练仍取决于宿主机驱动、WSL GPU 支持与所选工具要求。

## 升级、备份与卸载

先停止控制台与在途任务，切换到目标已发布源码提交，再用相同目录参数重跑同一安装命令。安装器会校验已有入口的归属、解释器路径与 SHA，拒绝覆盖其他应用或被手工修改的入口；遇冲突时请保留冲突文件并选择新的 `-BinDir`。同一源码可重复安装，项目状态保存在独立数据目录中。

停止写入后备份完整 `ERGORA_HOME`（默认 data 目录）、业务 Git 仓库与外部工具配置。换机后重新安装应用并核对每个项目路径与登录状态。恢复与删除语义见[服务远程访问、恢复与维护](../operations/services.md)。

在新路径登记新项目、导入精确模板并选择角色后端属于[换机与新项目重建](upgrades.md#换机与新项目重建)。续接历史任务要求同平台、原绝对数据目录与匹配状态；控制平面备份不包含外部执行 CONFIG/STATE、Temporal、业务 Git 或认证信息。当前数据库 schema 为 6，由应用正式打开时按序迁移；包版本号 `0.1.0`（与预发布旧版 `0.2.0` 构建一样）不区分源码或数据版本。回退前先留存升级后的状态，再恢复匹配的旧应用与旧备份，切勿手动降低 `user_version` 或只切 Git 代码。完整 Linux/WSL2 栈请按[联合备份与恢复](../operations/backup-recovery.md)处理；Windows 应用 CI 通过不证明活动工作流恢复。

控制平面无需管理员权限即可执行完整离线备份。先停止控制台、Worker 与其他工作，并对账外部作业：

```powershell
ergora ops state info
ergora ops state backup "$HOME\Ergora-backups\snapshot-001" --offline
ergora ops state verify-backup "$HOME\Ergora-backups\snapshot-001"
```

恢复前先按 `state info` 显示的路径将当前目录移至另一持久位置留存，再运行 `ergora ops state restore "$HOME\Ergora-backups\snapshot-001" --offline`（自定义目录使用 `ergora --home ORIGINAL_HOME ops state restore ...`）。目标目录必须尚不存在，且须匹配清单中记录的原 Windows 主目录；工具不会改写绝对路径或跨 Windows/WSL2 转换 Skill 身份。完整文件清单、数据库版本与恢复边界见[数据库迁移与离线备份](../architecture/state-migrations.md)。

卸载时先停止前台进程，删除应用目录以及属于该安装的 `ergora.exe` 和 `ergora-install.json`，并从用户 PATH 中移除对应 bin 目录。数据目录属于独立资产，须显式决定是否保留其历史，切勿把整个 `%LOCALAPPDATA%\Ergora` 当作仅含可重建程序文件的目录直接删除。

继续阅读：[配置与认证 Agent](../agents/configuration.md) · [登记项目](../projects/registration.md)。
