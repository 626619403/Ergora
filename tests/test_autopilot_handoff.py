"""Tests for Autopilot proposal-to-execution handoff bundles and evidence return verification."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from ergora.autopilot import engine, handoff, profiles
from ergora.configuration import projects
from ergora.interfaces import cli
from ergora.storage.assets import canonical_sha256
from ergora.storage.state import State


def _make_project(tmp_path: Path, project_id: str = "demo-proj") -> tuple[State, Path]:
    state = State(tmp_path / "home")
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    (repo / "README.md").write_text("# Demo project\n", encoding="utf-8")
    (repo / "notes.md").write_text("Baseline step time: 420ms.\n", encoding="utf-8")
    (repo / "src").mkdir()
    (repo / "src" / "trainer.py").write_text("def step():\n    return 1\n", encoding="utf-8")
    projects.create(state, project_id, repo)
    return state, repo


def _write_stub_cli(bin_dir: Path, name: str, body: str) -> Path:
    path = bin_dir / name
    path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    path.chmod(0o755)
    return path


def _install_stub_backends(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    bin_dir = tmp_path / "stub-bin"
    bin_dir.mkdir(exist_ok=True)
    prompt_log = tmp_path / "stub-prompts.jsonl"

    _write_stub_cli(
        bin_dir,
        "codex",
        f"""import json, pathlib, sys
prompt = sys.stdin.read()
with pathlib.Path({str(prompt_log)!r}).open("a", encoding="utf-8") as fh:
    fh.write(json.dumps({{"tool": "codex", "prompt": prompt}}) + "\\n")
out_path = pathlib.Path(sys.argv[sys.argv.index("--output-last-message") + 1])
result = {{
    "summary": "Structured proposal candidate ready for paired measurement",
    "artifacts": {{"response": "Proposed bounded overlap candidate with zero semantic drift"}},
}}
out_path.write_text(json.dumps(result), encoding="utf-8")
print(json.dumps({{"type": "turn.started"}}))
print(json.dumps({{"type": "turn.completed"}}))
""",
    )
    _write_stub_cli(
        bin_dir,
        "claude",
        f"""import json, pathlib, sys
prompt = sys.stdin.read()
with pathlib.Path({str(prompt_log)!r}).open("a", encoding="utf-8") as fh:
    fh.write(json.dumps({{"tool": "claude", "prompt": prompt}}) + "\\n")
