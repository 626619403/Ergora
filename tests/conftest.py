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
from fixtures.issues_support import candidate_for, make_issue_source, make_remote_candidate, writer_for
from fixtures.registrations_support import (
    make_experiments,
    make_reference_installation,
    make_registration,
)
from fixtures.review_support import make_review_manifest
from fixtures.training_cycle_support import (
    make_archive,
    make_cycle_selection,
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
def source(tmp_path: Path):
    yield from make_issue_source(tmp_path)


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
def review_manifest(tmp_path: Path):
    return make_review_manifest(tmp_path)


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
def search_request():
    return make_search_request()


@pytest.fixture
def search_input(request, search_request, configuration_source, tmp_path: Path, monkeypatch):
    return make_search_input(request, search_request, configuration_source, tmp_path, monkeypatch)


@pytest.fixture
def search_execution(search_input, service, configuration_source, tmp_path: Path, request):
    return make_search_execution(search_input, service, configuration_source, tmp_path, request)
