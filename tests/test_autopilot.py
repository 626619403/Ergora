"""Tests for config-driven Autopilot profiles, DAG checkpoint engine, Supervisor chat, and CLI/TUI wiring."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

import ergora.agents.runs as agent_runs
from ergora.autopilot import engine, profiles, supervisor
from ergora.configuration import projects
from ergora.interfaces import cli, tui
from ergora.storage.assets import canonical_sha256
from ergora.storage.state import State


def _make_project(tmp_path: Path, project_id: str = "demo-proj") -> tuple[State, Path]:
    state = State(tmp_path / "home")
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    (repo / "README.md").write_text("# Demo project\n", encoding="utf-8")
    (repo / "notes.md").write_text("Step latency baseline: 420ms.\n", encoding="utf-8")
    projects.create(state, project_id, repo)
    return state, repo


def test_declarative_config_formats_defaults_and_security_guards(tmp_path: Path):
    state, _ = _make_project(tmp_path)

    # Minimal 3-line YAML config defaults to auto leaves + human final_accept
    yaml_path = tmp_path / "minimal.yaml"
    yaml_path.write_text(
        "project: demo-proj\n"
        "workflow: training-optimization\n"
        "goal: Profile step latency and propose bounded optimizations\n",
        encoding="utf-8",
    )
    cfg = profiles.load_config_file(yaml_path, require_goal=True)
    assert cfg["mode"] == "text-only"
    assert cfg["default_gate"] == "auto"
    assert cfg["auto_accept"] is False
    assert cfg["checkpoints"] == {"final_accept": {"mode": "human", "when": "after"}}
    assert cfg["budget"]["wall_seconds"] == 1800

    # TOML and JSON parity
    toml_path = tmp_path / "profile.toml"
    toml_path.write_text(
        'project = "demo-proj"\n'
        'workflow = "training-optimization"\n'
        'human_gates = ["kernel/assess", "final_accept"]\n'
        "[budget]\nwall_seconds = 120\nmax_rounds = 2\ncheckpoint_ttl_seconds = 300\n"
        "[routing]\nbackend = \"codex\"\nreview_backend = \"claude\"\nreview_model = \"sonnet\"\n",
        encoding="utf-8",
    )
    toml_cfg = profiles.load_config_file(toml_path)
    assert toml_cfg["budget"]["leaf_timeout_seconds"] == 120
    assert toml_cfg["budget"]["checkpoint_ttl_seconds"] == 300
    assert toml_cfg["checkpoints"]["kernel/assess"] == {"mode": "human", "when": "before"}

    json_path = tmp_path / "profile.json"
    json_path.write_text(json.dumps({"project": "demo-proj", "workflow": "training-optimization"}), encoding="utf-8")
    assert profiles.load_config_file(json_path)["project"] == "demo-proj"

    # Saved reusable profile round-trip, YAML export, overwrite guard, tamper rejection, and delete
    saved = profiles.save_profile(state, "train-opt", toml_cfg)
    assert saved["name"] == "train-opt"
    assert [item["name"] for item in profiles.list_profiles(state)] == ["train-opt"]
    yaml_rendered = profiles.export_profile_yaml(saved)
    reloaded = profiles.parse_config_bytes(yaml_rendered.encode("utf-8"), ".yaml")
    assert reloaded["checkpoints"] == toml_cfg["checkpoints"]

    with pytest.raises(ValueError, match="already exists"):
        profiles.save_profile(state, "train-opt", toml_cfg, overwrite=False)

    # Reject secret/credential keys anywhere in config
    secret_yaml = tmp_path / "secret.yaml"
    secret_yaml.write_text(
        "project: demo-proj\nworkflow: training-optimization\ninputs:\n  extra:\n    api_key: nope\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="secret or credential"):
        profiles.load_config_file(secret_yaml)

    # Reject duplicate YAML keys
    dup_yaml = tmp_path / "dup.yaml"
    dup_yaml.write_text("project: demo-proj\nproject: other\nworkflow: training-optimization\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Duplicate YAML key"):
        profiles.load_config_file(dup_yaml)

    # Reject symlinked config files
    link = tmp_path / "link.yaml"
    link.symlink_to(yaml_path)
    with pytest.raises(ValueError, match="symlink"):
        profiles.load_config_file(link)

    # Reject conflicting auto_accept + final_accept human gate
    with pytest.raises(ValueError, match="Conflicting policy"):
        profiles.normalize_config({
            "project": "demo-proj",
            "workflow": "training-optimization",
            "auto_accept": True,
            "human_gates": ["final_accept"],
        })

    # Tamper detection on persisted profile JSON
    profile_file = Path(saved["path"])
    doc = json.loads(profile_file.read_text(encoding="utf-8"))
    doc["config"]["goal"] = "tampered"
    profile_file.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ValueError, match="digest mismatch"):
        profiles.load_profile(state, "train-opt")

    assert profiles.delete_profile(state, "train-opt")["deleted"] is True
    assert profiles.list_profiles(state) == []


def test_short_config_auto_propose_independent_review_loop_and_final_acceptance(tmp_path: Path):
    state, _ = _make_project(tmp_path)
    cfg_path = tmp_path / "opt.yaml"
    cfg_path.write_text(
        "project: demo-proj\n"
        "workflow: training-optimization\n"
        "goal: Reduce forward pass latency without losing accuracy\n"
        "budget:\n"
        "  wall_seconds: 600\n"
        "  max_rounds: 3\n"
        "routing:\n"
        "  backend: codex\n"
        "  model: primary-model\n"
        "  review_backend: claude\n"
        "  review_model: independent-reviewer-model\n"
        "inputs:\n"
        "  context_files:\n"
        "    - notes.md\n",
        encoding="utf-8",
    )

    calls: list[dict[str, Any]] = []

    def fake_runner(req: dict[str, Any]) -> dict[str, Any]:
        calls.append(req)
        leaf = req["leaf"]
        if leaf["role"] == "reviewer":
            assert req["routing"]["backend"] == "claude"
            assert req["routing"]["model"] == "independent-reviewer-model"
            verdict = "request-changes" if req["round"] == 1 else "approve"
            summary = "Need baseline variance bars" if verdict == "request-changes" else "Verified A/B plan and metrics"
            return {"id": f"rev-r{req['round']}", "status": "succeeded", "result": {"verdict": verdict, "summary": summary}}
        assert req["routing"]["backend"] == "codex"
        assert req["routing"]["model"] == "primary-model"
        return {
            "id": f"leaf-{leaf['short_path']}-r{req['round']}",
            "status": "succeeded",
            "result": {"summary": f"Completed {leaf['short_path']} in round {req['round']}"},
        }

    run = engine.start_run(state, config_path=cfg_path, options=engine.StartOptions(leaf_runner=fake_runner))
    assert run["status"] == "awaiting_acceptance"
    assert run["round"] == 2
    assert len(run["round_history"]) == 1
    assert any("Need baseline variance bars" in item["note"] for item in run["feedback_notes"])
    assert run["acceptance_report"]["all_reviews_approved"] is True
    assert all(row["input_digest"] for row in run["acceptance_report"]["leaf_results"])
    assert any("Step latency baseline: 420ms." in call["task_text"] for call in calls)

    # Final human acceptance finishes the run
    decision_id = run["pending_decision"]["decision_id"]
    done = engine.decide_run(
        state,
        run["run_id"],
        "approve",
        engine.DecisionOptions(note="LGTM, ready for execution handoff", expected_decision_id=decision_id, leaf_runner=fake_runner),
    )
    assert done["status"] == "completed"
    assert done["acceptance_note"] == "LGTM, ready for execution handoff"

    # Duplicate decision on completed run is rejected
    with pytest.raises(ValueError, match="no pending human decision"):
        engine.decide_run(
            state,
            run["run_id"],
            "approve",
            engine.DecisionOptions(expected_decision_id=decision_id),
        )


def test_mid_dag_checkpoint_pause_resume_runtime_edit_duplicate_stop_and_expiry(tmp_path: Path):
    state, _ = _make_project(tmp_path)
    now_epoch = [1_700_000_000.0]

    def fake_clock() -> float:
        return now_epoch[0]

    executed: list[str] = []

    def fake_runner(req: dict[str, Any]) -> dict[str, Any]:
        executed.append(f"r{req['round']}:{req['leaf']['short_path']}")
        return {
            "id": f"run-{len(executed)}",
            "status": "succeeded",
            "result": {"summary": f"ok {req['leaf']['short_path']}", "verdict": "approve"},
        }

    # Start with a mid-DAG checkpoint AFTER analysis/profile (default leaves stay automatic)
    run = engine.start_run(
        state,
        raw_config={
            "project": "demo-proj",
            "workflow": "training-optimization",
            "goal": "Validate mid-DAG checkpoints",
            "auto_accept": True,
            "budget": {"wall_seconds": 300, "checkpoint_ttl_seconds": 60},
            "checkpoints": {"analysis/profile": {"mode": "human", "when": "after"}},
        },
        options=engine.StartOptions(leaf_runner=fake_runner, clock=fake_clock),
    )
    assert run["status"] == "awaiting_decision"
    assert run["pending_decision"]["short_node"] == "analysis/profile"
    assert run["pending_decision"]["phase"] == "after"
    first_decision_id = run["pending_decision"]["decision_id"]

    # Dynamically add a checkpoint on upcoming node `kernel/assess` AND an already-completed node `flow/map`
    updated = engine.set_checkpoint(
        state,
        run["run_id"],
        "kernel/assess",
        mode="human",
        options=engine.CheckpointOptions(when="before", clock=fake_clock),
    )
    assert updated["checkpoint_changes"][-1]["run_id"] == run["run_id"]
    assert updated["checkpoint_changes"][-1]["manifest_digest"] == run["manifest_digest"]
    assert updated["checkpoint_changes"][-1]["applies_to"] == "current_round"

    updated2 = engine.set_checkpoint(
        state,
        run["run_id"],
        "flow/map",
        mode="human",
        options=engine.CheckpointOptions(when="before", clock=fake_clock),
    )
    assert updated2["checkpoint_changes"][-1]["applies_to"] == "next_round"

    # Wrong decision_id is rejected before mutating state
    with pytest.raises(ValueError, match="Stale or duplicate decision_id"):
        engine.decide_run(
            state,
            run["run_id"],
            "approve",
            engine.DecisionOptions(expected_decision_id="0000000000000000", leaf_runner=fake_runner, clock=fake_clock),
        )

    # Approve analysis/profile -> advances automatically through analysis/design and pauses BEFORE kernel/assess (same run_id!)
    resumed = engine.decide_run(
        state,
        run["run_id"],
        "approve",
        engine.DecisionOptions(note="Proceed to kernel assessment", expected_decision_id=first_decision_id, leaf_runner=fake_runner, clock=fake_clock),
    )
    assert resumed["run_id"] == run["run_id"]
    assert resumed["status"] == "awaiting_decision"
    assert resumed["pending_decision"]["short_node"] == "kernel/assess"
    assert resumed["pending_decision"]["phase"] == "before"

    # Replaying first_decision_id at the second checkpoint is rejected as stale/duplicate
    with pytest.raises(ValueError, match="Stale or duplicate decision_id"):
        engine.decide_run(
            state,
            run["run_id"],
            "approve",
            engine.DecisionOptions(expected_decision_id=first_decision_id, leaf_runner=fake_runner, clock=fake_clock),
        )

    # Advance clock beyond checkpoint_ttl_seconds -> expires cleanly and refuses late approval
    now_epoch[0] += 61.0
    with pytest.raises(ValueError, match="expired"):
        engine.decide_run(
            state,
            run["run_id"],
            "approve",
            engine.DecisionOptions(expected_decision_id=resumed["pending_decision"]["decision_id"], leaf_runner=fake_runner, clock=fake_clock),
        )
    expired = engine.inspect_run(state, run["run_id"], clock=fake_clock)
    assert expired["status"] == "expired"
    assert expired["pending_decision"] is None

    # Launch another paused run and verify explicit human STOP
    paused = engine.start_run(
        state,
        raw_config={
            "project": "demo-proj",
            "workflow": "training-optimization",
            "goal": "Check explicit STOP",
            "human_gates": ["flow/map"],
        },
        options=engine.StartOptions(leaf_runner=fake_runner, clock=fake_clock),
    )
    assert paused["status"] == "awaiting_decision"
    stopped = engine.stop_run(state, paused["run_id"], reason="operator halted experiment")
    assert stopped["status"] == "stopped"
    assert stopped["stop_reason"] == "operator halted experiment"
    with pytest.raises(ValueError, match="already terminal"):
        engine.stop_run(state, paused["run_id"])


def test_non_readonly_leaf_never_silently_escalates_permissions(tmp_path: Path):
    state, _ = _make_project(tmp_path)
    # repository-governance contains write/shell leaves; without a formal workspace executor it must fail closed
    run = engine.start_run(
        state,
        raw_config={
            "project": "demo-proj",
            "workflow": "repository-governance",
            "goal": "Audit architecture boundaries",
        },
        options=engine.StartOptions(auto_advance=False),
    )
    non_readonly_idx = next(i for i, leaf in enumerate(run["leaves"]) if not leaf["readonly_safe"])
    # Fast-forward cursor directly to the first write/shell leaf to prove fail-closed handoff guard
    run_dir = state.root / "autopilot" / "runs" / run["run_id"]
    run["cursor"] = non_readonly_idx
    engine._save_run_state(run_dir, run)

    paused = engine.advance_run(state, run["run_id"])
    assert paused["status"] == "awaiting_decision"
    assert paused["pending_decision"]["kind"] == "workspace_handoff_required"
    assert paused["pending_decision"]["options"] == ["abort"]
    with pytest.raises(ValueError, match="formal workspace authorization"):
        engine.decide_run(state, run["run_id"], "approve")
    aborted = engine.decide_run(state, run["run_id"], "abort", engine.DecisionOptions(note="handoff to development"))
    assert aborted["status"] == "aborted"


def test_conversational_supervisor_and_cli_and_tui_integration(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    state, _ = _make_project(tmp_path)
    cfg_file = tmp_path / "opt-profile.yaml"
    cfg_file.write_text(
        "project: demo-proj\n"
        "workflow: training-optimization\n"
        "human_gates:\n"
        "  - kernel/assess\n"
        "  - final_accept\n",
        encoding="utf-8",
    )

    # CLI profile save / list / show --yaml (under `ergora workflow autopilot` + prefix completion)
    assert cli.main(["--home", str(state.root), "workflow", "autopilot", "profile", "save", "opt", str(cfg_file)]) == 0
    saved_out = json.loads(capsys.readouterr().out)
    assert saved_out["name"] == "opt"

    assert cli.main(["--home", str(state.root), "workflow", "autopilot", "profile", "list"]) == 0
    list_out = json.loads(capsys.readouterr().out)
    assert [p["name"] for p in list_out["profiles"]] == ["opt"]

    assert cli.main(["--home", str(state.root), "wo", "au", "p", "l"]) == 0
    assert json.loads(capsys.readouterr().out) == list_out

    assert cli.main(["--home", str(state.root), "workflow", "autopilot", "profile", "show", "opt", "--yaml"]) == 0
    assert "workflow: training-optimization" in capsys.readouterr().out

    # Conversational Supervisor end-to-end (bilingual EN + ZH)
    def ok_runner(req: dict[str, Any]) -> dict[str, Any]:
        return {"id": f"s-{req['leaf']['short_path']}", "status": "succeeded", "result": {"summary": "done", "verdict": "approve"}}

    sess = supervisor.open_session(state, supervisor.OpenSessionOptions(session_id="chat-demo"))
    ctx = supervisor.TurnContext(leaf_runner=ok_runner)
    t1 = supervisor.handle_message(state, sess["session_id"], "使用配置 opt", ctx)
    assert t1["intent"] == "use_profile"
    assert t1["profile_name"] == "opt"

    t2 = supervisor.handle_message(state, sess["session_id"], "启动 Optimize attention memory", ctx)
    assert t2["needs_human_decision"] is True
    assert t2["pending_decision"]["short_node"] == "kernel/assess"

    t3 = supervisor.handle_message(state, sess["session_id"], "需要我决策", ctx)
    assert t3["needs_human_decision"] is True
    assert "kernel/assess" in t3["reply"]

    t4 = supervisor.handle_message(state, sess["session_id"], "同意 proceed with kernel check", ctx)
    assert t4["needs_human_decision"] is True
    assert t4["pending_decision"]["short_node"] == "final_accept"

    t5 = supervisor.handle_message(state, sess["session_id"], "approve ship it", ctx)
    assert t5["needs_human_decision"] is False
    assert t5["run_status"] == "completed"

    # CLI chat single-turn + status + runs
    assert cli.main(["--home", str(state.root), "workflow", "autopilot", "chat", "--session", "chat-demo", "-m", "status", "--json"]) == 0
    chat_out = json.loads(capsys.readouterr().out)
    assert chat_out["run_status"] == "completed"

    assert cli.main(["--home", str(state.root), "workflow", "autopilot", "runs", "--project", "demo-proj"]) == 0
    runs_out = json.loads(capsys.readouterr().out)
    assert len(runs_out["runs"]) == 1

    # CLI start --no-advance + checkpoint + stop
    assert cli.main(["--home", str(state.root), "workflow", "autopilot", "start", "--profile", "opt", "--goal", "CLI smoke", "--no-advance"]) == 0
    started_run = json.loads(capsys.readouterr().out)
    rid = started_run["run_id"]
    assert cli.main(["--home", str(state.root), "workflow", "autopilot", "checkpoint", rid, "analysis/design", "--mode", "human", "--when", "after"]) == 0
    cp_out = json.loads(capsys.readouterr().out)
    assert cp_out["checkpoints"]["root/analysis/design"] == {"mode": "human", "when": "after"}
    assert cli.main(["--home", str(state.root), "workflow", "autopilot", "stop", rid, "--reason", "smoke done"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "stopped"

    # TUI Goal Lock persists durably into the Autopilot Supervisor session & /autopilot command works
    tui_sess = tui.TuiSession(state, tui.TuiLaunchConfig(project="demo-proj", resume_session="tui-persist-1"), color=False)
    tui_sess.handle_line("/goal Ship autopilot TUI integration --yes")
    persisted = supervisor.load_session(state, "tui-persist-1")
    assert persisted["goal_contract"]["status"] == "locked"
    assert persisted["goal_contract"]["backend_binding"] == "autopilot-supervisor"

    ap_res = tui_sess.handle_line("/autopilot profiles")
    assert "opt" in ap_res.output


def test_security_path_containment_yaml_aliases_types_credentials_and_efforts(tmp_path: Path):
    state, repo = _make_project(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    secret_file = outside / "secret.txt"
    secret_file.write_text("TOP_SECRET_DATA\n", encoding="utf-8")

    # Reject absolute path, traversal, and intermediate symlinked directory in task_file / context_files
    for bad_path in (str(secret_file), "../outside/secret.txt"):
        with pytest.raises(ValueError, match="relative paths"):
            profiles.normalize_config({
                "project": "demo-proj",
                "workflow": "training-optimization",
                "goal": "check",
                "inputs": {"context_files": [bad_path]},
            })

    symlink_dir = repo / "linked"
    symlink_dir.symlink_to(outside)
    with pytest.raises(ValueError, match="symlinks"):
        engine.start_run(
            state,
            raw_config={
                "project": "demo-proj",
                "workflow": "training-optimization",
                "goal": "check symlink parent",
                "inputs": {"context_files": ["linked/secret.txt"]},
            },
            options=engine.StartOptions(auto_advance=False),
        )
    # Failed start_run leaves zero orphan run directories
    runs_dir = state.root / "autopilot" / "runs"
    assert not runs_dir.exists() or list(runs_dir.iterdir()) == []

    # Reject YAML aliases/anchors (DoS guard)
    alias_yaml = b"project: demo-proj\nworkflow: training-optimization\ninputs:\n  extra:\n    a: &x [1, 2]\n    b: [*x, *x]\n"
    with pytest.raises(ValueError, match="aliases"):
        profiles.parse_config_bytes(alias_yaml, ".yaml")

    # Reject non-JSON native YAML/TOML types cleanly as ValueError (never TypeError)
    for raw, suffix in (
        (b"project: demo-proj\nworkflow: training-optimization\ninputs:\n  extra:\n    d: 2026-12-02\n", ".yaml"),
        (b"project: demo-proj\nworkflow: training-optimization\ninputs:\n  extra:\n    b: !!binary R0lGODlh\n", ".yaml"),
        (b"project: demo-proj\nworkflow: training-optimization\ninputs:\n  extra:\n    s: !!set {a: null}\n", ".yaml"),
        (b'project = "demo-proj"\nworkflow = "training-optimization"\n[inputs.extra]\nd = 2026-12-02\n', ".toml"),
    ):
        with pytest.raises(ValueError, match="non-JSON|finite"):
            profiles.parse_config_bytes(raw, suffix)

    # Credential key rules: catch camelCase, plurals, middle segments, dot notation; allow ML token counts
    for forbidden in ("clientSecret", "my_api_key_v1", "secrets", "api.key", "bearer_token", "token"):
        with pytest.raises(ValueError, match="secret or credential"):
            profiles.normalize_config({
                "project": "demo-proj",
                "workflow": "training-optimization",
                "inputs": {"extra": {forbidden: "x"}},
            })
    ml_cfg = profiles.normalize_config({
        "project": "demo-proj",
        "workflow": "training-optimization",
        "routing": {"effort": "max", "review_effort": "ultracode"},
        "inputs": {"extra": {"token_budget": 4096, "token_count": 512, "eos_token": "<eos>"}},
    })
    assert ml_cfg["routing"]["effort"] == "max"
    assert ml_cfg["routing"]["review_effort"] == "ultracode"
    assert ml_cfg["inputs"]["extra"]["token_budget"] == 4096

    # Bidirectional auto_accept conflict and conflicting canonical checkpoint targets
    with pytest.raises(ValueError, match="Conflicting policy"):
        profiles.normalize_config({
            "project": "demo-proj",
            "workflow": "training-optimization",
            "auto_accept": False,
            "checkpoints": {"final_accept": "auto"},
        })
    with pytest.raises(ValueError, match="Conflicting checkpoint policies"):
        engine.start_run(
            state,
            raw_config={
                "project": "demo-proj",
                "workflow": "training-optimization",
                "goal": "conflict test",
                "human_gates": ["kernel/assess"],
                "checkpoints": {"root/kernel/assess": "auto"},
            },
            options=engine.StartOptions(auto_advance=False),
        )


def test_fail_closed_verdict_revise_flows_paused_auto_release_budget_and_list_resilience(tmp_path: Path):
    state, _ = _make_project(tmp_path)

    # Reviewer omitting verdict must fail closed to unknown & force awaiting_acceptance even when auto_accept=True
    def omitted_verdict_runner(req: dict[str, Any]) -> dict[str, Any]:
        return {"id": f"x-{req['leaf']['short_path']}", "status": "succeeded", "result": {"summary": "done"}}

    run_unknown = engine.start_run(
        state,
        raw_config={
            "project": "demo-proj",
            "workflow": "training-optimization",
            "goal": "Verify fail-closed reviewer verdict",
            "auto_accept": True,
        },
        options=engine.StartOptions(leaf_runner=omitted_verdict_runner),
    )
    assert run_unknown["status"] == "awaiting_acceptance"
    assert run_unknown["acceptance_report"]["all_reviews_approved"] is False

    # Revise flows: before-node revise, after-node revise (snapshots partial round & caps max_rounds), paused->auto release
    calls: list[tuple[int, str]] = []

    def ok_runner(req: dict[str, Any]) -> dict[str, Any]:
        calls.append((req["round"], req["leaf"]["short_path"]))
        return {"id": f"r{req['round']}-{len(calls)}", "status": "succeeded", "result": {"summary": "ok", "verdict": "approve"}}

    run = engine.start_run(
        state,
        raw_config={
            "project": "demo-proj",
            "workflow": "training-optimization",
            "goal": "Test revise & checkpoint unblock",
            "budget": {"wall_seconds": 300, "max_rounds": 2},
            "checkpoints": {
                "flow/map": {"mode": "human", "when": "before"},
                "analysis/profile": {"mode": "human", "when": "after"},
                "kernel/assess": {"mode": "human", "when": "before"},
            },
        },
        options=engine.StartOptions(leaf_runner=ok_runner),
    )
    assert run["pending_decision"]["short_node"] == "flow/map"

    # Revise at before checkpoint injects note and proceeds to pause after analysis/profile
    run = engine.decide_run(
        state,
        run["run_id"],
        "revise",
        engine.DecisionOptions(note="Include memory bandwidth breakdown", leaf_runner=ok_runner),
    )
    assert run["status"] == "awaiting_decision"
    assert run["pending_decision"]["short_node"] == "analysis/profile"
    assert run["pending_decision"]["phase"] == "after"
    assert "revise" in run["pending_decision"]["options"]

    # Revise at after checkpoint snapshots partial round 1, advances to round 2, re-runs analysis/profile, and omits revise at max_rounds=2
    run = engine.decide_run(
        state,
        run["run_id"],
        "revise",
        engine.DecisionOptions(note="Re-profile with batch=8", leaf_runner=ok_runner),
    )
    assert run["round"] == 2
    assert len(run["round_history"]) == 1 and run["round_history"][0]["partial"] is True
    assert run["pending_decision"]["short_node"] == "analysis/profile"
    assert "revise" not in run["pending_decision"]["options"]

    # Approve analysis/profile -> pauses before kernel/assess
    run = engine.decide_run(state, run["run_id"], "approve", engine.DecisionOptions(leaf_runner=ok_runner))
    assert run["pending_decision"]["short_node"] == "kernel/assess"

    # Switching paused node kernel/assess to auto releases the paused checkpoint cleanly
    released = engine.set_checkpoint(state, run["run_id"], "kernel/assess", mode="auto")
    assert released["status"] == "running"
    assert released["pending_decision"] is None
    assert released["checkpoint_changes"][-1]["released_paused_checkpoint"] is True

    final_paused = engine.advance_run(state, run["run_id"], leaf_runner=ok_runner)
    assert final_paused["status"] == "awaiting_acceptance"

    # Wall-seconds budget exhaustion (< 1.0s remaining)
    tick = [1000.0]

    def slow_runner(req: dict[str, Any]) -> dict[str, Any]:
        tick[0] += 9.5
        return {"id": "slow-1", "status": "succeeded", "result": {"summary": "slow", "verdict": "approve"}}

    budget_run = engine.start_run(
        state,
        raw_config={
            "project": "demo-proj",
            "workflow": "training-optimization",
            "goal": "Exhaust budget",
            "budget": {"wall_seconds": 10},
        },
        options=engine.StartOptions(leaf_runner=slow_runner, clock=lambda: tick[0]),
    )
    assert budget_run["status"] == "failed"
    assert "budget_exhausted" in (budget_run["stop_reason"] or "")

    # list_runs / list_profiles / list_sessions survive corrupted sibling entries
    bad_run = state.root / "autopilot" / "runs" / "deadbeef1234"
    bad_run.mkdir(parents=True)
    (bad_run / "state.json").write_text("{corrupt", encoding="utf-8")
    assert len(engine.list_runs(state)) >= 3

    bad_prof = state.root / "autopilot" / "profiles" / "corrupt.json"
    bad_prof.parent.mkdir(parents=True, exist_ok=True)
    bad_prof.write_text("{corrupt", encoding="utf-8")
    assert isinstance(profiles.list_profiles(state), list)

    bad_sess = state.root / "autopilot" / "sessions" / "corrupt.json"
    bad_sess.parent.mkdir(parents=True, exist_ok=True)
    bad_sess.write_text("{corrupt", encoding="utf-8")
    assert isinstance(supervisor.list_sessions(state), list)


def test_tui_resume_reload_readonly_error_cli_advance_and_supervisor_edge_cases(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
):
    state, _ = _make_project(tmp_path)

    # TUI persists Goal Lock with project and reloads it across a new TuiSession with resume_session
    first = tui.TuiSession(state, tui.TuiLaunchConfig(project="demo-proj", resume_session="tui-reload-1"), color=False)
    first.handle_line("/goal Preserve goal across restarts --yes")
    reloaded = tui.TuiSession(state, tui.TuiLaunchConfig(project="demo-proj", resume_session="tui-reload-1"), color=False)
    assert reloaded.goal_state.status == "locked"
    assert reloaded.goal_state.active is not None
    assert reloaded.goal_state.active.objective == "Preserve goal across restarts"
    assert reloaded.mode == "goal_lock"
    assert reloaded.handle_line("/exit").status == "blocked"
    assert supervisor.load_session(state, "tui-reload-1")["project"] == "demo-proj"

    # Missing config file in /autopilot returns error cleanly instead of crashing with FileNotFoundError
    missing_res = reloaded.handle_line("/autopilot load config does-not-exist.yaml")
    assert missing_res.status == "error"

    # Read-only sessions directory must fail cleanly without mutating in-memory goal_state
    ro_state = State(tmp_path / "ro-home")
    sessions_dir = ro_state.root / "autopilot" / "sessions"
    sessions_dir.mkdir(parents=True)
    sessions_dir.chmod(0o500)
    try:
        ro_tui = tui.TuiSession(ro_state, tui.TuiLaunchConfig(resume_session="ro-sess"), color=False)
        ro_tui.handle_line("/goal Attempt write under read-only home")
        res = ro_tui.handle_line("/goal confirm")
        assert res.status == "error"
        assert ro_tui.goal_state.status == "draft"
        assert ro_tui.goal_state.active is None
    finally:
        sessions_dir.chmod(0o700)

    # CLI advance command + Chinese pause on final_accept (no 前/后) + supervisor auto-unblock
    cfg_file = tmp_path / "adv.yaml"
    cfg_file.write_text("project: demo-proj\nworkflow: training-optimization\ngoal: Advance smoke\n", encoding="utf-8")
    assert cli.main(["--home", str(state.root), "workflow", "autopilot", "start", str(cfg_file), "--human-gate", "flow/map", "--no-advance"]) == 0
    rid = json.loads(capsys.readouterr().out)["run_id"]
    assert cli.main(["--home", str(state.root), "workflow", "autopilot", "advance", rid]) == 0
    adv_out = json.loads(capsys.readouterr().out)
    assert adv_out["status"] == "awaiting_decision"
    assert adv_out["pending_decision"]["short_node"] == "flow/map"

    sess = supervisor.open_session(state, supervisor.OpenSessionOptions(session_id="zh-edge", run_id=rid))
    t_final = supervisor.handle_message(state, sess["session_id"], "在 final_accept 暂停")
    assert t_final["intent"] == "checkpoint"

    def ok_runner(req: dict[str, Any]) -> dict[str, Any]:
        return {"id": f"u-{req['leaf']['short_path']}", "status": "succeeded", "result": {"summary": "ok", "verdict": "approve"}}

    t_auto = supervisor.handle_message(state, sess["session_id"], "auto flow/map", supervisor.TurnContext(leaf_runner=ok_runner))
    assert t_auto["run_status"] == "awaiting_acceptance"


def test_r3_allowlist_conflicts_recursion_credentials_caps_and_tui_supervisor_hardening(tmp_path: Path):
    state, repo = _make_project(tmp_path)

    # P1-A: Allowlist rejects verify-evidence, tool, choose-agent, and unknown instance kinds
    for bad_kind in ("verify-evidence", "tool", "choose-agent", "custom-future-op"):
        with pytest.raises(ValueError, match="does not support workflow graph constructs"):
            engine._extract_leaves({
                "instances": [
                    {"path": "root", "kind": "workflow", "permissions": {"read": [], "write": [], "shell": False, "network": []}},
                    {"path": "root/gate", "kind": bad_kind, "permissions": {"read": [], "write": [], "shell": False, "network": []}},
                ]
            })

    # P1-B: human_gates vs checkpoints downgrade conflict rejected; CLI --human-gate overrides aliased profile checkpoint
    with pytest.raises(ValueError, match="Conflicting policy"):
        profiles.normalize_config({
            "project": "demo-proj",
            "workflow": "training-optimization",
            "human_gates": ["kernel/assess", "final_accept"],
            "checkpoints": {"kernel/assess": "auto"},
        })

    profiles.save_profile(
        state,
        "aliased-auto",
        {
            "project": "demo-proj",
            "workflow": "training-optimization",
            "checkpoints": {"root/kernel/assess": {"mode": "auto", "when": "before"}},
        },
    )
    overridden = engine.start_run(
        state,
        profile_name="aliased-auto",
        options=engine.StartOptions(goal="Override alias", human_gates=("kernel/assess",), auto_advance=False),
    )
    assert overridden["checkpoints"]["root/kernel/assess"] == {"mode": "human", "when": "before"}

    # P2-A: Deeply nested YAML/TOML/JSON raise ValueError (never raw RecursionError) + unused YAML anchor rejected
    deep_yaml = b"a: " + b"[" * 1000 + b"]" * 1000 + b"\n"
    deep_toml = b"a = " + b"[" * 1000 + b"]" * 1000 + b"\n"
    deep_json = b"[" * 20_000 + b"]" * 20_000
    for raw, suffix in ((deep_yaml, ".yaml"), (deep_toml, ".toml"), (deep_json, ".json")):
        with pytest.raises(ValueError):
            profiles.parse_config_bytes(raw, suffix)
    with pytest.raises(ValueError, match="aliases and anchors"):
        profiles.parse_config_bytes(b"project: &p demo-proj\nworkflow: training-optimization\n", ".yaml")

    # P2-B: Acronym camelCase & plural compound credential keys rejected
    for secret_key in ("APIToken", "HFToken", "IDToken", "HTTPAuthorization", "apiKeys", "api_keys", "access_tokens", "refresh_tokens"):
        with pytest.raises(ValueError, match="secret or credential"):
            profiles.normalize_config({
                "project": "demo-proj",
                "workflow": "training-optimization",
                "inputs": {"extra": {secret_key: "x"}},
            })

    # P2-D & caps: MAX_EXTRA_BYTES, MAX_TOTAL_CONTEXT_BYTES, task_file containment, missing saved_at skipped in list_profiles
    with pytest.raises(ValueError, match="MAX_EXTRA_BYTES|serialized limit"):
        profiles.normalize_config({
            "project": "demo-proj",
            "workflow": "training-optimization",
            "inputs": {"extra": {"blob": "x" * (profiles.MAX_EXTRA_BYTES + 10)}},
        })
    with pytest.raises(ValueError, match="relative paths"):
        profiles.normalize_config({
            "project": "demo-proj",
            "workflow": "training-optimization",
            "inputs": {"task_file": "/etc/passwd"},
        })
    for idx in range(5):
        (repo / f"big_{idx}.txt").write_text("a" * 60_000, encoding="utf-8")
    with pytest.raises(ValueError, match="Combined task_file and context_files exceed"):
        engine.start_run(
            state,
            raw_config={
                "project": "demo-proj",
                "workflow": "training-optimization",
                "goal": "too much context",
                "inputs": {"context_files": [f"big_{idx}.txt" for idx in range(5)]},
            },
            options=engine.StartOptions(auto_advance=False),
        )

    prof_dir = state.root / "autopilot" / "profiles"
    missing_saved_cfg = profiles.normalize_config({"project": "demo-proj", "workflow": "training-optimization", "name": "nosaved"})

    (prof_dir / "nosaved.json").write_text(
        json.dumps({
            "schema_version": 1,
            "kind": "autopilot-profile",
            "name": "nosaved",
            "config_sha256": canonical_sha256(missing_saved_cfg),
            "config": missing_saved_cfg,
        }),
        encoding="utf-8",
    )
    assert all(item["name"] != "nosaved" for item in profiles.list_profiles(state))

    # P1-4 / P2-E: set_checkpoint & stop_run expiry, unapproved final_accept release refusal, final_acceptance revise
    clock_val = [2_000_000_000.0]

    def clock() -> float:
        return clock_val[0]

    def no_verdict_runner(req: dict[str, Any]) -> dict[str, Any]:
        return {"id": f"nv-{req['leaf']['short_path']}", "status": "succeeded", "result": {"summary": "done"}}

    unapproved = engine.start_run(
        state,
        raw_config={
            "project": "demo-proj",
            "workflow": "training-optimization",
            "goal": "Test final_accept guards",
            "budget": {"wall_seconds": 300, "max_rounds": 2, "checkpoint_ttl_seconds": 30},
        },
        options=engine.StartOptions(leaf_runner=no_verdict_runner, clock=clock),
    )
    assert unapproved["status"] == "awaiting_acceptance"
    still_paused = engine.set_checkpoint(
        state,
        unapproved["run_id"],
        "final_accept",
        mode="auto",
        options=engine.CheckpointOptions(clock=clock),
    )
    assert still_paused["status"] == "awaiting_acceptance"
    assert still_paused["checkpoint_changes"][-1]["released_paused_checkpoint"] is False

    # Revise at final_acceptance starts round 2 and clears stale acceptance_report before advancing
    revised = engine.decide_run(
        state,
        unapproved["run_id"],
        "revise",
        engine.DecisionOptions(note="Emit explicit review verdict", auto_advance=False, clock=clock),
    )
    assert revised["round"] == 2
    assert revised["acceptance_report"] is None

    # Advance into round 2 acceptance, then expire and verify set_checkpoint & stop_run reject expired run
    r2_paused = engine.advance_run(state, unapproved["run_id"], leaf_runner=no_verdict_runner, clock=clock)
    assert r2_paused["status"] == "awaiting_acceptance"
    clock_val[0] += 35.0
    with pytest.raises(ValueError, match="expired"):
        engine.set_checkpoint(state, unapproved["run_id"], "flow/map", mode="human", options=engine.CheckpointOptions(clock=clock))
    with pytest.raises(ValueError, match="already terminal"):
        engine.stop_run(state, unapproved["run_id"], clock=clock)

    # _append_event rejects symlink & _load_run_state rejects run_id mismatch
    ev_dir = tmp_path / "ev"
    ev_dir.mkdir()
    target_ev = tmp_path / "other.log"
    target_ev.write_text("", encoding="utf-8")
    (ev_dir / "events.jsonl").symlink_to(target_ev)
    with pytest.raises(ValueError, match="symlink"):
        engine._append_event(ev_dir, "test", {})

    mismatch_dir = state.root / "autopilot" / "runs" / "aaaaaaaaaaaa"
    mismatch_dir.mkdir(parents=True)
    bad_body = {"schema_version": 1, "kind": "autopilot-run", "run_id": "bbbbbbbbbbbb"}
    (mismatch_dir / "state.json").write_text(
        json.dumps({**bad_body, "state_sha256": canonical_sha256(bad_body)}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Corrupted Autopilot run state"):
        engine.inspect_run(state, "aaaaaaaaaaaa")

    # P2-C: TUI --yes rollback leaves zero dangling draft; /autopilot does not clobber profile project; corrupt hydration safe
    ro_state = State(tmp_path / "ro-yes-home")
    ro_sess_dir = ro_state.root / "autopilot" / "sessions"
    ro_sess_dir.mkdir(parents=True)
    ro_sess_dir.chmod(0o500)
    try:
        ro_tui = tui.TuiSession(ro_state, tui.TuiLaunchConfig(resume_session="ro-yes"), color=False)
        res = ro_tui.handle_line("/goal Auto confirm under readonly --yes")
        assert res.status == "error"
        assert ro_tui.goal_state.draft is None
        assert ro_tui.goal_state.status == "inactive"
    finally:
        ro_sess_dir.chmod(0o700)

    # Corrupt hydration (extreme revisions / invalid types) falls back cleanly
    corrupt_sess = state.root / "autopilot" / "sessions" / "tui-bad-hydrate.json"
    corrupt_sess.parent.mkdir(parents=True, exist_ok=True)
    bad_sess_body = {
        "schema_version": 1,
        "kind": "autopilot-supervisor-session",
        "session_id": "tui-bad-hydrate",
        "project": "demo-proj",
        "profile_name": None,
        "inline_config": None,
        "active_run_id": None,
        "goal_contract": {"status": "locked", "revisions": 10**9, "active": {"objective": "x", "non_negotiables": None}},
        "transcript": [],
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-01T00:00:00Z",
    }
    corrupt_sess.write_text(
        json.dumps({**bad_sess_body, "session_sha256": canonical_sha256(bad_sess_body)}),
        encoding="utf-8",
    )
    safe_tui = tui.TuiSession(state, tui.TuiLaunchConfig(resume_session="tui-bad-hydrate"), color=False)
    assert safe_tui.goal_state.status == "inactive"

    # Supervisor unknown session leaves zero lock files; save profile / advance / multiline revise work cleanly
    fresh_state = State(tmp_path / "fresh-sup-home")
    with pytest.raises(ValueError, match="Unknown Supervisor session"):
        supervisor.handle_message(fresh_state, "nonexistent-sess", "status")
    assert not (fresh_state.root / "autopilot" / "sessions").exists()

    other_repo = tmp_path / "repo2"
    other_repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=other_repo, check=True)
    projects.create(state, "other-proj", other_repo)
    profiles.save_profile(state, "other-prof", {"project": "other-proj", "workflow": "training-optimization", "goal": "g"})
    tui_proj = tui.TuiSession(state, tui.TuiLaunchConfig(project="demo-proj", resume_session="tui-proj-keep"), color=False)
    assert tui_proj.handle_line("/autopilot use profile other-prof").status == "ok"
    assert tui_proj.handle_line("/autopilot status").status == "ok"
    assert supervisor.load_session(state, "tui-proj-keep")["project"] == "other-proj"

    cfg_path = tmp_path / "sup-save.yaml"
    cfg_path.write_text("project: demo-proj\nworkflow: training-optimization\nhuman_gates:\n  - flow/map\n", encoding="utf-8")
    s2 = supervisor.open_session(state, supervisor.OpenSessionOptions(session_id="sup-r3"))
    assert supervisor.handle_message(state, s2["session_id"], f"load config {cfg_path}")["intent"] == "load_config"
    assert supervisor.handle_message(state, s2["session_id"], "save profile saved-from-chat")["intent"] == "save_profile"

    def ok_runner(req: dict[str, Any]) -> dict[str, Any]:
        return {"id": f"m-{req['leaf']['short_path']}", "status": "succeeded", "result": {"summary": "ok", "verdict": "approve"}}

    turn_start = supervisor.handle_message(
        state,
        s2["session_id"],
        "start Line 1 goal\nLine 2 detail",
        supervisor.TurnContext(leaf_runner=ok_runner),
    )
    assert turn_start["needs_human_decision"] is True
    turn_rev = supervisor.handle_message(
        state,
        s2["session_id"],
        "revise First constraint\nSecond constraint",
        supervisor.TurnContext(leaf_runner=ok_runner),
    )
    assert turn_rev["run_status"] == "awaiting_acceptance"


def _write_stub_cli(bin_dir: Path, name: str, body: str) -> Path:
    path = bin_dir / name
    path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    path.chmod(0o755)
    return path


@pytest.mark.skipif(os.name == "nt", reason="POSIX executable stub backends for real-subprocess verification")
def test_r4_native_subprocess_structured_result_verdict_and_evidence_propagation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    state, _ = _make_project(tmp_path)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    prompt_log = tmp_path / "prompts.jsonl"
    review_counter = tmp_path / "review-count.txt"
    review_mode_file = tmp_path / "review-mode.txt"
    review_mode_file.write_text("approve", encoding="utf-8")

    _write_stub_cli(
        bin_dir,
        "codex",
        f"""import json, pathlib, sys
