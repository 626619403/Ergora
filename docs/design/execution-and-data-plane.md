# Execution and data plane: routing, read-only protocols, and durable loops

English · [简体中文](../zh-CN/design/execution-and-data-plane.md) · [Documentation](../README.md) · [Design philosophy](overview.md)

Once a manifest is frozen, execution faces four classic engineering challenges: vendor CLIs expose asymmetric tool capabilities, large artifacts overflow text prompts, black-box external tools resist hardcoded adapters, and real optimization tasks require dozens of feedback rounds rather than a single pass.

This chapter explains how Ergora designs its execution layer and data plane to stay flexible across heterogeneous backends, multimodal artifacts, black-box tools, and long-horizon loops without sacrificing auditability.

## Why per-leaf `mode` and `effort` beat whole-graph locking

Different vendor CLIs naturally excel at different roles and expose different native sandboxes. For example, Codex natively integrates read-only MCP (`task-mcp`), whereas Antigravity CLI provides native Landlock-guarded workspace inspection (`readonly-tools`) and high-reasoning planning/review.

Locking an entire workflow graph to one global `mode` and one global `effort` creates two severe failures:

1. **Lowest-common-denominator collapse**: Mixing Codex and Antigravity leaves in one workflow forced every leaf down to `text-only`, even the exploration leaves that most need on-demand file reading.
2. **Latency and quota waste**: When a single synthesis or review leaf requires `max` reasoning, forcing a lightweight inventory leaf up to `max` wastes minutes of silent thinking on trivial scanning.

Ergora resolves both through one extensible per-leaf override table—**`routing.node_overrides`** keyed by compiled leaf path:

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

Why shape the interface as `node_overrides[leaf_path] -> object` instead of flat `leaf_efforts` or `leaf_modes` maps?

- **Zero schema thrashing (`1 -> 2 -> N`)**: Adding future per-leaf controls (`model`, `thinking_budget`, `temperature`, `seed`) adds keys inside the same node object without inventing parallel top-level maps or competing precedence rules.
- **Fail-closed honesty**: Unknown leaf paths or leaves pruned by `specialist_selection` fail immediately at admission; each leaf's effective `mode` is validated against its backend and OS and recorded explicitly in admission and receipts so frozen-snapshot reads (`text-only`, `task-mcp`) and live-checkout reads (`readonly-tools`) are never confused.
- **Right mode for the right leaf role**:

| Leaf role | Preferred mode | Why |
|---|---|---|
| Code exploration, large diff review, profiling analysis | Read-only protocol (`task-mcp` or `readonly-tools`) | Reads files on demand without manual `source_excerpts` curation or prompt overflow. |
| Pure synthesis, decision voting, blind audit | `text-only` | Single-turn execution (3–5x faster, zero wandering tool loops) and strict cognitive isolation so reviewers see only the submitted evidence packet. |
| Native Windows or pure HTTP/non-tool models | `text-only` | Zero OS-sandbox or MCP-server dependencies; deterministic single-file `prompt.txt` fallback everywhere. |

## Unified read-only resource protocol (`task-mcp`)

Maintaining a custom native sandbox for every new vendor CLI does not scale. Ergora's long-term read-only data plane therefore converges on **`task-mcp`**: an ephemeral, strictly read-only local MCP server (`ergora_task`) exposing only `list` and paginated `read` over virtual URIs—zero shell, zero writes, zero network, and zero host path disclosure.

```mermaid
flowchart LR
  Leaf["Read-only Agent Leaf\n(Codex · Claude · Antigravity · DeepSeek)"]
  MCP["ergora_task MCP Server\nlist(prefix, cursor) · read(uri, offset, limit)\nO_PATH/O_NOFOLLOW · SHA-256 verified · Read audit receipts"]
  NS1["skill/\nDeclared Skill references"]
  NS2["operator-evidence/\n0001/<sha256>.txt (ordered, collision-free)"]
  NS3["repo/\nBounded read-only repository view"]
  NS4["artifact/\nLarge content-addressed outputs"]

  Leaf <--> MCP
  MCP --> NS1
  MCP --> NS2
  MCP --> NS3
  MCP --> NS4
```

Key design details that prevent subtle bugs:

