# 执行层、只读协议与持久长循环

[English](../../design/execution-and-data-plane.md) · 简体中文 · [文档索引](../../README.zh-CN.md) · [设计哲学与第一性原理](overview.md)

当组合清单冻结完毕，真正的执行层会立刻面对四个经典难题：各家官方 CLI 能力天然不对称、大文件与大产物会撑爆文本提示词、外部黑盒工具如果逐个硬编码会迅速失控，以及真实的训练优化需要几十上百轮闭环反馈而不是一锤子买卖。

本章拆解 Ergora 如何设计执行层与数据面，在保持全程可审计的前提下，同时驾驭异构后端、多模态大产物、黑盒工具和长程优化循环。

## 为什么按叶配置 `mode` 与 `effort` 远胜全图锁死

不同厂商的 CLI 各有所长，底层沙箱形态也各不相同：例如 Codex 原生接入只读 MCP（`task-mcp`），而 Antigravity CLI 原生提供 Landlock 保护的只读查仓工具（`readonly-tools`）与强推理规划/审查能力。

如果把整张图锁死为一个全局 `mode` 和一个全局 `effort`，会直接导致两类严重退化：

1. **被迫退回最低公分母**：一旦混合使用 Codex 与 Antigravity，全图就被迫降级为 `text-only`，连最需要按需翻看源码的探索叶也失去了只读文件能力。
2. **延迟与额度双浪费**：只要某一个综合规划或审查叶需要 `max` 推理强度，轻量级的资产盘点叶也被迫拉到 `max`，在简单扫描上白烧数分钟静默思考。

Ergora 用一张单一、可扩展的每叶覆盖表——按编译后完整叶路径索引的 **`routing.node_overrides`**——同时根治这两个问题：

```yaml
routing:
  node_overrides:
    root/probe/inventory:
      effort: high
      mode: task-mcp
    root/design/synthesize:
      effort: xhigh
      mode: text-only
    root/measurement/review:
      effort: xhigh
      mode: readonly-tools
```

为什么把接口设计成 `node_overrides[leaf_path] -> object`，而不是平级的 `leaf_efforts`、`leaf_modes` 多张表？

- **零 Schema 抖动（`1 -> 2 -> N`）**：未来新增每叶 `model`、`thinking_budget`、`temperature`、`seed` 时，直接往同一个节点对象里加字段即可，无需再造四五张平级映射表或处理复杂的优先级冲突。
- **默认阻断与诚实审计**：未知叶路径或被 `specialist_selection` 剪枝的叶在准入阶段直接 fail-closed 报错；每个叶的有效 `mode` 按该叶实际后端与操作系统逐叶核验，并如实写入准入诊断与执行回执，绝不混淆冻结快照读（`text-only`、`task-mcp`）与工作树实时读（`readonly-tools`）。
- **按叶职责各取所需**：

| 叶节点职责 | 推荐模式 | 设计原因 |
|---|---|---|
| 代码探索、大 Diff 审查、性能画像定位 | 只读协议（`task-mcp` 或 `readonly-tools`） | 按需翻看源码与日志，不靠人工手工摘录 `source_excerpts`，也不撑爆提示词上限。 |
| 纯汇聚设计、投票决策、严格盲审 | `text-only` | 单轮直出（快 3–5 倍、杜绝工具闲逛），且严格隔离认知视野，保证审查员只基于提交证据包裁决。 |
| 原生 Windows 或纯 HTTP/无工具模型 | `text-only` | 零操作系统沙箱与 MCP 进程依赖，单一 `prompt.txt` 到处可运行。 |

## 统一跨后端只读资源协议（`task-mcp`）

为每个新接入的厂商 CLI 单独维护一套专属本地沙箱不可持续。因此，Ergora 将长期的跨后端只读数据面收敛到 **`task-mcp`**：一个随单次运行临起临撤的本地只读 MCP 服务（`ergora_task`），仅通过虚拟 URI 暴露 `list` 与分页 `read` 两个只读工具——零 shell、零写入、零联网、零宿主机路径暴露。

```mermaid
flowchart LR
  Leaf["只读 Agent 叶节点\n(Codex · Claude · Antigravity · DeepSeek)"]
  MCP["ergora_task 只读 MCP 服务\nlist(prefix, cursor) · read(uri, offset, limit)\nO_PATH/O_NOFOLLOW · SHA-256 校验 · 读取范围审计回执"]
  NS1["skill/\n声明的 Skill 扩展附件"]
  NS2["operator-evidence/\n0001/<sha256>.txt（有序、防同名碰撞）"]
  NS3["repo/\n受边界保护的只读代码仓视图"]
  NS4["artifact/\n内容寻址大产物按需分页读"]

  Leaf <--> MCP
  MCP --> NS1
  MCP --> NS2
  MCP --> NS3
  MCP --> NS4
```

几个避免隐蔽缺陷的关键接口细节：

