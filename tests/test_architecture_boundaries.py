"""Static import contracts for the installed, first-party control plane."""

import ast
import sys
from graphlib import TopologicalSorter
from importlib.util import resolve_name
from pathlib import Path

import pytest

import ergora


@pytest.fixture(scope="module")
def module_paths():
    root = Path(ergora.__file__).parent
    modules = {}
    for path in sorted(root.rglob("*.py")):
        relative = path.relative_to(root)
        if relative.parts[0] == "data":
            continue
        parts = relative.with_suffix("").parts
        if parts[-1] == "__init__":
            parts = parts[:-1]
        modules[".".join(("ergora", *parts))] = path
    return modules


@pytest.fixture(scope="module")
def module_imports(module_paths):
    imports = {}
    for module, path in module_paths.items():
        package = module if path.name == "__init__.py" else module.rpartition(".")[0]
        names = set()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=str(path))):
            if isinstance(node, ast.Import):
                names.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                source = resolve_name("." * node.level + (node.module or ""), package)
                names.add(source)
                names.update(f"{source}.{alias.name}" for alias in node.names)
        imports[module] = names
    return imports


@pytest.fixture(scope="module")
def local_dependencies(module_imports):
    return {
        module: names & module_imports.keys()
        for module, names in module_imports.items()
    }


def test_responsibility_packages_have_no_initialization_side_effects(module_paths):
    for module, path in module_paths.items():
        if module != "ergora" and path.name == "__init__.py":
            assert not ast.parse(path.read_text(encoding="utf-8"), filename=str(path)).body, module


def test_control_plane_import_graph_is_acyclic(local_dependencies):
    tuple(TopologicalSorter(local_dependencies).static_order())


@pytest.mark.parametrize("module,allowed", [
    ("ergora._paths", set()),
    ("ergora.configuration.catalog", {"ergora._paths"}),
    ("ergora.configuration.validation", {"ergora._paths"}),
    ("ergora.storage.state", set()), ("ergora.storage.git", set()),
    ("ergora.storage.assets", set()),
    ("ergora.improvement.case_markdown", {"ergora.storage.assets"}),
    ("ergora.training.materials", {"ergora.storage.assets"}),
    ("ergora.definitions.graph_contracts", set()),
    ("ergora.development.route_errors", {"ergora.definitions.graph_contracts"}),
    ("ergora.development.dags", {"ergora.definitions.graph_contracts", "ergora.development.route_errors"}), ("ergora.issues.identity", {"ergora.storage.urls"}),
    ("ergora.runtime.action_observations", set()),
    ("ergora.runtime.budget_clock", set()),
    ("ergora.development.budget", {
        "ergora.runtime", "ergora.runtime.budget_clock", "ergora.development.dags",
    }),
    ("ergora.development.six_stage", {"ergora.development.route_errors"}),
    ("ergora.development.envelopes", {
        "ergora.configuration.catalog", "ergora.development.dags", "ergora.issues.identity",
        "ergora.development.budget", "ergora.development.six_stage", "ergora.development.route_errors",
        "ergora.development", "ergora.development.verification", "ergora.storage.assets",
        "ergora.improvement.case_markdown",
    }),
    ("ergora.development.handoff", {
        "ergora._paths", "ergora.configuration", "ergora.configuration.validation",
        "ergora.development.envelopes", "ergora.issues.identity",
    }),
    ("ergora.runtime.windows_job", set()),
    ("ergora.runtime.processes", {"ergora.runtime.windows_job"}),
    ("ergora.configuration.verification", {"ergora.storage.assets"}),
    ("ergora.development.verification", {
        "ergora.configuration.verification", "ergora.storage.assets", "ergora.storage.git",
    }),
])
def test_foundations_do_not_depend_on_application_modules(local_dependencies, module_imports, module, allowed):
    assert local_dependencies[module] <= allowed, (module, local_dependencies[module] - allowed)
    if module in {
        "ergora._paths", "ergora.configuration.catalog", "ergora.definitions.graph_contracts", "ergora.development.dags",
        "ergora.development.envelopes", "ergora.development.route_errors", "ergora.issues.identity",
        "ergora.runtime.action_observations", "ergora.runtime.budget_clock",
        "ergora.development.budget", "ergora.development.six_stage", "ergora.storage.git",
        "ergora.development.verification", "ergora.improvement.case_markdown", "ergora.training.materials", "ergora.storage.assets",
    }:
        external_roots = {name.split(".")[0] for name in module_imports[module]
                          if name.split(".")[0] != "ergora"}
        assert external_roots <= sys.stdlib_module_names