- **Ordered content-addressed URIs**: Operator `--evidence-file` uploads discard host paths at intake, so `a/report.md` and `b/report.md` share the same basename. Addressing them as `operator-evidence/0001/<sha256>.txt` separates display names from identity and prevents same-basename or duplicate-content collisions.
- **Explicit non-definition provenance**: The scope schema distinguishes non-definition resource kinds (`operator_evidence`, `repo`, `artifact`) from Agent/Workflow definition resources so prompt-inline classifiers never confuse index-only MCP evidence with inline prompt text.
- **Versioned `render_policy`**: `task-mcp` leaves receive a compact SHA-256 index in the prompt (saving hundreds of kilobytes of headroom) while `text-only` leaves receive full inline bytes; binding `render_policy` in the run's opening state guarantees resumed historical runs never drift.

## Control plane vs data plane: `ArtifactRef` and `ExecutionDriver`

Passing 50 MB profiling traces, rendered images, video frames, or model checkpoints through JSON `result` strings or `state.json` crashes both LLM context limits and storage limits. Ergora separates the **control plane** from the **data plane**:

- **`ArtifactRef`**: Large or binary/multimodal outputs are written once to content-addressed object storage (local reflink/CAS, NFS, or S3) and referenced across graph ports by a tiny typed handle: `{artifact_id, uri, media_type, sha256, size_bytes, schema_ref?}`. Control files stay kilobytes wide while data scales to gigabytes.
- **Pluggable `ExecutionDriver`**: Instead of forcing every backend to implement synchronous local `Popen` with a 3,600-second ceiling, Ergora separates backend semantics from transport execution:
  - `SubprocessCliDriver`: Local interactive or batch CLIs with heartbeat monitoring.
  - `HttpApiDriver`: Direct stateless/streaming model APIs (including multimodal `ContentPart[]` payloads).
  - `AsyncRemoteJobDriver`: `submit / poll / cancel / fetch_artifacts` with a persisted external `JobHandle`, freeing local threads and surviving controller crashes across multi-hour cluster inference or diffusion sampling runs.

## Black-box tool plugins and durable `LoopNode`

### Declarative black-box tools (`tool-definition.json`)

Real engineering workflows routinely invoke external black-box tools—GPU profilers, kernel generators (`ForgeKernel`), static hotspot analyzers (`review.hotspots`), benchmark harnesses, and verifiers. Hardcoding each tool across eight core modules breaks `1 -> 2 -> N` extensibility.

Ergora models every black-box tool through an immutable **`tool-definition.json`** contract declaring:

- `capability`, `input_schema`, and `output_schema`;
- Read-only input mounts, declared output artifact paths, `env_allowlist`, and sandbox policy;
- Deterministic failure taxonomy (`user_error` vs `transient_infra` vs `fatal_auth`) and content-addressed caching keyed by `(tool_digest, env_digest, args, input_digests)`;
- Controlled **`Agent -> Tool` data edges** governed by project capability policy and pluggable `JobRunner` targets (`local`, `container`, `ssh`, `slurm`, `k8s-job`).

### Acyclic inner graphs + durable outer `LoopNode`

Why forbid arbitrary cycles inside a static workflow DAG when optimization requires 30–200 rounds of iteration? Because arbitrary inner cycles make static permission checking, budget sizing, and deadlock detection intractable.

Ergora gets the best of both worlds with a **two-level graph model**:

```mermaid
flowchart LR
  State["Externalized Loop State\nBest candidate · Metric ledger · Falsified hardware constraints"]
  Inner["Acyclic Inner DAG (1 Round)\nPropose -> Micro-bench / Tool -> Measure -> Review"]
  Gate["Deterministic Falsification Ratchet\nBeat baseline + invariants?"]
  Keep["Promote & Commit\nUpdate best pointer"]
  Revert["Rollback & Compact\nRecord falsified constraint"]

  State --> Inner
  Inner --> Gate
  Gate -- "pass" --> Keep
  Gate -- "fail" --> Revert
  Keep -- "continue_as_new / next round" --> State
  Revert -- "continue_as_new / next round" --> State
```

- **Inner round graph stays strictly acyclic**: Every single round remains statically auditable, compilable, and budget-checked.
- **Outer `LoopNode` provides durable iteration**: Backed by Temporal `continue_as_new` (eliminating event-history caps), typed state reducers (`best_by_metric`, `topk_population`), **rolling context compaction** (keeping recent $k$ rounds verbatim + a structured ledger of compact `experiment_cards` and `falsified_constraints` + on-demand `ArtifactRef` readback), multi-dimensional budgets (wall time, GPU-hours, tokens, tool calls), and automatic rollback on regression.
