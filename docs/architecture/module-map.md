# Source modules and ownership

English · [简体中文](../zh-CN/architecture/module-map.md) · [Documentation](../README.md)

The 15 top-level Python packages under `src/ergora/` have the following owners. Both CLI launchers call `ergora.interfaces.cli:main`.

|Package|Responsibility|
|---|---|
|[agents](../../src/ergora/agents/)|Backend adapters, leaf admission, graph dispatch and original Agent Runs|
|[autopilot](../../src/ergora/autopilot/)|Checkpointed runs, profiles, operator decisions and handoffs|
|[configuration](../../src/ergora/configuration/)|Project registration, role bindings and trusted verification settings|
|[definitions](../../src/ergora/definitions/)|Versioned Agents, Workflows and Skills, grants, manifests and prompt rendering|
|[development](../../src/ergora/development/)|Review material, review DAGs and source packets|
|[evidence](../../src/ergora/evidence/)|Portable handoff verification, original Job evidence and MCP cleanup|
|[execution](../../src/ergora/execution/)|Registered fixed candidate checks and their executor|
|[experiments](../../src/ergora/experiments/)|Frozen baselines and runners, submission, bounded selection, paired evidence, archives and approval|
|[graph](../../src/ergora/graph/)|Ready-node window, tool lifecycle, bounded LoopNode, STOP, original decisions and receipts|
|[improvement](../../src/ergora/improvement/)|Memory, evaluation, retrospective candidates and research|
|[interfaces](../../src/ergora/interfaces/)|CLI parser, HTTP routes, TUI and transport-specific presentation|
|[issues](../../src/ergora/issues/)|Tracker observations, issue snapshots and candidate writeback intents|
|[operations](../../src/ergora/operations/)|Backup, service control and tool diagnostics|
|[runtime](../../src/ergora/runtime/)|Process supervision, budget clocks, GPU leases and local/k8s JobRunner implementations|
|[storage](../../src/ergora/storage/)|Atomic file and SQLite state, locking and content identity|

## Data and dependency boundaries

`data/` contains package resources. Five bundled presets share the Skill library in `data/presets/skills/`. The package cycle ratchet permits four directed edges, in both directions between `agents` and each of `development` and `improvement`. Neither `storage` nor `runtime` imports another Ergora package. [Component change protocols](component-change-protocols.md)
