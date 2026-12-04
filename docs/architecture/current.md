# Current architecture and supported scope

English · [简体中文](../zh-CN/architecture/current.md) · [Documentation](../README.md)

Ergora `0.2.0` connects project contracts, composable specialist Agents, controlled execution, and checkable evidence. CLI, TUI, and Web Console call the same domain use cases. The [framework tour](framework-tour.md) shows the four execution routes and one CLI-to-protocol walkthrough.

The [source ownership map](module-map.md) locates every code owner across the 14 subpackages. Definition inheritance, control dependencies, and named data stay [separate contracts](../definitions/workflows/contracts.md). Added resources never enlarge [permissions](../definitions/workflows/permissions.md). Original evidence, budgets, unknown reconciliation, and process cleanup stay with their execution owners. Before editing a component, read the [component change protocols](component-change-protocols.md) and its directory `AGENTS.md`.

## Core runtime capabilities

Ergora `0.2.0` ships these capabilities on top of its core control plane:

- **Offline workflow packages**: 36 bundled presets, immutable `DefinitionLibrary` bundles, exact `workflow lock` and `workflow sync` (`workflow-requirements.json`), frozen manifests (`composition-manifest.json`), and prepared leaf inputs (`composition-input.json`).
- Standalone workflows can declare `operation: "tool"` for the installed `kernel.generate` and `review.hotspots` capabilities. The graph runner requires a selected root input and an explicit `--allow-tool` for that capability.
- **Read-only leaf execution modes**: `text-only` inlining, Linux `task-mcp` (`task-mcp-scope.json`) for declared Skill attachments, Linux Landlock `readonly-tools` for live checkout reads, and frozen `--original-evidence` inputs for standalone Antigravity reviewers.
- **Autopilot and interactive interfaces**: `ergora workflow autopilot` runs config-driven DAGs with sliding-window scheduling, pluggable checkpoints, bounded HTTP event tails, and exact historical specialist coverage. It exports non-authorizing handoff bundles (`execution_authorized: false`). The interactive TUI (`ergora ui terminal`) and Obsidian Dark Web Console (`ergora ui web`) share the same state.
- For `training-optimization-specialists`, `specialist_selection.py` compiles the requested `specialist_groups` into a frozen workflow. On local Linux, `--owner-receipts` supports this preset with `text-only` leaves and manual final acceptance. `_owner_receipts.py` chains reservations, retained attempts, and acceptance by SHA-256. The `training-experiment` handoff binds the committed head.
- **Formal delivery and code review**: six-stage Temporal development (`ergora run development`), separately authorized fixed-check Jobs, offline Git review packets (`ergora run review prepare`), and pure-stdlib Python diff-hunk AST branch hotspots (`ergora run review hotspots`, `authority_effect: "none"`).
- **Training, resources, campaigns, and improvement**: `ergora run training` manages experiments and finite controllers with a local GPU pool (`ergora ops gpu-pool`) and read-only cluster checks (`ergora ops cluster`). `ergora run campaign` runs durable Temporal campaigns, `ergora project memory shared` reads shared Markdown cases, and `ergora run evaluation` compares Skill suites offline.

## Release, CI, and governance gates

Ergora ships as package version `0.2.0`. It tracks the control-plane SQLite schema (consolidated baseline `1`) and structured format schemas separately. Read [state migrations](state-migrations.md) for schema rules.

All four GitHub Actions workflows support manual dispatch. Their automatic triggers differ.

- **Portability CI** (`portability.yml`) builds one wheel on Ubuntu. The standard Linux and Windows jobs install that wheel and verify the bundled reference with `ergora ops reference verify`. It runs on pull requests and on pushes to `main`, `master`, `refactor/**`, `feat/windows-support`, or `feat/evolution-console`. Pushes changing only `docs/**.md`, `docs/delivery/evidence/*.json`, `README.md`, or `AGENTS.md` are skipped.
- **Quality Gates** (`quality-gates.yml`) runs lint, complexity, Pyright, architecture, and governance checks on pull requests and on pushes to `main` or `dev/current`.
- **Campaign Temporal CI** (`campaign-temporal.yml`) tests Campaign Worker replacement with the pinned Temporal CLI. Pull requests and pushes to `main` or `dev/current` trigger it for changes to `src/ergora/campaigns/**`, `src/ergora/runtime/**`, `tests/conftest.py`, `tests/test_campaigns.py`, `scripts/ci/**`, `pyproject.toml`, `src/ergora/data/reference/platform/downloads/temporal-cli.json`, or the workflow file.
- **Docs CI** (`docs.yml`) builds the bilingual site in strict mode on pull requests that change `docs/**`, `mkdocs.yml`, `scripts/docs/**`, `pyproject.toml`, or the workflow file. Pushes to `main` and `v*` tags also trigger builds. Pages deploys on pushes to `main` or manual dispatch on `main`.

