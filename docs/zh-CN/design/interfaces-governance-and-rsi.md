# 代码组织、自动治理与递归自我改进

[English](../../design/interfaces-governance-and-rsi.md) · 简体中文 · [文档索引](../../README.zh-CN.md) · [设计哲学与第一性原理](overview.md)

再优雅的架构，如果代码目录无法让正确边界一目了然、又缺少自动化门禁拦住随手抄近道，几个版本后就会退化成泥球；而一个多 Agent 工程框架，只有能从自身真实运行遥测中持续学习进化、同时又不牺牲严谨性，才能发挥出全部威力。

作为最后一章，本章讲清楚 Ergora 为什么把代码拆成 14 个严格分层的子包、传输界面如何保持极薄、CI 如何把架构纪律变成可执行测试，以及双环递归自我改进（RSI）观察者如何安全地让同类任务越跑越好。

## 为什么代码库划分为 14 个严格子包

`src/ergora/` 下的每一个包都沿着清晰的单向依赖梯度承担唯一职责：

```mermaid
flowchart TB
  Transport["传输与交互层（最顶层）\ninterfaces/（CLI · TUI · HTTP · 零 CDN Web 控制台）\n零业务逻辑 · 共享应用 DTO"]
  Domains["领域与生命周期属主层\ndevelopment/ · training/ · campaigns/ · improvement/ · issues/ · operations/ · native/\n正式交付 · 训练周期 · 持久活动 · 记忆/Skill · 工单 · 备份"]
  Orchestration["Agent 与图编排层\nagents/ · autopilot/\n后端适配器 · 统一 task-mcp · 黑盒工具插件 · 滑窗 DAG 与 Owner Receipts"]
  Specs["配置与不可变定义层\nconfiguration/ · definitions/\n绑定 · 路由 · 严格 JSON/YAML 校验 · 多版本 Skill/Agent/Workflow · CompositionSpec"]
  Base["底层原语（最底层 · 对其他包零出边）\nstorage/（原子文件 · SQLite · SHA-256 · URL · 加固 Git）\nruntime/（单调时钟 · 进程/GPU 池 · Subreaper · Landlock）"]

  Transport --> Domains
  Transport --> Orchestration
  Domains --> Orchestration
  Orchestration --> Specs
  Specs --> Base
```

为什么采用这 14 个清晰子包，而不是几个模糊的 `core/` 和 `utils/`？

- **纯传输的 `interfaces/`**：CLI、交互式 TUI、HTTP API 与本地 Obsidian Web 控制台全部调用同一套应用用例入口，且严禁任何领域模块反向导入 `ergora.interfaces`。把传输层做薄后，在 `autopilot/engine.py` 加一条安全校验，CLI、TUI 与 Web 控制台会同时受保护。
- **零 CDN、确定性的交互体验**：Web 控制台（`src/ergora/data/console/`）严禁外部 CDN、内联 HTML 事件处理器与不安全 DOM 注入；CLI 全族统一支持 `--format json` 与 Claim-Check `--compact`（把冗长内联正文裁剪为 `{path/name, sha256, bytes}` 或 `{last_run_id, output_sha256}` 句柄，默认 JSON 保持向后兼容），完整输出 16 位 `decision_id` 方便直接复制签核，并提供有界 `status` 摘要而不在每次轮询时全量重放回执。
- **显式单一写所有权网关**：绝不允许五个模块同时直接修改 Temporal 工作流、GPU 租约或外部工单；每一类写边界都只归属唯一权威网关，由 `tests/test_architecture_boundaries.py` 中的 `_AUTHORITATIVE_WRITE_GATES` 静态锁死（同时拦截直接导入、相对导入、别名、`getattr`、`importlib.import_module` 与通配符 `*` 绕过）。
- **两层信息架构（[ADR 0007](../architecture/decisions/0007-agent-harness-and-two-tier-documentation.md)）**：面向人类 30 秒决策的活跃文档保持高信噪比与紧凑上限（`AGENTS.md` <= 150 行、活跃计划 <= 16 KB、交接摘要 <= 6 KB），而原始 SHA、耗时与逐字日志统一沉淀在可链接的机器审计产物目录中。
- **两级极简依赖纪律**：核心 `[project].dependencies` 牢牢锁在 `PyYAML` 与 `jsonschema` 两项。可选能力（`fastapi`、`temporalio`、`mcp`、`rich`）未安装时干净降级并在被请求时显式报错。