prompt = sys.stdin.read()
with pathlib.Path({str(prompt_log)!r}).open("a", encoding="utf-8") as fh:
    fh.write(json.dumps({{"tool": "codex", "prompt": prompt}}) + "\\n")
out_path = pathlib.Path(sys.argv[sys.argv.index("--output-last-message") + 1])
result = {{
    "summary": "Controlled structured proposal summary",
    "artifacts": {{"response": "UPSTREAM_EVIDENCE_MARKER_42: overlap reduces step latency by 12%"}},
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
cnt_path = pathlib.Path({str(review_counter)!r})
count = int(cnt_path.read_text(encoding="utf-8")) + 1 if cnt_path.exists() else 1
cnt_path.write_text(str(count), encoding="utf-8")
mode = pathlib.Path({str(review_mode_file)!r}).read_text(encoding="utf-8").strip()
decision = "request-changes" if (mode == "revise_once" and count == 1) else "approve"
result = {{
    "summary": f"Controlled reviewer verdict={{decision}} (call {{count}})",
    "decision": decision,
    "artifacts": {{"response": f"Review body for decision={{decision}}"}},
}}
print(json.dumps({{"structured_output": result, "is_error": False}}))
""",
    )
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "empty-codex-home"))

    cfg = {
        "project": "demo-proj",
        "workflow": "training-optimization",
        "goal": "Verify real subprocess structured result inspection and evidence handoff",
        "auto_accept": True,
        "budget": {"wall_seconds": 60, "leaf_timeout_seconds": 15, "max_rounds": 2},
        "routing": {
            "backend": "codex",
            "model": "gpt-6.2-sol",
            "review_backend": "claude-code",
            "review_model": "controlled-reviewer",
            "review_effort": "high",
            "allow_provider_switch": True,
            "backend_reason": "Controlled independent reviewer",
        },
    }
    run = engine.start_run(state, raw_config=cfg)
    assert run["status"] == "completed"
    assert run["acceptance_report"]["all_reviews_approved"] is True
    for leaf in run["leaves"]:
        nstate = run["node_states"][leaf["path"]]
        observed = agent_runs.inspect_run(state, "demo-proj", nstate["last_run_id"])
        assert observed["result"]["available"] is True
        assert nstate["output_sha256"] == observed["result"]["sha256"]
        assert nstate["last_input_digest"] == observed["run"]["input_digest"]
        assert nstate["summary"] == observed["result"]["document"]["summary"]
        assert "result.json" not in nstate["summary"]
    review_state = run["node_states"]["root/measurement/review"]
    assert review_state["verdict"] == "approve"

    logged_prompts = [json.loads(line) for line in prompt_log.read_text(encoding="utf-8").splitlines()]
    assert len(logged_prompts) == 5
    # Reviewer leaf must receive the real upstream response body, never a host result path
    assert "UPSTREAM_EVIDENCE_MARKER_42" in logged_prompts[-1]["prompt"]

    # Round-1 request-changes -> automatic round-2 retry -> approve over real subprocesses
    review_counter.unlink()
    review_mode_file.write_text("revise_once", encoding="utf-8")
    looped = engine.start_run(state, raw_config=cfg)
    assert looped["status"] == "completed"
    assert looped["round"] == 2
    assert looped["acceptance_report"]["all_reviews_approved"] is True


@pytest.mark.skipif(os.name == "nt", reason="POSIX subprocess control & lost-parent recovery verification")
def test_r4_live_stop_midflight_checkpoint_lost_parent_and_p2_guards(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    state, _ = _make_project(tmp_path)
    bin_dir = tmp_path / "ctrl-bin"
    bin_dir.mkdir()
    starts_file = tmp_path / "starts.txt"
    finishes_file = tmp_path / "finishes.txt"
    mode_file = tmp_path / "stub-mode.txt"

    _write_stub_cli(
        bin_dir,
        "codex",
        f"""import json, os, pathlib, sys, time
with pathlib.Path({str(starts_file)!r}).open("a", encoding="utf-8") as fh:
    fh.write(f"{{os.getpid()}}\\n")
_ = sys.stdin.read()
mode = pathlib.Path({str(mode_file)!r}).read_text(encoding="utf-8").strip()
if mode == "stop":
    time.sleep(15)
    with pathlib.Path({str(finishes_file)!r}).open("a", encoding="utf-8") as fh:
        fh.write(f"{{os.getpid()}}\\n")
    raise SystemExit(7)
if mode == "recover":
    time.sleep(1.5)
    with pathlib.Path({str(finishes_file)!r}).open("a", encoding="utf-8") as fh:
        fh.write(f"{{os.getpid()}}\\n")
    raise SystemExit(7)
if mode == "checkpoint":
    count = len(pathlib.Path({str(starts_file)!r}).read_text(encoding="utf-8").splitlines())
    if count == 1:
        time.sleep(1.5)
out_path = pathlib.Path(sys.argv[sys.argv.index("--output-last-message") + 1])
out_path.write_text(json.dumps({{"summary": "Controlled leaf ok", "artifacts": {{"response": "Body ok"}}}}), encoding="utf-8")
print(json.dumps({{"type": "turn.started"}}))
print(json.dumps({{"type": "turn.completed"}}))
""",
    )
    _write_stub_cli(
        bin_dir,
        "claude",
        """import json, sys
_ = sys.stdin.read()
print(json.dumps({"structured_output": {"summary": "Approved", "decision": "approve", "artifacts": {"response": "ok"}}, "is_error": False}))
""",
    )
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "empty-codex-home"))

    base_cfg = {
        "project": "demo-proj",
        "workflow": "training-optimization",
        "goal": "Control plane live test",
        "budget": {"wall_seconds": 40, "leaf_timeout_seconds": 12, "max_rounds": 1},
        "routing": {
            "backend": "codex",
            "model": "gpt-6.2-sol",
            "review_backend": "claude-code",
            "review_model": "controlled-reviewer",
            "allow_provider_switch": True,
            "backend_reason": "Controlled reviewer",
        },
    }

    def wait_starts(expected: int, timeout_s: float = 10.0) -> None:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if starts_file.exists() and len(starts_file.read_text(encoding="utf-8").splitlines()) >= expected:
                return
            time.sleep(0.025)
        raise AssertionError(f"Expected {expected} backend starts within {timeout_s}s")

    # 1) Live STOP while subprocess is running returns immediately, kills child, and blocks re-advance
    mode_file.write_text("stop", encoding="utf-8")
    run_stop = engine.start_run(state, raw_config=base_cfg, options=engine.StartOptions(auto_advance=False))
    adv_result: dict[str, Any] = {}

    def run_adv(rid: str) -> None:
        adv_result["run"] = engine.advance_run(state, rid)

    t_stop = threading.Thread(target=run_adv, args=(run_stop["run_id"],), daemon=True)
    t_stop.start()
    wait_starts(1)
    t0 = time.monotonic()
    stopped_ack = engine.stop_run(state, run_stop["run_id"], reason="Controlled live STOP")
    assert time.monotonic() - t0 < 2.0
    assert stopped_ack["status"] == "stopping"
    t_stop.join(timeout=8.0)
    assert not t_stop.is_alive()
    assert not finishes_file.exists()
    final_stop = engine.inspect_run(state, run_stop["run_id"])
    assert final_stop["status"] == "stopped"
    assert final_stop["stop_reason"] == "Controlled live STOP"
    assert engine.advance_run(state, run_stop["run_id"])["status"] == "stopped"
    assert len(starts_file.read_text(encoding="utf-8").splitlines()) == 1

    # 2) Mid-flight checkpoint insertion while leaf 1 is live returns immediately and pauses before analysis/design
    starts_file.unlink()
    mode_file.write_text("checkpoint", encoding="utf-8")
    run_cp = engine.start_run(state, raw_config=base_cfg, options=engine.StartOptions(auto_advance=False))
    t_cp = threading.Thread(target=run_adv, args=(run_cp["run_id"],), daemon=True)
    t_cp.start()
    wait_starts(1)
    t1 = time.monotonic()
    cp_ack = engine.set_checkpoint(
        state,
        run_cp["run_id"],
        "analysis/design",
        mode="human",
        options=engine.CheckpointOptions(when="before"),
    )
    assert time.monotonic() - t1 < 1.5
    assert cp_ack["checkpoint_changes"][-1]["run_id"] == run_cp["run_id"]
    assert cp_ack["checkpoint_changes"][-1]["manifest_digest"] == run_cp["manifest_digest"]
    t_cp.join(timeout=15.0)
    assert not t_cp.is_alive()
    paused_cp = engine.inspect_run(state, run_cp["run_id"])
    assert paused_cp["status"] == "awaiting_decision"
    assert paused_cp["pending_decision"]["node"] == "root/analysis/design"
    design_index = [leaf["path"] for leaf in paused_cp["leaves"]].index("root/analysis/design")
    assert len(starts_file.read_text(encoding="utf-8").splitlines()) == design_index

    # 3) Lost-parent recovery: SIGKILL advancing CLI subprocess -> dispatched identity preserved, ZERO second spawn
    starts_file.unlink()
    if finishes_file.exists():
        finishes_file.unlink()
    mode_file.write_text("recover", encoding="utf-8")
    run_rec = engine.start_run(state, raw_config=base_cfg, options=engine.StartOptions(auto_advance=False))
    src_root = str(Path(engine.__file__).resolve().parents[2])
    child_env = os.environ | {"PYTHONPATH": src_root}
    proc = subprocess.Popen(
        [sys.executable, "-m", "ergora", "--home", str(state.root), "workflow", "autopilot", "advance", run_rec["run_id"]],
        env=child_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    wait_starts(1)
    proc.kill()
    proc.wait(timeout=8)
    deadline = time.monotonic() + 6.0
    while not finishes_file.exists() and time.monotonic() < deadline:
        time.sleep(0.025)
    assert finishes_file.exists()
    pre_rec = engine.inspect_run(state, run_rec["run_id"])
    assert pre_rec["node_states"]["root/flow/map"]["status"] == "dispatched"
    orig_agent_run_id = pre_rec["node_states"]["root/flow/map"]["last_run_id"]
    assert isinstance(orig_agent_run_id, str) and orig_agent_run_id
    assert isinstance(pre_rec["node_states"]["root/flow/map"]["last_input_digest"], str)
    assert pre_rec["in_flight"]["agent_run_id"] == orig_agent_run_id

    reconciled = engine.advance_run(state, run_rec["run_id"])
    assert reconciled["status"] == "needs_reconciliation"
    assert reconciled["reconciliation"]["agent_run_id"] == orig_agent_run_id
    assert len(starts_file.read_text(encoding="utf-8").splitlines()) == 1
    # Re-advancing again still refuses to blindly spawn a second backend process
    reconciled_again = engine.advance_run(state, run_rec["run_id"])
    assert reconciled_again["status"] == "needs_reconciliation"
    assert len(starts_file.read_text(encoding="utf-8").splitlines()) == 1

    # 4) Agent C P2 guards: non-readonly leaf still gated with injected leaf_runner; TUI locked+active=None falls back cleanly
    called_non_ro = [False]

    def should_not_run(_req: dict[str, Any]) -> dict[str, Any]:
        called_non_ro[0] = True
        return {"status": "succeeded", "result": {"summary": "nope"}}

    ro_run = engine.start_run(
        state,
        raw_config={"project": "demo-proj", "workflow": "training-optimization", "goal": "non-ro check"},
        options=engine.StartOptions(auto_advance=False),
    )
    ro_dir = state.root / "autopilot" / "runs" / ro_run["run_id"]
    ro_state = json.loads((ro_dir / "state.json").read_text(encoding="utf-8"))
    ro_state["leaves"][0]["readonly_safe"] = False
    engine._save_run_state(ro_dir, ro_state)
    gated = engine.advance_run(state, ro_run["run_id"], leaf_runner=should_not_run)
    assert gated["status"] == "awaiting_decision"
    assert gated["pending_decision"]["kind"] == "workspace_handoff_required"
    assert called_non_ro[0] is False

    malformed_sess = state.root / "autopilot" / "sessions" / "tui-locked-no-active.json"
    malformed_sess.parent.mkdir(parents=True, exist_ok=True)
    malformed_body = {
        "schema_version": 1,
        "kind": "autopilot-supervisor-session",
        "session_id": "tui-locked-no-active",
        "project": "demo-proj",
        "profile_name": None,
        "inline_config": None,
        "active_run_id": None,
        "goal_contract": {"status": "locked", "enforcement": "supervisor_persisted", "active": None, "draft": None},
        "transcript": [],
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-01T00:00:00Z",
    }
    malformed_sess.write_text(
        json.dumps({**malformed_body, "session_sha256": canonical_sha256(malformed_body)}),
        encoding="utf-8",
    )
    hydrated_tui = tui.TuiSession(state, tui.TuiLaunchConfig(resume_session="tui-locked-no-active"), color=False)
    assert hydrated_tui.goal_state.status == "inactive"
    assert hydrated_tui.handle_line("/exit").status != "blocked"


@pytest.mark.skipif(os.name == "nt", reason="POSIX file lock & real subprocess verification")
def test_r5_stop_exit_window_supervisor_live_start_tamper_promotion_and_after_checkpoint(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    state, _ = _make_project(tmp_path)

    # 1) P1-1: stop_run on a parked status even while .advance.lock is still held must finalize "stopped" (never strand "stopping")
    parked = engine.start_run(
        state,
        raw_config={
            "project": "demo-proj",
            "workflow": "training-optimization",
            "goal": "Stop exit window check",
            "human_gates": ["flow/map"],
        },
    )
    assert parked["status"] == "awaiting_decision"
    parked_dir = state.root / "autopilot" / "runs" / parked["run_id"]
    with engine._advance_lock(parked_dir):
        stopped = engine.stop_run(state, parked["run_id"], reason="Window stop")
    assert stopped["status"] == "stopped"
    assert stopped["stop_reason"] == "Window stop"

    # 2) P1-2: Supervisor "start" persists active_run_id BEFORE advancing so concurrent "stop" hits the NEW run
    prev_run = engine.start_run(
        state,
        raw_config={"project": "demo-proj", "workflow": "training-optimization", "goal": "Previous run"},
        options=engine.StartOptions(auto_advance=False),
    )
    profiles.save_profile(
        state,
        "live-sup-prof",
        {"project": "demo-proj", "workflow": "training-optimization", "goal": "Live supervisor stop"},
    )
    sess = supervisor.open_session(
        state,
        supervisor.OpenSessionOptions(session_id="live-sup", profile_name="live-sup-prof", run_id=prev_run["run_id"]),
    )
    started_evt = threading.Event()

    def slow_custom_runner(req: dict[str, Any]) -> dict[str, Any]:
        started_evt.set()
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if req["stop_requested"]():
                return {"status": "cancelled", "error": "cancelled by live supervisor stop"}
            time.sleep(0.02)
        return {"status": "succeeded", "result": {"summary": "too slow", "verdict": "approve"}}

    start_holder: dict[str, Any] = {}

    def run_sup_start() -> None:
        start_holder["turn"] = supervisor.handle_message(
            state,
            sess["session_id"],
            "start Live concurrent stop target",
            supervisor.TurnContext(leaf_runner=slow_custom_runner),
        )

    t_sup = threading.Thread(target=run_sup_start, daemon=True)
    t_sup.start()
    assert started_evt.wait(timeout=5.0)
    stop_turn = supervisor.handle_message(state, sess["session_id"], "stop Halted from supervisor")
    assert stop_turn["run_id"] != prev_run["run_id"]
    assert stop_turn["run_status"] in ("stopping", "stopped")
    t_sup.join(timeout=5.0)
    assert not t_sup.is_alive()
    assert engine.inspect_run(state, prev_run["run_id"])["status"] == "running"
    assert engine.inspect_run(state, stop_turn["run_id"])["status"] == "stopped"

    # 3) Live set_checkpoint(when="after") on currently dispatched leaf pauses right after that leaf finishes
    after_evt = threading.Event()
    release_evt = threading.Event()
    called_nodes: list[str] = []

    def gating_runner(req: dict[str, Any]) -> dict[str, Any]:
        called_nodes.append(req["leaf"]["short_path"])
        if req["leaf"]["short_path"] == "flow/map":
            after_evt.set()
            release_evt.wait(timeout=5.0)
        return {"status": "succeeded", "result": {"summary": "x" * 12_000, "verdict": "approve"}}

    after_run = engine.start_run(
        state,
        raw_config={"project": "demo-proj", "workflow": "training-optimization", "goal": "After gate live"},
        options=engine.StartOptions(auto_advance=False),
    )
    t_after = threading.Thread(
        target=engine.advance_run,
        args=(state, after_run["run_id"]),
        kwargs={"leaf_runner": gating_runner},
        daemon=True,
    )
    t_after.start()
    assert after_evt.wait(timeout=5.0)
    cp_after = engine.set_checkpoint(
        state,
        after_run["run_id"],
        "flow/map",
        mode="human",
        options=engine.CheckpointOptions(when="after"),
    )
    assert cp_after["checkpoint_changes"][-1]["applies_to"] == "current_round"
    release_evt.set()
    t_after.join(timeout=5.0)
    assert not t_after.is_alive()
    paused_after = engine.inspect_run(state, after_run["run_id"])
    assert paused_after["status"] == "awaiting_decision"
    assert paused_after["pending_decision"]["node"] == "root/flow/map"
    assert paused_after["pending_decision"]["phase"] == "after"
    assert called_nodes == ["flow/map"]
    # P2-2: Oversized summary is cleanly capped at MAX_SUMMARY_CHARS
    assert len(paused_after["node_states"]["root/flow/map"]["summary"]) == engine.MAX_SUMMARY_CHARS

    # 4) Tampered result.json -> needs_reconciliation AND verified succeeded original attempt promotes without re-dispatch
    bin_dir = tmp_path / "promo-bin"
    bin_dir.mkdir()
    starts_log = tmp_path / "promo-starts.txt"
    _write_stub_cli(
        bin_dir,
        "codex",
        f"""import json, pathlib, sys
with pathlib.Path({str(starts_log)!r}).open("a", encoding="utf-8") as fh:
    fh.write("1\\n")
_ = sys.stdin.read()
out_path = pathlib.Path(sys.argv[sys.argv.index("--output-last-message") + 1])
out_path.write_text(json.dumps({{"summary": "Original promoted summary", "artifacts": {{"response": "Real body"}}}}), encoding="utf-8")
print(json.dumps({{"type": "turn.started"}}))
print(json.dumps({{"type": "turn.completed"}}))
""",
    )
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "empty-codex-home"))

    # Create a real completed agent run for leaf 0, then simulate lost parent BEFORE autopilot committed it
    promo_run = engine.start_run(
        state,
        raw_config={
            "project": "demo-proj",
            "workflow": "training-optimization",
            "goal": "Lost parent verified promotion",
            "human_gates": ["analysis/design"],
            "budget": {"wall_seconds": 60, "leaf_timeout_seconds": 15, "max_rounds": 1},
            "routing": {"backend": "codex", "model": "gpt-6.2-sol"},
        },
        options=engine.StartOptions(auto_advance=False),
    )
    promo_dir = state.root / "autopilot" / "runs" / promo_run["run_id"]
    ctx = engine._ExecContext(state, promo_dir)
    _, ticket = engine._next_step_under_state_lock(ctx, promo_run["run_id"])
    assert ticket is not None
    raw_res = agent_runs.run_input(
        state,
        "demo-proj",
        ticket.input_dir,
        timeout=15,
        backend="codex",
        model="gpt-6.2-sol",
        mode="text-only",
        input_digest=ticket.input_digest,
        run_id=ticket.agent_run_id,
    )
    assert raw_res["status"] == "succeeded"
    assert len(starts_log.read_text(encoding="utf-8").splitlines()) == 1
    # Tamper result.json -> inspect_run detects SHA mismatch -> advance holds needs_reconciliation with 0 new spawns
    res_file = Path(raw_res["result"])
    orig_bytes = res_file.read_bytes()
    res_file.write_text('{"summary":"tampered"}', encoding="utf-8")
    tampered = engine.advance_run(state, promo_run["run_id"])
    assert tampered["status"] == "needs_reconciliation"
    assert len(starts_log.read_text(encoding="utf-8").splitlines()) == 1
    # Restore exact verified result.json -> advance promotes original attempt WITHOUT re-spawning leaf 0, pauses at leaf 1 gate
    res_file.write_bytes(orig_bytes)
    promoted = engine.advance_run(state, promo_run["run_id"])
    assert promoted["status"] == "awaiting_decision"
    assert promoted["pending_decision"]["node"] == "root/analysis/design"
    assert promoted["node_states"]["root/flow/map"]["status"] == "completed"
    assert promoted["node_states"]["root/flow/map"]["summary"] == "Original promoted summary"
    assert len(starts_log.read_text(encoding="utf-8").splitlines()) == 1

    # P2-1: Direct stop_run after lost parent preserves unreconciled_agent_run_id observability
    orphan_run = engine.start_run(
        state,
        raw_config={"project": "demo-proj", "workflow": "training-optimization", "goal": "Orphan direct stop"},
        options=engine.StartOptions(auto_advance=False),
    )
    orphan_dir = state.root / "autopilot" / "runs" / orphan_run["run_id"]
    _, orphan_ticket = engine._next_step_under_state_lock(engine._ExecContext(state, orphan_dir), orphan_run["run_id"])
    assert orphan_ticket is not None
    stopped_orphan = engine.stop_run(state, orphan_run["run_id"], reason="Direct operator stop")
    assert stopped_orphan["status"] == "stopped"
    assert stopped_orphan["reconciliation"]["agent_run_id"] == orphan_ticket.agent_run_id
    orphan_events = [json.loads(line) for line in (orphan_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()]
    assert any(
        ev["event"] == "run_stopped" and ev["details"].get("unreconciled_agent_run_id") == orphan_ticket.agent_run_id
        for ev in orphan_events
    )

    # 5) r6 P1-1: _finalize_stopping_on_driver_abort finalizes "stopping" cleanly on BaseException (both in_flight!=None and in_flight=None)
    abort_evt = threading.Event()
    abort_go = threading.Event()

    def raising_runner(_req: dict[str, Any]) -> dict[str, Any]:
        abort_evt.set()
        abort_go.wait(timeout=5.0)
        raise KeyError("simulated uncaught BaseException mid-leaf")

    abort_run = engine.start_run(
        state,
        raw_config={"project": "demo-proj", "workflow": "training-optimization", "goal": "Abort mid-leaf"},
        options=engine.StartOptions(auto_advance=False),
    )
    abort_err: list[BaseException] = []

    def run_abort() -> None:
        try:
            engine.advance_run(state, abort_run["run_id"], leaf_runner=raising_runner)
        except BaseException as exc:
            abort_err.append(exc)

    t_abort = threading.Thread(target=run_abort, daemon=True)
    t_abort.start()
    assert abort_evt.wait(timeout=5.0)
    assert engine.stop_run(state, abort_run["run_id"], reason="Stop before abort")["status"] == "stopping"
    abort_go.set()
    t_abort.join(timeout=5.0)
    assert not t_abort.is_alive() and len(abort_err) == 1 and isinstance(abort_err[0], KeyError)
    finalized_abort = engine.inspect_run(state, abort_run["run_id"])
    assert finalized_abort["status"] == "stopped"
    assert finalized_abort["reconciliation"] is not None

    # in_flight=None abort & normal-exit stopping cleanup (e.g. concurrent set_checkpoint(auto) + stop_run before .advance.lock release)
    abort_none = engine.start_run(
        state,
        raw_config={"project": "demo-proj", "workflow": "training-optimization", "goal": "Abort no in-flight"},
        options=engine.StartOptions(auto_advance=False),
    )
    abort_none_dir = state.root / "autopilot" / "runs" / abort_none["run_id"]
    with engine._advance_lock(abort_none_dir):
        assert engine.stop_run(state, abort_none["run_id"], reason="Stop before prep abort")["status"] == "stopping"
    engine._finalize_stopping_if_idle(engine._ExecContext(state, abort_none_dir), abort_none["run_id"])
    assert engine.inspect_run(state, abort_none["run_id"])["status"] == "stopped"

    # Normal-exit window: set_checkpoint(auto) + stop_run interleaving while .advance.lock is still held resolves cleanly in _drive_run finally
    norm_run = engine.start_run(
        state,
        raw_config={
            "project": "demo-proj",
            "workflow": "training-optimization",
            "goal": "Normal exit stop window",
            "human_gates": ["flow/map"],
        },
        options=engine.StartOptions(auto_advance=False),
    )
    orig_next = engine._next_step_under_state_lock

    def interleaving_next(ctx: engine._ExecContext, rid: str):
        state_doc, ticket = orig_next(ctx, rid)
        if rid == norm_run["run_id"] and state_doc["status"] == "awaiting_decision":
            engine.set_checkpoint(state, rid, "flow/map", mode="auto")
            assert engine.stop_run(state, rid, reason="Normal-exit race stop")["status"] == "stopping"
        return state_doc, ticket

    monkeypatch.setattr(engine, "_next_step_under_state_lock", interleaving_next)
    engine.advance_run(state, norm_run["run_id"])
    monkeypatch.setattr(engine, "_next_step_under_state_lock", orig_next)
    assert engine.inspect_run(state, norm_run["run_id"])["status"] == "stopped"

    # 6) r6 P1-2: Concurrent start R1 -> stop -> use profile P2 -> start R2 must NOT clobber R2/P2 when R1 finishes
    profiles.save_profile(
        state,
        "prof-p2",
        {"project": "demo-proj", "workflow": "training-optimization", "goal": "Profile P2 goal"},
    )
    sess2 = supervisor.open_session(
        state,
        supervisor.OpenSessionOptions(session_id="no-clobber-sess", profile_name="live-sup-prof"),
    )
    r1_started = threading.Event()
    r1_release = threading.Event()

    def r1_runner(_req: dict[str, Any]) -> dict[str, Any]:
        r1_started.set()
        r1_release.wait(timeout=5.0)
        return {"status": "cancelled", "error": "r1 stopped"}

    t_r1 = threading.Thread(
        target=supervisor.handle_message,
        args=(state, sess2["session_id"], "start Task R1", supervisor.TurnContext(leaf_runner=r1_runner)),
        daemon=True,
    )
    t_r1.start()
    assert r1_started.wait(timeout=5.0)
    r1_id = supervisor.load_session(state, sess2["session_id"])["active_run_id"]
    assert r1_id is not None
    supervisor.handle_message(state, sess2["session_id"], "stop Halting R1")
    supervisor.handle_message(state, sess2["session_id"], "use profile prof-p2")
    r2_turn = supervisor.handle_message(
        state,
        sess2["session_id"],
        "start Task R2",
        supervisor.TurnContext(
            leaf_runner=lambda _req: {"status": "succeeded", "result": {"summary": "r2 ok", "verdict": "approve"}}
        ),
    )
    r2_id = r2_turn["run_id"]
    assert r2_id != r1_id
    r1_release.set()
    t_r1.join(timeout=5.0)
    assert not t_r1.is_alive()
    after_session = supervisor.load_session(state, sess2["session_id"])
    assert after_session["active_run_id"] == r2_id
    assert after_session["profile_name"] == "prof-p2"

    # 7) r6 P2-1 & P2-2: stop_run clears stale reconciliation when original attempt resolves cleanly; summary caps & non-terminal symmetry
    res_run = engine.start_run(
        state,
        raw_config={
            "project": "demo-proj",
            "workflow": "training-optimization",
            "goal": "Resolved stop clears reconciliation",
            "budget": {"wall_seconds": 60, "leaf_timeout_seconds": 15, "max_rounds": 1},
            "routing": {"backend": "codex", "model": "gpt-6.2-sol"},
        },
        options=engine.StartOptions(auto_advance=False),
    )
    res_dir = state.root / "autopilot" / "runs" / res_run["run_id"]
    _, res_ticket = engine._next_step_under_state_lock(engine._ExecContext(state, res_dir), res_run["run_id"])
    assert res_ticket is not None
    raw_ok = agent_runs.run_input(
        state,
        "demo-proj",
        res_ticket.input_dir,
        timeout=15,
        backend="codex",
        model="gpt-6.2-sol",
        mode="text-only",
        input_digest=res_ticket.input_digest,
        run_id=res_ticket.agent_run_id,
    )
    ok_file = Path(raw_ok["result"])
    saved_ok = ok_file.read_bytes()
    ok_file.write_text('{"summary":"bad"}', encoding="utf-8")
    assert engine.advance_run(state, res_run["run_id"])["status"] == "needs_reconciliation"
    ok_file.write_bytes(saved_ok)
    clean_stop = engine.stop_run(state, res_run["run_id"], reason="Operator closed after verifying result")
    assert clean_stop["status"] == "stopped"
    assert clean_stop["reconciliation"] is None
    assert clean_stop["node_states"]["root/flow/map"]["status"] == "completed"

    json_fallback_summary, _, _ = engine._extract_dict_fields({"payload": "z" * (engine.MAX_SUMMARY_CHARS + 500)})
    assert len(json_fallback_summary) == engine.MAX_SUMMARY_CHARS
    custom_out = engine._outcome_from_custom_runner({"status": "succeeded", "summary": "q" * (engine.MAX_SUMMARY_CHARS + 200)}, "analyst")
    assert len(custom_out.summary) == engine.MAX_SUMMARY_CHARS

    monkeypatch.setattr(agent_runs, "run_input", lambda *_args, **_kwargs: {"status": "unknown", "error": "indeterminate"})
    non_term_out, _ = engine._execute_dispatch_unlocked(engine._ExecContext(state, promo_dir), res_ticket)
    assert non_term_out.needs_reconciliation is True