result = {{
    "summary": "Independent review approved candidate and measurement plan",
    "decision": "approve",
    "artifacts": {{"response": "Verified paired A/B plan and invariant coverage"}},
}}
print(json.dumps({{"structured_output": result, "is_error": False}}))
""",
    )
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "empty-codex-home"))
    return prompt_log


def _training_run_config(
    *,
    auto_accept: bool = False,
    extra: dict[str, Any] | None = None,
    workflow: str = "training-optimization",
) -> dict[str, Any]:
    return {
        "project": "demo-proj",
        "workflow": workflow,
        "goal": "Reduce forward-pass latency with bounded paired A/B verification",
        "auto_accept": auto_accept,
        "budget": {"wall_seconds": 60, "leaf_timeout_seconds": 15, "max_rounds": 2},
        "routing": {
            "backend": "codex",
            "model": "gpt-6.2-sol",
            "effort": "max",
            "review_backend": "claude-code",
            "review_model": "controlled-reviewer",
            "review_effort": "xhigh",
            "allow_provider_switch": True,
            "backend_reason": "Controlled independent reviewer",
        },
        "inputs": {
            "context_files": ["notes.md"],
            "extra": extra or {"global_batch_size": 128, "precision": "bf16"},
        },
    }


def _run_accepted_proposal(
    state: State,
    *,
    auto_accept: bool = False,
    extra: dict[str, Any] | None = None,
    workflow: str = "training-optimization",
) -> dict[str, Any]:
    run = engine.start_run(
        state,
        raw_config=_training_run_config(auto_accept=auto_accept, extra=extra, workflow=workflow),
    )
    if auto_accept:
        assert run["status"] == "completed"
        return run
    assert run["status"] == "awaiting_acceptance"
    decision_id = run["pending_decision"]["decision_id"]
    done = engine.decide_run(
        state,
        run["run_id"],
        "approve",
        engine.DecisionOptions(note="Accepted for explicit handoff", expected_decision_id=decision_id),
    )
    assert done["status"] == "completed"
    return done


def _resign_run_state(state: State, run_id: str, mutator: Any) -> dict[str, Any]:
    state_path = state.root / "autopilot" / "runs" / run_id / "state.json"
    doc = json.loads(state_path.read_text(encoding="utf-8"))
    mutator(doc)
    body = {k: v for k, v in doc.items() if k != "state_sha256"}
    persisted = {**body, "state_sha256": canonical_sha256(body)}
    state_path.write_text(json.dumps(persisted, sort_keys=True) + "\n", encoding="utf-8")
    return persisted


def _resign_handoff(path: Path, base_doc: dict[str, Any], mutator: Any) -> None:
    doc = copy.deepcopy(base_doc)
    mutator(doc)
    body = {k: v for k, v in doc.items() if k != "handoff_sha256"}
    persisted = {**body, "handoff_sha256": canonical_sha256(body)}
    path.write_text(json.dumps(persisted, sort_keys=True) + "\n", encoding="utf-8")


def _resign_evidence_packet(path: Path, base_doc: dict[str, Any], mutator: Any) -> None:
    doc = copy.deepcopy(base_doc)
    mutator(doc)
    core = {k: v for k, v in doc.items() if k not in ("evidence_sha256", "next_round_inputs", "packet_sha256")}
    evidence_sha = canonical_sha256(core)
    doc["evidence_sha256"] = evidence_sha
    packet_body = {k: v for k, v in doc.items() if k != "packet_sha256"}
    persisted = {**packet_body, "packet_sha256": canonical_sha256(packet_body)}
    path.write_text(json.dumps(persisted, sort_keys=True) + "\n", encoding="utf-8")


def _build_nested_dict(levels: int) -> dict[str, Any]:
    node: Any = 1
    for idx in range(levels - 1):
        node = {f"k{idx}": node}
    assert isinstance(node, dict)
    return node


@pytest.mark.skipif(os.name == "nt", reason="POSIX executable stub backends for real on-disk leaf receipts")
def test_export_training_and_development_handoffs_from_accepted_runs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    state, _ = _make_project(tmp_path)
    _install_stub_backends(tmp_path, monkeypatch)

    train_run = _run_accepted_proposal(state, auto_accept=False)
    export_dir = tmp_path / "exports" / "train-round-1"
    ho_train = handoff.export_execution_handoff(
        state,
        train_run["run_id"],
        kind="training-experiment",
        output_dir=export_dir,
        notes="Prepare paired bf16 run under registered runner",
    )

    assert ho_train["schema_version"] == 1
    assert ho_train["kind"] == "autopilot-execution-handoff"
    assert ho_train["handoff_kind"] == "training-experiment"
    assert ho_train["execution_authorized"] is False
    assert ho_train["acceptance"]["source"] == "human_final_accept"
    assert len(ho_train["leaf_receipts"]) == 5
    assert {item["short_node"] for item in ho_train["leaf_receipts"]} == set(handoff.TRAINING_PREDECESSOR_STAGES)
    for receipt in ho_train["leaf_receipts"]:
        disk_file = state.root / receipt["result_relpath"]
        assert receipt["result_sha256"] == hashlib.sha256(disk_file.read_bytes()).hexdigest()

    payload = ho_train["payload"]
    assert payload["execution_authorized"] is False
    assert payload["experiment_draft_scaffold"]["contract_approved"] is False
    assert payload["experiment_draft_scaffold"]["execution"] == {"operation": "full-verify"}
    assert any("ergora run training" in gate for gate in payload["required_operator_gates"])

    stored_path = Path(ho_train["path"])
    exported_path = Path(ho_train["exported_path"])
    assert stored_path.read_bytes() == exported_path.read_bytes()
    assert "path" not in json.loads(exported_path.read_text(encoding="utf-8"))

    # Overwrite, symlink, grandparent symlink, .. traversal, and internal handoffs dir all refused
    with pytest.raises(ValueError, match="Refusing to overwrite existing handoff"):
        handoff.export_execution_handoff(state, train_run["run_id"], kind="training-experiment", output_dir=export_dir)

    real_gp = tmp_path / "real-gp"
    (real_gp / "sub").mkdir(parents=True)
    sym_gp = tmp_path / "sym-gp"
    sym_gp.symlink_to(real_gp)
    for bad_out in (
        sym_gp,
        sym_gp / "sub" / "nested-out",
        tmp_path / "exports" / ".." / "escaped",
        stored_path.parent,
        stored_path.parent / "sub-dir",
    ):
        with pytest.raises(ValueError):
            handoff.export_execution_handoff(state, train_run["run_id"], kind="training-experiment", output_dir=bad_out)

    # Auto-accepted development-work handoff with explicit scope and strict allowed_paths validation
    dev_run = _run_accepted_proposal(
        state,
        auto_accept=True,
        extra={
            "allowed_paths": ["src/trainer.py", "notes.md"],
            "acceptance": ["All unit tests pass"],
            "constraints": ["Keep public API unchanged"],
        },
    )
    ho_dev = handoff.export_execution_handoff(state, dev_run["run_id"], kind="development-work")
    assert ho_dev["execution_authorized"] is False
    assert ho_dev["acceptance"]["source"] == "auto_accept"
    assert ho_dev["payload"]["scope"]["allowed_paths"] == ["notes.md", "src/trainer.py"]
    assert ho_dev["payload"]["stage_receipts"]["planning"]
    assert ho_dev["payload"]["stage_receipts"]["contract"]
    assert ho_dev["payload"]["stage_receipts"]["review"]
    assert any("ergora run development" in gate for gate in ho_dev["payload"]["required_operator_gates"])

    with pytest.raises(ValueError, match="Unsupported handoff kind"):
        handoff.export_execution_handoff(state, dev_run["run_id"], kind="arbitrary-shell")

    # Non-list allowed_paths fails closed instead of silently falling back
    _resign_run_state(
        state,
        dev_run["run_id"],
        lambda doc: doc["initial_context"]["extra"].update(allowed_paths="src/trainer.py"),
    )
    with pytest.raises(ValueError, match="allowed_paths must be a list"):
        handoff.export_execution_handoff(state, dev_run["run_id"], kind="development-work")


@pytest.mark.skipif(os.name == "nt", reason="POSIX executable stub backends for acceptance provenance checks")
def test_export_rejects_ineligible_statuses_and_forged_acceptance_provenance(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    state, _ = _make_project(tmp_path)
    _install_stub_backends(tmp_path, monkeypatch)

    awaiting = engine.start_run(state, raw_config=_training_run_config(auto_accept=False))
    with pytest.raises(ValueError, match="not eligible for execution handoff"):
        handoff.export_execution_handoff(state, awaiting["run_id"], kind="training-experiment")

    aborted = engine.decide_run(
        state,
        awaiting["run_id"],
        "abort",
        engine.DecisionOptions(note="Abort", expected_decision_id=awaiting["pending_decision"]["decision_id"]),
    )
    with pytest.raises(ValueError, match="not eligible for execution handoff"):
        handoff.export_execution_handoff(state, aborted["run_id"], kind="training-experiment")

    running_run = engine.start_run(
        state,
        raw_config=_training_run_config(auto_accept=False),
        options=engine.StartOptions(auto_advance=False),
    )
    with pytest.raises(ValueError, match="not eligible for execution handoff"):
        handoff.export_execution_handoff(state, running_run["run_id"], kind="training-experiment")
    engine.stop_run(state, running_run["run_id"], reason="Operator halted")
    with pytest.raises(ValueError, match="not eligible for execution handoff"):
        handoff.export_execution_handoff(state, running_run["run_id"], kind="training-experiment")

    # Test forged/invalid provenance mutations against a baseline completed run snapshot
    base_run = _run_accepted_proposal(state, auto_accept=False)
    rid = base_run["run_id"]
    state_path = state.root / "autopilot" / "runs" / rid / "state.json"
    orig_bytes = state_path.read_bytes()

    mutations: list[tuple[str, Any]] = [
        ("not eligible", lambda d: d.update(status="needs_reconciliation", reconciliation={"node": "root/flow/map"})),
        ("unresolved", lambda d: d.update(in_flight_leaves=[{"node": "root/flow/map"}])),
        ("verdict is 'rejected'", lambda d: d["acceptance_report"].update(verdict="rejected")),
        # P0-1: Forged verdict="accepted" MUST NOT bypass missing human/auto provenance
        (
            "lacks verified final acceptance",
            lambda d: (
                d["acceptance_report"].update(verdict="accepted"),
                d["config"].update(auto_accept=False),
                d["checkpoints"].update(final_accept={"mode": "human", "when": "after"}),
                d.update(decision_history=[]),
            ),
        ),
        # P0-1: Stale config.auto_accept=True MUST NOT override runtime checkpoints.final_accept.mode="human" or absent final_accept
        (
            "lacks verified final acceptance",
            lambda d: (
                d["config"].update(auto_accept=True),
                d["checkpoints"].update(final_accept={"mode": "human", "when": "after"}),
                d.update(decision_history=[]),
            ),
        ),
        (
            "lacks verified final acceptance",
            lambda d: (
                d["config"].update(auto_accept=True),
                d["checkpoints"].pop("final_accept", None),
                d.update(decision_history=[]),
            ),
        ),
        # P0-1: Wrong decision phase ("before") rejected
        (
            "lacks verified final acceptance",
            lambda d: d["decision_history"][-1].update(phase="before"),
        ),
        # P0-1 / P1-1: bool-as-int in decision_history round, run round, or schema_version rejected
        (
            "lacks verified final acceptance",
            lambda d: d["decision_history"][-1].update(round=True),
        ),
        ("invalid round", lambda d: (d.update(round=True), d["acceptance_report"].update(round=True))),
        ("invalid acceptance_report", lambda d: d["acceptance_report"].update(schema_version=True)),
    ]
    for expected_err, mutator in mutations:
        state_path.write_bytes(orig_bytes)
        _resign_run_state(state, rid, mutator)
        with pytest.raises(ValueError, match=expected_err):
            handoff.export_execution_handoff(state, rid, kind="training-experiment")


@pytest.mark.skipif(os.name == "nt", reason="POSIX executable stub backends & symlinks")
def test_export_rejects_manifest_tamper_leaf_substitution_and_verdict_forgery(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    state, _ = _make_project(tmp_path)
    _install_stub_backends(tmp_path, monkeypatch)

    # Custom in-memory leaf_runner has no on-disk receipt -> fails closed
    custom_run = engine.start_run(
        state,
        raw_config={
            "project": "demo-proj",
            "workflow": "training-optimization",
            "goal": "In-memory runner only",
            "auto_accept": True,
        },
        options=engine.StartOptions(
            leaf_runner=lambda _req: {"status": "succeeded", "result": {"summary": "ok", "verdict": "approve"}}
        ),
    )
    with pytest.raises(ValueError, match="missing"):
        handoff.export_execution_handoff(state, custom_run["run_id"], kind="training-experiment")

    run = _run_accepted_proposal(state, auto_accept=True)
    rid = run["run_id"]
    state_path = state.root / "autopilot" / "runs" / rid / "state.json"
    orig_state = state_path.read_bytes()

    # On-disk result.json tamper, symlink replacement, deletion, and manifest tamper
    first_agent_run = run["node_states"][run["leaves"][0]["path"]]["last_run_id"]
    result_file = state.root / "runs" / first_agent_run / "result.json"
    orig_result = result_file.read_bytes()

    result_file.write_text('{"summary": "tampered"}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        handoff.export_execution_handoff(state, rid, kind="training-experiment")

    copy_file = tmp_path / "identical-result.json"
    copy_file.write_bytes(orig_result)
    result_file.unlink()
    result_file.symlink_to(copy_file)
    with pytest.raises(ValueError, match="symlink"):
        handoff.export_execution_handoff(state, rid, kind="training-experiment")

    result_file.unlink()
    with pytest.raises(ValueError, match="does not exist"):
        handoff.export_execution_handoff(state, rid, kind="training-experiment")
    result_file.write_bytes(orig_result)

    manifest_json = state.root / "autopilot" / "runs" / rid / "manifest" / "manifest.json"
    orig_manifest = manifest_json.read_bytes()
    manifest_json.write_text('{"tampered": true}\n', encoding="utf-8")
    with pytest.raises(ValueError):
        handoff.export_execution_handoff(state, rid, kind="training-experiment")
    manifest_json.write_bytes(orig_manifest)

    # P0-3: Leaf receipt substitution (copy leaf 0's real receipt into leaf 1) fails closed on instance mismatch!
    leaf0 = run["leaves"][0]["path"]
    leaf1 = run["leaves"][1]["path"]

    def _substitute_leaf(doc: dict[str, Any]) -> None:
        src = copy.deepcopy(doc["node_states"][leaf0])
        doc["node_states"][leaf1] = src
        for row in doc["acceptance_report"]["leaf_results"]:
            if row["node"] == leaf1:
                row["agent_run_id"] = src["last_run_id"]
                row["input_digest"] = src["last_input_digest"]
                row["output_sha256"] = src["output_sha256"]
                row["verdict"] = src["verdict"]

    _resign_run_state(state, rid, _substitute_leaf)
    with pytest.raises(ValueError, match="inspect_run verification"):
        handoff.export_execution_handoff(state, rid, kind="training-experiment")

    # P0-3: Duplicate or dropped leaves vs compiled manifest fail closed
    state_path.write_bytes(orig_state)
    _resign_run_state(state, rid, lambda d: d["leaves"].append(copy.deepcopy(d["leaves"][0])))
    with pytest.raises(ValueError, match="duplicate leaf paths"):
        handoff.export_execution_handoff(state, rid, kind="training-experiment")

    state_path.write_bytes(orig_state)
    _resign_run_state(state, rid, lambda d: d["leaves"].pop())
    with pytest.raises(ValueError, match="do not match frozen manifest"):
        handoff.export_execution_handoff(state, rid, kind="training-experiment")

    # P0-3: Forged verdict in state.json contradicting on-disk reviewer result.json fails closed
    state_path.write_bytes(orig_state)
    rev_path = "root/measurement/review"
    _resign_run_state(
        state,
        rid,
        lambda d: (
            d["node_states"][rev_path].update(verdict="request-changes"),
            [
                row.update(verdict="request-changes")
                for row in d["acceptance_report"]["leaf_results"]
                if row["node"] == rev_path
            ],
        ),
    )
    with pytest.raises(ValueError, match="differs from on-disk result verdict"):
        handoff.export_execution_handoff(state, rid, kind="training-experiment")

    # P0-3 / P2-2: Path traversal in allowed_paths (development) and context_files.source (training) fail closed
    state_path.write_bytes(orig_state)
    _resign_run_state(state, rid, lambda d: d["initial_context"]["extra"].update(allowed_paths=["../outside"]))
    with pytest.raises(ValueError, match="relative paths"):
        handoff.export_execution_handoff(state, rid, kind="development-work")

    state_path.write_bytes(orig_state)
    _resign_run_state(
        state,
        rid,
        lambda d: d["initial_context"]["context_files"][0].update(source="../outside.md"),
    )
    with pytest.raises(ValueError, match="relative paths"):
        handoff.export_execution_handoff(state, rid, kind="training-experiment")


@pytest.mark.skipif(os.name == "nt", reason="POSIX executable stub backends & symlinks")
def test_list_and_inspect_handoff_path_traversal_nested_gates_and_run_binding(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    state, _ = _make_project(tmp_path)
    _install_stub_backends(tmp_path, monkeypatch)

    run = _run_accepted_proposal(state, auto_accept=True)
    run_id = run["run_id"]
    assert handoff.list_handoffs(state, run_id) == []

    ho1 = handoff.export_execution_handoff(state, run_id, kind="training-experiment", notes="First")
    ho2 = handoff.export_execution_handoff(state, run_id, kind="development-work", notes="Second")

    listed = handoff.list_handoffs(state, run_id)
    assert {item["handoff_id"] for item in listed} == {ho1["handoff_id"], ho2["handoff_id"]}
    assert handoff.inspect_handoff(state, run_id, ho1["handoff_id"])["handoff_sha256"] == ho1["handoff_sha256"]

    for bad_run_id in ("../profiles", "abc/def", "not-hex-id!!", "../../etc/passwd"):
        with pytest.raises(ValueError, match="Invalid Autopilot run ID"):
            handoff.list_handoffs(state, bad_run_id)
        with pytest.raises(ValueError, match="Invalid Autopilot run ID"):
            handoff.inspect_handoff(state, bad_run_id, ho1["handoff_id"])

    for bad_hid in ("../state", "ho-123/../../etc", "ho.with.dots", "evidence-abcdef123456", ""):
        with pytest.raises(ValueError, match="Invalid Autopilot handoff ID"):
            handoff.inspect_handoff(state, run_id, bad_hid)

    ho1_path = Path(ho1["path"])
    ho1_orig = ho1_path.read_bytes()
    ho1_doc = json.loads(ho1_orig.decode("utf-8"))

    # Unsigned tamper fails digest check
    tampered = copy.deepcopy(ho1_doc)
    tampered["notes"] = "tampered note"
    ho1_path.write_text(json.dumps(tampered), encoding="utf-8")
    with pytest.raises(ValueError, match="digest mismatch"):
        handoff.inspect_handoff(state, run_id, ho1["handoff_id"])
    with pytest.raises(ValueError, match="digest mismatch"):
        handoff.list_handoffs(state, run_id)

    # P1-1: Re-signed forged top-level/nested auth gates and bool-as-int fail closed!
    resigned_cases: list[tuple[str, Any]] = [
        ("execution_authorized=false", lambda d: d.update(execution_authorized=True)),
        ("payload violates execution_authorized=false", lambda d: d["payload"].update(execution_authorized=True)),
        (
            "contract_approved=false",
            lambda d: d["payload"]["experiment_draft_scaffold"].update(contract_approved=True),
        ),
        ("Corrupted Autopilot handoff", lambda d: d.update(schema_version=True)),
        ("Corrupted Autopilot handoff", lambda d: d.update(round=True)),
        ("Corrupted Autopilot handoff", lambda d: d.pop("created_at", None)),
        ("Corrupted Autopilot handoff", lambda d: d.update(created_at=12345)),
    ]
    for err_pat, mutator in resigned_cases:
        _resign_handoff(ho1_path, ho1_doc, mutator)
        with pytest.raises(ValueError, match=err_pat):
            handoff.inspect_handoff(state, run_id, ho1["handoff_id"])
        with pytest.raises(ValueError, match=err_pat):
            handoff.list_handoffs(state, run_id)

    # Symlinked stored handoff fails closed
    copy_file = tmp_path / "ho1-copy.json"
    copy_file.write_bytes(ho1_orig)
    ho1_path.unlink()
    ho1_path.symlink_to(copy_file)
    with pytest.raises(ValueError, match="symlink"):
        handoff.inspect_handoff(state, run_id, ho1["handoff_id"])
    ho1_path.unlink()
    ho1_path.write_bytes(ho1_orig)

    # P1-1: Run-state binding mismatch detected on inspect_handoff and list_handoffs
    _resign_run_state(state, run_id, lambda d: d.update(acceptance_note="mutated after export"))
    with pytest.raises(ValueError, match="does not match live completed run"):
        handoff.inspect_handoff(state, run_id, ho1["handoff_id"])
    with pytest.raises(ValueError, match="does not match live completed run"):
        handoff.list_handoffs(state, run_id)


@pytest.mark.skipif(os.name == "nt", reason="POSIX executable stub backends")
def test_handoff_cli_uses_recorded_receipts_and_reports_verification_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
):
    state, repo = _make_project(tmp_path)
    prompt_log = _install_stub_backends(tmp_path, monkeypatch)
    run = _run_accepted_proposal(state)
    run_id = run["run_id"]
    dispatched = prompt_log.read_bytes()
    prefix = ["--home", str(state.root), "workflow", "autopilot", "handoff"]
    capsys.readouterr()

    def invoke(*args: str, code: int = 0) -> dict[str, Any]:
        assert cli.main([*prefix, *args]) == code
        output = capsys.readouterr()
        assert not output.err
        return json.loads(output.out)

    exported = invoke("export", run_id, "--kind", "training-experiment")
    handoff_id = exported["handoff_id"]
    assert exported["manifest_digest"] == run["manifest_digest"]
    assert exported["execution_authorized"] is False
    assert invoke("li", run_id)["handoffs"][0]["handoff_id"] == handoff_id
    assert invoke("inspect", run_id, handoff_id)["handoff_sha256"] == exported["handoff_sha256"]

    receipt = repo / "measurement.json"
    receipt.write_text('{"step_ms": 368.5}', encoding="utf-8")
    packet = invoke(
        "attach-evidence", run_id, handoff_id, "--evidence-file", str(receipt),
        "--metrics", str(receipt), "--correctness", "failed",
    )
    assert packet["handoff_sha256"] == exported["handoff_sha256"]
    assert packet["correctness_passed"] is False
    assert packet["metrics"] == {"step_ms": 368.5}

    offline_home = tmp_path / "unused-home"
    prefix[1] = str(offline_home)
    verified = invoke("verify", packet["path"])
    assert verified["verified"] is True
    assert verified["evidence_trust_level"] == "operator_attestation"
    assert verified["operator_attestation"]["verified_by_training_readback"] is False
    receipt.write_text("{}", encoding="utf-8")
    assert invoke("verify", packet["path"], code=1)["verified"] is False
    assert not offline_home.exists()
    assert prompt_log.read_bytes() == dispatched


@pytest.mark.skipif(os.name == "nt", reason="POSIX executable stub backends")
def test_attach_execution_evidence_attestation_and_next_round_normalize_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    state, repo = _make_project(tmp_path)
    prompt_log = _install_stub_backends(tmp_path, monkeypatch)

    run = _run_accepted_proposal(state, auto_accept=True)
    ho = handoff.export_execution_handoff(state, run["run_id"], kind="training-experiment")

    repo_evidence = repo / "artifacts" / "paired-ab-report.json"
    repo_evidence.parent.mkdir(parents=True)
    repo_evidence.write_text(
        json.dumps({"baseline_ms": 420.0, "candidate_ms": 368.5, "marker": "ROUND1_MEASURED_RESULT"}) + "\n",
        encoding="utf-8",
    )
    external_evidence = tmp_path / "external-trace-summary.txt"
    external_evidence.write_text("kernel_time_pct=61.2\ncomm_time_pct=18.4\n", encoding="utf-8")

    packet = handoff.attach_execution_evidence(
        state,
        run["run_id"],
        ho["handoff_id"],
        handoff.EvidenceSubmission(
            evidence_files=[repo_evidence, external_evidence],
            metrics={"step_latency_ms": 368.5, "tokens_per_sec": 14820.2, "speedup_pct": 12.26},
            correctness_passed=True,
            summary="Paired A/B passed all 8 correctness checks with 12.26% speedup",
        ),
    )
    packet_path = Path(packet["path"])
    assert packet_path.name == f"evidence-{packet['evidence_id']}.json"
    assert packet["execution_authorized"] is False
    assert packet["evidence_trust_level"] == "operator_attestation"
    assert packet["operator_attestation"]["correctness_passed"] is True
    assert packet["operator_attestation"]["verified_by_training_readback"] is False
    assert [item["handoff_id"] for item in handoff.list_handoffs(state, run["run_id"])] == [ho["handoff_id"]]

    verified = handoff.verify_evidence_packet(packet_path)
    assert verified["verified"] is True
    assert verified["status"] == "verified"
    assert verified["evidence_trust_level"] == "operator_attestation"
    assert verified["operator_attestation"]["verified_by_training_readback"] is False

    # next_round_inputs is directly consumable by profiles.normalize_config AND runnable by engine.start_run
    next_inputs = packet["next_round_inputs"]
    assert next_inputs["context_files"] == ["artifacts/paired-ab-report.json"]
    extra = next_inputs["extra"]
    assert extra["handoff_sha256"] == ho["handoff_sha256"]
    assert extra["evidence_sha256"] == packet["evidence_sha256"]
    assert extra["evidence_trust_level"] == "operator_attestation"
    assert extra["operator_attestation"]["verified_by_training_readback"] is False

    round2_cfg = profiles.normalize_config(
        {
            **_training_run_config(auto_accept=True),
            "goal": "Round 2 optimization using verified Round 1 execution evidence",
            "inputs": next_inputs,
        },
        require_goal=True,
    )
    prompt_log.unlink(missing_ok=True)
    round2_run = engine.start_run(state, raw_config=round2_cfg)
    assert round2_run["status"] == "completed"
    prompts = [json.loads(line)["prompt"] for line in prompt_log.read_text(encoding="utf-8").splitlines()]
    assert any("ROUND1_MEASURED_RESULT" in text and packet["evidence_sha256"] in text for text in prompts)

    # Repo-relative binary / >64KiB artifact is hashed and verified, excluded from context_files; 55-level metrics work
    large_trace = repo / "artifacts" / "trace-70k.bin"
    large_trace.write_bytes(b"\x00\x01\x02" * 24_000)
    deep_ok_pkt = handoff.attach_execution_evidence(
        state,
        run["run_id"],
        ho["handoff_id"],
        handoff.EvidenceSubmission(
            evidence_files=[large_trace],
            metrics=_build_nested_dict(55),
            correctness_passed=False,
            summary="Binary trace attached; correctness failed on rank 3",
        ),
    )
    assert deep_ok_pkt["next_round_inputs"]["context_files"] == []
    assert handoff.verify_evidence_packet(Path(deep_ok_pkt["path"]))["verified"] is True
    norm_deep = profiles.normalize_config(
        {**_training_run_config(auto_accept=True), "inputs": deep_ok_pkt["next_round_inputs"]},
        require_goal=True,
    )
    assert norm_deep["inputs"]["extra"]["correctness_passed"] is False


@pytest.mark.skipif(os.name == "nt", reason="POSIX executable stub backends & symlinks")
def test_evidence_packet_verification_and_fail_closed_security_guards(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    state, repo = _make_project(tmp_path)
    _install_stub_backends(tmp_path, monkeypatch)

    run = _run_accepted_proposal(state, auto_accept=True)
    ho = handoff.export_execution_handoff(state, run["run_id"], kind="training-experiment")

    ev_dir = tmp_path / "ev-root" / "sub"
    ev_dir.mkdir(parents=True)
    ev_file = ev_dir / "metrics.txt"
    orig_ev = b"step_ms=368.5\n"
    ev_file.write_bytes(orig_ev)

    packet = handoff.attach_execution_evidence(
        state,
        run["run_id"],
        ho["handoff_id"],
        handoff.EvidenceSubmission(evidence_files=[ev_file], metrics={"step_ms": 368.5}, correctness_passed=True),
    )
    packet_path = Path(packet["path"])
    pkt_orig = packet_path.read_bytes()
    pkt_doc = json.loads(pkt_orig.decode("utf-8"))

    # Tampered, symlinked, and deleted referenced evidence files fail verify_evidence_packet
    ev_file.write_bytes(b"step_ms=999.9\n")
    assert handoff.verify_evidence_packet(packet_path)["verified"] is False

    ev_copy = tmp_path / "ev-copy.txt"
    ev_copy.write_bytes(orig_ev)
    ev_file.unlink()
    ev_file.symlink_to(ev_copy)
    assert handoff.verify_evidence_packet(packet_path)["verified"] is False

    ev_file.unlink()
    assert handoff.verify_evidence_packet(packet_path)["verified"] is False
    ev_file.write_bytes(orig_ev)
    assert handoff.verify_evidence_packet(packet_path)["verified"] is True

    # Symlinked packet_path, .. traversal in packet_path, and directory packet_path fail closed
    sym_pkt = tmp_path / "sym-pkt.json"
    sym_pkt.symlink_to(packet_path)
    for bad_pkt in (
        sym_pkt,
        packet_path.parent / ".." / packet_path.parent.name / packet_path.name,
        packet_path.parent,
    ):
        with pytest.raises(ValueError):
            handoff.verify_evidence_packet(bad_pkt)

    # P1-1 / P1-2 / P2-1: Re-signed packet tampering (context_files injection, /./ & // dupes, schema) fails closed
    ev_path_str = str(ev_file.resolve())
    dot_alias = f"{ev_file.parent}/./{ev_file.name}"
    slash_alias = f"{ev_file.parent}//{ev_file.name}"
    leading_double_slash = "/" + ev_path_str

    def _append_alias(doc: dict[str, Any], alias_path: str) -> None:
        dup = copy.deepcopy(doc["evidence_files"][0])
        dup["path"] = alias_path
        doc["evidence_files"].append(dup)
        doc["next_round_inputs"]["extra"]["evidence_digests"].append(
            {
                "name": dup["name"],
                "sha256": dup["sha256"],
                "bytes": dup["bytes"],
            }
        )

    resigned_pkt_cases: list[tuple[str, Any]] = [
        ("binding mismatch", lambda d: d["next_round_inputs"]["extra"].update(summary="altered")),
        ("binding mismatch", lambda d: d["next_round_inputs"]["extra"].update(correctness_passed=1)),
        # P1-1: Unhashed repo file injected into next_round_inputs.context_files fails even when packet_sha256 re-signed
        ("context_files mismatch", lambda d: d["next_round_inputs"].update(context_files=["secret_config.txt"])),
        ("ordinary relative paths", lambda d: d["next_round_inputs"].update(context_files=["../escape.txt"])),
        ("invalid context_files", lambda d: d["next_round_inputs"].update(context_files=[" notes.md"])),
        ("invalid context_files", lambda d: d["next_round_inputs"].update(context_files=["a\nb.md"])),
        ("duplicate evidence_files", lambda d: d["evidence_files"].append(copy.deepcopy(d["evidence_files"][0]))),
        # P1-2: Unnormalized raw path_str aliases (/./, //, leading //) rejected BEFORE Path() normalization
        ("absolute normalized path", lambda d: _append_alias(d, dot_alias)),
        ("absolute normalized path", lambda d: _append_alias(d, slash_alias)),
        ("absolute normalized path", lambda d: d["evidence_files"][0].update(path=leading_double_slash)),
        ("absolute normalized path", lambda d: d["evidence_files"][0].update(path="relative/path.txt")),
        # P2-1: Strict top-level key allowlist, missing summary, non-dict metrics, non-str run_id, bool schema_version
        ("Corrupted evidence packet", lambda d: d.update(api_key="smuggled")),
        ("Corrupted evidence packet", lambda d: d.pop("summary", None)),
        ("metrics must be a mapping", lambda d: d.update(metrics=None)),
        ("run_id and handoff_id must be strings", lambda d: d.update(run_id=123456789012)),
        ("Corrupted evidence packet", lambda d: d.update(schema_version=True)),
        ("operator_attestation", lambda d: d["operator_attestation"].update(verified_by_training_readback=True)),
    ]
    for err_pat, mutator in resigned_pkt_cases:
        _resign_evidence_packet(packet_path, pkt_doc, mutator)
        with pytest.raises(ValueError, match=err_pat):
            handoff.verify_evidence_packet(packet_path)
    packet_path.write_bytes(pkt_orig)

    # Fail-closed attach_execution_evidence guards: NaN/Inf, depth>56, secrets, symlinks (incl. grandparent), .., dir, >4MiB
    repo_ev = repo / "notes.md"
    for bad_metrics in ({"x": float("nan")}, {"x": float("inf")}, {"nested": [float("-inf")]}):
        with pytest.raises(ValueError, match="Non-finite"):
            handoff.attach_execution_evidence(
                state,
                run["run_id"],
                ho["handoff_id"],
                handoff.EvidenceSubmission(evidence_files=[repo_ev], metrics=bad_metrics, correctness_passed=True),
            )
    with pytest.raises(ValueError, match="nesting depth"):
        handoff.attach_execution_evidence(
            state,
            run["run_id"],
            ho["handoff_id"],
            handoff.EvidenceSubmission(
                evidence_files=[repo_ev], metrics=_build_nested_dict(58), correctness_passed=True
            ),
        )
    with pytest.raises(ValueError, match="secret or credential"):
        handoff.attach_execution_evidence(
            state,
            run["run_id"],
            ho["handoff_id"],
            handoff.EvidenceSubmission(evidence_files=[repo_ev], metrics={"api_key": "nope"}, correctness_passed=True),
        )

    sym_gp = tmp_path / "sym-ev-gp"
    sym_gp.symlink_to(tmp_path / "ev-root")
    sym_direct = tmp_path / "sym-ev-direct.txt"
    sym_direct.symlink_to(ev_file)
    oversized = tmp_path / "oversized.bin"
    oversized.write_bytes(b"x" * (handoff.MAX_EVIDENCE_FILE_BYTES + 1))

    for bad_files in (
        [],
        [repo_ev, repo_ev],
        [sym_direct],
        [sym_gp / "sub" / "metrics.txt"],
        [ev_dir / ".." / "sub" / "metrics.txt"],
        [ev_dir],
        [oversized],
    ):
        with pytest.raises(ValueError):
            handoff.attach_execution_evidence(
                state,
                run["run_id"],
                ho["handoff_id"],
                handoff.EvidenceSubmission(evidence_files=bad_files, correctness_passed=True),
            )

    with pytest.raises(ValueError, match="must be a boolean"):
        handoff.attach_execution_evidence(
            state,
            run["run_id"],
            ho["handoff_id"],
            handoff.EvidenceSubmission(evidence_files=[repo_ev], correctness_passed=1),  # type: ignore[arg-type]
        )
    with pytest.raises(ValueError, match="EvidenceSubmission"):
        handoff.attach_execution_evidence(state, run["run_id"], ho["handoff_id"], {"bad": True})  # type: ignore[arg-type]