## 把架构规范写成可执行治理门禁

光靠文档提醒拦不住架构腐化。Ergora 把关键设计不变量全部写进每次提交都会执行的确定性治理测试（见 [ADR 0007](../architecture/decisions/0007-agent-harness-and-two-tier-documentation.md) 与 [ADR 0008](../architecture/decisions/0008-subpackage-topology-and-write-ownership-gates.md)）：

| 治理门禁 | 强制检查内容 | 为什么至关重要 |
|---|---|---|
| **静态拓扑与环路棘轮** | `storage/` 与 `runtime/` 零出边；`interfaces/` 仅在顶层；零跨包 `_private` 导入；Tarjan SCC 与包级环边单调收紧；封存 `GATE_SOURCES` 维持 `-P -S` 纯标准库隔离。 | 让无意引入的耦合在几秒内立刻红灯，而不是几个月后才发现拆不动。 |
| **AST 写所有权门禁** | 静态扫描确认修改类 Temporal 更新、工作区运行、工单回写与备份/服务控制只经过声明的唯一网关模块。 | 无论人类开发者还是 AI Agent 协作，状态跃迁永远保持单真源。 |
| **复杂度与类型棘轮** | 深度 Ruff 规则（`max-statements = 100`、`C901`、`PLR0911–0915`）叠加单调扩大的 Pyright `basic`/`standard` 类型目标。 | 让模块保持深接口与高可读性，杜绝巨型面条函数回潮。 |
| **双语文档与公开卫生门禁** | 英文与简体中文页 1 对 1 镜像、各级标题数一致、零死链、严格 `mkdocs build --strict`、Vale 术语校验，以及覆盖 Git 追踪文件与嵌套 ZIP 的自动化脱敏扫描（拦截宿主绝对路径与内部标记）。 | 确保公开文档长期可信、同步更新且零私有信息泄露。 |
| **SLSA 单 Wheel 晋升 CI** | 前置单个确定性 `build` 作业，固定 `SOURCE_DATE_EPOCH` 与 `PYTHONHASHSEED=0` 产出唯一 Wheel 与 `wheel-provenance.json`；全矩阵 Linux 与分片原生 Windows 作业统一安装并测试同一份 Wheel（并保留原生 Windows PowerShell 安装校验）。 | 消除测试轮与发布轮哈希漂移，大幅压缩跨平台回归反馈时间。 |

## 递归自我改进（RSI）：为什么朴素“边跑边改”一定会失败

任何真实工程工作流在长期运行中都会暴露新摩擦：某条提示词漏掉硬件边界、某轻量叶在 `max` 档耗时过长、多叶汇合预算偏紧，或框架在高并发下露出新边角。

在模板中挂载一个**最高能力的观察者（Observer）**，持续观察模板、框架、Agent 与 Skill 的真实表现并驱动演进，是通往真正 RSI 的必由之路——但**必须避开朴素“内联热改”的四大经典陷阱**：

1. **运行期热改污染因果归因**：如果观察者在任务执行途中原地改写提示词、Skill 或框架代码，你无法分辨指标涨跌究竟源于业务改动还是工作流漂移，且一次改坏就会直接把在跑任务弄崩。
2. **自导自演与提示词膨胀**：若同一模型既改提示词又自判“改得更好”，大模型自演进极易滑向**单题过拟合（不断往提示词堆特判）**或**暗中放宽审查门禁来刷高通过率**。
3. **阻塞主路径与空耗顶级额度**：让最高能力模型在每个微步骤后同步介入，会把主任务延迟拉长数倍。
4. **混淆四层爆炸半径**：调一个叶的 `effort` 几乎零风险，而改 Ergora Python 核心引擎必须走完整测试与 CI，两者绝不能共用同一套写入权限。

