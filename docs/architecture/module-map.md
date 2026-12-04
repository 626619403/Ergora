# Source modules and ownership

English · [简体中文](../zh-CN/architecture/module-map.md) · [Documentation](../README.md)

Use this map to locate the module that owns a change. Read its directory `AGENTS.md` and the [component change protocols](component-change-protocols.md) before editing. Read the [architecture overview](current.md) for the product contract, and read [development](execution/development.md) and [training execution](execution/training.md) for recovery obligations.

## Modules and dependencies

Ergora organizes first-party code into 14 responsibility subpackages plus `_paths.py` and `data/`. Package `__init__.py` files hold no forwarding exports or SDK setup. The installed `ergora` command calls `ergora.interfaces.cli:main`. `python -m ergora` reaches the same function through `ergora.__main__`. The root `__init__.py` holds package metadata. The stdlib-only `_paths` module resolves the single packaged `data/` tree.

```text
src/ergora/
  _paths.py
  configuration/       catalog, bindings, routing, projects, registrations, validation, verification
  storage/             SQLite State, immutable asset trees, bounded local Git objects
  agents/              standalone graphs, runs and sessions, invocation, backend_adapters, MCP, a2a
  autopilot/           config-driven engine, sliding-window scheduler, checkpoints, events, supervisor, handoff
  definitions/         Agent and Workflow packages, offline lock/sync (packages), graph_contracts, bundles, Skills
  issues/              identity, backends, remote_readonly, snapshots, use cases, writebacks
  development/         task contracts, context, budgets, design, native client, six_stage
    runtime/           original six-stage process owners, candidate checks, export, reconciliation
    review/            exact packets, Python AST hotspots, external PR/MR sources, review requests
  training/            materials, configuration, execution_protocol, search, rounds, cycles
    runtime/           original experiment, evidence, tracking, and controller process owners
  campaigns/           local operator plan, original Temporal workflow, readback, recipient, worker service
  improvement/         memory, shared_cases, evaluation, optimization, research, retrospectives, rsi_policy, kernel
  runtime/             processes/reaper, landlock, windows_job, budget_clock, action_observations, gpu_pool, gpu_guard, cluster_allocators
  native/              resources, compiler, registration, files, history, commands
  operations/          diagnostics (tools), offline backups, selected service control
  interfaces/          CLI, TUI, themes and keybindings, HTTP routers (web, autopilot_http, campaign_http), route preview
  data/                JSON schemas, 36 presets, drivers, design-profiles, console assets, bundled v2.2 reference tree
```

