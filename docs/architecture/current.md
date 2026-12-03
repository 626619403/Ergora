# Current architecture and supported scope

English · [简体中文](../zh-CN/architecture/current.md) · [Documentation](../README.md)

Ergora `0.2.0` connects project contracts, composable specialist Agents, controlled execution, and checkable evidence. CLI, TUI, and Web Console call the same domain use cases. The [framework tour](framework-tour.md) shows the four execution routes and one CLI-to-protocol walkthrough.

The [source ownership map](module-map.md) locates every code owner across the 14 subpackages. Definition inheritance, control dependencies, and named data stay [separate contracts](../definitions/workflows/contracts.md). Added resources never enlarge [permissions](../definitions/workflows/permissions.md). Original evidence, budgets, unknown reconciliation, and process cleanup stay with their execution owners. Before editing a component, read the [component change protocols](component-change-protocols.md) and its directory `AGENTS.md`.

## Core runtime capabilities

Ergora `0.2.0` ships these capabilities on top of its core control plane:

- **Offline workflow packages**: 36 bundled presets, immutable `DefinitionLibrary` bundles, exact `workflow lock` and `workflow sync` (`workflow-requirements.json`), frozen manifests (`composition-manifest.json`), and prepared leaf inputs (`composition-input.json`).
- **Read-only leaf execution modes**: `text-only` inlining, Linux `task-mcp` (`task-mcp-scope.json`) for declared Skill attachments, Linux Landlock `readonly-tools` for live checkout reads, and frozen `--original-evidence` inputs for standalone Antigravity reviewers.
- **Autopilot and interactive interfaces**: `ergora workflow autopilot` runs config-driven DAGs with sliding-window scheduling, pluggable checkpoints, bounded HTTP event tails, and exact historical specialist coverage. It exports non-authorizing handoff bundles (`execution_authorized: false`). The interactive TUI (`ergora ui terminal`) and Obsidian Dark Web Console (`ergora ui web`) share the same state.
- **Formal delivery and code review**: six-stage Temporal development (`ergora run development`), separately authorized fixed-check Jobs, offline Git review packets (`ergora run review prepare`), and pure-stdlib Python diff-hunk AST branch hotspots (`ergora run review hotspots`, `authority_effect: "none"`).
- **Training, resources, campaigns, and improvement**: `ergora run training` manages experiments and finite controllers with a local GPU pool (`ergora ops gpu-pool`) and read-only cluster checks (`ergora ops cluster`). `ergora run campaign` runs durable Temporal campaigns, `ergora project memory shared` reads shared Markdown cases, and `ergora run evaluation` compares Skill suites offline.

## Release, CI, and governance gates

Ergora ships as package version `0.2.0`. It tracks the control-plane SQLite schema (consolidated baseline `1`) and structured format schemas separately. Read [state migrations](state-migrations.md) for schema rules.

Four GitHub Actions workflows check every repository change:

- **Portability CI** (`.github/workflows/portability.yml`): builds and installs the wheel on Linux (`scripts/ci/linux-groups.json`) and Windows (with PowerShell 5.1 checks). It also runs `ergora ops reference verify` across all 283 bundled reference files.
- **Quality Gates** (`.github/workflows/quality-gates.yml`): runs static lint, complexity targets, Pyright, architecture boundaries, and repository governance tests.
- **Campaign Temporal CI** (`.github/workflows/campaign-temporal.yml`): runs real Temporal Campaign Worker replacement tests against a SHA-256-pinned Temporal CLI binary.
- **Docs CI** (`.github/workflows/docs.yml`): builds the strict bilingual MkDocs Material site (`mkdocs build --strict`) and deploys GitHub Pages from `main`.

Deterministic tests in `tests/test_repo_governance.py` and `tests/test_architecture_boundaries.py` (read [ADR 0007](decisions/0007-agent-harness-and-two-tier-documentation.md) and [ADR 0008](decisions/0008-subpackage-topology-and-write-ownership-gates.md)) enforce six repository gates:

