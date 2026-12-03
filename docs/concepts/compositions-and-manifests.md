# Compositions and Manifests

English · [简体中文](../zh-CN/concepts/compositions-and-manifests.md) · [Documentation](../README.md)

A Workflow composition arranges specialist Agents and child Workflows into a versioned directed acyclic graph (DAG). A frozen manifest locks that expanded graph into an immutable directory before any task runs.

## Three graph relationships

Every composition combines three explicit relationships:

1. **Structural inheritance**: Parent Workflows pass complete instructions, Skills, and context down to every descendant node.
2. **Control dependencies (`depends_on`)**: Edges define which upstream stages finish before downstream nodes start.
3. **Named data ports (`inputs` and `outputs`)**: Ports name exactly which upstream outputs feed each downstream stage.

```mermaid
flowchart LR
  Task["Input: task"] --> Flow["flow (ergora-training-flow-map@1.1.2)"]
  Flow -->|"port: flow.result"| Analysis["analysis (ergora-training-analysis@2.2.5)"]
  Analysis -->|"port: analysis.result"| Kernel["kernel (ergora-kernel-assessment@1.2.2)"]
  Flow -->|"port: flow.result"| Measure["measurement (ergora-measurement-review@2.0.4)"]
  Analysis -->|"port: analysis.result"| Measure
  Kernel -->|"port: kernel.result"| Measure
  Measure --> Gather["gather (join: all)"]
```

## Preview, freeze, and check

Ergora never executes an unreviewed graph directly from a preset name. Every static composition follows a three-step lock:

1. **Preview (`ergora workflow preview`)**: Expands all child nodes against your `grant.json`, computes total instances and material bytes, and prints `preview_sha256`.
2. **Freeze (`ergora workflow freeze-manifest`)**: Requires `--preview-sha256 "$PREVIEW_SHA"` and writes a complete manifest directory containing every pinned definition and asset.
3. **Check (`ergora workflow verify-manifest`)**: Recomputes the manifest digest offline to show that nothing changed on disk.

## Concrete `demo-opt` example

In the [Getting Started guide](../getting-started.md), `ergora-training-proposal@4.2.19` expands to five specialist leaves (`root/flow/map`, `root/analysis/design`, `root/analysis/profile`, `root/kernel/assess`, and `root/measurement/review`; inspect current packaged versions with `ergora workflow presets`):

```text
preview_sha256: 6b744d5d9c63fc990cb9a8fe79ce69156f313d720d9d549cf90f1cbf50bb9b0e
manifest digest: 175e48dfa02b391f4e29eedc76cafe81968f35307e0f6139e718d35a1beba630
execution_authorized: false
```

Preparing one leaf (`prepare-from-manifest ... root/flow/map`) copies the compiled `40`-KiB prompt and assets into a self-contained input directory (`$WORK_DIR/flow-input`). Editing `task.json` later does not change that frozen input directory.

## Static manifests vs live execution

Freezing a manifest or checking an input directory does not run upstream ports, contact models, or authorize code edits. Single-leaf `run-input` runs only the selected leaf against the task body you supply. Full multi-stage scheduling uses formal task contracts.

## Next reading

- [Compose and freeze a workflow](../definitions/workflows/compose.md)
- [Workflow data and execution contracts](../definitions/workflows/contracts.md)
- [Invoke and inspect one frozen workflow leaf](../definitions/workflows/leaf-calls.md)
