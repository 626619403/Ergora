"""Regression tests for DEFECT-BENCH-03/04/06 backend gates and CLI file-path UX."""

from __future__ import annotations

import json
import os
import re
import shlex
import stat
import subprocess
import sys

import pytest

from ergora.agents import backends as agent_backends
from ergora.agents import invocation as agents
from ergora.configuration import catalog as components
from ergora.interfaces import cli

_VALID_AGY_RULE_RE = re.compile(
    r"^(command|read_file|write_file|read_url|mcp|execute_url|download_url|unsandboxed)\s*\(.*\)$"
)


def test_antigravity_effort_gate_uses_catalog_ssot_and_rejects_invalid_values(tmp_path):
    protocol = tmp_path / "protocol"
    protocol.mkdir()
    configured_efforts = tuple(components.COMPONENTS["antigravity-cli"]["configuration"]["properties"]["effort"]["enum"])
    assert "low" in configured_efforts and "xhigh" in configured_efforts

    # Omitted effort stays valid and emits no --effort flag.
    omitted = agent_backends.for_binding({"tool": "antigravity-cli"})
    if sys.platform == "linux":
        omitted.check_invocation()
    omitted_argv, _ = omitted.command(agent_backends.Invocation("reviewer", "Inspect.", tmp_path, protocol, 30, None))
    assert "--effort" not in omitted_argv

    for effort in configured_efforts:
        adapter = agent_backends.for_binding({"tool": "antigravity-cli", "effort": effort})
        if sys.platform == "linux":
            adapter.check_invocation()
        argv, _ = adapter.command(agent_backends.Invocation("reviewer", "Inspect diff.", tmp_path, protocol, 30, None))
        assert "--effort" in argv
        assert argv[argv.index("--effort") + 1] == effort

    for bad_effort in ("ultra", "ultracode", "", None, 42):
        adapter = agent_backends.for_binding({"tool": "antigravity-cli", "effort": bad_effort})
        if sys.platform == "linux":
            with pytest.raises(ValueError, match=re.escape(repr(bad_effort))):
                adapter.check_invocation()
        with pytest.raises(ValueError, match=re.escape(repr(bad_effort))):
            adapter.command(agent_backends.Invocation("reviewer", "Inspect diff.", tmp_path, protocol, 30, None))