def test_configuration_verification_uses_only_stdlib(module_imports):
    external_roots = {name.split(".")[0] for name in module_imports["ergora.configuration.verification"]
                      if name.split(".")[0] != "ergora"}
    assert external_roots <= sys.stdlib_module_names


def test_application_modules_do_not_import_entry_points(local_dependencies):
    entry_points = {
        module
        for module in local_dependencies
        if module in {"ergora.__main__", "ergora.interfaces"}
        or module.startswith("ergora.interfaces.")
    }
    for module, dependencies in local_dependencies.items():
        if module not in entry_points:
            assert not dependencies & entry_points, (module, dependencies & entry_points)


def test_reference_internals_are_imported_only_at_the_boundary(module_imports):
    internal_roots = ("agent_platform", "dev_platform", "perf_temporal", "ergora.data.reference")
    native_owners = {
        "ergora.development.native", "ergora.development.inputs", "ergora.training.native",
        "ergora.training.execution_protocol",
    }
    native_packages = ("ergora.native", "ergora.development.runtime", "ergora.training.runtime")
    for module, names in module_imports.items():
        if module not in native_owners and not any(
            module == owner or module.startswith(owner + ".") for owner in native_packages
        ):
            internals = {name for name in names
                         if any(name == root or name.startswith(root + ".") for root in internal_roots)}
            assert not internals, (module, internals)


_AUTHORITATIVE_WRITE_GATES: tuple[tuple[str, frozenset[str], frozenset[str]], ...] = (
    (
        "ergora.campaigns.workflow",
        frozenset({
            "start",
            "send_stop",
            "send_check",
            "send_rollover",
            "send_screen_owner_notice",
            "send_acceptance",
            "send_claim",
        }),
        frozenset({"ergora.campaigns.workflow", "ergora.campaigns.application"}),
    ),
    (
        "ergora.agents.runs",
        frozenset({"run_workspace"}),
        frozenset({"ergora.agents.runs", "ergora.agents.stage_driver"}),
    ),
    (
        "ergora.native.registration",
        frozenset({"registration_io"}),
        frozenset({"ergora.native.registration", "ergora.configuration.registrations"}),
    ),
    (
        "ergora.development.native",
        frozenset({
            "task_approval",
            "task_cancellation",
            "task_design_source",
            "task_export",
            "task_fixed_candidate_check",
            "task_work_priority",
        }),
        frozenset({"ergora.development.native", "ergora.development.application"}),
    ),
    (
        "ergora.development.native",
        frozenset({"task_submission"}),
        frozenset({"ergora.development.native", "ergora.development.application", "ergora.operations.backups"}),
    ),
    (
        "ergora.development.native",
        frozenset({"task_reconciliation"}),
        frozenset({"ergora.development.native", "ergora.development.application", "ergora.development.runtime.creation"}),
    ),
    (
        "ergora.development.runtime.creation_process",
        frozenset({"task_preparation"}),
        frozenset({"ergora.development.runtime.creation_process", "ergora.development.application"}),
    ),
    (
        "ergora.development.runtime.creation_process",
        frozenset({"task_creation"}),
        frozenset({
            "ergora.development.runtime.creation_process",
            "ergora.development.application",
            "ergora.development.runtime.executor",
        }),
    ),
    (
        "ergora.training.native",
        frozenset({
            "training_setup",
            "training_preparation",
            "training_submission",
            "training_execution",
            "training_release",
            "training_cancellation",
        }),
        frozenset({"ergora.training.native", "ergora.training.application"}),
    ),
    (
        "ergora.training.execution_protocol",
        frozenset({"admit_cycle_capacity"}),
        frozenset({"ergora.training.execution_protocol", "ergora.training.cycles"}),
    ),
    (
        "ergora.training.execution_protocol",
        frozenset({"record_stopped"}),
        frozenset({"ergora.training.execution_protocol", "ergora.training.runtime.budget"}),
    ),
    (
        "ergora.issues.backends",
        frozenset({"create_comment", "add_label"}),
        frozenset({"ergora.issues.backends", "ergora.issues.writebacks"}),
    ),
    (
        "ergora.issues.writebacks",
        frozenset({"send"}),
        frozenset({"ergora.issues.writebacks", "ergora.interfaces.cli", "ergora.interfaces.web"}),
    ),
    (
        "ergora.operations.backups",
        frozenset({"create", "restore"}),
        frozenset({"ergora.operations.backups", "ergora.interfaces.cli"}),
    ),
    (
        "ergora.operations.services",
        frozenset({"control"}),
        frozenset({"ergora.operations.services", "ergora.interfaces.cli", "ergora.interfaces.web"}),
    ),
)