| Responsibility | Actual owners and consumers |
|---|---|
| Configuration | [catalog](../../src/ergora/configuration/catalog.py), [bindings](../../src/ergora/configuration/bindings.py), [routing](../../src/ergora/configuration/routing.py), [projects](../../src/ergora/configuration/projects.py), [registrations](../../src/ergora/configuration/registrations.py), [validation](../../src/ergora/configuration/validation.py), [verification](../../src/ergora/configuration/verification.py), [bounded YAML loader](../../src/ergora/configuration/document_yaml.py). Domain use cases consume normalized settings and project revisions. |
| Durable storage | [State](../../src/ergora/storage/state.py), [asset trees](../../src/ergora/storage/assets.py), [bounded Git material](../../src/ergora/storage/git.py), [HTTP(S) URL validation](../../src/ergora/storage/urls.py). Definitions, review packets, offline backups, and runtime evidence reuse these foundation owners. |
| Agents | [graphs](../../src/ergora/agents/graphs.py), [backends](../../src/ergora/agents/backends.py), [backend_adapters](../../src/ergora/agents/backend_adapters), [invocation](../../src/ergora/agents/invocation.py), [runs](../../src/ergora/agents/runs.py), [native_sources](../../src/ergora/agents/native_sources.py), [mcp](../../src/ergora/agents/mcp.py), [stage_driver](../../src/ergora/agents/stage_driver.py), [a2a_client](../../src/ergora/agents/a2a_client.py), [workflow tool registry](../../src/ergora/agents/workflow_tools.py). Graphs dispatch through the same leaf-run owner as single calls. |
| Autopilot | [engine](../../src/ergora/autopilot/engine.py), [scheduler](../../src/ergora/autopilot/_scheduler.py), [dispatch](../../src/ergora/autopilot/_dispatch.py), [checkpoints](../../src/ergora/autopilot/_checkpoints.py), [events](../../src/ergora/autopilot/_events.py), [store](../../src/ergora/autopilot/_store.py), [profiles](../../src/ergora/autopilot/profiles.py), [supervisor](../../src/ergora/autopilot/supervisor.py), [handoff](../../src/ergora/autopilot/handoff.py), [hash-chained owner receipts](../../src/ergora/autopilot/_owner_receipts.py), [specialist subset compilation](../../src/ergora/autopilot/specialist_selection.py), [experiment card validation](../../src/ergora/autopilot/experiment_cards.py). Runs read-only DAGs and exports non-authorizing handoffs. |
| Definitions | [agents](../../src/ergora/definitions/agents.py), [workflows](../../src/ergora/definitions/workflows.py), [packages](../../src/ergora/definitions/packages.py), [graph_contracts](../../src/ergora/definitions/graph_contracts.py), [bundles](../../src/ergora/definitions/bundles.py), [skills](../../src/ergora/definitions/skills.py). Owns immutable versions, offline dependency locks and sync, and static compilation. |
| Issue sources | [identity](../../src/ergora/issues/identity.py), [backends](../../src/ergora/issues/backends.py), [remote_readonly](../../src/ergora/issues/remote_readonly.py), [snapshots](../../src/ergora/issues/snapshots.py), [application](../../src/ergora/issues/application.py), [writebacks](../../src/ergora/issues/writebacks.py). Keeps observations, local context, and external write attempts separate. |
| Development | [application](../../src/ergora/development/application.py), [envelopes](../../src/ergora/development/envelopes.py), [inputs](../../src/ergora/development/inputs.py), [context](../../src/ergora/development/context.py), [native](../../src/ergora/development/native.py), [runtime](../../src/ergora/development/runtime), [review](../../src/ergora/development/review) (including [hotspots](../../src/ergora/development/review/hotspots.py), [workflow tool adapter](../../src/ergora/development/review/hotspot_tool.py)). Owns Development Tasks, candidate evidence, and offline review packets. |
| Training | [application](../../src/ergora/training/application.py), [materials](../../src/ergora/training/materials.py), [execution_protocol](../../src/ergora/training/execution_protocol.py), [native](../../src/ergora/training/native.py), [search](../../src/ergora/training/search.py), [rounds](../../src/ergora/training/rounds.py), [cycles](../../src/ergora/training/cycles.py), [runtime](../../src/ergora/training/runtime). [Retained archive readback](../training/evidence-and-approval.md#read-a-retained-local-archive-after-unsuccessful-execution) checks failed-run evidence without approving baselines. |
| Campaigns | [application](../../src/ergora/campaigns/application.py), [records](../../src/ergora/campaigns/records.py), [workflow](../../src/ergora/campaigns/workflow.py), [readback](../../src/ergora/campaigns/readback.py), [worker_service](../../src/ergora/campaigns/worker_service.py), [recipient](../../src/ergora/campaigns/recipient.py), [recipient_gate](../../src/ergora/campaigns/recipient_gate.py), [task_acceptance](../../src/ergora/campaigns/task_acceptance.py), [github_actions_notice](../../src/ergora/campaigns/github_actions_notice.py). Owns durable `ErgoraCampaign` readiness, readback, and wake records. [Campaign guide](../improvement/campaigns.md) |
| Improvement | [memory](../../src/ergora/improvement/memory.py), [shared_cases](../../src/ergora/improvement/shared_cases.py), [evaluation](../../src/ergora/improvement/evaluation.py), [skill_adoption](../../src/ergora/improvement/skill_adoption.py), [retrospectives](../../src/ergora/improvement/retrospectives.py), [document_corrections](../../src/ergora/improvement/document_corrections.py), [optimization](../../src/ergora/improvement/optimization.py), [research](../../src/ergora/improvement/research.py), [scheduling](../../src/ergora/improvement/scheduling.py), [rsi_policy](../../src/ergora/improvement/rsi_policy.py), [kernel](../../src/ergora/improvement/kernel.py). |
| Live resources | [processes](../../src/ergora/runtime/processes.py), [landlock](../../src/ergora/runtime/landlock.py), [windows_job](../../src/ergora/runtime/windows_job.py), [budget_clock](../../src/ergora/runtime/budget_clock.py), [action_observations](../../src/ergora/runtime/action_observations.py), [gpu_pool](../../src/ergora/runtime/gpu_pool.py), [gpu_guard](../../src/ergora/runtime/gpu_guard.py), [cluster_allocators](../../src/ergora/runtime/cluster_allocators.py). Shared process, clock, lease, and cluster observation primitives. |
| Native integration | [resources](../../src/ergora/native/resources.py), [compiler](../../src/ergora/native/compiler.py), [registration](../../src/ergora/native/registration.py), [files](../../src/ergora/native/files.py), [history](../../src/ergora/native/history.py), [commands](../../src/ergora/native/commands.py). Owns reference boundary checks and isolated native calls. |
| Operations | [tools](../../src/ergora/operations/tools.py), [backups](../../src/ergora/operations/backups.py), [services](../../src/ergora/operations/services.py). Composes existing domain owners for doctor checks, offline backups, and service control. |
| Transport and UI | [cli](../../src/ergora/interfaces/cli.py), [tui](../../src/ergora/interfaces/tui.py), [autopilot_cli](../../src/ergora/interfaces/autopilot_cli.py), [cluster_cli](../../src/ergora/interfaces/cluster_cli.py), [web](../../src/ergora/interfaces/web.py), [autopilot_http](../../src/ergora/interfaces/autopilot_http.py), [campaign_http](../../src/ergora/interfaces/campaign_http.py), [composition_preview](../../src/ergora/interfaces/composition_preview.py). Parses requests and calls domain use cases. Console assets stay under `data/console/`. |

The acyclic rule applies to the fully qualified module import graph. `tests/test_repo_governance.py` and `tests/test_architecture_boundaries.py` enforce the package-cycle and Tarjan SCC ratchets plus `_AUTHORITATIVE_WRITE_GATES` (read [ADR 0008](decisions/0008-subpackage-topology-and-write-ownership-gates.md)). `storage/` and `runtime/` have zero outgoing dependencies on other Ergora packages. Domain modules never import `ergora.interfaces` or `ergora.__main__`. Cross-package private imports stay at `0`, and reference internals stay behind declared native and runtime boundaries.

## Invocation and data ownership

Transport modules parse user requests. Domain use cases own identity, permissions, revisions, and lifecycle state. Neither the Web Console nor the TUI runs a second scheduler. The console [asynchronous view contract](interfaces.md) binds project, control directory, and selection generation to every response.

Formal development flows through `development.application` to `development.native`, then to the dedicated operation process and Temporal workflow. [Development execution](execution/development.md) documents complete materials, preparation, budgets, and finalization. Work and review data flow from declared producers and receipts. A dependency edge grants no extra resource access.

### Graphs, Autopilot, single-leaf calls, improvement, and training

`agents.graphs` schedules ready Agent leaves within frozen concurrency limits and writes the graph record. `agents.runs` owns leaf runs, frozen `--original-evidence` checks, and native session continuations. `agents.invocation` owns backend calls and result checks. `agents.native_sources` reads bounded native records. [Standalone graph execution](../definitions/workflows/compose.md#run-a-standalone-workflow-graph) · [Execution routes](framework-tour.md#definitions-and-execution-routes)

`autopilot.engine` and `autopilot._scheduler` drive config-based read-only DAGs by reusing `definitions.workflows` and `agents.runs`. `autopilot._events` writes bounded event logs consumed by CLI streaming, TUI panels, and `interfaces.autopilot_http`. `autopilot.handoff` exports non-authorizing bundles (`execution_authorized: false`) and checks operator-attested evidence packets offline.

Improvement generation, evaluation, adoption, rollback, and context freezing stay separate use cases. `training.application` calls `training.native` and its own runtime processes. An index or proposal never runs an experiment or advances a baseline. Read [training execution](execution/training.md) before changing authorization, clock, stop, or recovery owners.

## Agent backend integration

Extend `AgentBackend` under `agents.backend_adapters` and register it in `agents.backends._BACKENDS` for `for_binding`. Keep backend-specific configuration, invocation flags, prompt limits, and supported modes inside that adapter. `IssueBackend` owns its own factory in `issues.backends`, and `ClusterAllocator` owns read-only cluster adapters in `runtime.cluster_allocators`. Similar names across families do not form one universal plugin registry.

GEPA, ReMe, research scheduling, and ForgeKernel keep their real domain integration points. Report declarations, installation, native identity, authentication, supported operations, and actual runs separately. Optional capabilities fail visibly when unavailable. Adding catalog metadata never implements a capability.

## Configuration, data, and evidence ownership

| Persisted material | Authoritative owner |
|---|---|
| Projects, memory revisions, evaluations, and local records | `storage.state` connections plus the owning domain transaction. Read [state migrations](state-migrations.md). |
| Agent, Workflow, and Skill objects, locks, and manifests | `definitions.bundles`, `definitions.packages`, and the [resource contract](../definitions/resources.md). Exact digests cover bytes and executable bits. |
| Autopilot profiles, run state, events, and handoff bundles | `autopilot._store`, `autopilot._events`, `autopilot.profiles`, and `autopilot.handoff` under `$ERGORA_HOME/autopilot/`. For owner-backed runs, `state.json` is a compact view. `autopilot._owner_receipts` reads full state from the projection referenced by the committed `head.json`. |
| Registration intent, publication, and recovery | `configuration.registrations` plus `native.registration`. Control records do not replace external state backups. |
| Task runs, approvals, candidates, claims, and external Jobs | Original development operation, Temporal, executor, and evidence owners. [Task recovery](../development/run-and-recover.md) keeps original IDs and unknown results. |
| Training manifests, runners, executions, leases, and archives | Training protocol, per-operation runtime owners, and `runtime.gpu_pool`. [Evidence approval](../training/evidence-and-approval.md) stays separate from execution. |
| Process lifetime and budgets | Original domain owner plus `runtime.processes` and `runtime.budget_clock`. Subtree reaping stays separate from signal delivery. |

Module relocation never renames SQLite tables, stored directories, schema IDs, queue names, or evidence keys. Distinct [digest contracts](contracts/identities.md) stay separate. Historical observations keep their original identity. Changed code never inherits an older candidate's checks or restarts an original budget.

## Change impacts and integration

Trace the full configuration, construction, invocation, result, and recovery path before editing code. Keep interchangeable implementations behind their family interface. Add a new seam only when real variation exists. Keep domain input and identity checks in their owning module instead of duplicating guards in UI or scheduler layers.

Changing a target training framework's model, optimizer, dataset, or forward pass follows that project's own directory protocol and authorization. Ergora proposal presets do not own target training code. Read [component change protocols](component-change-protocols.md) to check data, gradient, parallelism, resource, and recovery obligations.

## Native reference responsibilities

The bundled v2.2 reference tree remains the formal runtime implementation. `native.resources`, `native.compiler`, `native.registration`, `native.files`, `native.history`, and `native.commands` own reference integration. Task and training operations use `development.native` and `training.native`. No root `reference.py` facade exists.

Dedicated native processes keep each selected installation's `ROOT`, `CONFIG`, `STATE`, and import order. Ordinary CLI and HTTP imports never initialize a native platform or optional SDK loop. Read [reference boundary](reference-boundary.md) for exact process and reader contracts. Source edits alone never upgrade a registered installation or prove live recovery.
