# 工作流数据与执行合同

[English](../../../definitions/workflows/contracts.md) · 简体中文 · [文档目录](../../../README.zh-CN.md)

## 结构继承、控制依赖与具名数据

模板的“父/子”关系是版本化的数据关系，专长 Agent 则是独立的完整定义包，无需为每位专家编写 Python 子类。同一精确定义可多次实例化；完整实例路径用于区分权限、材料来源、并发计数、后端选择与会话。

|关系|含义|现行规则|
|---|---|---|
|结构父/子|工作流嵌套工作流或 Agent 实例|每个叶累积全部结构祖先声明的 Skill/instructions/context，再追加自身材料；不读取兄弟节点或控制前驱的私有材料|
|控制依赖|`depends_on` 决定可运行顺序；显式 all-join 等待所列分支|静态有界 DAG 拒绝环；正式阶段仅执行受支持的投影，不支持画布重调度|
|具名数据|输入绑定到父输入或已声明依赖的输出|端口既不建立继承也不授予权限；实际值在原生产者回执与声明产物核验通过后交付|

每个工作流的权限受其结构父级与操作员显式授权约束；每个 Agent 节点进一步受所属工作流约束。写入仅允许在声明的工作区范围内进行。若收窄读取范围导致继承材料不可读，编译会直接拒绝，而不会丢弃祖先材料继续执行。相同材料字节可去重，但所有逻辑 ID 与来源均保留；相同 ID 对应不同内容，或相同 Skill 加载名称对应不同目录树时均会被拒绝。

新增资源仍须沿整条父链具备访问权；提权须逐级发布必要父/子的新精确版本并更新引用（最后发布根），不得绕过父级。普通包附件不会仅因随包存储就进入作用范围。预算限制包含每个祖先实例的材料预算与并发配额；超限会显式拒绝，而不是截断后仍宣称完整继承。完整定义/准入与模型实际逐页读取属于不同证据，后者需要原始 `list/read` 回复。

## 定义与数据流

