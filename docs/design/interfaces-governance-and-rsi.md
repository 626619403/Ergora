# Code organization, automated governance, and recursive self-improvement

English · [简体中文](../zh-CN/design/interfaces-governance-and-rsi.md) · [Documentation](../README.md) · [Design philosophy](overview.md)

Good architecture survives its first prototype only if the code layout makes the right boundaries obvious and automated tests stop accidental shortcuts before they merge. And a multi-agent engineering system reaches its full potential only when it can systematically learn from its own execution telemetry without losing rigor.

This final chapter explains why Ergora's source tree is split into 14 strict subpackages, how its transport interfaces stay thin, how CI enforces architectural elegance automatically, and how the dual-loop Recursive Self-Improvement (RSI) Observer evolves workflows safely over time.

## Why the codebase is organized into 14 subpackages

Every package under `src/ergora/` owns one clear responsibility along an upward dependency gradient:

```mermaid
flowchart TB
  Transport["Transport & UI (Top)\ninterfaces/ (CLI · TUI · HTTP · Zero-CDN Web Console)\nZero business logic · Shared application DTOs"]
  Domains["Domain & Lifecycle Owners\ndevelopment/ · training/ · campaigns/ · improvement/ · issues/ · operations/ · native/\nFormal delivery · Training cycles · Durable campaigns · Memory/Skills · Trackers · Backups"]
  Orchestration["Agent & Graph Orchestration\nagents/ · autopilot/\nBackend adapters · Unified task-mcp · Tool plugins · Sliding-window DAG & Owner Receipts"]
  Specs["Configuration & Immutable Definitions\nconfiguration/ · definitions/\nBindings · Routing · Strict JSON/YAML validation · Multi-version Skills/Agents/Workflows · CompositionSpec"]
  Base["Foundations (Bottom · Zero Outgoing Edges)\nstorage/ (Atomic files · SQLite · SHA-256 · URLs · Safe Git)\nruntime/ (Monotonic clocks · Process/GPU pool · Subreaper · Landlock)"]

  Transport --> Domains
  Transport --> Orchestration
  Domains --> Orchestration
  Orchestration --> Specs
  Specs --> Base
```

Why this exact split instead of a few giant "utils" and "core" modules?

- **Pure-transport `interfaces/`**: CLI, interactive TUI, HTTP API, and the local Obsidian Web Console all invoke the exact same application-service entrypoints. No domain module may ever import `ergora.interfaces`. Keeping transport thin ensures that a safety check added in `autopilot/engine.py` automatically protects CLI, TUI, and Web Console simultaneously.
- **Zero-CDN, deterministic UX**: The Web Console (`src/ergora/data/console/`) forbids external CDNs, inline HTML event handlers, and unsafe DOM injection; CLI commands share uniform `--format json` and Claim-Check `--compact` handles (replacing bulky inline text with compact `{path/name, sha256, bytes}` or `{last_run_id, output_sha256}` references while keeping default JSON backwards-compatible), display full 16-character `decision_id` values so operators can copy directly into `autopilot decide`, and expose bounded `status` summaries without triggering full receipt replays on every poll.
- **Explicit write-ownership gateways**: Instead of letting five modules touch Temporal workflows, GPU leases, or external issue trackers directly, each mutating boundary has one single gateway enforced by `_AUTHORITATIVE_WRITE_GATES` in `tests/test_architecture_boundaries.py` (blocking direct, relative, aliased, `getattr`, `importlib.import_module`, and wildcard `*` bypasses).
- **Two-tier information architecture ([ADR 0007](../architecture/decisions/0007-agent-harness-and-two-tier-documentation.md))**: Human decision documents stay compact and high-signal (`AGENTS.md` <= 150 lines, active plans <= 16 KB, handoffs <= 6 KB), while raw SHAs, timings, and verbatim logs live in machine-audit artifact directories linked by reference.
- **Two-tier dependency discipline**: Core `[project].dependencies` stays locked to `PyYAML` and `jsonschema`. Optional capabilities (`fastapi`, `temporalio`, `mcp`, `rich`) degrade cleanly and fail visibly when requested without being installed.

## Architecture as executable governance

Documentation alone cannot stop architectural drift. Ergora turns its design rules into fast, deterministic tests executed on every change (see [ADR 0007](../architecture/decisions/0007-agent-harness-and-two-tier-documentation.md) and [ADR 0008](../architecture/decisions/0008-subpackage-topology-and-write-ownership-gates.md)):

| Governance gate | What it enforces | Why it matters |
|---|---|---|
| **Static topology & cycle ratchets** | `storage/` and `runtime/` zero outgoing edges; `interfaces/` top-only; zero cross-package `_private` imports; monotonic Tarjan SCC and package-cycle ratchets; sealed `GATE_SOURCES` stdlib isolation (`-P -S`). | Makes accidental coupling fail immediately in seconds rather than months later. |
| **AST write-ownership gates** | Verifies that mutating Temporal updates, workspace runs, tracker writebacks, and backup/service controls route exclusively through declared gateway modules. | Guarantees single-owner state transitions across human and AI contributors alike. |
| **Complexity & typing ratchets** | Deep Ruff rules (`max-statements = 100`, `C901`, `PLR0911–0915`) plus monotonically expanding Pyright `basic` and `standard` targets. | Keeps modules deep and readable instead of accreting unmaintainable megafunctions. |
| **Bilingual & hygiene verification** | 1-to-1 English and Simplified Chinese page parity, matching heading hierarchies, zero broken links, strict `mkdocs build --strict`, Vale glossary checks, and automated Git + ZIP scanning for leaked host paths or internal markers. | Keeps public documentation trustworthy, current, and free of private leaks. |
| **SLSA "Build Once, Promote Artifact" CI** | One deterministic `build` job pins `SOURCE_DATE_EPOCH` and `PYTHONHASHSEED=0` to produce a single wheel plus `wheel-provenance.json`; all Linux and sharded Windows matrix jobs install and test that exact wheel (plus native Windows PowerShell installer verification). | Eliminates wheel-hash drift between test and release artifacts and catches cross-platform failures early. |

