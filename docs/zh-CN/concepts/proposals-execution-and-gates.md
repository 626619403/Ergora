# 提案、执行与证据门禁

[English](../../concepts/proposals-execution-and-gates.md) · 简体中文 · [文档索引](../../README.zh-CN.md)

Ergora 将多 Agent 协作拆分为三项独立权限：提出方案、执行运行与批准结果。任何 Agent 消息本身都不能批准代码或放行实验。

## 三权分离模型

| 阶段 | 执行主体 | 权限边界 | 产出物 |
|---|---|---|---|
| 1. 提案 | 只读专家 Agent | `write: []`、`shell: false`、`formal_execution_authorized: false` | 参考性流程图、方案与审查报告（`training-flow-map`） |
| 2. 执行 | 已登记可信运行器或六阶段执行器 | 仅在固定预算内运行单份显式批准的 manifest | 候选分支、配对 AB/BA 运行与内容寻址证据包 |
| 3. 门禁与采用 | 独立检查 + 人类操作员 | 按精确 SHA-256（`evidence_sha256`）审阅归档证据 | `ELIGIBLE_FOR_HUMAN_REVIEW` 回执及显式人工采用或拒绝 |

```mermaid
flowchart LR
  Prop["1. 提案（只读专家 Agent）"] -->|"显式合同批准"| Exec["2. 执行（可信运行器）"]
  Exec -->|"内容寻址证据包"| Gate["3. 独立门禁（perfctl / 可信检查）"]
  Gate -->|"ELIGIBLE_FOR_HUMAN_REVIEW"| Human["4. 人类按精确 SHA-256 决定"]
  Human -->|"拒绝 / 负结果"| Neg["保留归档与 negative-results.jsonl"]
```

![Ergora 职责分离与可信门禁终端示范](../../assets/demos/gates-and-contracts.svg)

## 五层证据边界

切勿混淆不同层级的输出。`demo-opt` 旅程完整覆盖全部五层：

1. **模板合同文件**：`ergora workflow templates copy` 复制出的占位文件。
2. **冻结提案合同**：不可变清单摘要（`175e48df...`，`execution_authorized: false`）。
3. **静态准入回执**：`check-input` 核查提示词体积与权限上限，不调用模型。
4. **参考性模型回执**：`run-input` 加 `run graph leaf` 返回绑定 `source_sha256` 与 `baseline_sha256` 的经核验 `training-flow-map`，仓库零修改。
5. **实测证据与人工采用**：合成 CPU 演示（`perfctl.py gate`）仅证明格式与确定性复算（`quality_assessment: NOT_EVALUATED`、`promotion_approved: false`）；真实 GPU 采用必须依赖真实配对运行、独立质量检查与显式人工批准。

## 保留负结果记录

失败运行与被否决的优化候选会保存在保留本地归档与 `negative-results.jsonl` 中。完整记录失败原因可避免后续轮次与新专家会话重复无效尝试。

## 延伸阅读

- [把专家提案转为实验合同](../training/proposals.md)
- [读取训练证据并批准精确结果](../training/evidence-and-approval.md)
- [读取原始证据并导出精确候选](../development/evidence-and-export.md)