@pytest.mark.skipif(sys.platform != "linux", reason="Native CLI adapters require Linux")
def test_antigravity_text_only_enforces_pre_tool_hook_valid_deny_rules_and_exact_prompt(tmp_path):
    cwd_text = tmp_path / "cwd-text"
    cwd_text.mkdir()
    proto_text = tmp_path / "proto-text"
    proto_text.mkdir()
    adapter = agent_backends.for_binding({"tool": "antigravity-cli", "effort": "xhigh"})
    policy = adapter.composition_policy("text-only")
    assert "PreToolUse" in policy["model_tools"]
    assert "permissions.deny" in policy["model_tools"]
    assert "fail-closed post-run stream audit" in policy["model_tools"]
    assert "--settings" in policy["ambient_configuration"]

    text_argv, text_stdin = adapter.command(
        agent_backends.Invocation("reviewer", "Check candidate patch.", cwd_text, proto_text, 30, None, mode="text-only")
    )
    assert "--disable-slash-commands" in text_argv
    assert "--mode" not in text_argv
    assert "--settings" in text_argv
    settings = json.loads(text_argv[text_argv.index("--settings") + 1])
    deny = settings["permissions"]["deny"]
    assert all(_VALID_AGY_RULE_RE.match(rule) for rule in deny), deny
    assert {
        "command(*)",
        "read_file(*)",
        "read_file(/)",
        "write_file(*)",
        "write_file(/)",
        "mcp(*)",
        "read_url(*)",
        "download_url(*)",
        "execute_url(*)",
        "unsandboxed(*)",
    } <= set(deny)
    # Prompt sent to agy must match request.prompt verbatim (never drift from frozen prompt_sha256).
    assert json.loads(text_stdin)["message"]["content"] == "Check candidate patch."

    # Verify generated .agents/hooks.json and execute the actual PreToolUse hook fail-closed.
    hooks_path = cwd_text / ".agents" / "hooks.json"
    hooks_doc = json.loads(hooks_path.read_text(encoding="utf-8"))
    hook_cmd = hooks_doc["ergora-text-only-deny"]["PreToolUse"][0]["hooks"][0]["command"]
    assert hooks_doc["ergora-text-only-deny"]["PreToolUse"][0]["matcher"] == "*"
    hook_argv = shlex.split(hook_cmd)
    for tool_name, expected in (
        ("finish", "allow"),
        ("search_web", "deny"),
        ("invoke_subagent", "deny"),
        ("read_file", "deny"),
        ("write_file", "deny"),
        ("run_command", "deny"),
        ("read_url_content", "deny"),
    ):
        proc = subprocess.run(
            hook_argv,
            input=json.dumps({"hookEventName": "PreToolUse", "toolCall": {"name": tool_name}}),
            text=True,
            capture_output=True,
            check=True,
            timeout=10,
        )
        assert json.loads(proc.stdout)["decision"] == expected, (tool_name, proc.stdout)
    for raw_payload in (
        "{not-json",
        "null",
        "[]",
        json.dumps({"toolCall": "run_command"}),
        json.dumps({"toolCall": {"name": 123}}),
        json.dumps({"toolCall": {"name": " finish "}}),
        json.dumps({"toolCall": {"name": ""}}),
    ):
        denied = subprocess.run(hook_argv, input=raw_payload, text=True, capture_output=True, check=True, timeout=10)
        assert denied.returncode == 0
        assert json.loads(denied.stdout)["decision"] == "deny", (raw_payload, denied.stdout)

    if os.name != "nt":
        assert stat.S_IMODE((cwd_text / ".agents").stat().st_mode) == 0o700
        assert stat.S_IMODE(hooks_path.stat().st_mode) == 0o600
        assert stat.S_IMODE((proto_text / "agy-text-only-hook.py").stat().st_mode) == 0o600

    # Refuses non-empty cwd (including repeated call in same cwd) and symlinked cwd with zero leftover files.
    proto_retry = tmp_path / "proto-retry"
    proto_retry.mkdir()
    with pytest.raises(ValueError, match="empty isolated working directory"):
        adapter.command(
            agent_backends.Invocation("reviewer", "Second call.", cwd_text, proto_retry, 30, None, mode="text-only")
        )
    assert not (proto_retry / "agy-text-only-hook.py").exists()

    cwd_nonempty = tmp_path / "cwd-nonempty"
    cwd_nonempty.mkdir()
    (cwd_nonempty / "existing.txt").write_text("keep", encoding="utf-8")
    proto_nonempty = tmp_path / "proto-nonempty"
    proto_nonempty.mkdir()
    with pytest.raises(ValueError, match="empty isolated working directory"):
        adapter.command(
            agent_backends.Invocation("reviewer", "Check.", cwd_nonempty, proto_nonempty, 30, None, mode="text-only")
        )
    assert not (cwd_nonempty / ".agents").exists()
    assert not (proto_nonempty / "agy-text-only-hook.py").exists()

    if os.name != "nt":
        cwd_real = tmp_path / "cwd-real"
        cwd_real.mkdir()
        cwd_link = tmp_path / "cwd-link"
        cwd_link.symlink_to(cwd_real)
        proto_link = tmp_path / "proto-link"
        proto_link.mkdir()
        with pytest.raises(ValueError, match="non-symlink working directory"):
            adapter.command(
                agent_backends.Invocation("reviewer", "Check.", cwd_link, proto_link, 30, None, mode="text-only")
            )
        assert not (cwd_real / ".agents").exists()
        assert not (proto_link / "agy-text-only-hook.py").exists()

    # Native mode does not install text-only hooks or deny settings.
    cwd_native = tmp_path / "cwd-native"
    cwd_native.mkdir()
    proto_native = tmp_path / "proto-native"
    proto_native.mkdir()
    native_argv, native_stdin = adapter.command(
        agent_backends.Invocation("inspector", "Inspect repo.", cwd_native, proto_native, 30, None, mode="native")
    )
    assert "--disable-slash-commands" not in native_argv
    assert "--settings" not in native_argv
    assert not (cwd_native / ".agents").exists()
    assert json.loads(native_stdin)["message"]["content"] == "Inspect repo."