## Recursive self-improvement (RSI): why naive self-editing fails

Every real engineering workflow exposes friction over time: a leaf prompt misses a hardware edge case, a specialist leaf runs too slowly at `max` effort, a multi-leaf workflow wastes context budget, or a framework corner case surfaces under load.

Attaching a **highest-capability Observer** to learn from runs and continuously improve the workflow is the natural path to genuine RSI—**provided you avoid four fatal failure modes of naive inline self-editing**:

1. **Mid-run contamination**: If an Observer edits prompts, Skills, or framework code *while a task is running*, causal attribution collapses—you cannot tell whether a metric changed because of the code under test or because the workflow mutated underneath it, and a bad edit can crash the live task.
2. **Self-certification and prompt bloat**: An LLM that both edits a prompt and grades its own edit drifts toward stuffing single-task hacks into prompts (overfitting and sprawl) or quietly loosening review gates to manufacture higher pass rates.
3. **Critical-path latency and quota burn**: Running the strongest model synchronously after every small step stalls the main task and multiplies token cost.
4. **Conflated blast radii**: Tuning a leaf's `effort` is low-risk; modifying Ergora's Python runtime requires full test suites and CI. Both cannot share one mutation channel.

## The dual-loop RSI Observer architecture

Ergora models RSI as an optional, orthogonal meta-plane (**`observer_mode: off | shadow | propose | ratified-rsi`**) built on three interlocking pillars: **an asynchronous read-only Observer, four stratified mutation tiers, and an independent benchmark ratchet**.

```mermaid
flowchart TB
  Run["Primary Workflow Run\n(Frozen manifest · Unmodified during execution)"]
  Telemetry["Structured Telemetry & Outcomes\nevents.jsonl · prompt_budgets · falsified_constraints\nleaf receipts · MFU / latency / pass-rate metrics"]
  Observer["Async High-Capability Observer (Read-Only Sidecar)\nTriggered at round or run boundaries · Zero write access to live run"]

  subgraph Tiers["Four Stratified Proposal Tiers (Smallest Blast Radius First)"]
    L1["L1 · Routing & Budget Config\nnode_overrides (effort/mode), budgets, selection"]
    L2["L2 · Skill & Prompt Polish\nAnti-sprawl byte budget (additions must compress dead weight)"]
    L3["L3 · Workflow Topology\nNew versioned candidate (<id>/<new_version>/)"]
    L4["L4 · Framework Code PR\nStructured defect + minimal repro test + patch PR (CI-gated)"]
  end

  Ratchet["Independent Benchmark Ratchet\nFixed suite of historical similar tasks\nChecks: Effectiveness up · Cost/Latency down · Zero gate relaxation"]
  Promote["Ratchet Promote\nAdopt candidate & update baseline"]
  Reject["Discard & Remember\nAppend failure reason to Observer memory"]

  Run --> Telemetry
  Telemetry --> Observer
  Observer --> L1
  Observer --> L2
  Observer --> L3
  Observer --> L4
  L1 --> Ratchet
  L2 --> Ratchet
  L3 --> Ratchet
  L4 -. "Full CI + independent review" .-> Promote
  Ratchet -- "strictly beats baseline" --> Promote
  Ratchet -- "regresses or bloats" --> Reject
  Reject -. "prevent repeat mistakes" .-> Observer
```

### How each pillar keeps RSI safe and compounding

- **Asynchronous read-only runtime sidecar**: The Observer runs out-of-band at round or run boundaries using the template's highest-capability model. It never blocks the critical path and never mutates the active run. Inside a `LoopNode`, it may emit bounded advisory signals solely for the *next* round (for example, lowering effort on a slow leaf or pinning a newly observed hardware memory ceiling as a hard constraint).
- **Four stratified proposal tiers**:
  - **L1 (Routing & Budgets)**: Adjusts `node_overrides`, budgets, or specialist selection—instant, reversible, lowest risk.
  - **L2 (Skills & Prompts)**: Bounded diffs governed by a strict **anti-sprawl byte ceiling**—adding a rule requires compressing or deleting redundant prose so prompts grow sharper, not fatter.
  - **L3 (Workflow Topology)**: Emits a new immutable versioned candidate under `<id>/<new_version>/` via multi-version presets, leaving the baseline intact for clean A/B comparison.
  - **L4 (Framework Source)**: Produces only a structured defect report, minimal reproduction test, and candidate patch PR that must pass non-editable wheel qualification, Portability CI, and independent code review—never live hot-patching.
- **Independent benchmark ratchet**: Every L1–L3 candidate is treated as untrusted until evaluated on a fixed replay/holdout suite of similar historical tasks across three hard axes: **task effectiveness** (higher MFU gain or bug detection rate), **efficiency** (lower wall-clock time and token cost), and **safety/non-regression** (zero loosened review gates, zero prompt bloat). Candidates promote only when they strictly beat the baseline; rejected ideas are recorded in the Observer's failure memory so the system compounds genuine engineering improvements instead of repeating failed meta-edits.