## 双环 RSI 观察者架构

Ergora 将 RSI 建模为可选挂载的正交元平面（**`observer_mode: off | shadow | propose | ratified-rsi`**），由三根互锁支柱组成：**异步只读高能旁路观察者、四层分级提案通道、以及独立基准棘轮**。

```mermaid
flowchart TB
  Run["主工作流运行\n（冻结清单 · 运行期严禁热改）"]
  Telemetry["结构化遥测与结果\nevents.jsonl · 预算余量 · 已证伪硬件约束\n叶回执 · MFU / 耗时 / 通过率指标"]
  Observer["异步高能观察者（只读旁路）\n仅在回合或运行边界触发 · 对在跑任务零写权限"]

  subgraph Tiers["四层分级提案（按爆炸半径由小到大）"]
    L1["L1 · 路由与预算配置\nnode_overrides (effort/mode)、预算、选组"]
    L2["L2 · Skill 与提示词精修\n受反膨胀字节预算约束（加规则必压冗余）"]
    L3["L3 · 工作流拓扑演进\n生成新版本候选（<id>/<new_version>/）"]
    L4["L4 · 框架源码 PR\n结构化缺陷单 + 最小复现单测 + 候选补丁（走 CI）"]
  end

  Ratchet["独立基准棘轮\n固定同类历史任务回放/留出集\n卡三线：效果提升 · 耗时/成本下降 · 门禁零放宽"]
  Promote["棘轮晋升\n采纳候选并刷新基线"]
  Reject["丢弃并记入失败记忆\n防止观察者重复踩坑"]

  Run --> Telemetry
  Telemetry --> Observer
  Observer --> L1
  Observer --> L2
  Observer --> L3
  Observer --> L4
  L1 --> Ratchet
  L2 --> Ratchet
  L3 --> Ratchet
  L4 -. "全量 CI + 独立代码审查" .-> Promote
  Ratchet -- "严格击败基线" --> Promote
  Ratchet -- "退化或膨胀" --> Reject
  Reject -. "回灌失败教训" .-> Observer
```

### 三根支柱如何保证 RSI 安全且复利增长

- **异步只读运行期旁路**：观察者使用模板中最高能力的模型，仅在回合或运行边界异步触发，绝不阻塞主路径，也绝不热改正在运行的任务。在 `LoopNode` 长循环内部，它最多只向**下一回合**输出有界建议（例如给慢叶降档、把刚实测撞到的显存墙固定为硬约束）。
- **按爆炸半径分为四层提案**：
  - **L1（路由与预算参数）**：调整 `node_overrides`、预算上限或专家选组——风险最低、即时可回滚；
  - **L2（Skill 与提示词）**：受严格**反膨胀字节天花板**约束——每增一条有效规则必须同步压缩或删除过时冗余文本，保证提示词越改越犀利而非越改越肥；
  - **L3（工作流拓扑）**：通过多版本目录产出 `<id>/<new_version>/` 新版本候选，保留原基线用于纯净 A/B 对比；
  - **L4（框架源码）**：**仅产出结构化缺陷单、最小复现单测与候选 Patch/PR**，必须通过非可编辑 Wheel 校验、Portability CI 与独立代码审查方可合入，永不原地热修补。
- **独立历史同类任务基准棘轮**：所有 L1–L3 改进一律视为未信候选，必须在固定的同类历史任务回放/留出集上同时过三道硬指标：**任务效果更强（如 MFU 涨幅或缺陷检出率）**、**运行更省（耗时与 token 下降）**、**安全零退化（审查门禁零放宽、提示词零膨胀）**。严格击败基线即棘轮晋升；未通过则自动丢弃并把原因写入观察者的失败记忆，确保系统持续沉淀真正的工程复利而非重复无效尝试。