def _imports_target_module(tree: ast.AST, package: str, target_module: str) -> bool:
    parent_pkg, _, leaf = target_module.rpartition(".")
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(alias.name == target_module or alias.name.startswith(target_module + ".") for alias in node.names):
                return True
        elif isinstance(node, ast.ImportFrom):
            source = resolve_name("." * node.level + (node.module or ""), package)
            if source == target_module:
                return True
            if source == parent_pkg and any(alias.name in (leaf, "*") for alias in node.names):
                return True
        elif isinstance(node, ast.Call) and _is_dynamic_import_of(node, target_module):
            return True
    return False


def _is_dynamic_import_of(node: ast.Call, target_module: str) -> bool:
    func = node.func
    is_import_call = (
        (isinstance(func, ast.Attribute) and func.attr == "import_module")
        or (isinstance(func, ast.Name) and func.id in {"import_module", "__import__"})
    )
    if not is_import_call or not node.args:
        return False
    first = node.args[0]
    return isinstance(first, ast.Constant) and first.value == target_module


def _find_guarded_symbol_uses(
    tree: ast.AST,
    *,
    package: str,
    target_module: str,
    guarded_symbols: frozenset[str],
) -> list[tuple[int, str]]:
    """Return (lineno, reason) for direct, relative, aliased, wildcard, or getattr references to guarded symbols."""
    findings: list[tuple[int, str]] = []
    imports_target = _imports_target_module(tree, package, target_module)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            source = resolve_name("." * node.level + (node.module or ""), package)
            if source == target_module:
                for alias in node.names:
                    if alias.name == "*":
                        findings.append((node.lineno, f"wildcard import from {target_module}"))
                    elif alias.name in guarded_symbols:
                        findings.append((node.lineno, f"direct import of {target_module}.{alias.name}"))
        elif imports_target and isinstance(node, ast.Attribute) and node.attr in guarded_symbols:
            findings.append((node.lineno, f"attribute access .{node.attr} alongside {target_module} import"))
        elif imports_target and isinstance(node, ast.Call):
            if (
                isinstance(node.func, ast.Name)
                and node.func.id == "getattr"
                and len(node.args) >= 2
                and isinstance(node.args[1], ast.Constant)
                and isinstance(node.args[1].value, str)
                and node.args[1].value in guarded_symbols
            ):
                findings.append((node.lineno, f"getattr bypass for {node.args[1].value}"))
    return sorted(set(findings))


def test_authoritative_write_entrypoints_allow_only_authorized_callers(module_paths):
    for target_module, guarded_symbols, allowed_callers in _AUTHORITATIVE_WRITE_GATES:
        target_path = module_paths.get(target_module)
        defined_symbols: set[str] = set()
        if target_path is not None:
            target_tree = ast.parse(target_path.read_text(encoding="utf-8"), filename=str(target_path))
            defined_symbols = {
                node.name
                for node in target_tree.body
                if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
            }
            for cls in target_tree.body:
                if isinstance(cls, ast.ClassDef):
                    defined_symbols.update(
                        item.name
                        for item in cls.body
                        if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef)
                    )

        violations: list[tuple[str, int, str]] = []
        authorized_hits: set[str] = set()
        for module, path in module_paths.items():
            package = module if path.name == "__init__.py" else module.rpartition(".")[0]
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            hits = _find_guarded_symbol_uses(
                tree,
                package=package,
                target_module=target_module,
                guarded_symbols=guarded_symbols,
            )
            if module in allowed_callers:
                for _, reason in hits:
                    for sym in guarded_symbols:
                        if sym in reason:
                            authorized_hits.add(sym)
            elif hits:
                violations.extend((module, lineno, reason) for lineno, reason in hits)

        assert not violations, f"Unauthorized caller(s) of {target_module}: {violations}"
        present_guarded = guarded_symbols & defined_symbols
        if present_guarded:
            assert present_guarded <= authorized_hits, (
                f"Expected authorized gateway caller for {sorted(present_guarded - authorized_hits)}"
            )