- **有序内容寻址 URI**：操作者传入的 `--evidence-file` 在入口会剥离宿主机路径，`a/report.md` 与 `b/report.md` 会拥有相同文件名。采用 `operator-evidence/0001/<sha256>.txt` 将显示名与寻址标识解耦，天然消除同名异容与同容重复碰撞。
- **区分非定义来源类型**：作用域 Schema 将非定义只读来源（`operator_evidence`、`repo`、`artifact`）与 Agent/Workflow 定义资源明确区分，防止提示词内联分类器误把仅做索引的 MCP 证据当成已内联文本。
- **版本化 `render_policy`**：`task-mcp` 叶在提示词里仅接收紧凑的 SHA-256 索引（释放数百 KB 预算空间），`text-only` 叶保留全量内联；开局运行状态固化 `render_policy` 版本，保证历史运行续接时零摘要漂移。

## 控制面与数据面分离：`ArtifactRef` 与 `ExecutionDriver`

把 50 MB 的性能日志、渲染图像、视频帧或模型 checkpoint 塞进 JSON `result` 字符串或 `state.json`，会同时击穿大模型上下文与持久化存储上限。Ergora 将**控制面**与**数据面**彻底解耦：

- **`ArtifactRef`（一等内容寻址产物引用）**：大文本、二进制与多模态产物一次性写入内容寻址对象存储（本地 reflink/CAS、NFS 或 S3），图边与状态文件只传递轻量类型化句柄 `{artifact_id, uri, media_type, sha256, size_bytes, schema_ref?}`。控制面始终保持在 KB 级，数据面平滑扩展到 GB 级。
- **可插拔 `ExecutionDriver`（执行驱动层）**：不再强迫所有后端塞进硬顶 3,600 秒的本地同步 `Popen`，而是把模型语义与执行传输拆开：
  - `SubprocessCliDriver`：本地交互式或批处理 CLI，带心跳与无活动超时监测；
  - `HttpApiDriver`：无状态/流式直连模型 API（原生支持多模态 `ContentPart[]`）；
  - `AsyncRemoteJobDriver`：提供 `submit / poll / cancel / fetch_artifacts` 并持久化外部 `JobHandle`，释放本地工作线程，支撑数小时集群推理或扩散采样并在控制器崩溃后无损续接。

## 黑盒工具插件契约与持久长循环 `LoopNode`

### 声明式黑盒工具插件（`tool-definition.json`）

真实工程与训练优化频繁调用外部黑盒工具——GPU profiler、算子生成器（`ForgeKernel`）、静态 AST 热点分析器（`review.hotspots`）、基准测试与验证脚本。如果每接一个工具都要改 8 个核心 Python 文件，框架必然僵化。

Ergora 用不可变的 **`tool-definition.json`** 契约统一接入外部黑盒工具，声明：

- `capability`、`input_schema` 与 `output_schema`；
- 只读输入挂载、声明的输出产物路径、`env_allowlist` 与沙箱策略；
- 确定性故障分层（`user_error` / `transient_infra` / `fatal_auth`）以及按 `(tool_digest, env_digest, args, input_digests)` 索引的确定性缓存；
- 受项目能力策略约束的 **`Agent -> Tool` 数据边**与可插拔 `JobRunner`（`local`、`container`、`ssh`、`slurm`、`k8s-job`）。

### 无环内部图 + 一等公民外层持久 `LoopNode`

既然真实优化需要 30–200 轮迭代，为什么依然严禁在单张静态工作流图里直接画环？因为图内任意环会让静态权限审计、预算估算与死锁检测全部失效。

Ergora 用**两层图模型**兼得静态可审计与长程迭代能力：

```mermaid
flowchart LR
  State["外置循环状态\n最优候选指针 · 指标台账 · 已证伪硬件边界"]
  Inner["无环内部 DAG（单回合）\n提出假设 -> 微基准/黑盒工具 -> 实测 -> 审查"]
  Gate["确定性证伪棘轮\n是否严格击败基线且守住不变量？"]
  Keep["晋升并提交\n更新最优指针"]
  Revert["自动回滚并压缩\n沉淀已证伪硬件约束"]

  State --> Inner
  Inner --> Gate
  Gate -- "通过" --> Keep
  Gate -- "未通过" --> Revert
  Keep -- "continue_as_new / 下一回合" --> State
  Revert -- "continue_as_new / 下一回合" --> State
```

- **内部单回合图保持严格无环**：每一轮都能在启动前完成静态编译、权限核验与提示词余量估算。
- **外层 `LoopNode` 负责持久演进**：底层依托 Temporal `continue_as_new`（打破事件历史上限），提供类型化状态归约器（`best_by_metric`、`topk_population`）、**滚动上下文压缩**（保留近 $k$ 轮原文 + 紧凑 `experiment_cards` 与 `falsified_constraints` 结构化台账 + `ArtifactRef` 按需回读）、多维预算（墙钟、GPU 小时、token、工具调用次数）以及退化自动回滚。
