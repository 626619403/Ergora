# Modular composition: Skills, Agents, Workflows, and compilation

English · [简体中文](../zh-CN/design/composition-and-definitions.md) · [Documentation](../README.md) · [Design philosophy](overview.md)

A common trap in agent frameworks is treating a workflow as one monolithic prompt file or one hardcoded Python script. The moment you need to swap a reviewer, add a specialist branch, reuse one coding Skill across five workflows, or upgrade a vendor model name, you end up cloning the entire template and maintaining dozens of diverging copies.

Ergora solves this by treating agent orchestration like **`torch.nn.Module`**: small, self-contained, versioned building blocks that compose hierarchically through explicit interfaces and compile down into one immutable, verifiable execution artifact.

## The `nn.Module` hierarchy of building blocks

Every composable object in Ergora sits at a clean level of granularity:

```mermaid
flowchart LR
  Skill["Skill\nReusable methodology & rules\n(SKILL.md + optional references/)"]
  Agent["Atomic Agent\nRole + Instructions + Skills + Permissions\n(Can run solo as a 1-node unit)"]
  Sub["Sub-Workflow\nReusable pure-work, pure-review,\nor specialist fan-out module"]
  Root["Root Workflow / CompositionSpec\nDeclarative wiring, slot binding,\nand node selection"]
  Manifest["Frozen Composition Manifest\n(schema_version: 1 · exact SHA-256 tree)"]

  Skill --> Agent
  Agent --> Sub
  Agent --> Root
  Sub --> Root
  Root -- "compile & freeze" --> Manifest
```

Why does every level exist?

- **Skills** capture reusable engineering discipline (evidence contracts, review checklists, bug-diagnosis methodology) independently of any single Agent or Workflow.
- **Atomic Agents** are first-class executable units. You do not need to wrap a single reviewer or helper inside a throwaway boilerplate workflow just to run it: `CompositionSpec` lifts a bare Agent directly into a single-leaf unit.
- **Sub-Workflows** package recurring multi-leaf patterns—for example, a four-leaf orthogonal review module (`architecture`, `code-quality`, `correctness`, `test-quality`), a pure-work implementation module, or a four-specialist performance fan-out—so higher-level workflows compose proven building blocks rather than re-declaring edges by hand.
- **Frozen Composition Manifests** are the single compiler output (`schema_version: 1`). Every downstream runtime—standalone graph, Autopilot, Development Task, or Training Cycle—executes against a frozen manifest whose full dependency tree is anchored by SHA-256.

## Three orthogonal contracts (and monotonic permissions)

Many orchestration systems tangle prompt text, execution order, data passing, and tool permissions into a single blob. Ergora keeps **four concerns strictly orthogonal** (see [ADR 0005](../architecture/decisions/0005-composable-workflows.md)):

1. **Definition inheritance (top-down context)**: Parent workflow instructions and Skills flow down to descendant leaves as read-only guidance, giving every leaf shared domain rules without duplicating text across child definitions.
2. **Control dependencies (`depends_on`)**: Define *when* a node may run (ordering and `all-join` synchronization) without conflating execution order with payload schemas.
3. **Named data ports (`inputs` / `outputs` / `fields`)**: Define *what* structured data flows from root inputs or upstream producers into each leaf, making data lineage explicit and verifiable.
4. **Monotonic narrowing permissions (`permissions` + `grant`)**: Permissions can only narrow as you move down the tree—**adding a Skill, context file, or sub-workflow never widens `write`, `shell`, or `network` authority**. A workflow declared with `write: []`, `shell: false`, `network: []` cannot accidentally gain shell access just because a newly imported sub-component asks for it.

Why separate these four? Because you can add a new review guideline without altering control flow, rewire a data edge without widening permissions, and audit security boundaries statically before a single token is spent.

## Multi-version content-addressed catalogs and offline lockfiles

In early flat-directory layouts (`data/presets/agents/<id>/`), only one version of a shared Agent could live in the repository at a time. Updating one widely reused Agent (such as an experiment designer or measurement reviewer) forced a cascade across 25+ parent workflow manifests and pinned example fixtures.

