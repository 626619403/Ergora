"""Repository-wide shared pytest fixtures.

Shared fixtures live here so test modules never import sibling `test_*` modules.
Domain-specific helper functions live under `tests/fixtures/*_support.py`.
Modules requiring specialized `installation` variants (e.g. managed training runtime
installations) override `installation` locally at module scope while reusing
`registration` and `experiments` automatically via pytest fixture resolution.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from fixtures.agents_support import (
    make_native_correction_case,
    make_native_session_case,
)
from fixtures.development_support import (
    make_budget_creation,
    make_budget_graph,
    make_cancellation_client,
    make_creation_project,
    make_full_creation,
    make_full_graph,
    make_native_client,
    make_original_input,
    make_prepared_composition,
    make_submitted_creation,
    make_task_store,
    make_work_creation,
    make_work_graph,
)
from fixtures.issues_support import (
    candidate_for,
    make_issue_creation,
    make_issue_source,
    make_remote_candidate,
    make_source_submission,
    writer_for,
)
from fixtures.registrations_support import (
    make_experiments,
    make_reference_installation,
    make_registration,
)
from fixtures.review_support import (
    make_requirements_creation,
    make_requirements_input,
    make_review_manifest,
)
from fixtures.task_runtime_support import (
    make_closed_evidence,
    make_export_client,
    make_external_client,
    make_external_task,
    make_original_job,
    make_pending_plan,
)
from fixtures.training_cycle_support import (
    make_archive,
    make_controller_admission,
    make_controller_dispatch,
    make_cycle_budget_root,
    make_cycle_candidate,
    make_cycle_operation_fault,
    make_cycle_sdk_activity,
    make_cycle_sdk_completion,
    make_cycle_selection,
    make_cycle_workflow,
    make_f1_cpu_snapshot,
    make_historical_execution,
    make_stop_after,
    make_training_prepared,
    make_training_service,
)
from fixtures.training_search_support import (
    make_search_execution,
    make_search_input,
    make_search_request,
)
from fixtures.training_support import (
    make_configuration_project,
    make_configuration_source,
    make_prepared_training_installation,
)
from fixtures.workflow_support import (
    make_base,
    make_converter,
    make_evidence,
)


@pytest.fixture
def supported_headless_preflight(monkeypatch: pytest.MonkeyPatch) -> None:
    # Exercise orchestration with the supported headless platform while retaining native launch gates.
    from ergora.agents.backend_adapters import headless

    if headless.sys.platform != "linux":
        monkeypatch.setattr(headless, "sys", SimpleNamespace(platform="linux"))


@pytest.fixture(scope="module")
def installation(tmp_path_factory) -> Path:
    return make_reference_installation(tmp_path_factory)


@pytest.fixture
def registration(tmp_path: Path, installation: Path):
    return make_registration(tmp_path, installation)


@pytest.fixture
def experiments(registration, request):
    return make_experiments(registration, request)


@pytest.fixture
def base(tmp_path: Path):
    return make_base(tmp_path)


@pytest.fixture
def evidence():
    return make_evidence()


@pytest.fixture
def converter(monkeypatch):
    return make_converter(monkeypatch)


@pytest.fixture
def creation_project(registration):
    return make_creation_project(registration)


@pytest.fixture
def submitted_creation(creation_project, request):
    return make_submitted_creation(creation_project, request)


@pytest.fixture
def native_client(monkeypatch):
    return make_native_client(monkeypatch)


@pytest.fixture
def work_graph(tmp_path: Path):
    return make_work_graph(tmp_path)


@pytest.fixture
def work_creation(creation_project, work_graph, tmp_path: Path):
    return make_work_creation(creation_project, work_graph, tmp_path)


@pytest.fixture
def full_graph(work_graph, tmp_path: Path, request):
    return make_full_graph(work_graph, tmp_path, request)


@pytest.fixture
def full_creation(request, tmp_path: Path):
    return make_full_creation(request, tmp_path)


@pytest.fixture
def budget_graph(work_graph, tmp_path: Path):
    return make_budget_graph(work_graph, tmp_path)


@pytest.fixture
def budget_creation(work_creation, budget_graph, tmp_path: Path):
    return make_budget_creation(work_creation, budget_graph, tmp_path)


@pytest.fixture
def original_input(budget_creation, monkeypatch, request):
    return make_original_input(budget_creation, monkeypatch, request)


@pytest.fixture
def prepared_composition(budget_creation, monkeypatch):
    return make_prepared_composition(budget_creation, monkeypatch)


@pytest.fixture
def task_store(registration, tmp_path: Path):
    return make_task_store(registration, tmp_path)


@pytest.fixture
def cancellation_client(monkeypatch):
    return make_cancellation_client(monkeypatch)


@pytest.fixture
def source(tmp_path: Path):
    yield from make_issue_source(tmp_path)


@pytest.fixture
def issue_creation(source, budget_creation, tmp_path: Path, request):
    return make_issue_creation(source, budget_creation, tmp_path, request)


@pytest.fixture
def source_submission(issue_creation, monkeypatch):
    return make_source_submission(issue_creation, monkeypatch)


@pytest.fixture(params=["github", "gitlab"])
def writer(source, monkeypatch, request):
    return writer_for(source, monkeypatch, request.param)


@pytest.fixture
def candidate(writer, monkeypatch):
    return candidate_for(writer, monkeypatch)


@pytest.fixture
def remote(candidate, monkeypatch):
    return make_remote_candidate(candidate, monkeypatch)


@pytest.fixture
def native_session_case(tmp_path: Path, monkeypatch):
    return make_native_session_case(tmp_path, monkeypatch)


@pytest.fixture
def native_correction_case(native_session_case):
    return make_native_correction_case(native_session_case)


@pytest.fixture
def requirements_creation(budget_creation, budget_graph, tmp_path: Path, request):
    return make_requirements_creation(budget_creation, budget_graph, tmp_path, request)


@pytest.fixture
def requirements_input(requirements_creation, monkeypatch):
    return make_requirements_input(requirements_creation, monkeypatch)


@pytest.fixture
def review_manifest(tmp_path: Path):
    return make_review_manifest(tmp_path)


@pytest.fixture
def export_client(export_task, monkeypatch):
    return make_export_client(export_task, monkeypatch)


@pytest.fixture
def external_task(submitted_creation, native_client, monkeypatch):
    return make_external_task(submitted_creation, native_client, monkeypatch)


@pytest.fixture
def external_client(external_task, monkeypatch):
    return make_external_client(external_task, monkeypatch)


@pytest.fixture
def pending_plan(tmp_path: Path, monkeypatch):
    return make_pending_plan(tmp_path, monkeypatch)


@pytest.fixture
def original_job(pending_plan, monkeypatch):
    return make_original_job(pending_plan, monkeypatch)


@pytest.fixture
def closed_evidence(original_job, converter, monkeypatch):
    return make_closed_evidence(original_job, converter, monkeypatch)


@pytest.fixture(scope="module")
def prepared_training_installation(tmp_path_factory):
    return make_prepared_training_installation(tmp_path_factory)


@pytest.fixture
def configuration_source(tmp_path: Path, monkeypatch):
    return make_configuration_source(tmp_path, monkeypatch)


@pytest.fixture
def configuration_project(registration, configuration_source):
    return make_configuration_project(registration, configuration_source)


@pytest.fixture
def stop_after(monkeypatch):
    return make_stop_after(monkeypatch)


@pytest.fixture
def archive(experiments):
    return make_archive(experiments)


@pytest.fixture
def f1_cpu_snapshot():
    return make_f1_cpu_snapshot()


@pytest.fixture
def cycle_sdk_completion():
    return make_cycle_sdk_completion()


@pytest.fixture
def cycle_workflow():
    return make_cycle_workflow()


@pytest.fixture
def prepared(experiments):
    return make_training_prepared(experiments)


@pytest.fixture
def historical_execution(prepared, request):
    return make_historical_execution(prepared, request)


@pytest.fixture
def service(prepared, monkeypatch, tmp_path: Path):
    return make_training_service(prepared, monkeypatch, tmp_path)


@pytest.fixture
def cycle_selection(prepared, request):
    return make_cycle_selection(prepared, request)


@pytest.fixture
def controller_admission(cycle_selection, tmp_path: Path, request):
    return make_controller_admission(cycle_selection, tmp_path, request)


@pytest.fixture
def cycle_candidate(controller_admission, cycle_operation_fault, service, monkeypatch, cycle_budget_root):
    return make_cycle_candidate(controller_admission, cycle_operation_fault, service, monkeypatch, cycle_budget_root)


@pytest.fixture
def cycle_operation_fault(monkeypatch, tmp_path: Path):
    return make_cycle_operation_fault(monkeypatch, tmp_path)


@pytest.fixture
def controller_dispatch(controller_admission, cycle_operation_fault, monkeypatch, tmp_path: Path):
    return make_controller_dispatch(controller_admission, cycle_operation_fault, monkeypatch, tmp_path)


@pytest.fixture
def cycle_sdk_activity(controller_dispatch, request):
    return make_cycle_sdk_activity(controller_dispatch, request)


@pytest.fixture
def cycle_budget_root(monkeypatch):
    return make_cycle_budget_root(monkeypatch)


@pytest.fixture
def search_request():
    return make_search_request()


@pytest.fixture
def search_input(request, search_request, configuration_source, tmp_path: Path, monkeypatch):
    return make_search_input(request, search_request, configuration_source, tmp_path, monkeypatch)


@pytest.fixture
def search_execution(search_input, service, configuration_source, tmp_path: Path, request):
    return make_search_execution(search_input, service, configuration_source, tmp_path, request)