@pytest.mark.skipif(sys.platform != "linux", reason="Native CLI adapters require Linux")
def test_antigravity_hook_install_preserves_an_existing_protocol_file(tmp_path):
    cwd = tmp_path / "cwd"
    protocol = tmp_path / "protocol"
    cwd.mkdir()
    protocol.mkdir()
    script = protocol / "agy-text-only-hook.py"
    script.write_bytes(b"original evidence")
    adapter = agent_backends.for_binding({"tool": "antigravity-cli"})
    request = agent_backends.Invocation("reviewer", "Check.", cwd, protocol, 30, None, mode="text-only")

    with pytest.raises(ValueError, match="Failed to install Antigravity text-only hooks safely"):
        adapter.command(request)

    assert script.read_bytes() == b"original evidence"
    assert list(cwd.iterdir()) == []


@pytest.mark.skipif(sys.platform != "linux", reason="Native CLI adapters require Linux")
@pytest.mark.parametrize(
    "case, mode, expect_ok",
    [
        ("clean_text_only", "text-only", True),
        ("tool_done", "text-only", False),
        ("tool_error_denied", "text-only", False),
        ("subagent_error_denied", "text-only", False),
        ("zero_steps_text_only", "text-only", False),
        ("zero_steps_native", "native", True),
    ],
)
def test_antigravity_stream_audit_and_first_gate_effort_rejection(tmp_path, case, mode, expect_ok):
    worktree = tmp_path / f"worktree-{case}"
    worktree.mkdir()
    cli_path = tmp_path / f"fake-agy-{case}"
    cli_path.write_text(
        f"""#!{sys.executable}
import json
import sys
from pathlib import Path

case = {case!r}
mode = {mode!r}
args = sys.argv[1:]
assert ("--disable-slash-commands" in args) == (mode == "text-only")
assert ("--settings" in args) == (mode == "text-only")
if mode == "text-only":
    assert (Path.cwd() / ".agents" / "hooks.json").is_file()
incoming = json.loads(sys.stdin.readline())
assert incoming["message"]["content"] == "Original prompt text."
cid = "conv-gate-1"
payload = {{"summary": "ok", "artifacts": {{"response": "checked"}}, "decision": "approve"}}
print(json.dumps({{"event": "init", "conversation_id": cid, "init": {{"cwd": str(Path.cwd())}}}}))
if case == "clean_text_only":
    for st in ("user_input", "agent_response", "finish"):
        print(json.dumps({{"event": "step_update", "step_update": {{"conversation_id": cid, "step_type": st, "state": "DONE"}}}}))
elif case == "tool_done":
    print(json.dumps({{"event": "step_update", "step_update": {{"conversation_id": cid, "step_type": "tool", "tool_name": "run_command", "state": "DONE"}}}}))
elif case == "tool_error_denied":
    print(json.dumps({{"event": "step_update", "step_update": {{"conversation_id": cid, "step_type": "tool", "tool_name": "search_web", "state": "ERROR"}}}}))
elif case == "subagent_error_denied":
    print(json.dumps({{"event": "step_update", "step_update": {{"conversation_id": cid, "step_type": "subagent", "tool_name": "invoke_subagent", "state": "ERROR"}}}}))
print(json.dumps({{"event": "result", "result": {{"conversation_id": cid, "status": "SUCCESS", "num_turns": 1, "structured_output": payload}}}}))
""",
        encoding="utf-8",
    )
    cli_path.chmod(0o700)
    schema = agents.result_schema(["response"], review=True)
    out_dir = tmp_path / f"run-{case}"
    report = agents.invoke(
        {"tool": "antigravity-cli", "executable": str(cli_path), "effort": "xhigh"},
        "reviewer",
        "Original prompt text.",
        worktree,
        out_dir,
        10,
        schema,
        mode=mode,
    )
    if expect_ok:
        assert report["status"] == "succeeded", report
        assert (out_dir.with_name(out_dir.name + ".protocol") / "prompt.txt").read_text(encoding="utf-8") == (
            "Original prompt text."
        )
    else:
        assert report["status"] == "failed", report
        if case == "zero_steps_text_only":
            assert "no auditable step_update events" in report["error"]


