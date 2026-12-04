# Design philosophy and first principles

English · [简体中文](../zh-CN/design/overview.md) · [Documentation](../README.md) · [Framework tour](../architecture/framework-tour.md)

Most multi-agent frameworks start from a chat loop: put several LLMs in a room, hand them shell tools, pass text back and forth, and hope the final answer is right. That model works for short demos, then breaks down on real software delivery and multi-GPU training optimization. Prompts drift silently, models self-certify untested guesses, crashes trigger duplicate side effects, large logs overflow context windows, and upgrading one shared prompt breaks twenty downstream workflows.

Ergora is designed from the opposite direction. It treats multi-agent engineering as a **verifiable systems problem**: small immutable primitives at the bottom, orthogonal contracts in the middle, strict separation between control and data, and explicit human or benchmark-ratcheted authority at the top.

This design guide walks through Ergora from the smallest storage and safety primitives up to multi-backend execution, crash recovery, code governance, and recursive self-improvement (RSI). Each chapter explains not only *how* a layer works, but *why* its interfaces are shaped that way and *why* certain tempting shortcuts are deliberately refused.

## The six first principles

Every major interface in Ergora traces back to six architectural invariants.

1. **Immutability before execution**: Static assets (Skills, Agents, Workflows, and compiled manifests) are content-addressed by SHA-256 and frozen before any model runs. Live execution never mutates definitions in place.
2. **Separation of work, evidence, and acceptance**: Producing a patch, kernel, or optimization proposal never grants authority to accept it. Execution produces verifiable evidence; independent read-only verifiers or benchmark ratchets judge that evidence; promotion is an explicit, separate transition.
3. **Fail-closed authority and single write-ownership**: Ambiguous state, empty reviewer sets, missing receipts, or unrecognized configuration keys fail closed rather than silently falling back. Every state-mutating boundary (Temporal updates, GPU leases, tracker writebacks, owner receipts) has exactly one authoritative gateway enforced by static AST tests.
4. **Control plane separated from data plane**: The control plane exchanges compact, schema-validated JSON and content hashes. Large diffs, profiling logs, source files, and multimodal tensors travel over content-addressed `ArtifactRef` handles and read-only MCP resource namespaces instead of stuffing unbounded text into prompts or state files.
5. **Orthogonal, composable primitives (`1 -> 2 -> N`)**: Inspired by `torch.nn.Module`, Ergora composes small reusable units—Skills, atomic single-Agent units, pure-work or pure-review sub-workflows, and outer durable loops—through explicit contracts rather than monolithic templates. Adding the second or twentieth tool, backend, preset version, or node parameter should require declaring data, not rewriting core orchestration.
6. **Stratified, ratcheted self-improvement**: Workflows and Skills improve through an asynchronous, read-only high-capability Observer that proposes bounded changes across four risk tiers and promotes them only when they beat the baseline on an independent evaluation suite.

## From smallest primitive to whole system

The architecture stacks six clean layers. Lower layers know nothing about higher layers; `storage/` and `runtime/` have zero outgoing imports to the rest of Ergora.

```mermaid
flowchart TB
  L0["Layer 0 · Foundations\nstorage/ & runtime/ (zero outgoing package edges)\nAtomic I/O · Content SHA-256 · URL/YAML guards · Monotonic clocks · Process & GPU leases"]
  L1["Layer 1 · Immutable Definitions & Composition\nconfiguration/ & definitions/\nMulti-version Skills/Agents/Workflows · Offline lock/sync · CompositionSpec -> Frozen Manifest"]
  L2["Layer 2 · Execution & Data Plane\nagents/ & autopilot/\nPer-leaf mode & effort overrides · Unified read-only task-mcp · ArtifactRef · ExecutionDriver · Black-box Tools · LoopNode"]
  L3["Layer 3 · Authority, Evidence & Domain Engines\ndevelopment/ · training/ · campaigns/ · improvement/ · issues/\nHash-chained Owner Receipts · Transactional Outbox · 3-tier evidence trust · Durable Temporal cycles"]
  L4["Layer 4 · Pure-Transport Control Plane\ninterfaces/ (CLI · TUI · HTTP · Zero-CDN Web Console)\nShared application DTOs · Claim-Check --compact · Bounded status views"]
  L5["Meta-Plane · Governance & Recursive Self-Improvement (RSI)\nExecutable architecture ratchets · Single-wheel CI · Async Read-Only Observer -> Benchmark Ratchet"]

  L0 --> L1
  L1 --> L2
  L2 --> L3
  L3 --> L4
  L2 -. "telemetry & receipts" .-> L5
  L3 -. "outcomes & failures" .-> L5
  L5 -. "ratcheted L1-L4 proposals" .-> L1
```

