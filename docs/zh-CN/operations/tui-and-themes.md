# 交互式 TUI、控制台快捷键与主题

[English](../../operations/tui-and-themes.md) · 简体中文 · [文档目录](../../README.zh-CN.md)

Ergora 提供全屏终端界面（`ergora ui terminal`）、可自定义快捷键（`ergora ui keymap`）、单色极简主题与角色动画（`ergora ui theme` 与 `ergora ui pet`）以及 Obsidian 暗色 Web 控制台（`ergora ui web`）。所有界面资源均在本地离线运行。

## 1. 安装可选 TUI 扩展

核心 CLI 仅依赖 `PyYAML` 与 `jsonschema`。如需行编辑补全、快捷键交互以及本地 GIF 动画转换，请安装可选扩展 `tui`：

```bash
pip install '.[tui]'
```

随时检查可选依赖的就绪状态：

```bash
ergora doctor --json
```

若未安装 `prompt_toolkit`，`ergora ui terminal` 会平滑降级为标准行输入而不会报错。

## 2. 启动与使用终端界面

![Ergora 内联 TUI 会话示范](../../assets/demos/tui-inline-session.svg)

启动界面后在底部输入。Enter 提交，Esc+Enter 换行，Page Up 和 Page Down 滚动会话。可以先用 `/status`、`/backend` 或 `/help`。

```bash
ergora ui terminal
```

你也可以在启动时绑定项目、指定模式、发送首条指令或恢复历史会话：

```bash
ergora ui terminal --project demo-opt --mode guided
ergora ui terminal -p "/status"
ergora ui terminal -c
ergora ui terminal -r SESSION_ID
```

常用启动参数：

| 参数 | 用途 |
|---|---|
| `--project PROJECT` | 将当前会话绑定到指定已注册项目 |
| `-p, --prompt PROMPT` | 启动时执行一条初始提示词或斜杠命令 |
| `-c, --continue` | 继续当前项目的最近一次记录会话 |
| `-r, --resume SESSION` | 关联并恢复指定的历史会话 ID |
| `--mode {plan,guided,goal_lock}` | 设置初始执行模式 |
| `--model MODEL` | 指定当前会话偏好的模型标签 |
| `--goal GOAL` | 启动时起草本地目标锁定契约（加 `--yes` 立即批准） |
| `--animation-mode {default,fun,minimal,off}` | 选择启动动画触发模式 |
| `--banner` | 在非交互 CI 输出中打印无 ANSI 转义的单次横幅 |
| `--allow-shell` | 允许在无 shell 展开前提下直接执行 `!command` 本地命令 |

### 输入前缀

TUI 输入框支持 5 种快捷前缀：

| 前缀 | 行为 | 示例 |
|---|---|---|
| `/` | 执行斜杠命令 | `/status`、`/plan`、`/keymap` |
| `@` | 将工作区文件或路径引用固定到会话上下文 | `@train.py` |
| `#` | 固定持久化约束条件，在 `/compact` 压缩后仍保留 | `#keep baseline unchanged` |
| `!` | 在传入 `--allow-shell` 时直接执行本地命令（关闭 `stdin` 且限制输出长度） | `!git status -sb` |
| `?` | 显示快捷键速查表 | `?` |

### 核心斜杠命令

斜杠命令支持唯一前缀。例如，`/stat` 对应 `/status`。按 Enter 执行，按 Tab 补全。`/st` 等有歧义的前缀会显示匹配的命令。

| 命令 | 用途 |
|---|---|
| `/status`、`/doctor`、`/config` | 查看项目状态、可选扩展、主题与当前配置 |
| `/autopilot` | 与持久化的 Autopilot 模板监管者对话（`profiles`、`use profile`、`start`、`status`、`pause`、`auto`、`approve`、`revise`、`stop`） |
| `/plan`、`/permissions`、`/backend`、`/model` | 切换只读规划模式、核查权限边界、按 `preview_sha256` 预览或应用角色后端与模型，或查看绑定与设置会话模型 |
| `/goal`、`/approve`、`/stop` | 起草、确认、暂停、恢复或停止持久化至 Autopilot 监管者会话的目标锁定契约 |
| `/dag`、`/agents`、`/review`、`/evidence`、`/diff` | 查看任务图、Agent 运行、审查队列、证据与工作区差异 |
| `/context`、`/compact`、`/rewind`、`/clear` | 查看固定上下文、压缩历史、回溯检查点或清空对话记录 |
| `/theme`、`/pet`、`/keymap`、`/console`、`/help`、`/exit` | 管理主题、本地宠物包、快捷键、Web 控制台地址、帮助与退出 |

### 持久化目标锁定边界

`/goal` 与 `--goal` 会将当前目标锁定契约与修订摘要持久化到 `$ERGORA_HOME/autopilot/sessions/` 下的 Autopilot 监管者会话中；使用 `ergora ui terminal --resume SESSION_ID` 重启终端时会自动重载锁定状态与 `/exit` 防误退护栏。配合 `/autopilot`（或 `ergora workflow autopilot`）可在只读叶准入边界内驱动配置化工作流；`/goal` 不会静默放宽只读权限，也不会授权真实 GPU 训练。详见[配置化 Autopilot 与模板监管者](autopilot.md)。

