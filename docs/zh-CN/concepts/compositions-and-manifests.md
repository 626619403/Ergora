# 工作流组合与冻结清单

[English](../../concepts/compositions-and-manifests.md) · 简体中文 · [文档索引](../../README.zh-CN.md)

工作流组合将多个专家 Agent 与子工作流编排为带版本的有向无环图（DAG）。冻结清单（manifest）会在任何任务执行之前，把展开后的完整图锁定为不可变目录。

## 三类图关系

每份组合定义都由三种显式关系构成：

1. **结构继承**：父工作流将完整说明、Skill 与上下文向下传递给全部后代节点。
2. **控制依赖（`depends_on`）**：依赖边规定上游阶段完成后下游节点才能启动。
3. **命名数据端口（`inputs` 与 `outputs`）**：端口精确指明哪些上游输出喂给下游阶段。

```mermaid
flowchart LR
  Task["输入：task"] --> Flow["flow（ergora-training-flow-map@1.1.1）"]
  Flow -->|"端口：flow.result"| Analysis["analysis（ergora-training-analysis@2.2.3）"]
  Analysis -->|"端口：analysis.result"| Kernel["kernel（ergora-kernel-assessment@1.2.1）"]
  Flow -->|"端口：flow.result"| Measure["measurement（ergora-measurement-review@2.0.2）"]
  Analysis -->|"端口：analysis.result"| Measure
  Kernel -->|"端口：kernel.result"| Measure
  Measure --> Gather["gather（join: all）"]
```

## 预览、冻结与核验

Ergora 不会凭预设名直接执行未经审阅的图。静态组合始终遵循三步锁定流程：

1. **预览（`ergora composition preview`）**：结合 `grant.json` 展开全部子节点，统计实例数与材料字节数，并输出 `preview_sha256`。
2. **冻结（`ergora composition freeze-manifest`）**：要求传入 `--preview-sha256 "$PREVIEW_SHA"`，生成包含全部固定定义与资源的完整清单目录。
3. **核验（`ergora composition verify-manifest`）**：离线重算清单摘要，确认磁盘内容未被修改。

## `demo-opt` 实操示例

在[新手入门指南](../getting-started.md)中，`ergora-training-proposal@4.2.17` 会展开出五个专家叶节点（`root/flow/map`、`root/analysis/design`、`root/analysis/profile`、`root/kernel/assess` 与 `root/measurement/review`）：

```text
preview_sha256: ea132672f669dff57028f8dfba98572fdb04d25b064f93059319b7821b60c66f
manifest digest: a5c00ba306b9174846950abb01c092f16d487fc16ad5ea8cb5c8c238a069c49d
execution_authorized: false
```

准备单个叶节点（`prepare-from-manifest ... root/flow/map`）会将编译后的约 `36` KiB 提示词与资源复制到独立输入目录（`$WORK_DIR/flow-input`）。此后修改 `task.json` 不会改变这份已冻结的输入目录。

## 静态清单与实时执行边界

冻结清单或核验输入目录不会运行上游端口、不会连接模型，也不会授予代码写权限。单叶 `run-input` 仅按你提供的任务正文执行所选叶节点；完整多阶段调度走正式任务契约。

## 延伸阅读

- [组合并冻结工作流](../definitions/workflows/compose.md)
- [工作流数据与执行合同](../definitions/workflows/contracts.md)
- [调用与检查冻结的工作流叶](../definitions/workflows/leaf-calls.md)
