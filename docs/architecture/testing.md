# Maintain tests and interpret CI evidence

English · [简体中文](../zh-CN/architecture/testing.md) · [Documentation](../README.md)

Run the Ergora `0.2.0` checks from the repository root with Python 3.11 or newer. For routine checks, install `.[dev,web,gepa,temporal,task-mcp]` and run `python -m pytest tests`. Real Temporal checks require an isolated service set through `ERGORA_TEMPORAL_TEST_ADDRESS` or a pinned Temporal CLI binary via `ERGORA_TEST_TEMPORAL_BIN`. Existing tests retain skips when that service or an optional capability is unavailable.

## GitHub Actions workflows

Each GitHub Actions workflow produces its own evidence. See the [workflow triggers](current.md#release-ci-and-governance-gates) for branch and path filters.

1. **Portability CI** (`.github/workflows/portability.yml`) builds one wheel on Ubuntu. Each native job installs that wheel, verifies its packaged reference identity (`python -m ergora ops reference verify`), and uploads regression artifacts. The first Windows shard also checks installation and upgrades with PowerShell 5.1.
2. **Quality Gates** (`.github/workflows/quality-gates.yml`): runs fast lightweight lint, complexity, type-checking, architecture boundary, and repository governance verification on Ubuntu (`ruff`, `pyright`, `tests/test_architecture_boundaries.py`, and `tests/test_repo_governance.py`).
3. **Campaign Temporal CI** (`.github/workflows/campaign-temporal.yml`): runs the independent real Temporal Campaign Worker replacement workflow on Linux, verifying the pinned Temporal CLI archive SHA-256 (`src/ergora/data/reference/platform/downloads/temporal-cli.json`) and executing live Temporal Campaign Worker replacement and History reconciliation checks.
4. **Docs CI** (`.github/workflows/docs.yml`) builds the bilingual MkDocs site in strict mode.

## Governance and static architecture gates

Run the fast local governance suite without optional heavy extras:

```bash
python -m pytest tests/test_architecture_boundaries.py tests/test_repo_governance.py -v
```

These tests enforce the deterministic gates defined in [ADR 0007](decisions/0007-agent-harness-and-two-tier-documentation.md) and [ADR 0008](decisions/0008-subpackage-topology-and-write-ownership-gates.md):

- **Whole-repo Ruff deep rules**: `ruff check src/ergora tests` must remain at `0` violations across `E`, `F`, `B`, `I`, `UP`, `SIM`, `RUF`, selected security rules (`S*`), and refactor checks (`PLR*`, `max-statements = 100`); `CLEAN_COMPLEXITY_TARGETS` additionally enforces `C901` and `PLR0911–0915`.
- **Pyright coverage**: `PYRIGHT_CLEAN_TARGETS` (`basic` mode) and monotonic `PYRIGHT_STANDARD_TARGETS` (`standard` mode) must remain at `0` errors.
- **AST authoritative write-ownership gates**: `_AUTHORITATIVE_WRITE_GATES` in `tests/test_architecture_boundaries.py` restricts mutating gateways (Campaign workflow updates, workspace runs, native registration/task/training RPCs, cycle capacity/stop records, issue writebacks, offline backups, and service control) to their single declared owner modules, rejecting direct, relative, aliased, `getattr`, `importlib.import_module`, and wildcard bypasses.
- `tests/test_architecture_boundaries.py` checks that the first-party module graph is acyclic. At package level, `tests/test_repo_governance.py` checks directed edges within strongly connected components against `ALLOWED_LEGACY_PACKAGE_CYCLE_EDGES` and their members against `ALLOWED_LEGACY_SCC_PACKAGES`. `storage/` and `runtime/` have zero outgoing Ergora package dependencies, `interfaces/` owns transport, and cross-test `from test_* import` edges stay at `0`.
- **Public hygiene and external confidentiality gate**: `test_repository_hygiene_and_external_confidentiality_gate` recursively scans plain UTF-8 files and nested ZIP archives for personal/host paths, forbids >1 MiB committed HTML archives under `docs/`, and supports an external regex list via `ERGORA_CONFIDENTIAL_PATTERNS_FILE`.
- **Harness and CI parity**: validates `.agents/manifest.json`, `.mcp.json.example`, `.contextive/definitions.glossary.yml`, `.vale.ini`, `.pre-commit-config.yaml`, `pyproject.toml` Ruff/Pyright pin synchronization with `quality-gates.yml`, CLI parser/handler parity, and complete test registration in `scripts/ci/linux-groups.json`.

## Installed-wheel boundary and sharded runner

`portability.yml` checks the installed wheel. To reproduce this boundary in an independent virtual environment, install `build`, run `python -m build --wheel`, then install the generated wheel from `dist/` with the `dev,web,gepa,temporal,task-mcp` extras. Use a non-editable installation and keep `src/` out of `PYTHONPATH`. Then run:

```bash
python -m ergora ops reference verify
python scripts/ci/run.py --collect-only --output .ergora/checks/collect-all
python scripts/ci/run.py --group 0 --collect-only --output .ergora/checks/collect-group-0
python scripts/ci/run.py --group 0 --output .ergora/checks/run-group-0
```

Use a new result directory for every command. The runner rejects an existing directory so old logs cannot be mistaken for a new result. Omitting `--group`, or using `all`, selects the platform's full scope. For the full local Windows suite, use `all`. Linux covers `tests`, frozen-reference contracts, portable, workflow `AdapterTests` and runtime; Windows covers `tests` and contracts. The runner adds only its observation plugin and Linux reference import path to `PYTHONPATH`; the application still imports from the current interpreter's installed wheel.

Linux groups use the explicit [file list](../../scripts/ci/linux-groups.json), with every test file registered once. Add new files to a group and update moved paths there. The plugin collects the full scope before selecting the requested group, rejecting unregistered files, duplicate assignments, missing paths, invalid groups and empty selections. Whole-file execution preserves intra-file fixture/case order; groups use independent runners. After `--collect-only` for all groups, verify that their `collected.nodeids` union equals the full collection and that intersections are empty. The number of groups alone does not establish complete coverage.

`portability.yml` derives its Linux groups from the same JSON. In the standard matrix, each Linux group has a 20-minute limit and each of the three Windows shards has a 55-minute limit. Before rebalancing groups, use actual phase durations to assess the slowest complete file and installation/upload headroom. Do not hide timeouts by deleting failure/recovery checks.

Result directories retain `request.json`, complete `stdout.txt`, `phases.jsonl`, JUnit and, after normal runner completion, `result.json`. JSONL immediately records full/selected nodeids, phase starts, setup/call/teardown outcomes, durations/failure bodies, collection skips/failures and session termination. Subtests have a different `report_type` from their parent case; their durations are already included in parent phases and must not be summed again. Normal pytest exit 0 establishes that selection's pass. `--collect-only` establishes collection/selection only.

An interruption can leave no session `finish`, JUnit or runner result. The last phase start identifies in-flight scope; it does not prove deadlock. CI attempts to upload written files with `always()`, but a hard job deadline or lost runner can prevent upload. Preserve missing originals, cancellation and incomplete outcomes at their actual scope. Invoke observations through `python -m pytest`; do not call `pytest.main()` at the top level of a custom driver, where spawn could rerun it.
