# 将复盘成果带入下一次任务

[English](../../improvement/workflow.md) · 简体中文 · [文档索引](../../README.zh-CN.md)

Ergora 将复盘产出分为三类相互独立的候选：项目记忆、标准 Skill 以及工作流版本。你可以只采用其中任意一类。候选生成、模型审查与导出都不会自动采用任何内容；每份产出都保留各自的原始记录，正式任务仍需重新显式选择并冻结它们。

开始前，请先按[安装与配置](../install/linux.md)准备好环境、登记项目并配置实际使用的后端。命令中的 `my-project` 为项目 ID；相对文件路径相对于运行 CLI 的当前目录。网页端填写的路径则指控制台所在机器可读的目录。

```mermaid
flowchart TD
    A["读取同一任务的完整证据与负结果"] --> B["显式选择来源并准备冻结输入"]
    B --> C["运行作者叶与审查叶，保留原始回复"]
    C --> D["检查并导出所选候选"]
    D --> E["Skill：固定可信评价套件，分别评价两侧并显式采用"]
    D --> F["记忆：核对正文、来源与有效期并显式保存"]
    D --> G["工作流：导入新版本，预览权限并保存精确 manifest"]
    E --> H["为新的正式任务显式选择当前材料"]
    F --> H
    G --> H
    H --> I["准备、预览并创建任务，冻结全部祖先材料"]
    I --> J["另行提交六阶段执行并批准精确计划"]
```

## 准备并检查候选

首先[采集并读取完整离线证据](retrospectives.md)，保留原任务、运行、回执、文件摘要、失败记录和未知成本。作者与审查者可以使用不同后端；带依赖边的静态图仍需按照模板的[单叶调用步骤](retrospectives.md)完成完整的前驱交接。图定义本身不代表这些叶节点已经执行。

在控制台的“复盘改进”中选择项目与候选方向，准备完整输入，显式调用所选叶节点，然后检查原始结果并导出。CLI 使用 `retrospective prepare` / `prepare-memory` / `prepare-workflow`，以及对应方向的检查与导出命令。下表链接了完整字段与示例。每次操作后请保存返回的输入摘要、原始结果 SHA256、候选摘要和导出目录；这些信息仅标识本次选择，不代表质量认证。

| 候选类型 | 操作指南 | 显式采用的原接口 |
|---|---|---|
| Skill | [完整 Skill 候选](retrospectives.md) | 导入目录；固定同一可信套件；分别评价两侧并比较；`skill adopt` |
| 项目记忆 | [记忆候选](retrospectives.md) | 使用完整 `memory.txt`、原始来源与原始修订号执行 `memory save` |
| 工作流 | [完整根工作流候选](retrospectives.md) | 使用 `ergora workflow import` 导入新版本；预览原始权限；显式 freeze-manifest |

## 分别采用各类产出

**Skill：** 导入后续版本只会新增一个候选，活动版本（head）保持不变。维护者需提前登记可信套件，固定评价器文件以及 `train` / `validation` / `holdout` 用例；生成器无法更改评价器，也无法访问隐藏的保留集用例。分别评价原基线与候选，审阅完整比较结果，再附带理由执行采用。在控制台中通过“Skill 演进”操作。核心 CLI 步骤如下；请使用每条命令实际返回的摘要与运行 ID。

```bash
ergora project skill import my-project ./candidates/my-skill
ergora run evaluation register my-project ./trusted-suite.json
ergora run evaluation run my-project BASELINE_DIGEST --suite SUITE_DIGEST
ergora run evaluation run my-project CANDIDATE_DIGEST --suite SUITE_DIGEST
ergora run evaluation compare my-project BASELINE_RUN CANDIDATE_RUN
ergora project skill adopt my-project --baseline-run BASELINE_RUN --candidate-run CANDIDATE_RUN --revision CURRENT_HEAD_REVISION --reason '已审阅完整评价与适用范围'
```

**项目记忆：** 在“长期记忆”中显式新增或修订条目，选择导出的 UTF-8 文件，并在保存前核对 `receipt.json` 中的来源、ID、预期修订号和有效期。导出回执中的 `save.memory_id` / `save.expected_revision` 分别对应 CLI 的 `--id` / `--revision` 和 HTTP 的 `id` / `revision`；回执本身不是可直接原样提交的 HTTP 请求。新建条目时省略原 ID；修订操作会在原修订历史后追加新修订，不覆盖历史。修订时省略有效期会保留原截止时间；恢复已过期材料不会自动为其续期。