- **Whole-repo Ruff deep rules**: enforces `E/F/B/I/UP/SIM/RUF/S*/PLR*` (`max-statements = 100`) at zero violations across `src/ergora` and `tests`, plus monotonic `CLEAN_COMPLEXITY_TARGETS` (`C901`, `PLR0911–0915`).
- **Pyright typing coverage**: keeps zero errors across `PYRIGHT_CLEAN_TARGETS` (`basic` mode) and monotonic `PYRIGHT_STANDARD_TARGETS` (`standard` mode).
- **AST authoritative write-ownership gates**: `_AUTHORITATIVE_WRITE_GATES` binds mutating Temporal updates, workspace runs, native RPCs, and cycle admission or stop witnesses to declared single-owner gateways. It applies the same single-owner rule to external issue writebacks, offline backups, and service control.
- **Subpackage topology and cycle ratchets**: keeps `storage/` and `runtime/` free of outgoing Ergora imports and keeps `interfaces/` transport-only. Legacy edges (`ALLOWED_LEGACY_PACKAGE_CYCLE_EDGES`) and Tarjan SCC members (`ALLOWED_LEGACY_SCC_PACKAGES`) can only shrink. Cross-package private imports and cross-test `from test_* import` edges stay at `0`. `GATE_SOURCES` keeps a tiered AST seal over sealed training execution modules.
- **Public hygiene, bilingual parity, and confidentiality**: scans plain UTF-8 files and nested ZIP archives for host paths and blocks HTML archives over 1 MiB under `docs/`. It also checks EN/ZH heading parity, language-local links, and optional external regex rules via `ERGORA_CONFIDENTIAL_PATTERNS_FILE`.
- **UI, CLI, and dependency minimalism**: locks core `[project].dependencies` to `PyYAML` and `jsonschema` and keeps non-TTY and JSON CLI output free of ANSI escapes. It blocks third-party raster or video media, external CDNs, unsafe DOM sinks, and inline HTML handlers under `src/ergora/data/console/`, while preserving Obsidian Console DOM hooks.

## Current boundaries and planned work

These planned capabilities are not yet delivered in `0.2.0`:

- **Hash-chained Autopilot commit log**: durable cross-round selection authority and crash-boundary replay in the Autopilot control directory remain planned work.
- **Generalized compile-time composition spec**: declarative subset specialist selection without hand-authored derived workflows remains planned work.
- **Declarative black-box tool definitions**: portable workflow-level tool declarations remain planned work.
- **Local review-packet CAS deduplication**: content-addressed local storage deduplication across review packets remains planned work.
- **Durable multi-round outer loop contract**: automatic durable chaining across Autopilot proposals, formal execution runs, and follow-up rounds remains planned work.
- **Additional graph and approval extensions**: general Repeat loops, arbitrary mixed-stage graphs, and multiple native six-stage instances per task remain outside current execution scope. The executable protected human design-approval channel also remains outside current scope.

Formal six-stage work, trusted checks, independent review, and recovery follow the [workflow contracts](../definitions/workflows/contracts.md#specialist-writers-and-original-work-units) and [formal task guide](../development/tasks.md#formal-task-sequence-and-recovery). Canvas capacity does not show that many Agents ran. Model quality, real GPU gains, external integrations, and host isolation each require measured evidence, not inference from definitions, authentication, CI, or documentation.

## Guides and references

- [Ergora framework tour](framework-tour.md): system diagram, four execution routes, and CLI-to-protocol walkthrough.
- [Three-template walkthroughs](../development/templates.md): complete compositions, per-instance backends, the formal-task page, and training proposals.
- [Autopilot guide](../operations/autopilot.md) and [interactive TUI guide](../operations/tui-and-themes.md): config-driven runs, checkpoints, handoffs, TUI shortcuts, and themes.
- [Task guide index](../README.md) and [training overview](../training/overview.md): unified CLI and page entrypoints with original-ID recovery.
- [Review materials](../review/materials.md) and [campaign operator guide](../improvement/campaigns.md): offline review packets, branch hotspots, and durable Temporal campaigns.
- [Complete Linux deployment reference (Chinese source)](../../src/ergora/data/reference/platform/README.zh-CN.md) and [complete training reference (Chinese source)](../../src/ergora/data/reference/platform/docs/TRAINING.md): frozen bundled reference manuals that keep original command identities.
- [Windows guide](../install/windows.md): separates the native Windows control plane from Linux `task-mcp`, Landlock `readonly-tools`, and full native execution. WSL2 execution acceptance cannot be inferred from Windows CI.
- [Improvement workflow](../improvement/workflow.md): adopts the three retrospective types separately before freezing materials in new tasks.
- [Rebuilding on another machine](../install/upgrades.md#move-to-another-machine-or-rebuild-a-new-project) and [joint backup](../operations/backup-recovery.md): separate clean rebuilds from same-platform historical restores at original paths.