Deterministic tests in `tests/test_repo_governance.py` and `tests/test_architecture_boundaries.py` (read [ADR 0007](decisions/0007-agent-harness-and-two-tier-documentation.md) and [ADR 0008](decisions/0008-subpackage-topology-and-write-ownership-gates.md)) enforce six repository gates:

- **Whole-repo Ruff deep rules**: enforces `E/F/B/I/UP/SIM/RUF/S*/PLR*` (`max-statements = 100`) at zero violations across `src/ergora` and `tests`, plus monotonic `CLEAN_COMPLEXITY_TARGETS` (`C901`, `PLR0911–0915`).
- **Pyright typing coverage**: keeps zero errors across `PYRIGHT_CLEAN_TARGETS` (`basic` mode) and monotonic `PYRIGHT_STANDARD_TARGETS` (`standard` mode).
- **AST authoritative write-ownership gates**: `_AUTHORITATIVE_WRITE_GATES` binds mutating Temporal updates, workspace runs, native RPCs, and cycle admission or stop witnesses to declared single-owner gateways. It applies the same single-owner rule to external issue writebacks, offline backups, and service control.
- **Subpackage topology and cycle ratchets**: keeps `storage/` and `runtime/` free of outgoing Ergora imports and keeps `interfaces/` transport-only. Legacy edges (`ALLOWED_LEGACY_PACKAGE_CYCLE_EDGES`) and Tarjan SCC members (`ALLOWED_LEGACY_SCC_PACKAGES`) can only shrink. Cross-package private imports and cross-test `from test_* import` edges stay at `0`. `GATE_SOURCES` keeps a tiered AST seal over sealed training execution modules.
- **Public hygiene, bilingual parity, and confidentiality**: scans plain UTF-8 files and nested ZIP archives for host paths and blocks HTML archives over 1 MiB under `docs/`. It also checks EN/ZH heading parity, language-local links, and optional external regex rules via `ERGORA_CONFIDENTIAL_PATTERNS_FILE`.
- **UI, CLI, and dependency minimalism**: locks core `[project].dependencies` to `PyYAML` and `jsonschema` and keeps non-TTY and JSON CLI output free of ANSI escapes. It blocks third-party raster or video media, external CDNs, unsafe DOM sinks, and inline HTML handlers under `src/ergora/data/console/`, while preserving Obsidian Console DOM hooks.

## Current boundaries and planned work

These planned capabilities are not yet delivered in `0.2.0`:

- A general composition spec for selecting subsets in arbitrary workflows remains planned.
- Portable declarations for new tool implementations remain planned.
- **Local review-packet CAS deduplication**: content-addressed local storage deduplication across review packets remains planned work.
- **Durable multi-round outer loop contract**: automatic durable chaining across Autopilot proposals, formal execution runs, and follow-up rounds remains planned work.
- **Additional graph and approval extensions**: general Repeat loops, arbitrary mixed-stage graphs, and multiple native six-stage instances per task remain outside current execution scope. The executable protected human design-approval channel also remains outside current scope.

Formal six-stage work, trusted checks, independent review, and recovery follow the [workflow contracts](../definitions/workflows/contracts.md#specialist-writers-and-original-work-units) and [Development Task guide](../development/tasks.md#formal-task-sequence-and-recovery). Canvas capacity does not show that many Agents ran. Model quality, real GPU gains, external integrations, and host isolation each require measured evidence, not inference from definitions, authentication, CI, or documentation.

## Guides and references

- [Ergora framework tour](framework-tour.md): system diagram, four execution routes, and CLI-to-protocol walkthrough.
- [Three-template walkthroughs](../development/templates.md): complete compositions, per-instance backends, the Development Task page, and training proposals.
- [Autopilot guide](../operations/autopilot.md) and [interactive TUI guide](../operations/tui-and-themes.md): config-driven runs, checkpoints, handoffs, TUI shortcuts, and themes.
- [Task guide index](../README.md) and [training overview](../training/overview.md): unified CLI and page entrypoints with original-ID recovery.
- [Review materials](../review/materials.md) and [campaign operator guide](../improvement/campaigns.md): offline review packets, branch hotspots, and durable Temporal campaigns.
- [Complete Linux deployment reference (Chinese source)](../../src/ergora/data/reference/platform/README.zh-CN.md) and [complete training reference (Chinese source)](../../src/ergora/data/reference/platform/docs/TRAINING.md): frozen bundled reference manuals that keep original command identities.
- [Windows guide](../install/windows.md): separates the native Windows control plane from Linux `task-mcp`, Landlock `readonly-tools`, and full native execution. WSL2 execution acceptance cannot be inferred from Windows CI.
- [Improvement workflow](../improvement/workflow.md): adopts the three retrospective types separately before freezing materials in new tasks.
- [Rebuilding on another machine](../install/upgrades.md#move-to-another-machine-or-rebuild-a-new-project) and [joint backup](../operations/backup-recovery.md): separate clean rebuilds from same-platform historical restores at original paths.
