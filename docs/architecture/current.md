# Current architecture and supported scope

English · [简体中文](../zh-CN/architecture/current.md) · [Documentation](../README.md)

Ergora (`0.1.0` initial open-source release) connects project contracts, composable specialist Agents, execution and verifiable evidence. CLI and web share application use cases. The standalone graph CLI runs supported read-only compositions. Formal delivery uses the bundled reference implementation's original six stages and Temporal. The [framework tour](framework-tour.md) shows those routes alongside one-leaf calls, native project sessions, local campaign records, training and evaluation.

The [source ownership map](module-map.md) locates current modules and their actual consumers. Definition inheritance, control dependencies and named data remain [distinct contracts](../definitions/workflows/contracts.md); added resources do not enlarge [permissions](../definitions/workflows/permissions.md). Original candidate evidence, budgets, unknown reconciliation and process cleanup stay with their execution owners. Before changing a component, read the [component protocol](component-change-protocols.md) and its directory instructions.

## Release, CI and governance gates

Ergora ships as package version `0.1.0` while managing control-plane SQLite schema (`v6`, preserving migration compatibility for legacy pre-release `0.2.0` databases) and structured format schemas independently; see [state migrations](state-migrations.md). Repository verification runs across three GitHub Actions workflows:

- **Portability CI** (`.github/workflows/portability.yml`): builds and installs the wheel on Linux (sharded via `scripts/ci/linux-groups.json`) and Windows (`all`, plus PowerShell 5.1 installer/upgrade checks) and verifies bundled reference assets (`ergora ops reference verify`).
- **Quality Gates** (`.github/workflows/quality-gates.yml`): runs fast static lint, complexity, Pyright, architecture boundary, and repository governance checks.
- **Campaign Temporal CI** (`.github/workflows/campaign-temporal.yml`): runs the independent real Temporal Campaign Worker replacement regression suite against a SHA-256-verified pinned Temporal CLI binary.

Deterministic repository gates in `tests/test_repo_governance.py` and `tests/test_architecture_boundaries.py` (see [ADR 0007](decisions/0007-agent-harness-and-two-tier-documentation.md) and [ADR 0008](decisions/0008-subpackage-topology-and-write-ownership-gates.md)) enforce:

- **Whole-repo Ruff deep rules** (`E/F/B/I/UP/SIM/RUF/S*/PLR*`, `max-statements = 100`) at zero violations across `src/ergora` and `tests`, plus monotonic `CLEAN_COMPLEXITY_TARGETS` (`C901`, `PLR0911–0915`).
- **Pyright typing coverage**: zero errors across `PYRIGHT_CLEAN_TARGETS` (`basic` mode) and monotonic `PYRIGHT_STANDARD_TARGETS` (`standard` mode).
- **AST authoritative write-ownership gates** (`_AUTHORITATIVE_WRITE_GATES`): statically restrict mutating Temporal workflow updates, workspace runs, native registration/task/training RPCs, cycle admission/stop witnesses, external issue writebacks, offline backups, and service control to their declared single-owner gateway modules, blocking direct, relative, aliased, `getattr`, `importlib.import_module`, and wildcard bypasses.
- **Package-cycle and SCC ratchet**: `storage/` and `runtime/` remain acyclic foundations with zero outgoing dependencies on other Ergora packages; `interfaces/` remains top-level transport only; legacy top-level package cycles (`ALLOWED_LEGACY_PACKAGE_CYCLE_PAIRS`) and Tarjan SCC membership (`ALLOWED_LEGACY_SCC_PACKAGES`) can only shrink, and cross-test `from test_* import` edges stay at `0`.
- **Public hygiene and external confidentiality gate**: recursively scans plain UTF-8 files and nested ZIP archives for personal/host paths, forbids oversized (>1 MiB) committed HTML archives under `docs/`, and supports optional external regex scanning via `ERGORA_CONFIDENTIAL_PATTERNS_FILE`.
- **UI, CLI and dependency minimalism gates**: keep core `[project].dependencies` minimal (`PyYAML` and `jsonschema` only), require zero ANSI escape leakage in non-TTY / JSON CLI output, forbid committed third-party raster/video media or external CDN links under `src/ergora/data/console/`, forbid `innerHTML`/`outerHTML`/`document.write` sinks and inline HTML event handlers, and verify the Obsidian Dark Studio shell preserves all original console DOM contract hooks.

## Guides, platforms and acceptance scope

- [Three-template walkthroughs](../development/templates.md): complete compositions, per-instance backends, the current formal-task page and training proposals.
- [Current task guide index](../README.md), [training and continuous improvement guide](../training/overview.md): unified CLI/pages and original-ID recovery.
- [Complete Linux deployment / daily reference guide (Chinese source)](../../src/ergora/data/reference/platform/README.zh-CN.md), [complete training reference guide (Chinese source)](../../src/ergora/data/reference/platform/docs/TRAINING.md): preserve the full frozen bundled distribution without changing original command identities.
- [Windows guide](../install/windows.md): distinguish native control plane / static definitions from Linux task-MCP / complete execution; WSL2 is a deployment path whose actual execution acceptance cannot be inferred from Windows CI.
- [Complete improvement journey](../improvement/workflow.md): adopt the three retrospective types separately, then explicitly freeze materials in new tasks.
- The [campaign operator guide](../improvement/campaigns.md) covers the record-only Unix CLI and original Temporal readback.
- [Rebuilding on another machine](../install/upgrades.md#move-to-another-machine-or-rebuild-a-new-project) and [joint backup](../operations/backup-recovery.md): separate new-project rebuilding from same-platform historical restore at original paths.

Formal six-stage work, trusted integration / verification, independent review and recovery are defined by the [workflow contract](../definitions/workflows/contracts.md#specialist-writers-and-original-work-units) and [usage guide](../development/tasks.md#formal-task-sequence-and-recovery). Canvas capacity does not mean that many Agents have executed; model quality, real GPU gains, complete Forge and production isolation each require actual measurements, not inference from definitions, authentication, CI or documentation.