Drawing directly from **Nix**, **pnpm**, and **OCI content-addressed stores**, Ergora decouples logical catalog aliases from immutable versioned storage:

- **Multi-version storage (`data/presets/{agents,workflows}/<id>/<version>/`)**: Multiple immutable versions coexist side-by-side in both the shipped preset tree and the runtime `DefinitionLibrary` (`ID -> version -> SHA-256 digest`). Upgrading a shared leaf for a new workflow leaves historical workflows and examples untouched with zero cascading breakage.
- **Declarative offline lockfiles (`ergora workflow lock` / `sync`)**: A workflow's exact transitive closure of Skills, Agents, and sub-workflows is captured in a portable `workflow.lock.json` (`workflow-requirements`). `ergora workflow sync --source <local-dir-or-archive>` validates the full dependency tree and atomically publishes missing objects bottom-up without ever silently reaching out to the internet—preserving air-gapped supply-chain safety and Windows compatibility without symlinks.

## Declarative `CompositionSpec` and compile-time lowering

Whenever users want to adjust a template—swap one reviewer, enable 2 of 4 domain specialists, or combine a pure-work sub-module with an orthogonal review sub-module—writing a brand-new template from scratch creates massive maintenance sprawl.

Instead, Ergora provides a pure compile-time **`CompositionSpec`** layer (`definitions/composer.py`) supporting:

- **Bare-Agent lifting**: Run any single Agent as an atomic unit without boilerplate wrapper files.
- **Role- and port-checked `swap_nodes` / `bind_slots`**: Replace a specialist or reviewer slot while statically verifying matching roles, ports, and permission bounds.
- **Compile-time `select_nodes` / `exclude_nodes`**: Prune optional specialist groups *before* freezing the manifest—eliminating runtime dead-node branches and post-freeze `skipped_paths` complexity.

Crucially, **`CompositionSpec` lowers to the exact same immutable `schema_version: 1` manifest**. You gain full structural flexibility at authoring time with zero weakening of auditability, caching, or cryptographic pinning at execution time.

## Decoupling models, parameters, and KV-cache-friendly prompts

Hardcoding concrete vendor model names inside hashed `agent.json` definitions creates brittle coupling: the moment a provider releases a new model version or renames a slug, every preset hash breaks. Likewise, injecting dynamic run IDs or random temp paths at byte zero of a prompt destroys Transformer KV prefix caching across parallel leaves and multi-round runs.

Ergora decouples these axes cleanly:

1. **Capability-tier floors instead of pinned vendor names**: Agent definitions express capability requirements (capability tier / alias predicates) while concrete `backend`, `model`, `effort`, `mode`, and structured `inference_config` (`thinking_budget`, `temperature`, `seed`) are resolved at runtime through an external model capability registry and `routing.node_overrides`.
2. **Stratified three-layer prompt layout**: Every leaf prompt is serialized deterministically in **Static First, Volatile Last** order:

```text
+-----------------------------------------------------------------------+
| 1. IMMUTABLE STATIC PREFIX (Byte-deterministic & KV-cacheable)        |
|    - Core Agent instructions, inherited Workflow guidance, SKILL.md   |
|    - Deterministically sorted tool / output schemas                   |
+-----------------------------------------------------------------------+ <--- Prefix Cache Boundary
| 2. SHARED FROZEN CONTEXT (Stable across sibling leaves & rounds)      |
|    - Frozen repository context, commit-pinned source_excerpts         |
|    - Compact SHA-256 index of frozen operator evidence                |
+-----------------------------------------------------------------------+
| 3. VOLATILE LEAF ENVELOPE (Tail-only runtime payload)                 |
|    - Target Leaf path/role + 178 B single-leaf scope boundary         |
|    - Run ID, round number, upstream producer outputs & round feedback |
+-----------------------------------------------------------------------+
```

Placing volatile metadata strictly at the tail preserves KV prefix cache hits across sibling leaves and iterations, cutting time-to-first-token latency and repeated input token costs without changing a single semantic rule.