## Why we support X—and deliberately refuse Y

A framework's real character shows most clearly in what it refuses to allow. The table below summarizes the core trade-offs that keep Ergora predictable as workflows grow.

| Choice Ergora supports | Shortcut Ergora deliberately refuses | Why this boundary makes the system stronger |
|---|---|---|
| Immutable versioned bundles (`<id>/<version>/`) and offline `workflow lock`/`sync` | In-place prompt mutation or silent network downloads at run start | Prevents one shared leaf edit from breaking twenty downstream workflows and guarantees air-gapped reproducibility. |
| Explicit per-leaf `mode` and `effort` via `routing.node_overrides` | Forcing every backend to implement every mode, or silently downgrading modes mid-run | Heterogeneous CLIs have real capability differences; explicit per-leaf routing unlocks the best of each backend while keeping every leaf's evidence source auditable. |
| Acyclic inner DAGs wrapped by an explicit durable outer `LoopNode` | Arbitrary cycles inside a single static workflow graph | Keeps every single-round graph statically inspectable, budgetable, and deadlock-free while enabling 30–200 round iterative optimization with rolling compaction. |
| Read-only verification from frozen disk originals and non-empty required reviewers | Trusting cached `state.json` projections or letting `all([]) == True` auto-approve | Eliminates projection-tampering and empty-reviewer bypasses by construction. |
| Declarative black-box tool plugins (`tool-definition.json`) with controlled `Agent -> Tool` edges | Hardcoding each external profiler/compiler across eight core Python files | Turns onboarding the next black-box tool into a declarative manifest with deterministic caching and sandbox isolation. |
| Asynchronous read-only RSI Observer gated by an independent benchmark ratchet | Letting an inline agent hot-edit prompts or framework code mid-execution | Preserves clean causal attribution during a run and stops self-certification, prompt sprawl, and single-task overfitting. |
| Content-addressed `ArtifactRef` and read-only MCP namespaces (`list`/`read`) | Dumping raw 200 KB diffs, logs, or binary tensors into `prompt.txt` and `state.json` | Keeps control-plane state tiny, prevents prompt truncation, and preserves KV prefix cache hit rates across rounds. |
| Executable AST and topology ratchets in CI | Relying on manual code-review reminders for layering and write ownership | Ensures architectural elegance does not erode after hundreds of commits and multiple contributors. |

## Reading map

Follow the chapters in order to build the full mental model from the ground up:

| Chapter | Focus | Key questions answered |
|---|---|---|
| [1. Design philosophy](overview.md) | First principles and global trade-offs | Why Ergora exists, why naive agent loops fail, and what invariants govern every layer. |
| [2. Storage and safety foundations](storage-and-identity.md) | Layer 0 primitives (`storage/`, `runtime/`) | Why `storage/` and `runtime/` have zero outgoing dependencies, how atomic durability and symlink/GPU/clock safety work, and when locks must be short versus held as OS fences. |
| [3. Modular composition](composition-and-definitions.md) | Skills, Agents, Workflows, and compilation | How `nn.Module`-style composition, three orthogonal contracts, multi-version presets, `CompositionSpec`, and three-layer prefix-cached prompts fit together. |
| [4. Execution and data plane](execution-and-data-plane.md) | Routing, `task-mcp`, `ArtifactRef`, tools, and `LoopNode` | When to use `read` versus `text-only`, why per-leaf mode beats whole-graph locking, how unified read-only MCP and durable loops work. |
| [5. Authority, evidence, and recovery](authority-evidence-and-handoff.md) | Receipts, outbox recovery, and trust tiers | How hash-chained Owner Receipts, Transactional Outbox idempotency, capability predicates, and single-leaf scope envelopes guarantee trustworthy outcomes. |
| [6. Code organization, governance, and RSI](interfaces-governance-and-rsi.md) | 14 subpackages, CI ratchets, and RSI Observer | Why the codebase is split into 14 subpackages, how automated governance protects elegance, and how the dual-loop RSI Observer improves future tasks safely. |