@pytest.mark.skipif(sys.platform != "linux", reason="Native CLI adapters require Linux")
def test_antigravity_invalid_effort_rejected_at_first_admission_gate(tmp_path):
    worktree = tmp_path / "worktree"
    worktree.mkdir()
    schema = agents.result_schema(["response"], review=True)
    with pytest.raises(ValueError, match="effort"):
        agents.invoke(
            {"tool": "antigravity-cli", "effort": "ultra"},
            "reviewer",
            "Original prompt text.",
            worktree,
            tmp_path / "run-bad",
            10,
            schema,
            mode="text-only",
        )


@pytest.mark.parametrize(
    "argv, option",
    [
        (["agent", "run", "--help"], "--prompt FILE"),
        (["agent", "continue", "--help"], "--prompt FILE"),
        (["composition", "prepare", "--help"], "--task FILE"),
        (["composition", "prepare-from-manifest", "--help"], "--task FILE"),
    ],
)
def test_cli_prompt_and_task_help_explicitly_document_file_path(capsys, argv, option):
    with pytest.raises(SystemExit) as exc:
        cli.parser().parse_args(argv)
    assert exc.value.code == 0
    help_text = capsys.readouterr().out
    assert option in help_text
    assert "file" in help_text.lower()


@pytest.mark.parametrize(
    "make_argv, option",
    [
        (lambda home, bad: ["--home", str(home), "agent", "run", "demo", "inspector", "--prompt", bad], "--prompt"),
        (
            lambda home, bad: [
                "--home",
                str(home),
                "agent",
                "continue",
                "demo",
                "sess-1",
                "--parent",
                "run-1",
                "--prompt",
                bad,
                "--revision",
                "1",
                "--intent",
                "intent-1",
            ],
            "--prompt",
        ),
        (
            lambda home, bad: [
                "--home",
                str(home),
                "composition",
                "prepare",
                "wf",
                "1.0.0",
                "root/leaf",
                "--grant",
                str(home / "grant.json"),
                "--task",
                bad,
                "--directory",
                str(home / "out"),
                "--max-prompt-bytes",
                "4096",
            ],
            "--task",
        ),
        (
            lambda home, bad: [
                "--home",
                str(home),
                "composition",
                "prepare-from-manifest",
                str(home / "manifest"),
                "root/leaf",
                "--task",
                bad,
                "--directory",
                str(home / "out"),
                "--max-prompt-bytes",
                "4096",
            ],
            "--task",
        ),
    ],
)
def test_cli_prompt_and_task_reject_inline_text_missing_and_directory_cleanly(tmp_path, capsys, make_argv, option):
    home = tmp_path / "home"
    home.mkdir()
    inline_too_long = "Inline prompt text instead of file path: " + ("x" * 400)
    missing = str(tmp_path / "does-not-exist.md")
    directory = str(tmp_path)

    for bad_input in (inline_too_long, missing, directory):
        code = cli.main(make_argv(home, bad_input))
        captured = capsys.readouterr()
        assert code == 2
        assert f"ERROR: {option} expects a readable UTF-8 file path (pass a file path, not inline text):" in captured.err