@pytest.mark.parametrize(
    "module,source,expected_blocked",
    [
        # Positive controls: adapter calling authorized application entrypoints or read-only workflow helpers.
        (
            "ergora.campaigns.task_acceptance",
            "from ergora.campaigns.application import record_acceptance, claim_successor\n"
            "record_acceptance()\nclaim_successor()\n",
            False,
        ),
        (
            "ergora.interfaces.campaign_http",
            "from ergora.campaigns import workflow\nworkflow.read_acceptance_history()\n",
            False,
        ),
        # Negative controls: direct, relative, aliased, dynamic, getattr, and wildcard bypasses.
        (
            "ergora.campaigns.task_acceptance",
            "from ergora.campaigns.workflow import send_acceptance\nsend_acceptance()\n",
            True,
        ),
        (
            "ergora.interfaces.campaign_http",
            "from ..campaigns.workflow import send_claim as sneaky\nsneaky()\n",
            True,
        ),
        (
            "ergora.interfaces.cli",
            "import ergora.campaigns.workflow as wf\nwf.send_acceptance()\n",
            True,
        ),
        (
            "ergora.campaigns.task_acceptance",
            "from . import workflow as local_wf\ngetattr(local_wf, 'send_claim')()\n",
            True,
        ),
        (
            "ergora.campaigns.task_acceptance",
            "import importlib\nwf = importlib.import_module('ergora.campaigns.workflow')\nwf.send_acceptance()\n",
            True,
        ),
        (
            "ergora.campaigns.task_acceptance",
            "from .workflow import *\n",
            True,
        ),
    ],
)
def test_authoritative_write_gate_blocks_direct_relative_alias_getattr_and_wildcard_bypasses(
    module,
    source,
    expected_blocked,
):
    package = module.rpartition(".")[0]
    hits = _find_guarded_symbol_uses(
        ast.parse(source, filename=f"{module}.py"),
        package=package,
        target_module="ergora.campaigns.workflow",
        guarded_symbols=frozenset({"send_acceptance", "send_claim"}),
    )
    assert bool(hits) is expected_blocked, (module, hits)


def test_runtime_action_observations_has_no_dynamic_imports(module_imports, module_paths):
    target = "ergora.runtime.action_observations"
    assert "importlib" not in module_imports[target]
    tree = ast.parse(module_paths[target].read_text(encoding="utf-8"), filename=str(module_paths[target]))
    dynamic_calls = [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and (
            (isinstance(node.func, ast.Attribute) and node.func.attr == "import_module")
            or (isinstance(node.func, ast.Name) and node.func.id in {"import_module", "__import__"})
        )
    ]
    assert not dynamic_calls, f"Unexpected dynamic import in {target}: lines {dynamic_calls}"


def test_cross_package_callers_use_public_runtime_clock_and_process_apis(module_paths):
    checks = (
        ("ergora.runtime.budget_clock", frozenset({"_clock"})),
        ("ergora.runtime.processes", frozenset({"_adopt_children", "_reap_children"})),
    )
    for target_module, forbidden_symbols in checks:
        violations: list[tuple[str, int, str]] = []
        for module, path in module_paths.items():
            if module == target_module:
                continue
            package = module if path.name == "__init__.py" else module.rpartition(".")[0]
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            hits = _find_guarded_symbol_uses(
                tree,
                package=package,
                target_module=target_module,
                guarded_symbols=forbidden_symbols,
            )
            violations.extend((module, lineno, reason) for lineno, reason in hits)
        assert not violations, f"Cross-package private {target_module} usage: {violations}"
