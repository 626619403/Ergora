"""Shared training runner and prepared-installation fixture factories (ERG-TEST-01)."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import ergora.native.resources as native_resources

_FIXTURES_DIR = Path(__file__).resolve().parent


def make_prepared_training_installation(tmp_path_factory):
    if sys.platform != "linux":
        pytest.skip("Native source preparation uses Linux/WSL2 directory synchronization")
    root = tmp_path_factory.mktemp("native-source-parent") / "training runtime with spaces"
    receipt = native_resources.prepare_training(root, protocol=native_resources.TRAINING_PROTOCOL)
    return root, receipt


def make_configuration_source(tmp_path: Path, monkeypatch) -> dict:
    """A real reviewed source identity; constructing its reference never imports it."""
    import ergora.training.configuration as training_configuration

    source = tmp_path / "trusted configuration source"
    source.mkdir()
    environment = dict(
        os.environ,
        GIT_AUTHOR_NAME="Fixture",
        GIT_AUTHOR_EMAIL="fixture@example.test",
        GIT_COMMITTER_NAME="Fixture",
        GIT_COMMITTER_EMAIL="fixture@example.test",
    )

    def git(root: Path, *arguments: str) -> str:
        result = subprocess.run(
            ["git", "-C", str(root), *arguments],
            env=environment,
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )
        return result.stdout.strip()

    def commit(root: Path, message: str) -> str:
        git(root, "add", ".")
        git(root, "-c", "commit.gpgsign=false", "commit", "-m", message)
        return git(root, "rev-parse", "HEAD")

    git(source, "init")
    shutil.copyfile(_FIXTURES_DIR / "training_configuration_driver.py", source / "driver.py")
    source_commit = commit(source, "trusted test-only CPU configuration driver")
    markers = tmp_path / "configuration markers"
    monkeypatch.setenv("ERGORA_TEST_CONFIGURATION_MARKERS", str(markers))
    selected = training_configuration.source_reference(source, source_commit, "driver.py")
    contract_sha = hashlib.sha256((source / "driver.py").read_bytes()).hexdigest()
    input_sha = hashlib.sha256(json.dumps(list(range(3500, 3548)), separators=(",", ":")).encode()).hexdigest()
    screen_plan = {
        "scheme": "fixture-cpu-screen-v1",
        "requested_tier": "screened",
        "verification_experiment_id": "cpu-full-verification",
        "input_plan": {"scheme": "fixed-positive-integers-v1", "sha256": input_sha},
        "window": {
            "unit": "source_samples",
            "minimum_work": 1,
            "maximum_work": 48,
            "warmup_maximum_work": 0,
            "maximum_windows": 1,
            "maximum_seconds": 10.5,
        },
        "checks": [
            {"id": name, "kind": kind, "contract_sha256": contract_sha, "source_entrypoint": "driver.py"}
            for name, kind in (("finite-output", "finite"), ("independent-output", "behavior"))
        ],
        "resources": [
            {
                "metric": "peak_rss",
                "unit": "bytes",
                "scope": "whole_runner_process",
                "aggregation": "peak",
                "required": False,
                "limit": None,
            }
        ],
        "screening": {
            "target": "throughput",
            "minimum_improvement_fraction": 0,
            "noise_fraction": 0,
            "comparison_scheme": "fixture-integer-reference-projection-v1",
        },
    }
    return {
        "source": source,
        "reference": selected,
        "markers": markers,
        "git": git,
        "commit": commit,
        "screen_plan": screen_plan,
    }


def make_configuration_project(registration, configuration_source: dict) -> dict:
    """Real source/config commits; registration itself must never import the driver."""
    state, definition = registration
    repository = Path(definition["repo"])
    git, commit = configuration_source["git"], configuration_source["commit"]
    configuration = repository / "src/configuration.json"
    configuration.parent.mkdir()
    baseline_raw = b'{ "global_batch": 12, "microbatch": 3, "strategy": "redundant-loop" }\r\n'
    configuration.write_bytes(baseline_raw)
    baseline_commit = commit(repository, "baseline CPU source configuration")
    candidate_raw = b'{"global_batch":24,"microbatch":6,"strategy":"closed-form"}\n'
    configuration.write_bytes(candidate_raw)
    candidate_commit = commit(repository, "candidate CPU source configuration")
    selected = configuration_source["reference"]
    runner = {
        "schema_version": 2,
        "runner_template_id": "configuration-cpu",
        "project": "demo",
        "repo": definition["repo"],
        "command": [
            str(Path(definition["execution"]["installation"]) / ".venv/bin/python"),
            "{configuration_driver}",
            "{configuration_request}",
        ],
        "timeout_seconds": 20,
        "configuration_readback": {
            "protocol": "training-configuration-driver-v1",
            "source": selected,
            "prepared_json_format": None,
            "baseline_reference_protocol": None,
            "screen": None,
            "manifest_configuration_role": "source-bytes",
            "observation_scheme": "fixture-cpu-configuration-v1",
        },
    }
    return {
        "state": state,
        "definition": definition,
        "runner": runner,
        "markers": configuration_source["markers"],
        "baseline_raw": baseline_raw,
        "baseline_commit": baseline_commit,
        "candidate_raw": candidate_raw,
        "candidate_commit": candidate_commit,
        "configuration": configuration,
        "source": configuration_source["source"],
        "git": git,
        "commit": commit,
        "screen_plan": configuration_source["screen_plan"],
    }