包入口为 `workflow.json`，格式见 [schema v1](../../../../src/ergora/data/schemas/workflow-definition-v1.json) 与 [schema v2](../../../../src/ergora/data/schemas/workflow-definition-v2.json)。仅接受 JSON，允许可选 UTF-8 BOM；重复 JSON 键和未知字段会被拒绝。包目录树与资源遵循[Agent 定义资源与存储边界](../resources.md#资源与存储边界)的摘要、路径、大小、目录限制及同平台恢复合同。

|字段|消费者与含义|
|---|---|
|`schema_version`、`id`、`version`、`description`|版本库与 CLI 展示；格式版本为严格整数 1 或 2，ID 使用小写 kebab 格式，版本由三段精确数字组成，无隐式 latest。|
|`resources`|有序本地 instructions/context/Skill，可为空；复用 Agent 资源格式与完整摘要检查。|
|`inputs`|输入端口名称数组；静态检查映射，正式 `dag-v1` 按冻结绑定投影根任务或已完成前驱的具名输出。|
|`outputs`|输出端口 → 来源绑定，取自本工作流输入或本地节点输出。|
|`nodes`|Agent 引用、Workflow 引用、all-join，以及 Workflow v2 的 `verify-evidence` 和 `choose-agent` 操作，共同决定实例与本地图。|
|`permissions`|本工作流的请求/子级上限；沿完整结构祖先链并与项目授权共同检查。|
|`limits`|本子树的深度、实例、并发与完整静态材料上限；根与项目总限额覆盖全部子树。|

Agent/Workflow 引用必须包含 `kind`、`id`、`version` 与 `digest`。`digest` 标识整个包目录树，可由 `check`/`import`/`show` 获取，而非单个 JSON 文件的 SHA。每个节点拥有本图唯一 `id` 与显式 `depends_on`。Agent 节点还包含 `role`、`permissions` 和恰好一个 `task` 输入，结果端口固定为 `result`，且目标 Agent 必须支持该角色。Workflow 节点的输入/输出由精确目标版本声明。

`{"input":"task"}` 传递工作流输入的完整值；`{"node":"implement","output":"result"}` 传递直接依赖节点的一个完整具名输出。引用不会隐式添加依赖。端口值是运行期消费的不透明数据，静态检查在执行前解析引用。

在独立 Workflow v2 中，Agent 或子工作流输入可通过 `{"fields":{"request":{"input":"task"},"analysis":{"node":"analyze","output":"result"}}}` 组装为一个对象。每个字段使用一条普通绑定；字段名须唯一且符合端口命名语法，数量为 1 至 32。所有引用的前驱节点都必须列入 `depends_on`。独立图根据原输入与已完成输出组装对象，在预留后继 Agent 前应用完整输入与提示上限。具名字段绑定由独立图路由支持；单叶调用仍由调用方提供完整任务。

`{"id":"gather","join":"all","depends_on":["structure","correctness","test-value"]}` 声明汇合，其 `result` 输出为所有依赖分支完整具名输出的映射。汇合是等待所有列出分支的数据屏障。正式只读并行审查要求根输出指向覆盖所有叶的显式 all-join；原可信运行器在核对每个必需分支的候选、会话与回执后才产出聚合引用。静态 all-join 本身既非多数票，也不是人工批准。

## 原始固定验证证据

在 Workflow v2 定义中使用 `operation: "verify-evidence"` 并通过独立图路由执行。编译器将该实例记录为 `verify-evidence` 类型，其 `source` 绑定必须沿工作流输入端口追溯到显式提供的根输入（嵌套工作流与根均适用）。以下片段将该操作的固定 `result` 端口暴露为工作流输出：

```json
{
  "schema_version": 2,
  "inputs": ["source"],
  "outputs": {"evidence": {"node": "verify", "output": "result"}},
  "nodes": [
    {
      "id": "verify",
      "depends_on": [],
      "operation": "verify-evidence",
      "inputs": {"source": {"input": "source"}}
    }
  ]
}
```

定位器绑定原 `task_id`、`run_id`、`event_id`、`candidate_sha` 与 `receipt_sha256`。原生读取器对照原历史、完整检查结果与进程记录重新校验该精确成功的固定验证作业；证据缺失或不匹配会使节点失败。读取成功返回定位器、原项目与项目修订、`check_results_sha256`、`fixed_check_ids` 与 `status: validated`。检查执行、批准、发布及对原任务的修改仍由各自既有正式所有者承担；独立图输入与运行要求见[读取原始固定验证证据](compose.md#读取原始固定验证证据)。

## 条件 Agent 路由

Workflow v2 的 `choose-agent` 节点从其唯一依赖（同级分析器 Agent）的 `result` 获取 `source`，并在 `branches` 中按顺序列出 1 至 8 个不同的同级 Agent ID。每条分支直接依赖选择器并可使用无条件输入。每个分析器对应一个选择器，每条分支仅归属一个选择器。原分析器回复必须包含 `artifacts.route`，其值为所列本地 ID 或表示明确不跟进的保留值 `none`。现有 Agent 运行器校验并保存原结果；路由缺失或无效会在派发任何分支前使整图失败。

选择器的 `result` 包含所选本地 ID 或 `none`（例如 `{"choice":"structure"}`）。依赖条件分支或暴露其输出须使用 all-join：汇合将每个跳过分支的完整实例路径映射为 `{"status":"skipped"}`，将已执行分支的路径映射为常规 `{"result":...}` 包装。条件分支不能馈送另一分支，也不能充当另一选择器的分析器。正式任务准入会拒绝 `choose-agent`。详见[选择后续 Agent](compose.md#选择后续-agent)。

`run.json` 中 `route_decisions` 的每条记录将选择器决定绑定到分析器的精确来源实例、原 run ID、输入摘要与结果摘要，并按声明顺序记录可选与跳过的完整实例路径及所选路径（或 null）。通过保存的分析器 run ID 与 `composition inspect-run` 可读取原输入与回复。

## 静态必需与建议审查声明

WorkflowDefinition v2 要求每个 `role: reviewer` 的 Agent 节点显式声明 `review_requirement: required` 或 `advisory`。这是工作流实例职责，同一专家在不同节点可承担不同职责；AgentDefinition 仍为 v1。其他角色、子工作流引用与 join 不接受该字段。更改嵌套审查叶的职责须保存新子定义版本并沿父链更新精确引用；权限、Skill 与上下文继承规则不变。

例如，[review-requirements](../../../../examples/composition/review-requirements/workflow.json) 将结构审查设为必需、测试价值审查设为建议：

```bash
ergora composition check examples/composition/review-requirements
ergora composition import examples/composition/review-requirements
ergora composition preview review-requirements 1.0.0 --grant examples/composition/preview-grant.json
ergora composition prepare-manifest review-requirements 1.0.0 --grant examples/composition/preview-grant.json --directory ./review-requirements-manifest
```

先按[工作流组合示例](compose.md#运行示例)导入结构审查者与测试价值审查者。预览展示各叶声明；只要递归引用包含任一 v2 定义，`composition-preview.schema_version` 即为 2，完整包与备份保留原身份。全 v1 组合保持原预览版本与字节，活动模板不会降级历史成员。

正式开发支持该组合；配置见[为正式任务冻结审查组合](../../development/preparation.md#为正式任务冻结审查组合)。组合至少包含一名必需审查者，且所有必需与建议分支均须完成。所选输出必须指向覆盖所有成员的显式 all-join（单个审查者亦然）。仅在核验同一候选、独立会话、完整产物与实际模型意见后，可信运行器才允许建议性 `request-changes` 连同原发现进入汇合；其原回执保持 `FAILED`，汇合记录职责与意见。必需的修改请求、运行失败、缺失输出、超时、合同违反及未确认清理仍阻塞推进。独立 `run-input` 只调用选定叶，不聚合工作流，也不产生正式批准。

## 正式只读审查的数据端口

[serial-review](../../../../examples/composition/serial-review/workflow.json) 复用三份独立子模板：先完成结构审查，再并行执行正确性与测试价值审查，最后经显式 all-join 汇合。按前文导入专家与三份子模板后：

```bash
ergora composition import examples/composition/serial-review
ergora composition prepare-manifest serial-review 1.0.0 --grant examples/composition/preview-grant.json --directory ./serial-review-manifest
ergora composition verify-manifest ./serial-review-manifest
```

将 `serial-review` 嵌入所选原生六阶段实例下。在 [definition8 任务](../../development/preparation.md#在单次预算授权下完成准备)中将 `review_protocol` 设为 `dag-v1`，并选择完整 manifest 与审查子树的实例路径；审查在原候选集成与验证之后执行。

结构父级决定祖先资源与权限，`depends_on` 仅控制顺序，`inputs`/`outputs` 选择数据来源。仅由控制依赖连接的审查仍进入最终聚合，但不会自动成为下游提示或 Skill。嵌套工作流在全部节点完成后才发布具名输出，可包含多个输出。所选审查子树具有单个终结输出，其投影链终点必须为显式 all-join，且完成依赖的传递闭包必须覆盖每位审查者（含串行上游审查者）。

每个输入通过 `bindings` 映射到 `task` 或稳定的 `<instance_path>#<port>`，`values` 表存储唯一值。汇合值引用每个直接依赖的全部具名输出，重复模板实例保留各自路径。实际模型输入的 `review_inputs.results` 为所有绑定审查来源提供原阶段、回执与摘要，以及完整声明阶段产物与可信意见。调用前会核验原请求/上下文/回执/claim、候选及实际读取 SHA。建议性 `request-changes` 可在保留 FAILED 原件的前提下流入下游；运行失败无法提供有效端口值。

动态端口与完整前驱正文内联至实际 prompt；task-mcp 仍仅暴露本叶及结构祖先的固定资源，不自动开放兄弟或前驱的宿主文件。祖先材料与已声明前驱结果共同计入 1,000,000 字节完整 prompt 上限；共享表避免重复展开同一汇合值，超限输入会被执行器直接拒绝。原运行时所有者继续负责跨成员会话隔离、祖先并发上限、取消、未知结果对账与历史恢复。

## 专长写者与原工作单元

[specialist-work](../../../../examples/composition/specialist-work/workflow.json) 将实现与验证分配给两份独立专家定义，前者完成后将原产物传给后者；[specialist-delivery](../../../../examples/composition/specialist-delivery/workflow.json) 再将工作汇合连接到三路并行审查。两者复用原六阶段：盘点、规划与所有者批准各执行一次，随后执行原工作单元、集成、可信验证与审查。

导入前文的三位审查专家与子模板后，导入实现专家及新组合：

```bash
ergora agent definition import examples/agents/kernel-implementer
ergora agent definition import examples/agents/validation-implementer
ergora composition import examples/composition/specialist-work
ergora composition import examples/composition/specialist-delivery
ergora composition prepare-manifest specialist-delivery 1.0.0 --grant examples/composition/preview-grant.json --directory ./specialist-delivery-manifest
ergora composition verify-manifest ./specialist-delivery-manifest
```

使用 task-definition v8 并在原生实例下选择工作与审查子树。当所选原生实例为 manifest 根时，路径如下：

```json
{
  "review_protocol": "dag-v1",
  "review_instance": "root/review",
  "mode": "task-mcp",
  "execution": {
    "protocol": "work-units-v2",
    "instance": "root/work",
    "assignments": {
      "implementation": "root/work/implementation",
      "validation": "root/work/validation"
    },
    "mode": "workspace-task-mcp"
  }
}
```

保留实际的 `manifest` 路径与 `manifest_digest`。`assignments` 的键须与原 `input.work_units[].id` 一一对应；本例中 `validation` 单元必须依赖 `implementation`。每个所选 work 叶映射到一个单元，可通过不同实例路径复用同一专家。静态图与原单元必须具有完全一致的传递顺序。准备、工作与审查必须互不重叠且共同覆盖图中的每个 Agent；工作子树还必须包含覆盖所有叶的显式非空 all-join。遗漏成员或额外执行顺序均会被拒绝。

`backend_overrides` 为所有实际写者与审查者分别选择后端、模型与原因。初始 workspace 模式支持 Linux/WSL2 上的 Codex，并要求为每位写者显式选择 `{"tool":"codex","sandbox":"current-container"}`；外层项目还须通过[正式六阶段执行桥接](../../agents/formal-execution.md#可选的正式六阶段执行桥接)确认当前容器。示例 Agent 定义保留普通 Codex 绑定，未经显式选择不会自动降低隔离要求。新 workspace 模式不支持 Claude、自定义命令或 mini-swe-agent，会在执行前拒绝；它们的既有模式不变。审查可选择其他后端；`prefer-distinct` 在选用同后端时须写明回退理由，多样性比较的是所有实际写者而非项目默认实现者。

工作节点完整继承并收窄权限链；每个原单元的所有路径必须完全落在其有效写范围（逻辑前缀 `workspace/`）内。Executor 继续拥有独立 checkout、依赖提交合并、路径门禁、确定性检查、取消围栏与可信提交。Agent 不能提交或移动 HEAD；无效结果不会传给后继。每位写者同时受原单元并发、执行器容量及全部结构祖先配额约束。

`work-units-v2` 是 Input12 内的工作单元合同，worker 使用 `.composition-v12`，executor 使用 `requests-composition-v12`。`composition check-input/run-input` 仍是独立只读叶接口。可写执行器在已登记的 Linux/WSL2 容器内使用 Git 与范围门禁；原生工作区工具保留其执行环境的操作系统访问权限。

实际工作输入包含全部祖先指令、上下文、Skill 正文/附件入口及已批准计划。`stage-artifacts-v1` 传递全部声明阶段产物与可信检查/意见：profile 的 `artifacts_by_stage`、work 的可信 `test-results`、verify 的可信 `check-results`、回执中的全部检查引用，以及 review 的可信 `composition-review-decision`。这些正文全部内联；模型摘要不能替代本合同承诺的产物。日志、先前 prompt 与 MCP 审计等完整原件留在原回执索引、`task evidence` 与离线交接中，不作为下游结果递归重复复制；保留索引也不证明下游模型已读完整审计。

`work_inputs.results` 按实例路径保存端口来源与直接工作依赖的并集，`dependencies` 将单元 ID 映射到实例路径，每个来源只交付一次。未绑定数据端口的控制依赖仍交付其声明产物与可信检查，控制边不增加祖先 Skill。审查仍接收原计划/验证结果及绑定来源。

原请求/上下文/准入、实际绑定/会话、claim、formal-call/invocation/selection、回执产物逐字节内容及 Git 祖先关系均会校验，且校验涵盖生产者回执引用的原始审计产物。工作端口不是审查意见，可信读取器继续验证审查意见。进入审查前仍强制完成集成/验证、最终候选与原批准计划。每个作业引用完整保存的准入记录及原 manifest 与资源。完整输入上限维持 1,000,000 字节；确实超限的声明产物或祖先材料会在调用前直接拒绝，绝不截断。

原 attempt/monitor/unknown 与取消恢复规则保持不变。若原调用与提交完成后、回执发布前中断，恢复复用同一 job/context 与监控产物；若 HEAD 已变化，须核验原 Executor 在首次 HEAD 门禁后保存的完整调用证据，缺失或不符会拒绝并要求对账。缺少可靠外部结果时保持未知状态，不得重派写者或更换 ID。运行结束后可通过 `agent runs` 与正式 `task evidence` 读取原调用和产物，并为原任务导出离线交接。

## 盘点与规划的完整材料

使用当前 [task-definition schema8](../../../../src/ergora/data/schemas/task-definition-v8.json)，生成正式 input12。inventory 与 plan 各自选择一个只读工作流子树与一个标准协调者。原六阶段所有者在冻结的祖先并发上限内运行就绪专家，将完整前驱原件交给协调者，等待所有者批准标准计划，并保留可信检查、候选身份与清理机制。

在导入专长工作与并行审查依赖之后，导入准备 Agent、两个准备组、包装器与原生父包：

```bash
ergora agent definition import examples/composition/agents/development-preparer
ergora composition import examples/composition/preparation-inventory
ergora composition import examples/composition/preparation-plan
ergora composition import examples/composition/preparation-guide
ergora composition import examples/composition/prepared-delivery
ergora composition import examples/composition/native-development
ergora composition prepare-manifest native-development 1.1.0 --grant examples/composition/preview-grant.json --directory ./native-development-manifest
```

完整的 schema8 定义包含 `budget`、原工作/审查选择以及单次原生调用，其中准备部分为：

```json
{
  "native": {"protocol": "six-stage-v1", "instance": "root/development"},
  "preparation": {
    "protocol": "preparation-dag-v1",
    "inventory": {"instance": "root/development/preparation/inventory", "coordinator": "root/development/preparation/inventory/coordinator"},
    "plan": {"instance": "root/development/preparation/plan", "coordinator": "root/development/preparation/plan/coordinator"},
    "mode": "task-mcp",
    "repository_paths": ["src"]
  }
}
```

这些字段位于 `composition` 内。每个盘点叶显式选择角色 `inspector`，每个规划叶选择 `planner`。协调者消费其他所有成员，终结 all-join 覆盖整组；单成员组使用相同形状。多角色 Agent 引用声明其实际角色；后端覆盖指向实际叶路径且须满足定义的模型下限。准备、工作与审查共同恰好覆盖每个 Agent 叶一次。

若需选用其他专家，从已安装的真实定义回执出发，先修订盘点与规划组：组内 `expert-results` 显式汇合每位所选专家，协调者依赖并消费其完整结果，`done` 显式汇合所有专家与协调者，且组输出指向 `done`。对于跨端变更，盘点独立运行契约/服务端/客户端/验证专家；规划独立启动契约与验证，服务端/客户端等待完整契约端口。原 Executor 仍向每位规划者提供标准盘点结果；准备包装器中盘点与规划保留独立的根任务输入。验证义务与接口提案须在所有者批准前由协调者完成对齐。

随后依次发布修订后的准备引用、所选交付包的准备引用，以及唯一的原生父引用。每层均使用前一次发布返回的精确版本与摘要，保持未改资源、权限上限及工作/审查引用不变，并选用未被占用的任务修订版本。预览并冻结最终原生父包，保存全部基准/发布与 manifest 回执。[可执行示例](../../../../examples/composition/development-specialists/publish.py)使用标准 `definitions.workflows.revise` 与 `freeze_manifest` API 完成该序列，演示共享契约夹具的唯一所有权、分离的服务端/客户端路径以及同时依赖两者的集成工作。同一流程也适用于治理专用专家或单成员准备组；这些选择创建不可变任务修订，不会在执行期修改已冻结图。

`repository_paths` 包含相对起始提交的相对前缀并覆盖所有工作单元路径；`['.']` 选择整个仓库。请包含所需的构建/模型配置；可信读取器会自动包含适用的祖先 `AGENTS.md`。每个文件均须满足各叶读取上限；二进制/特殊 Git 对象和超限完整材料会显式失败。Skill、指令与上下文沿结构祖先链累积，不授予 shell、网络或实验权限。

非协调者盘点专家使用提供的源码与既有证据；只有盘点协调者运行原可信基线命令并发布标准行为基线，每位规划者接收同一份标准盘点结果。阶段端口保留完整严格的 UTF-8 输出字节及其原请求、回执、claim/会话、所选后端与调用身份；可信 `preparation-sources` 产物绑定所有成员。原计划读取器在批准前核验并展示这些原件；工作与最终审查消费同一已批准计划，模型散文不能替代可信来源表。

必需的非内联 Skill 附件沿用 task-MCP 原完整读取覆盖检查；已完整内联的正文无需重复读取。覆盖检查证明字节送达，而非模型理解。完整上下文/prompt 上限维持 1,000,000 字节并沿用原计划材料条目上限，超限会在进入后继模型前直接拒绝。

按[在单次预算授权下完成准备](../../development/preparation.md#在单次预算授权下完成准备)依次执行带预算准备 → 预览 → 双摘要创建，再进行原启动/批准/取消/恢复操作。同一个出生时钟覆盖编译、队列、人工等待、全部有限成员槽位与清理。当前 worker 消费 `.composition-v12` / `requests-composition-v12`。可选工单来源与所选项目上下文沿用同一 schema8/input12 合同。既有冻结记录保留原身份；当前安装不执行已移除的旧准备输入 8–11，升级前须使用原安装完成、取消或对账。

[正式所选 MoE 示例](../../../../examples/composition/optimization-selected-moe/README.md)在单棵 18 叶原生树（`ergora-selected-moe-development@1.1.14`）中固定源码/profile/主题盘点专家、实验/主题/kernel 规划与四路最终审查，公共策略快照从同一开发祖先继承。十九个独立主题 preset 保留其显式只读提案接口，选择主题根不会自动执行训练。

继续阅读：[继承资源、权限与静态预算](permissions.md) · [准备任务的冻结组合](../../development/preparation.md)。
