# 选择优化专家

[English](../../training/specialists.md) · 简体中文 · [文档索引](../../README.zh-CN.md)

## 通用性能诊断

Ergora 维护了性能分析、实验设计、算子设计与测量审查的定义和组合；参见[改进工作流指南](../improvement/workflow.md)和[Agent 定义](../definitions/agents.md#内置专家)。十九个方法入口保留十九个逻辑方法专家角色：[十六个优化方向专家与三个支持专家](../../../src/ergora/data/presets/workflows/ergora-training-proposal/skills/ergora-bottleneck-optimization/SKILL.md#sixteen-optimization-directions-and-three-support-roles)。性能剖析（profiling）和性能诊断是复用 `ergora-performance-analyst@2.3.2` 的两个独立逻辑支持角色；算子专题复用 `kernel-designer`；公共实验设计与测量审查保持独立。引用论文或 Skill 不会导入完整的原生 Agent 工作流；Forge 等工具仍需单独适配与准入。

```bash
ergora workflow install-preset optimization-performance-diagnosis
```

请使用安装返回的完整 `root` 引用准备清单（或通过 `ergora workflow presets` 查看当前随包版本）。根为 `ergora-opt-performance-diagnosis-proposal@1.2.4`；`root/specialist` 绑定 `ergora-performance-analyst@2.3.2`，并配有 `root/design` 和 `root/measurement/review`。诊断专家附带标准 [`ergora-performance-diagnosis`](../../../src/ergora/data/presets/agents/ergora-performance-analyst/skills/ergora-performance-diagnosis/SKILL.md)：先固定能够复现同一症状的反馈命令，再按实际格式、版本、阶段与硬件选用现有报告读取工具。缺少可比证据时保留 `unknown`，并向原 runner 请求有界补充测量。

通过[单叶输入与调用](../definitions/workflows/leaf-calls.md#准备完整的单叶输入)为该精确根准备授权文件和清单，分别调用 `root/specialist` 与 `root/design`，再将两份完整原结果一并传给 `root/measurement/review`。独立方向根只做有界专题分析；完整优化通过公共根继承策略与环境记录。权限保持只读，不带 shell 或网络访问。工具安装、可用性与授权需单独核验，真实收益须通过原 runner 与证据门禁验收。

如果只需要导入项目级 Skill，可在登记真实项目后于本仓库检出根目录执行：

```bash
ergora project skill import my-project \
  src/ergora/data/presets/agents/ergora-performance-analyst/skills/ergora-performance-diagnosis
```

首次导入确立初始基线，后续候选不会自动采用。独立执行 `agent run --skill ergora-performance-diagnosis` 不会修改模板固定的材料。完整选择区别见[重构指南](../development/preparation.md#使用重构配方)。

## 独立优化方向子模板

请将每项任务路由给对应的既有方向 owner，再选用适用的方法配方；专家无需加载所有方向的材料。三个支持角色分别是性能诊断、性能剖析和显存快照。TP/DP/PP 重叠、MoE 分发器（dispatcher）选择与 MoE 重叠仍是三个独立优化方向，各配一位专家。高效 SDPA 归属算子/注意力 owner。当某位 owner 繁忙时，应将相关任务排在其后，不要为同一任务、后端或方法另起一名专家。请通过 `ergora workflow presets` 及所选根的发布回执查看当前实际版本，各方向根并不共用同一版本号。普通三叶根包含 `root/specialist`、`root/design` 与 `root/measurement/review`；专家方法与上下文归对应专家所有，设计与测量审查保持各自合同。低精度方向额外保留前驱 `root/kernel`；算子专题的 `root/specialist` 本身已是 `kernel-designer`，不额外增加该节点。这些裸方法根仅提供有界专题提案，不授予在已指派方向中再实例化额外专家的权限。完整优化会将选定方向作为公共根的实际后代纳入，同时继承完整的公共 Skill 和环境记录。

每一轮都应依据当前可信剖析与源码流图瓶颈证据选择最需要的子集；目录并不要求同时启动全部十九个角色或填满无关方向。完成当前方向的约定任务、配对测量与清理后，再根据剩余证据决定下一优先级并交接给对应的既有或新方向 owner，同时让原专家保留在原方向。须保留必需阶段、质量门禁及原准入与预算；参见[完整交接策略](../../../src/ergora/data/presets/workflows/ergora-training-proposal/skills/ergora-bottleneck-optimization/SKILL.md#profile-driven-direction-selection-and-handoff)。

| 安装预设 | 根 ID | 方法材料与输出 |
| --- | --- | --- |
| `optimization-memory-tuning` | `ergora-opt-memory-tuning-proposal` | 最热 rank/阶段的状态、激活、工作区与分配器容量拆解，缺失项估算、碎片假设与有界对比 |
| `optimization-activation-recompute` | `ergora-opt-activation-recompute-proposal` | 实际版本的选择性/全层重计算边界、RNG/数值/梯度/通信重放以及图捕获/卸载兼容性 |
| `optimization-cpu-offloading` | `ergora-opt-cpu-offloading-proposal` | 区分层级激活、细粒度激活与优化器卸载机制；主机/页锁定内存/NUMA/传输/CPU 计算与总成本 |
| `optimization-cuda-graphs` | `ergora-opt-cuda-graphs-proposal` | 主机关键路径、实际捕获/重放/优化器范围、地址/RNG/内存池生命周期与建立开销摊销 |
| `optimization-sequence-packing` | `ergora-opt-sequence-packing-proposal` | 四条路径：离线、批内、Worker 缓冲与全局批；样本边界、MTP、损失权重、有效 token 与恢复 |
| `optimization-parallelism` | `ergora-opt-parallelism-proposal` | 稠密/专家网格合法性、rank/阶段/拓扑、有界布局及独立训练/恢复证据 |
| `optimization-megatron-fsdp` | `ergora-opt-megatron-fsdp-proposal` | 状态容量与通信权衡、实际 DDP 开关、检查点格式、权重重分片与完整训练续跑分别校验 |
| `optimization-hierarchical-cp` | `ergora-opt-hierarchical-cp-proposal` | HCP 选用依据、内外组/MPU/TE 路径、实际注意力/梯度及端到端收益证据 |
| `optimization-tp-dp-overlap` | `ergora-opt-tp-dp-overlap-proposal` | 实际生效的 TP/DP/PP 路径、bucket/精度/启动归属、关键路径与资源争用 |
| `optimization-moe-dispatcher` | `ergora-opt-moe-dispatcher-proposal` | 实际分发器/后端初始化、ABI/拓扑、自然路由以及独立全 rank 正确性 |
| `optimization-moe-overlap` | `ergora-opt-moe-overlap-proposal` | 区分普通 EP 重叠与延迟 wgrad（delayed wgrad）、版本/图捕获/重计算约束及独立测量 |
| `optimization-profiling` | `ergora-opt-profiling-proposal` | 原 trace、稳态窗口与 rank 覆盖率、区间并集、依赖归因与有界关键路径机会 |
| `optimization-memory-snapshot` | `ergora-opt-memory-snapshot-proposal` | 可信报告、分配器/历史定义、步对齐与快照差异；缺失峰值或设备总量保持 `unknown` |
| `optimization-recipe-model` | `ergora-opt-recipe-model-proposal` | 模型/任务/配方身份、收敛语义与执行映射、真实构造器/映射/模态缺口；适配走原开发流程 |
| `optimization-model-verification` | `ergora-opt-model-verification-proposal` | 十二项核心核验、完整权重/前向/训练/续跑/质量证据；退出码 0 与结构合法卡片不能替代实际结果 |
| `optimization-cluster-resiliency` | `ergora-opt-cluster-resiliency-proposal` | 唯一 rank 生成器、原实验/job/周期与 `unknown`、日志归因、持久检查点与恢复后下一次更新证据；只读提案 |
| `optimization-low-precision` | `ergora-opt-low-precision-proposal` | 低精度专长外加独立设计、算子评估与测量审查；核查 PTQ、QAT/QAD 与 TE 格式、运行时、质量及成本 |
| `optimization-kernel` | `ergora-opt-kernel-proposal` | 算子专长外加独立设计与测量审查；核查实际包装器、oracle、编译基线与整体测量；原生工具须单独准入 |

进行主机内存容量工作时，须保持原进程集与采样窗口明确：fork 共享 RSS 之和、PSS、主机/cgroup 可用容量以及匿名页/文件页归因属于不同观察；缺失计数器保持 `UNKNOWN`。共享环境指引涵盖原生 IPC/临时路径、可选流与失败报告边界。涉及 DataLoader Tensor FD/socket 的回归测试须在目标实际构造器与匹配运行时中执行；应如实记录不可用或未测试范围，不要把路径名检查当作传输验收。

以容量诊断为例，先准备好项目、后端、根授权文件和真实 UTF-8 任务正文，通过 `ergora workflow presets` 或 `install-preset` 回执核对已安装版本（下方命令固定为提交 `8077f920` 的 `1.2.4`），再运行原命令：

```bash
ergora workflow install-preset optimization-memory-tuning
ergora workflow show ergora-opt-memory-tuning-proposal 1.2.4
ergora workflow prepare-manifest ergora-opt-memory-tuning-proposal 1.2.4 --grant ./grant.json --directory ./memory-manifest
ergora workflow prepare-from-manifest ./memory-manifest root/specialist --task ./memory-task.txt --directory ./memory-specialist --max-prompt-bytes 100000
ergora workflow check-input PROJECT_ID ./memory-specialist --mode task-mcp --backend codex --backend-reason "显式指定专家后端"
ergora workflow run-input PROJECT_ID ./memory-specialist --mode task-mcp --backend codex --backend-reason "显式指定专家后端" --timeout 600
```

请从精确根读取授权的 `permissions`/`limits`，并按[完整清单准备](../definitions/workflows/compose.md#保存和分享完整组合)完成配置。如需额外权限，必须先修订所有相关父级上限，再修订子模板；任务文本无法提权。请提供实际代码、配置与依赖版本、模型及 token/batch、精度/优化器/PEFT、网格/rank、失败阶段以及原 trace/快照/峰值、目标与独立数值/质量门禁、允许变更、资源/时间预算和恢复要求。缺口一律标为 `unknown`，切勿编造测量数据。

单次调用仅运行所选叶节点。单独准备好 `root/design` 输入并调用后，须将完整的专家与设计原产物、出处摘要及实际实验材料填入新的测量审查任务中。测量审查默认优先使用不同于执行端的后端，并记录覆盖或回退原因。配置可解析、估算占用低于容量、未发生 OOM 或短程 loss 正常均不代表端到端性能或质量通过。库版本仅作知识来源，不能证明目标环境已安装或适用。多方向组合请通过精确引用挂载到公共根之下；当前单叶调用既不会自动调度训练，也不会自动注入前驱结果。

集群与恢复提案还需提供实际入口点与初始化方式、节点数与每节点进程数、原提交回执与作业身份、全 rank 日志与共享路径、检查点提交与分片，以及恢复后下一次更新的证据。可由 `srun` 直接拉起训练进程，或每节点启动一个拉起器，按实际入口只选一种 rank 生成器。丢失确认须先按原身份核对。基于空日志给出的 `RESTART` 建议和异步保存入队均仍属未核验状态。`optimization-cluster-resiliency` 不会运行 Slurm、NVRx 或任何恢复动作。确定性归因工具、内置模型的 Restart Agent 与实际集群执行均须各自准入；完整步骤和出处见声明上下文。

低精度提案需要源权重与精度、模块与模态覆盖范围、tokenizer 与对话模板、校准/开发/独立留出（holdout）数据、逐任务质量阈值、格式/算法/缩放/打包方式以及目标运行时和硬件身份。该方向额外保留 `root/kernel`：先手动提供完整专家与设计原件，再将三份完整原结果连同实际实验材料交给测量审查。须分别核查 PTQ、QAT/QAD 与 TE 训练。`effective_bits`、低困惑度、短程 loss 或搜索返回 `best` 均不能替代任务质量或真实性能。提案不会随之安装或执行原生 ModelOpt、AutoRound 或 TE；原 runner、评估与采用门禁保持不变。

算子提案需要实际算子与调用方、形状分布/步幅/布局、数值/别名/RNG 与所需梯度、硬件/编译器/DSL 以及当前编译基线。本专题的 `root/specialist`（`kernel-designer`）负责提出候选；请单独调用 `root/design`，再将两份完整原结果和真实实验材料交给测量审查。完整公共根中的算子评估阶段依然保留。候选自生成的 `PASS`、原生裁判和退出码 0 各有其有限范围。完整包装器覆盖、独立 oracle、梯度及实际整步/服务测量须独立验证；局部算子加速不会直接等同于整体收益。上下文列出了 KDA、Forge、KernelAgent/Fuser、GEAK、AKG 和 robust-kbench 的固定来源与准入条件；提案包既不安装也不执行这些工具，也不改变原工具、runner、评估与采用 owner。

CUDA 图提案需要实际 trace、形状分布、地址与 RNG 生命周期、当前编译情况以及捕获范围。请将捕获成功与实际重放、冷启动及稳态收益分开验证。序列打包（packing）提案还需要数据与 tokenizer 身份、实际样本边界/掩码/损失分母、原生路径与续跑状态。按所选版本区分运行时 THD 与离线/批内限制；配置的 token 容量不等于有效源 token 吞吐。缺口保持未核验，实验与采用由原 runner 和 owner 决定。

并行提案还需要实际的稠密/专家网格、本地注意力头/专家/层切分、rank 顺序与节点互联。普通网格的两项整除性下界既不能替代原生校验器，也不覆盖自定义布局或 GTP 支持。请区分 FSDP 实现与配置版本：所引用快照使用 `ddp.use_megatron_fsdp`，旧 `dist` 字段已移除。保存/加载前检查 `fsdp_dtensor`，并分别验证权重重分片与完整优化器/RNG/数据顺序恢复。HCP 需要显式启用、分层通信组实际传入注意力模块以及独立数值证据。仅凭最低 TE 版本、通信组创建成功或短程 loss 无法证明组合正确。库与求解器仍是原生工具；上下文引用既不安装 Agent，也不授予执行权限。

通信提案应先冻结真实网格与 `rank <-> GPU <-> NIC` 映射、原基线以及精确框架/库版本。原有实现可能会禁用 TP 请求。DP 配置须与实际 DDP/优化器消费者一致；bucket 按参数量计，且 FSDP 并非同一开关。MoE 须先证明所选 flex 后端在目标环境中成功初始化；缺包失败不是性能结果。固定的 Bridge 源码识别 `deepep / hybridep / ncclep`，显式 `None` 选择 `alltoall`，不支持的最终后端绝不会被静默替换。MoE 重叠与延迟 wgrad（delayed wgrad）须分开对比；同时启用两者的测架无法归因各自效果。强制负载均衡会改变路由语义；自然路由、全 rank 数值/梯度/恢复以及非剖析配对整步测量仍需独立验收。方向资源详述了固定实现前提，既不替代实际版本的完整校验器，也不替代训练质量门禁。

性能剖析提案应先提供可信原报告身份、工具与 schema、稳态步区间、全部已采集 rank/PP 阶段、时钟与丢失事件。由原工具 owner 准备完整文本或 JSON 分析；这些只读叶节点不能运行 SQL/采集，也不能安装依赖。`nsys query` 等操作还可能生成缓存或自动安装包，须另行核查操作与资源权限。时间预算按裁剪区间的并集计算；只有存在真实生产者依赖时，才能将暴露的通信或拷贝归因为阻塞，缺失计数器保持 `unknown`。剖析估算的优化空间不是实际加速；实际改动仍须通过独立的非剖析配对测量与质量验证。

显存快照提案优先提供来自原解析器的完整可信文本/JSON 以及原快照摘要。切勿要求只读 Agent 执行任意 pickle 反序列化；反序列化、出处可信度以及内存/事件/时间预算归经授权的解析器 owner 负责。请写明实际开始录制时刻、所选设备/rank、历史丢失情况、步标记、图捕获/分配器以及对齐方式。将转储时刻的 `allocated / active / awaiting-free / inactive` 与重建历史峰值和设备总占用分开报告；等待释放的显存块尚未可复用。缺少原始分配、步信息或其他 rank 时，无法得出全局余量、泄漏、性能或采用结论。固定来源的 Plotly 图表依赖 CDN，生成的 HTML 不一定完全离线可用。两个方向均可独立选用预设并按上述三叶手动交接运行，不会安装 Nsight 或快照解析器，也不会隐式获得额外权限。

继续阅读：[将专家提案转化为实验合同](proposals.md) · [准备精确训练实验](prepare-experiments.md)。