## 3. 自定义快捷键

Ergora 内置 15 条与现代终端及编辑器一致的默认快捷键，自定义配置保存在 `$ERGORA_HOME/keybindings.json`。

查看当前生效的快捷键：

```bash
ergora ui keymap
ergora ui keymap --json
```

覆盖单条快捷键或恢复默认配置：

```bash
ergora ui keymap --set command.palette=Ctrl+Shift+P
ergora ui keymap --reset
```

TUI 与 Web 控制台核心默认快捷键：

| 动作 | 默认按键 | 作用域 |
|---|---|---|
| 循环切换执行模式（`Plan -> Guided -> Goal Lock`） | `Shift+Tab` | 全局 |
| 在运行期间将后续指令排入队列 | `Tab` | 输入框 |
| 打开模糊搜索命令面板 | `Ctrl+P` / `Ctrl+K` | 全局 |
| 中断当前轮次或关闭浮层 | `Esc` | 全局 |
| 打开检查点回溯菜单 | `Esc Esc` | 全局 |
| 展开完整记录或清空视口 | `Ctrl+O` / `Ctrl+L` | 全局 |
| 反向搜索历史指令或调起 `$EDITOR` 编辑 | `Ctrl+R` / `Ctrl+G` | 输入框 |
| 切换工作区视图（任务、Agent、审查、证据） | `Ctrl+1` .. `Ctrl+4` | 工作区 |
| 打开快捷键速查表 | `?` | 输入框 |

当 `$ERGORA_HOME/keybindings.json` 内容损坏时，Ergora 会显式报错而不会静默忽略。运行 `ergora ui keymap --reset` 即可恢复干净的默认配置。

## 4. Obsidian 暗色主题与角色动画

Ergora 默认采用克制的 **Obsidian 暗色** 单色板（`#0D0F12` 画布、`#13161B` 表面、`#F8FAFC` 纯白高亮），搭配黑白单色 **Convergent Prism** 几何标识。

查看主题色板与内置动画：

```bash
ergora ui theme show
ergora ui theme animations
ergora ui theme banner --scene startup --mode default
```

内置 26 套动画覆盖 6 个场景，并遵循双层加权策略：

- **90% 默认几何层**：全场景共 15 套极简黑白单色几何棱镜动画（其中 `startup` 场景 6 套，启动总时长控制在 `<= 450 ms`）。
- **10% 趣味彩蛋层**：全场景共 11 套原创纯文本动画（其中 `startup` 场景 4 套；可通过 `--animation-mode minimal` 仅保留几何层、`--animation-mode fun` 提高彩蛋概率，或 `--animation-mode off` 完全关闭）。

### 仅限本地的自定义 GIF 与宠物导入器

你可以将本地 GIF 动画或 `awesome-codex-pet` 目录（含 `pet.json` 与 spritesheet）导入 `$ERGORA_HOME/animations/`，无需向 Ergora 仓库提交任何二进制媒体文件。

浏览 23 只精选宠物目录（`awesome-codex-pet` 标识）：

```bash
ergora ui pet catalog
```

通过精选目录标识或本地 `pet.json` 目录安装宠物包，或将本地 GIF 转为动画包：

```bash
ergora ui pet install codex-orb--legeling
ergora ui pet install /path/to/pet-dir --from-dir --slug my-pet
ergora ui theme import-gif /path/to/loop.gif --id custom-loop --scene idle
ergora ui pet list
ergora ui pet preview --id pet-codex-orb--legeling-startup
```

自定义动画的安全与开源协议边界：

1. **Apache-2.0 合规隔离**：导入的动画包严格保留在你的本地 `$ERGORA_HOME` 中，切勿将第三方 `CC BY-NC` 素材或位图媒体提交到 Ergora 仓库。
2. **下载与图像防护**：远程目录安装仅允许直连 `raw.githubusercontent.com` 的 HTTPS 请求、禁止重定向并强制校验公网 DNS IP。图像解码将单帧限制在 `4,000,000` 像素与单边 `4096 px` 以内。
3. **终端转义安全**：自定义动画会拦截不安全的 OSC、C0 与 C1 控制序列，仅放行安全的 SGR 颜色码。

## 5. Obsidian Web 控制台交互

启动本地 Web 控制台（需要 `web` 扩展，`scripts/install.sh` 默认已安装）：

```bash
ergora ui web
```

也可以使用别名 `ergora ui web --port 8977`。控制台仅监听本机回环地址（`127.0.0.1`），零外部 CDN 依赖，并默认启用 Obsidian 暗色主题。

Web 控制台快捷交互：

- 按 `Ctrl+K` / `Cmd+K` 打开命令面板。
- 按 `Alt+G` 打开 Goal Mode 抽屉，按 `Alt+T` 切换 Obsidian 暗色与亮色主题，按 `Alt+R` 刷新工作空间状态。
- 通过右上角状态按钮查看只读 Goal Mode 状态，通过左下角侧边栏字符挂件切换或暂停单色微动画。

回环地址鉴权与服务生命周期规则请参阅 [使用本地控制台](console.md) 与 [诊断与管理服务](services.md)。