**工作流：** 在“Agent 与组合库”中显式导入完整目录，关闭回执弹窗，点击“刷新定义库”，选中回执中的精确 ID / 版本，然后预览并保存完整 manifest。导入会校验依赖并拒绝缺失的子定义；分享单个根工作流目录时，须一并提供并导入其精确依赖。导入新版本不会改动旧 manifest，也不会自动选中或运行它。

## 冻结新任务并在后续恢复

在 Linux / WSL2 上，参照[正式任务材料选择](../development/preparation.md)：组合任务定义（`schema_version: 1`）会在原生六阶段组合配置上显式追加可选的 `context` 字段。下方仅展示该字段，请将其合并进完整的任务定义配置中。

```json
{
  "context": {
    "root_version": "1.0.2",
    "memories": [{"id": "MEMORY_ID", "revision": 2}],
    "skills": [{"name": "my-skill", "digest": "CURRENT_ADOPTED_DIGEST", "revision": 2}]
  }
}
```

`composition.manifest` 与 `manifest_digest` 标识显式选择的完整工作流；`root_version` 是为这批材料派生的新根版本，必须与其基线根版本不同。记忆修订号以及 Skill 摘要 / 活动 head 修订号必须是精确、当前有效且处于活动状态的选择；首次导入的 Skill 基线也可以被选中，但这并不意味着已经测得改进。相关实例必须通过 `task-mcp` / `workspace-task-mcp` 投递 Skill 附件。所有父模板的材料都会累积到子实例中；选择材料不会扩大父级权限，容量不足时会拒绝整次准备。

```bash
ergora run development prepare my-project --definition ./task.json --revision PROJECT_REVISION
ergora run development preview my-project --definition ./task.json --revision PROJECT_REVISION
ergora run development create my-project --definition ./task.json --revision PROJECT_REVISION --prepare-sha256 PREPARE_SHA --preview-sha256 PREVIEW_SHA
ergora run development show my-project TASK_ID
```

在“正式任务”中选中已创建的记录，展开“冻结项目资料与派生根来源”，即可查看原始记忆正文、来源、有效期以及精确的 Skill 身份。该区域读取的是任务归档，而不是当前活动材料。

以上步骤建立的是冻结契约。随后需另行[提交原运行](../development/run-and-recover.md)，并在任务等待批准时[阅读并显式批准精确计划](../development/design-and-approval.md)。已创建的任务携带其原始完整材料；后续的记忆修订、过期、删除、Skill 回退或新工作流版本都不会在执行期间替换它们。Skill 附件保留在冻结包中，记忆正文则在上下文 JSON 中通过 JSON 转义保留其原始 Unicode 与换行符。

如果来源在准备之后、首次创建之前发生变化，旧选择会被拒绝。请先读取原创建记录；如果尚未保存创建意图，请显式选择当前材料并以新任务 ID 重新准备。若已存在待决意图，请按原 ID / 意图 SHA 恢复，切勿用当前材料重新编译原任务或重置其预算。遇到未知响应时同样必须先读取原记录，并遵循独立的[创建 / 提交恢复](../development/tasks.md)流程；不要依据页面提示推断执行状态。

如需撤回某项改进：对 Skill 使用带理由的 `skill rollback` 回到先前活动版本；对记忆使用 `restore` 将历史正文作为新修订追加；对工作流则为新任务改选旧的精确 manifest。三者的修订规则相互独立，每次操作后请重新读取当前状态。不要将合成评分器、模型的 approve 决定或成功导入视作真实质量、训练性能或外部资源可用性的证明。

后端配置与实际模式准入遵循 [Agent 配置](../agents/configuration.md)与[后端选择](../agents/backends.md)。静态选择、身份认证与实际被接受的任务始终是相互独立的检查。

继续阅读：[生成来源绑定的复盘候选](retrospectives.md) · [评价并采用 Skill 候选](skills-and-evaluation.md) · [准备任务的冻结组合](../development/preparation.md)。
