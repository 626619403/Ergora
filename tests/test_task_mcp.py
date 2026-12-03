"""Task-scoped fixed resources and actual official SDK stdio connections."""

import asyncio
import base64
import builtins
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from copy import deepcopy
from pathlib import Path

import pytest

import ergora.agents.invocation as agents
import ergora.agents.mcp as task_mcp
import ergora.agents.runs as agent_runs
import ergora.configuration.projects as projects
import ergora.definitions.agents as agent_definitions
import ergora.definitions.workflows as workflows
from ergora.interfaces.cli import main
from ergora.runtime import processes
from ergora.storage.assets import digest_tree
from ergora.storage.state import State

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
READ = {"read": ["definitions", "workspace"], "write": [], "shell": False, "network": []}
LIMITS = {"depth": 8, "instances": 128, "concurrency": 4, "material_bytes": 262144}


@pytest.fixture
def scoped(tmp_path, request):
    if sys.platform != "linux" or importlib.util.find_spec("mcp") is None:
        pytest.skip("Creating fixed task MCP scopes requires Linux and the task-mcp extra")
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", str(repo)], check=True, capture_output=True)
    state = State(tmp_path / "state")
    projects.create(state, "demo", repo)
    source = tmp_path / "agent"
    shutil.copytree(EXAMPLES / "agents/architecture-reviewer", source)
    appendix = source / "skills/architecture-evidence/references"
    appendix.mkdir()
    leaf_bytes = b"\xff\0Leaf attachment.\r\n"
    (appendix / "leaf.bin").write_bytes(leaf_bytes * getattr(request, "param", 1))
    (source / "undeclared.txt").write_text("This same-directory file is not a resource.")
    doc = json.loads((source / "agent.json").read_text())
    doc["resources"][-1]["digest"] = digest_tree(source / "skills/architecture-evidence")[0]
    (source / "agent.json").write_text(json.dumps(doc))
    agent = agent_definitions.import_bundle(state, source)
    sibling_source = tmp_path / "sibling"
    shutil.copytree(source, sibling_source)
    doc["id"] = "sibling-reviewer"
    (sibling_source / "agent.json").write_text(json.dumps(doc))
    sibling = agent_definitions.import_bundle(state, sibling_source)

    def ref(document, kind):
        return {"kind": kind, "id": document["definition"]["id"], "version": "1.0.0", "digest": document["digest"]}

    def node(identity, document, kind):
        return {"id": identity, "ref": ref(document, kind), "depends_on": [], "inputs": {"task": {"input": "task"}},
                **({"role": "reviewer", "permissions": deepcopy(READ)} if kind == "agent" else {})}

    def workflow(identity, nodes):
        directory = tmp_path / identity
        skill = directory / "skills" / (identity + "-skill")
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_bytes(f"---\nname: {identity}-skill\ndescription: Scoped ancestor resource\n---\nRead {identity} instructions.\n".encode())
        (skill / "attachment.txt").write_bytes((identity + " ancestor attachment. 资料\r\n").encode())
        (directory / "workflow.json").write_text(json.dumps({"schema_version": 1, "id": identity, "version": "1.0.0",
            "description": "Scoped resource workflow", "permissions": READ, "limits": LIMITS,
            "inputs": ["task"], "outputs": {"result": {"node": nodes[0]["id"], "output": "result"}}, "nodes": nodes,
            "resources": [{"id": identity + "-skill", "kind": "skill", "path": "skills/" + skill.name,
                           "digest": digest_tree(skill)[0]}]}))
        return workflows.import_bundle(state, directory)

    inner = workflow("inner", [node("review", agent, "agent")])
    workflow("outer", [node("inner", inner, "workflow"), node("sibling", sibling, "agent")])
    source = tmp_path / "input"
    workflows.prepare_input(state.root, "outer", "1.0.0", "root/inner/review",
                            {"schema_version": 1, "permissions": READ, "limits": LIMITS}, b"Review the exact input.", source, 30000)
    prepared = workflows.inspect_input(source, material=True)
    scope = task_mcp.freeze(prepared, "a" * 32, tmp_path / "scope.json")
    return state, prepared, scope


def test_all_ancestors_and_skill_attachments_are_fixed_without_exposing_siblings_or_unlisted_files(scoped):
    _, prepared, scope = scoped
    view = task_mcp.ResourceView.load(Path(scope["path"]), scope["sha256"])
    names = [item["uri"] for item in view.list()["files"]]
    for uri in ("definitions/workflow/outer/1.0.0/skills/outer-skill/attachment.txt",
                "definitions/workflow/inner/1.0.0/skills/inner-skill/attachment.txt"):
        assert "ancestor attachment" in view.read(uri)["content"]
    binary = "definitions/agent/architecture-reviewer/1.0.0/skills/architecture-evidence/references/leaf.bin"
    read = view.read(binary)
    assert read["encoding"] == "base64" and base64.b64decode(read["content"]) == b"\xff\0Leaf attachment.\r\n"
    assert all("sibling" not in uri and "undeclared" not in uri and "index.json" not in uri for uri in names)
    assert all(f"Read {identity} instructions." in prepared["prompt"] for identity in ("outer", "inner"))
    assert {source["instance"] for item in view.list()["files"] for source in item["sources"]} == {"root", "root/inner", "root/inner/review"}
    shutil.rmtree(prepared["path"])
    assert view.read(binary) == read


@pytest.mark.parametrize("path", ["../scope.json", "/etc/passwd", "C:/secret", "\\\\server\\share", "definitions/../index.json",
                                  "definitions//agent", "definitions\0private", "workspace/README.md",
                                  "definitions/agent/sibling-reviewer/1.0.0/instructions.md"])
def test_tool_paths_cannot_escape_or_read_other_input_assets(scoped, path):
    _, _, scope = scoped
    view = task_mcp.ResourceView.load(Path(scope["path"]), scope["sha256"])
    for operation in (view.read, view.list):
        with pytest.raises(ValueError):
            operation(path)


def test_pages_reassemble_exact_bytes_and_keep_complete_metadata(scoped):
    _, _, scope = scoped
    view = task_mcp.ResourceView.load(Path(scope["path"]), scope["sha256"])
    page, names, offset = None, [], 0
    while page is None or page["next_offset"] is not None:
        page = view.list(offset=offset, max_entries=1)
        names.extend(item["uri"] for item in page["files"])
        offset = page["next_offset"]
    assert names == sorted(view.contents)
    uri = next(name for name in names if name.endswith("attachment.txt"))
    content, offset = bytearray(), 0
    while offset is not None:
        page = view.read(uri, offset=offset, max_bytes=3)
        content.extend(page["content"].encode("utf-8") if page["encoding"] == "utf-8" else base64.b64decode(page["content"]))
        offset = page["next_offset"]
    assert bytes(content) == view.contents[uri] and hashlib.sha256(content).hexdigest() == page["sha256"]
    for operation, kwargs in ((view.read, {"path": uri, "offset": -1}), (view.read, {"path": uri, "max_bytes": True}),
                              (view.list, {"max_entries": 101})):
        with pytest.raises(ValueError):
            operation(**kwargs)


@pytest.mark.parametrize("scoped", [6_000], indirect=True)
def test_standalone_scope_uses_verified_original_snapshot(scoped, tmp_path, monkeypatch, capsys):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    from mcp.types import CallToolResult, TextContent

    state, prepared, inline = scoped
    original = task_mcp.ResourceView.load(Path(inline["path"]), inline["sha256"])
    binary = next(uri for uri in original.contents if uri.endswith("/leaf.bin"))
    cross_block = {"path": binary, "offset": 65_530, "max_bytes": 20}
    expected = original.read(**cross_block)

    def decode_text_result(result: CallToolResult) -> dict:
        assert not result.is_error
        block, = result.content
        assert isinstance(block, TextContent)
        return json.loads(block.text)

    async def read_native(config, stderr):
        async with (
            stdio_client(StdioServerParameters(**config), errlog=stderr) as (reader, writer),
            ClientSession(reader, writer) as session,
        ):
            await session.initialize()
            tools = await session.list_tools()
            assert sorted(tool.name for tool in tools.tools) == ["list", "read"]
            listing = await session.call_tool("list", {})
            assert decode_text_result(listing) == original.list()
            assert (await session.call_tool("read", {"path": "workspace/README.md"})).is_error
            ranged = await session.call_tool("read", cross_block)
            assert decode_text_result(ranged) == expected
            for entry in original.list()["files"]:
                if entry["inlined_in_prompt"]:
                    continue
                uri, offset = entry["uri"], 0
                while offset is not None:
                    result = await session.call_tool("read", {"path": uri, "offset": offset})
                    page = decode_text_result(result)
                    assert page == original.read(uri, offset)
                    offset = page["next_offset"]

    def local_agent(*args, task_mcp, **kwargs):
        with (tmp_path / "snapshot-native.stderr").open("w", encoding="utf-8") as stderr:
            asyncio.run(read_native(task_mcp, stderr))
        return {"status": "succeeded", "returncode": 0}

    monkeypatch.setattr(agents, "invoke", local_agent)
    assert main(["--home", str(state.root), "workflow", "run-input", "demo", prepared["path"],
                 "--mode", "task-mcp", "--input-digest", prepared["digest"]]) == 0
    run = json.loads(capsys.readouterr().out)
    assert not run["formal_execution_authorized"] and run["policy"]["requested_permissions"] == READ
    scope = run["task_mcp"]["scope"]
    scope_path = Path(scope["path"])
    document = json.loads(scope_path.read_bytes())
    assert document["input_digest"] == prepared["digest"] == scope["input_digest"]
    assert all("asset_path" in entry and "content_base64" not in entry for entry in document["files"].values())
    assert scope_path.stat().st_size < Path(inline["path"]).stat().st_size // 4
    native_audit = Path(run["task_mcp"]["native"]["receipt"]).read_bytes()
    coverage = task_mcp.verify_reads(document, native_audit)["attachments"]
    assert {uri for uri, row in coverage.items() if row["size"] == row["covered_bytes"]} == {
        entry["uri"] for entry in original.list()["files"] if not entry["inlined_in_prompt"]
    }
    assert task_mcp.verify_cleanup(native_audit, scope["sha256"])["state"] == "closed"

    detached = tmp_path / "detached"
    detached.mkdir()
    snapshot = Path(run["input_path"])
    cold_snapshot = detached / snapshot.name
    shutil.copytree(snapshot, cold_snapshot)
    cold_scope = detached / scope_path.name
    shutil.copyfile(scope_path, cold_scope)
    assert workflows.inspect_input(cold_snapshot)["digest"] == prepared["digest"]
    view = task_mcp.ResourceView.load(cold_scope, scope["sha256"])
    assert view.list() == original.list() and view.read(**cross_block) == expected
    mismatched_scope = cold_scope.with_name("0" * 32 + ".scope.json")
    shutil.copyfile(cold_scope, mismatched_scope)
    with pytest.raises(ValueError, match="original run"):
        task_mcp.ResourceView.load(mismatched_scope, scope["sha256"])

    changed = cold_snapshot / "assets" / document["files"][binary]["asset_path"]
    with changed.open("r+b") as stream:
        stream.seek(65_536)
        value = stream.read(1)[0]
        stream.seek(65_536)
        stream.write(bytes([value ^ 0xff]))
    with pytest.raises(ValueError, match="block changed"):
        view.read(**cross_block)
    with pytest.raises(ValueError, match="scope identity"):
        task_mcp.ResourceView.load(cold_scope, scope["sha256"])
    assert task_mcp.ResourceView.load(Path(inline["path"]), inline["sha256"]).read(**cross_block) == expected


@pytest.mark.parametrize("kind", ["symlink", "hardlink", "fifo"])
def test_modified_resource_links_and_special_files_are_rejected(scoped, tmp_path, kind):
    _, prepared, _ = scoped
    agent = next(item for item in prepared["composition"]["instances"] if item["path"] == prepared["request"]["instance"])
    ref = agent["ref"]
    file = Path(prepared["path"]) / "assets/agent-definitions/objects" / ref["digest"] / "instructions.md"
    outside = tmp_path / "outside"
    file.rename(outside)
    if kind == "symlink":
        file.symlink_to(outside)
    elif kind == "hardlink":
        os.link(outside, file)
    else:
        os.mkfifo(file)
    with pytest.raises((OSError, ValueError)):
        task_mcp.freeze(prepared, "b" * 32, tmp_path / "refused-scope.json")
    assert not (tmp_path / "refused-scope.json").exists()


def test_replaced_file_between_inventory_and_open_is_not_followed(scoped, tmp_path, monkeypatch):
    _, prepared, _ = scoped
    original = task_mcp._fixed_bytes
    called = False
    def replaced(root, name, expected):
        nonlocal called
        if not called:
            called = True
            target = root / name
            outside = tmp_path / "secret"
            outside.write_text("This must not become a tool response.")
            target.unlink()
            target.symlink_to(outside)
        return original(root, name, expected)
    monkeypatch.setattr(task_mcp, "_fixed_bytes", replaced)
    with pytest.raises(OSError):
        task_mcp.freeze(prepared, "b" * 32, tmp_path / "refused-scope.json")
    assert called and not (tmp_path / "refused-scope.json").exists()


def test_actual_official_sdk_stdio_roundtrip_and_missing_server(scoped, tmp_path):
    _, _, scope = scoped
    audit = tmp_path / "preflight.jsonl"
    result = asyncio.run(task_mcp.probe(task_mcp.launch(scope, audit), tmp_path / "probe.stderr"))
    assert result["initialized"] and result["tools"] == ["list", "read"]
    assert task_mcp.verify_native(audit, scope["sha256"])["ready"]
    events = [json.loads(line) for line in audit.read_text().splitlines()]
    start = next(event for event in events if event.get("event") == "started")
    assert not any("KEY" in key or "TOKEN" in key or key == "PYTHONPATH" for key in start["environment_keys"])
    assert any(event.get("event") == "closed" for event in events)
    with pytest.raises(ValueError, match="preflight failed"):
        asyncio.run(task_mcp.probe({"command": str(tmp_path / "missing"), "args": []}, tmp_path / "failed.stderr"))


def test_attachment_delivery_requires_continuous_actual_read_ranges(scoped, tmp_path):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    _, _, scope = scoped
    audit = tmp_path / 'resource-ranges.jsonl'
    document = json.loads(Path(scope['path']).read_bytes())
    attachments = [uri for uri in document['files'] if uri.endswith(('attachment.txt', 'leaf.bin'))]

    async def exercise(stderr):
        async with (
            stdio_client(StdioServerParameters(**task_mcp.launch(scope, audit)), errlog=stderr) as (reader, writer),
            ClientSession(reader, writer) as session,
        ):
            await session.initialize()
            await session.list_tools()
            for uri in attachments:
                # Overlapping responses do not fill the missing byte at 3.
                for offset, size in ((0, 3), (0, 3), (4, 65536)):
                    response = await session.call_tool('read', {'path': uri, 'offset': offset, 'max_bytes': size})
                    assert not response.is_error
            with pytest.raises(ValueError, match='not completely read'):
                task_mcp.verify_reads(document, audit.read_bytes())
            for uri in attachments:
                response = await session.call_tool('read', {'path': uri, 'offset': 3, 'max_bytes': 1})
                assert not response.is_error
        return task_mcp.verify_reads(document, audit.read_bytes())

    with (tmp_path / "resource-ranges.stderr").open("w", encoding="utf-8") as stderr:
        coverage = asyncio.run(exercise(stderr))['attachments']
    assert coverage.keys() == set(attachments)
    assert all(item['size'] == item['covered_bytes'] for item in coverage.values())


def test_successful_model_cannot_substitute_for_missing_native_mcp_connection(scoped, monkeypatch, capsys):
    state, prepared, _ = scoped
    async def preflight(*args):
        return {"initialized": True, "tools": ["list", "read"], "read_only_probe": "succeeded"}
    def model(*args, **kwargs):
        return {"status": "succeeded", "returncode": 0}
    monkeypatch.setattr(task_mcp, "probe", preflight)
    monkeypatch.setattr(agents, "invoke", model)
    assert main(["--home", str(state.root), "workflow", "run-input", "demo", prepared["path"], "--mode", "task-mcp"]) == 1
    run = json.loads(capsys.readouterr().out)
    assert run["status"] == "failed" and run["finished"] and "receipt is missing" in run["error"]
    assert run == agent_runs.runs(State(state.root), "demo")[0]


def test_task_mcp_reports_missing_dependency_or_platform_before_a_model_call(monkeypatch):
    if sys.platform == "linux":
        monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)
        expected = "optional dependency"
    else:
        expected = "requires Linux"
    with pytest.raises(ValueError, match=expected):
        task_mcp.check_available()


@pytest.mark.parametrize("backend", ["codex", "claude-code"])
@pytest.mark.parametrize("transport_failure", [True, False])
def test_native_transport_failure_cannot_be_hidden_by_a_valid_result_but_resource_rejection_can_recover(
        scoped, monkeypatch, capsys, backend, transport_failure):
    state, prepared, _ = scoped
    result = {"summary": "Review completed", "artifacts": {"response": "Evidence"}, "decision": "approve"}

    async def preflight(*args):
        return {"initialized": True, "tools": ["list", "read"], "read_only_probe": "succeeded"}

    def native(argv, cwd, output, *args, **kwargs):
        running = agent_runs.runs(state, "demo")[0]
        digest = running["task_mcp"]["scope"]["sha256"]
        audit = state.root / "runs" / (running["id"] + ".mcp-native.jsonl")
        audit.write_text(json.dumps({"scope_sha256": digest, "method": "tools/list", "success": True,
                                     "tools": ["list", "read"]}) + "\n", encoding="utf-8")
        # Shapes captured from the actual CLIs: both final results are valid.
        if backend == "codex":
            Path(argv[argv.index("--output-last-message") + 1]).write_text(json.dumps(result), encoding="utf-8")
            events = [{"type": "item.completed", "item": {"type": "mcp_tool_call", "server": "ergora_task",
                "tool": "read", "status": "failed", "result": None if transport_failure else {
                    "content": [{"type": "text", "text": "Error executing tool read"}]},
                "error": {"message": "Transport closed"} if transport_failure else None}}]
        else:
            events = [
                {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "call_1",
                    "name": "mcp__ergora_task__read", "input": {"path": "../forbidden"}}]}},
                {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "call_1",
                    "is_error": True, "content": "Connection closed" if transport_failure else "Error executing tool read"}]},
                 "tool_use_result": "Error: Connection closed" if transport_failure else {
                     "content": "Error: Error executing tool read", "_meta": {
                         "io.modelcontextprotocol/serverInfo": {"name": "ergora-task", "version": "1"}}}},
                {"type": "result", "is_error": False, "structured_output": result}]
        output.mkdir()
        (output / "stdout.txt").write_text("".join(json.dumps(event) + "\n" for event in events), encoding="utf-8")
        return {"status": "succeeded", "returncode": 0, "output": str(output)}

    monkeypatch.setattr(task_mcp, "probe", preflight)
    monkeypatch.setattr(processes, "run", native)
    code = main(["--home", str(state.root), "workflow", "run-input", "demo", prepared["path"],
                 "--mode", "task-mcp", "--backend", backend])
    run = json.loads(capsys.readouterr().out)
    assert code == (1 if transport_failure else 0)
    assert run["status"] == ("failed" if transport_failure else "succeeded") and run["finished"]
    if transport_failure:
        assert "transport" in run["error"].lower() and not (Path(run["output"]) / "result.json").exists()
    else:
        assert json.loads(Path(run["result"]).read_text()) == result
    assert run == agent_runs.runs(State(state.root), "demo")[0]


def test_broken_optional_sdk_import_is_a_finished_failure_before_model_call(scoped, monkeypatch, capsys):
    state, prepared, _ = scoped
    original = builtins.__import__

    def imported(name, *args, **kwargs):
        if name == "mcp.client.stdio":
            raise ModuleNotFoundError("Injected missing SDK submodule")
        return original(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", imported)
    monkeypatch.setattr(processes, "run", lambda *a, **k: pytest.fail("Broken SDK must not call the model"))
    assert main(["--home", str(state.root), "workflow", "run-input", "demo", prepared["path"],
                 "--mode", "task-mcp"]) == 1
    run = json.loads(capsys.readouterr().out)
    assert run["status"] == "failed" and run["finished"] and "working mcp 2.3.0" in run["error"]
    assert run == agent_runs.runs(State(state.root), "demo")[0]


@pytest.mark.parametrize("event", [
    {"type": "assistant", "message": {}},
    {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "mcp__ergora_task__read"}]}},
])
def test_malformed_native_stream_finishes_durably(scoped, monkeypatch, capsys, event):
    state, prepared, _ = scoped

    async def preflight(*args):
        return {"initialized": True, "tools": ["list", "read"]}

    def native(argv, cwd, output, *args, **kwargs):
        output.mkdir()
        result = {"type": "result", "is_error": False, "structured_output": {
            "summary": "claim", "artifacts": {"response": "claim"}, "decision": "approve"}}
        (output / "stdout.txt").write_text(json.dumps(event) + "\n" + json.dumps(result) + "\n", encoding="utf-8")
        return {"status": "succeeded", "returncode": 0, "output": str(output)}

    monkeypatch.setattr(task_mcp, "probe", preflight)
    monkeypatch.setattr(processes, "run", native)
    assert main(["--home", str(state.root), "workflow", "run-input", "demo", prepared["path"],
                 "--mode", "task-mcp", "--backend", "claude-code"]) == 1
    run = json.loads(capsys.readouterr().out)
    assert run["status"] == "failed" and run["finished"] and "Invalid structured" in run["error"]
    assert not (Path(run["output"]) / "result.json").exists()
    assert run == agent_runs.runs(State(state.root), "demo")[0]


@pytest.mark.parametrize("kind", ["symlink", "hardlink", "fifo"])
def test_replaced_scope_links_and_fifo_fail_without_blocking(scoped, tmp_path, kind):
    _, _, scope = scoped
    target = Path(scope["path"])
    original = tmp_path / "original-scope.json"
    target.rename(original)
    if kind == "symlink":
        target.symlink_to(original)
    elif kind == "hardlink":
        os.link(original, target)
    else:
        os.mkfifo(target)
    # A process deadline also catches the old blocking FIFO open. The native
    # service uses this same installed module under isolated Python execution.
    program = ("from pathlib import Path;import sys;from ergora.agents.mcp import ResourceView\n"
               "try: ResourceView.load(Path(sys.argv[1]),sys.argv[2])\n"
               "except (OSError,ValueError): print('refused')\n"
               "else: print('accepted')\n")
    result = subprocess.run([sys.executable, "-I", "-c", program, str(target), scope["sha256"]],
                            capture_output=True, text=True, timeout=5)
    assert result.returncode == 0 and result.stdout.strip() == "refused", result.stderr


def test_interrupt_during_preflight_is_a_durable_cancelled_run(scoped, monkeypatch, capsys):
    state, prepared, _ = scoped

    async def interrupted(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr(task_mcp, "probe", interrupted)
    monkeypatch.setattr(processes, "run", lambda *a, **k: pytest.fail("Interrupted preflight must not call the model"))
    assert main(["--home", str(state.root), "workflow", "run-input", "demo", prepared["path"],
                 "--mode", "task-mcp"]) == 1
    run = json.loads(capsys.readouterr().out)
    assert run["status"] == "cancelled" and run["finished"]
    assert run == agent_runs.runs(State(state.root), "demo")[0]


@pytest.mark.parametrize("backend", ["codex", "claude-code"])
@pytest.mark.parametrize("mode", ["text-only", "task-mcp"])
def test_capability_check_has_complete_ceilings_and_resources_without_starting_a_run(scoped, monkeypatch, capsys, backend, mode):
    state, prepared, _ = scoped
    revision = state.project("demo")["revision"]

    def not_called(*args, **kwargs):
        pytest.fail("Admission must not freeze scope, probe servers or invoke a model")

    monkeypatch.setattr(task_mcp, "freeze", not_called)
    monkeypatch.setattr(task_mcp, "probe", not_called)
    monkeypatch.setattr(agents, "invoke", not_called)
    assert main(["--home", str(state.root), "workflow", "check-input", "demo", prepared["path"],
                 "--mode", mode, "--backend", backend, "--model", "selected-model", "--backend-reason", "Review diversity"]) == 0
    admission = json.loads(capsys.readouterr().out)
    policy = admission["policy"]
    assert admission["kind"] == "composition-admission" and admission["formal_execution_authorized"] is False
    assert admission["binding"] == {"tool": backend, "model": "selected-model"} and admission["backend_reason"] == "Review diversity"
    assert policy["requested_permissions"] == READ
    assert [item["path"] for item in policy["permission_ceilings"]] == ["supplied-grant", "root", "root/inner", "root/inner/review"]
    assert all(item["permissions"] == READ for item in policy["permission_ceilings"])
    capabilities = policy["capabilities"]
    assert capabilities["fixed_resource_read"]["status"] == ("enforced" if mode == "task-mcp" else "unsupported")
    assert capabilities["task_mcp"]["tools"] == (["list", "read"] if mode == "task-mcp" else [])
    assert all(capabilities[name]["status"] == "unsupported" for name in (
        "workspace_read", "write", "shell", "tool_network_origins", "external_mcp", "host_isolation"))
    if backend == "claude-code" and mode == "task-mcp":
        assert "OAuth/keychain are not read" in policy["authentication"]
    assert capabilities["backend_sandbox"]["status"] == ("advisory" if backend == "codex" else "unsupported")
    assert {source["instance"] for resource in admission["context"]["resources"] for source in resource["sources"]} == {
        "root", "root/inner", "root/inner/review"}
    assert all("text" not in resource for resource in admission["context"]["resources"])
    assert agent_runs.runs(state, "demo") == [] and not (state.root / "runs").exists()
    assert state.project("demo")["revision"] == revision


def test_list_marks_inlined_prompt_resources_vs_skill_attachments_matching_verify_reads(scoped, tmp_path):
    _, _, scope = scoped
    scope_doc = json.loads(Path(scope["path"]).read_text(encoding="utf-8"))
    view = task_mcp.ResourceView.load(Path(scope["path"]), scope["sha256"])
    listed = view.list()["files"]
    assert listed
    inlined = {item["uri"] for item in listed if item["inlined_in_prompt"] is True}
    attachments = {item["uri"] for item in listed if item["inlined_in_prompt"] is False}
    assert inlined and attachments
    assert inlined.isdisjoint(attachments)

    def _audit_for(document: dict, uris: set[str]) -> bytes:
        lines = [
            json.dumps({
                "method": "tools/call",
                "success": True,
                "tool": "read",
                "read": {
                    "uri": uri,
                    "sha256": document["files"][uri]["sha256"],
                    "size": document["files"][uri]["size"],
                    "offset": 0,
                    "bytes": document["files"][uri]["size"],
                },
            })
            for uri in sorted(uris)
        ]
        return ("\n".join(lines) + "\n").encode("utf-8")

    # Reading only inlined_in_prompt=False URIs satisfies verify_reads() 1:1 without rereading inlined prompt text.
    verified = task_mcp.verify_reads(scope_doc, _audit_for(scope_doc, attachments))
    assert set(verified["attachments"]) == attachments
    assert {
        "definitions/workflow/outer/1.0.0/skills/outer-skill/attachment.txt",
        "definitions/workflow/inner/1.0.0/skills/inner-skill/attachment.txt",
        "definitions/agent/architecture-reviewer/1.0.0/skills/architecture-evidence/references/leaf.bin",
    } == attachments

    # Nested references/SKILL.md inside a Skill directory is NOT inlined in prompt.txt (unlike top-level SKILL.md).
    nested_scope = deepcopy(scope_doc)
    nested_uri = "definitions/agent/architecture-reviewer/1.0.0/skills/architecture-evidence/references/SKILL.md"
    nested_bytes = b"# Nested reference named SKILL.md\n"
    nested_scope["files"][nested_uri] = {
        "size": len(nested_bytes),
        "sha256": hashlib.sha256(nested_bytes).hexdigest(),
        "content_base64": base64.b64encode(nested_bytes).decode("ascii"),
        "sources": deepcopy(
            nested_scope["files"][
                "definitions/agent/architecture-reviewer/1.0.0/skills/architecture-evidence/references/leaf.bin"
            ]["sources"]
        ),
    }
    nested_raw = json.dumps(nested_scope, sort_keys=True).encode("utf-8")
    nested_path = tmp_path / "nested-skill-scope.json"
    nested_path.write_bytes(nested_raw)
    nested_view = task_mcp.ResourceView.load(nested_path, hashlib.sha256(nested_raw).hexdigest())
    nested_by_uri = {item["uri"]: item["inlined_in_prompt"] for item in nested_view.list()["files"]}
    assert nested_by_uri["definitions/agent/architecture-reviewer/1.0.0/skills/architecture-evidence/SKILL.md"] is True
    assert nested_by_uri[nested_uri] is False
    with pytest.raises(ValueError, match="references/SKILL.md"):
        task_mcp.verify_reads(nested_scope, _audit_for(nested_scope, attachments))
    nested_verified = task_mcp.verify_reads(nested_scope, _audit_for(nested_scope, attachments | {nested_uri}))
    assert set(nested_verified["attachments"]) == attachments | {nested_uri}

    # MCP server tool metadata also surfaces inlined_in_prompt guidance to models.
    tools = asyncio.run(task_mcp._build_server(view).list_tools())
    descriptions = {tool.name: tool.description or "" for tool in tools}
    assert "inlined_in_prompt=true" in descriptions["list"]
    assert "inlined_in_prompt=false" in descriptions["read"]


def test_check_input_cli_and_http_distinguish_omitted_vs_explicit_codex_config(scoped, tmp_path, monkeypatch, capsys):
    from fastapi.testclient import TestClient

    from ergora.interfaces.web import create_app

    state, prepared, _ = scoped
    ambient = tmp_path / "ambient-codex"
    ambient.mkdir()
    (ambient / "config.toml").write_text('model_provider = "ambient_custom"\n', encoding="utf-8")
    monkeypatch.setenv("CODEX_HOME", str(ambient))

    explicit = tmp_path / "explicit-codex.toml"
    explicit.write_text(
        'model_provider = "explicit_gw"\n'
        '[model_providers.explicit_gw]\n'
        'base_url = "https://gw.example.test/v1"\n'
        'wire_api = "responses"\n'
        'supports_websockets = false\n'
        'env_key = "EXPLICIT_GW_KEY"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("EXPLICIT_GW_KEY", "secret-val-do-not-print")

    assert main(["--home", str(state.root), "workflow", "check-input", "demo", prepared["path"],
                 "--mode", "text-only", "--backend", "codex"]) == 0
    without_cfg_raw = capsys.readouterr().out
    without_cfg = json.loads(without_cfg_raw)

    assert main(["--home", str(state.root), "workflow", "check-input", "demo", prepared["path"],
                 "--mode", "text-only", "--backend", "codex", "--codex-config", str(explicit)]) == 0
    with_cfg_raw = capsys.readouterr().out
    with_cfg = json.loads(with_cfg_raw)

    assert without_cfg_raw != with_cfg_raw
    assert without_cfg["inference_routing"]["source"] == "default-ignore-user-config"
    assert without_cfg["inference_routing"]["ambient_model_provider"] == "ambient_custom"
    assert with_cfg["inference_routing"]["source"] == "explicit-codex-config"
    assert with_cfg["inference_routing"]["model_provider"] == "explicit_gw"
    assert with_cfg["inference_routing"]["supports_websockets"] is False
    assert with_cfg["inference_routing"]["env_key_configured"] is True
    assert "secret-val-do-not-print" not in with_cfg_raw

    # Web HTTP /composition-inputs/check exposes the exact same inference_routing diagnostics without mutating state.
    revision = state.project("demo")["revision"]
    with TestClient(
        create_app(state.root),
        base_url="http://127.0.0.1:8977",
        headers={"Origin": "http://127.0.0.1:8977", "X-Ergora-Request": "1"},
    ) as client:
        http_without = client.post(
            "/api/projects/demo/composition-inputs/check",
            json={"directory": prepared["path"], "input_digest": prepared["digest"], "backend": "codex"},
        )
        assert http_without.status_code == 200, http_without.text
        assert http_without.json()["inference_routing"] == without_cfg["inference_routing"]

        http_with = client.post(
            "/api/projects/demo/composition-inputs/check",
            json={
                "directory": prepared["path"],
                "input_digest": prepared["digest"],
                "backend": "codex",
                "codex_config": str(explicit),
            },
        )
        assert http_with.status_code == 200, http_with.text
        assert http_with.json()["inference_routing"] == with_cfg["inference_routing"]
        assert "secret-val-do-not-print" not in http_with.text
    assert state.project("demo")["revision"] == revision


def _synthetic_read_scope() -> tuple[dict, str, str, int]:
    uri = "definitions/agent/demo/1.0.0/skills/demo-skill/references/note.txt"
    payload = b"Attachment payload.\n"
    digest = hashlib.sha256(payload).hexdigest()
    scope = {
        "files": {
            uri: {
                "sha256": digest,
                "size": len(payload),
                "sources": [{"uri": "definitions/agent/demo/1.0.0/skills/demo-skill"}],
            },
        },
    }
    return scope, uri, digest, len(payload)


def _valid_native_events(scope_sha: str, *, note: str = "ok") -> list[dict]:
    return [
        {"scope_sha256": scope_sha, "method": "initialize", "success": True, "note": note},
        {
            "scope_sha256": scope_sha,
            "method": "tools/list",
            "success": True,
            "tools": ["list", "read"],
            "protocol_version": "2025-03-26",
            "note": note,
        },
    ]


def _valid_cleanup_events(scope_sha: str, *, note: str = "ok") -> list[dict]:
    identity = {
        "pid": 999_999_999,
        "start_ticks": "0",
        "boot_id": "00000000-0000-0000-0000-000000000000",
    }
    return [
        {
            "event": "started",
            "scope_sha256": scope_sha,
            "pid": identity["pid"],
            "identity": identity,
            "note": note,
        },
        {"event": "closed", "scope_sha256": scope_sha, "pid": identity["pid"], "note": note},
    ]


def _valid_read_events(uri: str, digest: str, size: int, *, note: str = "ok") -> list[dict]:
    return [
        {
            "method": "tools/call",
            "success": True,
            "tool": "read",
            "note": note,
            "read": {"uri": uri, "sha256": digest, "size": size, "offset": 0, "bytes": size},
        },
    ]


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_w8_d19_mcp_audit_verifiers_accept_unescaped_unicode_separators_in_strings(tmp_path: Path, newline: str):
    scope_sha = "a" * 64
    unicode_note = "line\u2028paragraph\u2029nel\u0085escaped\x0b\x0cend"

    native_raw = (
        newline.join(json.dumps(event, ensure_ascii=False) for event in _valid_native_events(scope_sha, note=unicode_note))
        + newline
    ).encode("utf-8")
    assert b"\xe2\x80\xa8" in native_raw and b"\xe2\x80\xa9" in native_raw and b"\xc2\x85" in native_raw
    audit_path = tmp_path / "native-unicode.jsonl"
    audit_path.write_bytes(native_raw)
    native = task_mcp.verify_native(audit_path, scope_sha)
    assert native["ready"] is True
    assert native["handshake_observed"] is True
    assert native["protocol_version"] == "2025-03-26"
    assert native["tools"] == ["list", "read"]
    assert native["receipt"] == str(audit_path)
    assert native["receipt_sha256"] == hashlib.sha256(native_raw).hexdigest()

    cleanup_raw = (
        newline.join(json.dumps(event, ensure_ascii=False) for event in _valid_cleanup_events(scope_sha, note=unicode_note))
        + newline
    ).encode("utf-8")
    cleanup = task_mcp.verify_cleanup(cleanup_raw, scope_sha)
    assert cleanup["state"] == "closed"
    assert cleanup["audit_sha256"] == hashlib.sha256(cleanup_raw).hexdigest()

    scope_doc, uri, digest, size = _synthetic_read_scope()
    reads_raw = (
        newline.join(
            json.dumps(event, ensure_ascii=False) for event in _valid_read_events(uri, digest, size, note=unicode_note)
        )
        + newline
    ).encode("utf-8")
    reads = task_mcp.verify_reads(scope_doc, reads_raw)
    assert reads["attachments"][uri] == {"sha256": digest, "size": size, "covered_bytes": size}


@pytest.mark.parametrize("separator", ["\r", "\x0b", "\x0c", "\u0085", "\u2028", "\u2029"])
def test_w8_d19_mcp_audit_verifiers_reject_non_lf_record_separators(tmp_path: Path, separator: str):
    scope_sha = "b" * 64
    scope_doc, uri, digest, size = _synthetic_read_scope()

    native_raw = (
        separator.join(json.dumps(event, ensure_ascii=False) for event in _valid_native_events(scope_sha)) + "\n"
    ).encode("utf-8")
    audit_path = tmp_path / "bad-sep-native.jsonl"
    audit_path.write_bytes(native_raw)
    with pytest.raises(ValueError):
        task_mcp.verify_native(audit_path, scope_sha)

    cleanup_raw = (
        separator.join(json.dumps(event, ensure_ascii=False) for event in _valid_cleanup_events(scope_sha)) + "\n"
    ).encode("utf-8")
    with pytest.raises(ValueError):
        task_mcp.verify_cleanup(cleanup_raw, scope_sha)

    read_pair = [
        {"method": "initialize", "success": True},
        *_valid_read_events(uri, digest, size),
    ]
    reads_raw = (separator.join(json.dumps(event, ensure_ascii=False) for event in read_pair) + "\n").encode("utf-8")
    with pytest.raises(ValueError):
        task_mcp.verify_reads(scope_doc, reads_raw)


def test_w8_d18_verify_native_reads_once_without_toctou_and_rejects_fs_hazards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    import ergora.storage.assets as storage_assets

    scope_sha = "c" * 64
    original_raw = (
        "\n".join(json.dumps(event) for event in _valid_native_events(scope_sha)) + "\n"
    ).encode("utf-8")
    audit_path = tmp_path / "native.jsonl"
    audit_path.write_bytes(original_raw)

    # Single-read TOCTOU check: mutate the file immediately after the single read and forbid Path.read_bytes/read_text.
    real_reader = storage_assets.read_regular_bytes
    read_calls = 0

    def spy_reader(path: Path, **kwargs):
        nonlocal read_calls
        read_calls += 1
        data = real_reader(path, **kwargs)
        audit_path.write_bytes(b'{"tampered": true}\n')
        return data

    monkeypatch.setattr(storage_assets, "read_regular_bytes", spy_reader)
    monkeypatch.setattr(Path, "read_bytes", lambda self: pytest.fail("verify_native must not call Path.read_bytes"))
    monkeypatch.setattr(Path, "read_text", lambda self, *a, **k: pytest.fail("verify_native must not call Path.read_text"))

    receipt = task_mcp.verify_native(audit_path, scope_sha)
    assert read_calls == 1
    assert receipt["receipt_sha256"] == hashlib.sha256(original_raw).hexdigest()
    assert receipt["receipt_sha256"] != hashlib.sha256(b'{"tampered": true}\n').hexdigest()

    monkeypatch.undo()

    # Missing file preserves the expected missing-receipt error.
    with pytest.raises(ValueError, match="receipt is missing"):
        task_mcp.verify_native(tmp_path / "missing.jsonl", scope_sha)

    # Directory is rejected with ValueError.
    directory = tmp_path / "audit-dir"
    directory.mkdir()
    with pytest.raises(ValueError):
        task_mcp.verify_native(directory, scope_sha)

    # Oversized (> 1_000_000 bytes) audit is rejected across verify_native, verify_cleanup, and verify_reads.
    oversized_bytes = b'{"scope_sha256":"' + scope_sha.encode("ascii") + b'","pad":"' + (b"x" * 1_000_001) + b'"}\n'
    oversized_path = tmp_path / "oversized.jsonl"
    oversized_path.write_bytes(oversized_bytes)
    with pytest.raises(ValueError):
        task_mcp.verify_native(oversized_path, scope_sha)
    with pytest.raises(ValueError):
        task_mcp.verify_cleanup(oversized_bytes, scope_sha)
    scope_doc, _, _, _ = _synthetic_read_scope()
    with pytest.raises(ValueError):
        task_mcp.verify_reads(scope_doc, oversized_bytes)

    if os.name == "posix":
        # Symlink to valid audit file is refused without following.
        real_target = tmp_path / "real-audit.jsonl"
        real_target.write_bytes(original_raw)
        link_path = tmp_path / "symlink-audit.jsonl"
        link_path.symlink_to(real_target)
        with pytest.raises(ValueError):
            task_mcp.verify_native(link_path, scope_sha)

        # Dangling symlink is refused without following.
        dangling = tmp_path / "dangling-audit.jsonl"
        dangling.symlink_to(tmp_path / "nonexistent-target.jsonl")
        with pytest.raises(ValueError):
            task_mcp.verify_native(dangling, scope_sha)

        # FIFO is refused immediately without blocking.
        fifo_path = tmp_path / "fifo-audit.jsonl"
        os.mkfifo(fifo_path)
        with pytest.raises(ValueError):
            task_mcp.verify_native(fifo_path, scope_sha)

        # Unix domain socket (ENXIO on Linux open) translates to ValueError, matching pre-patch is_file().
        import socket
        import tempfile

        with tempfile.TemporaryDirectory(prefix="erg-mcp-sock-") as sock_dir:
            sock_path = Path(sock_dir) / "audit.sock"
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                sock.bind(str(sock_path))
                with pytest.raises(ValueError, match="receipt is missing or oversized"):
                    task_mcp.verify_native(sock_path, scope_sha)
            finally:
                sock.close()

    # Non-ENXIO OSError (e.g. EACCES) still propagates as OSError rather than being masked as missing.
    import errno

    def deny_read(path: Path, **kwargs):
        raise PermissionError(errno.EACCES, "Permission denied", str(path))

    monkeypatch.setattr(storage_assets, "read_regular_bytes", deny_read)
    with pytest.raises(PermissionError):
        task_mcp.verify_native(audit_path, scope_sha)


@pytest.mark.parametrize(
    "case,inject",
    [
        ("duplicate-key", lambda base: base[:-1] + ',"extra":1,"extra":2}\n'),
        ("nan", lambda base: base[:-1] + ',"metric":NaN}\n'),
        ("infinity", lambda base: base[:-1] + ',"metric":Infinity}\n'),
        ("neg-infinity", lambda base: base[:-1] + ',"metric":-Infinity}\n'),
        ("depth-bound-70", lambda base: base[:-1] + ',"nested":' + '{"a":' * 70 + "1" + "}" * 70 + "}\n"),
        ("recursion-depth-2000", lambda base: base[:-1] + ',"nested":' + '{"a":' * 2000 + "1" + "}" * 2000 + "}\n"),
    ],
)
def test_w8_d18_mcp_audit_verifiers_reject_strict_json_violations_on_otherwise_valid_audits(
    tmp_path: Path, case: str, inject,
):
    scope_sha = "d" * 64
    scope_doc, uri, digest, size = _synthetic_read_scope()

    native_lines = [json.dumps(event) for event in _valid_native_events(scope_sha)]
    bad_native_bytes = (native_lines[0] + "\n" + inject(native_lines[1])).encode("utf-8")
    audit_path = tmp_path / f"strict-native-{case}.jsonl"
    audit_path.write_bytes(bad_native_bytes)
    with pytest.raises(ValueError):
        task_mcp.verify_native(audit_path, scope_sha)

    cleanup_lines = [json.dumps(event) for event in _valid_cleanup_events(scope_sha)]
    bad_cleanup_bytes = (cleanup_lines[0] + "\n" + inject(cleanup_lines[1])).encode("utf-8")
    with pytest.raises(ValueError):
        task_mcp.verify_cleanup(bad_cleanup_bytes, scope_sha)

    read_line = json.dumps(_valid_read_events(uri, digest, size)[0])
    bad_read_bytes = inject(read_line).encode("utf-8")
    with pytest.raises(ValueError):
        task_mcp.verify_reads(scope_doc, bad_read_bytes)


@pytest.mark.parametrize(
    "case,mutate,expected_match",
    [
        ("blank-line", lambda raw: raw + b"\n", None),
        ("whitespace-only-line", lambda raw: raw + b"   \n", None),
        ("utf8-bom", lambda raw: b"\xef\xbb\xbf" + raw, None),
        ("bare-cr-at-eof", lambda raw: raw.removesuffix(b"\n") + b"\r", "non-LF record separator"),
        ("trailing-bare-cr-line", lambda raw: raw + b"\r", "non-LF record separator"),
        ("bare-cr-inside-json", lambda raw: raw.replace(b":", b":\r", 1), "non-LF record separator"),
        ("double-cr-before-lf", lambda raw: raw.removesuffix(b"\n") + b"\r\r\n", "non-LF record separator"),
        ("non-dict-list", lambda raw: b"[1, 2, 3]\n" + raw, "JSON objects"),
        ("non-dict-null", lambda raw: b"null\n" + raw, "JSON objects"),
        ("non-dict-string", lambda raw: b'"just-a-string"\n' + raw, "JSON objects"),
        ("invalid-utf8", lambda raw: raw + b"\xff\xfe\n", "valid UTF-8"),
    ],
)
def test_w8_d18_mcp_audit_verifiers_fail_closed_on_malformed_records(
    tmp_path: Path, case: str, mutate, expected_match: str | None,
):
    scope_sha = "d" * 64
    scope_doc, uri, digest, size = _synthetic_read_scope()

    valid_native = ("\n".join(json.dumps(event) for event in _valid_native_events(scope_sha)) + "\n").encode("utf-8")
    valid_cleanup = ("\n".join(json.dumps(event) for event in _valid_cleanup_events(scope_sha)) + "\n").encode("utf-8")
    valid_reads = ("\n".join(json.dumps(event) for event in _valid_read_events(uri, digest, size)) + "\n").encode(
        "utf-8",
    )

    baseline_path = tmp_path / f"valid-{case}.jsonl"
    baseline_path.write_bytes(valid_native)
    assert task_mcp.verify_native(baseline_path, scope_sha)["ready"] is True
    assert task_mcp.verify_cleanup(valid_cleanup, scope_sha)["state"] == "closed"
    assert uri in task_mcp.verify_reads(scope_doc, valid_reads)["attachments"]

    audit_path = tmp_path / f"bad-{case}.jsonl"
    audit_path.write_bytes(mutate(valid_native))
    with pytest.raises(ValueError, match=expected_match):
        task_mcp.verify_native(audit_path, scope_sha)
    with pytest.raises(ValueError, match=expected_match):
        task_mcp.verify_cleanup(mutate(valid_cleanup), scope_sha)
    with pytest.raises(ValueError, match=expected_match):
        task_mcp.verify_reads(scope_doc, mutate(valid_reads))


def test_w8_d18_mcp_audit_verifiers_reject_malformed_field_types(tmp_path: Path):
    scope_sha = "e" * 64
    one_byte_uri = "definitions/agent/demo/1.0.0/skills/demo-skill/references/one.txt"
    one_byte_digest = hashlib.sha256(b"x").hexdigest()
    scope_doc = {
        "files": {
            one_byte_uri: {
                "sha256": one_byte_digest,
                "size": 1,
                "sources": [{"uri": "definitions/agent/demo/1.0.0/skills/demo-skill"}],
            },
        },
    }

    # String "false" must not be treated as truthy success in verify_native.
    bad_native = tmp_path / "truthy-str.jsonl"
    bad_native.write_text(
        json.dumps({"scope_sha256": scope_sha, "method": "tools/list", "success": "false", "tools": ["list", "read"]})
        + "\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="tools/list did not succeed"):
        task_mcp.verify_native(bad_native, scope_sha)

    # Missing pid / non-dict identity must fail closed with ValueError (never KeyError/TypeError).
    for bad_cleanup in (
        [{"event": "started", "scope_sha256": scope_sha}, {"event": "closed", "scope_sha256": scope_sha}],
        [
            {"event": "started", "scope_sha256": scope_sha, "pid": True, "identity": {"pid": True}},
            {"event": "closed", "scope_sha256": scope_sha, "pid": True},
        ],
        [
            {"event": "started", "scope_sha256": scope_sha, "pid": 42, "identity": "not-a-dict"},
            {"event": "closed", "scope_sha256": scope_sha, "pid": 42},
        ],
    ):
        raw = ("\n".join(json.dumps(event) for event in bad_cleanup) + "\n").encode("utf-8")
        with pytest.raises(ValueError):
            task_mcp.verify_cleanup(raw, scope_sha)

    # Non-dict read payload, bool size (True == 1), or truthy string success must fail closed with ValueError.
    for bad_read in (
        {"method": "tools/call", "success": True, "tool": "read", "read": "not-a-dict"},
        {
            "method": "tools/call",
            "success": True,
            "tool": "read",
            "read": {"uri": one_byte_uri, "sha256": one_byte_digest, "size": True, "offset": 0, "bytes": 1},
        },
        {
            "method": "tools/call",
            "success": "false",
            "tool": "read",
            "read": {"uri": one_byte_uri, "sha256": one_byte_digest, "size": 1, "offset": 0, "bytes": 1},
        },
    ):
        raw = (json.dumps(bad_read) + "\n").encode("utf-8")
        with pytest.raises(ValueError):
            task_mcp.verify_reads(scope_doc, raw)


def test_w8_d18_verify_cleanup_rejects_forged_pid_and_identity_before_liveness_check(monkeypatch: pytest.MonkeyPatch):
    scope_sha = "f" * 64
    live_pid = os.getpid()
    live_identity = (
        processes.identity(live_pid)
        if sys.platform == "linux"
        else {"pid": live_pid, "start_ticks": "42", "boot_id": "00000000-0000-0000-0000-000000000000"}
    )
    boot_id = live_identity["boot_id"]

    def _encode(started_pid, identity, closed_pid) -> bytes:
        events = [
            {"event": "started", "scope_sha256": scope_sha, "pid": started_pid, "identity": identity},
            {"event": "closed", "scope_sha256": scope_sha, "pid": closed_pid},
        ]
        return ("\n".join(json.dumps(event) for event in events) + "\n").encode("utf-8")

    # Baseline on Linux proves the unmutated live identity really triggers the live-process refusal.
    if sys.platform == "linux":
        with pytest.raises(ValueError, match="still alive"):
            task_mcp.verify_cleanup(_encode(live_pid, live_identity, live_pid), scope_sha)

    forged_cases = [
        # Float pid variants on a live process must not bypass liveness check via int/float equality.
        ("float-identity-pid", live_pid, {**live_identity, "pid": float(live_pid)}, live_pid),
        ("float-closed-pid", live_pid, live_identity, float(live_pid)),
        ("float-started-pid", float(live_pid), live_identity, live_pid),
        ("float-all-pids", float(live_pid), {**live_identity, "pid": float(live_pid)}, float(live_pid)),
        # Bool pid variants for pid=1 (True == 1 in Python) must be rejected strictly.
        ("bool-identity-pid", 1, {"pid": True, "start_ticks": "0", "boot_id": boot_id}, 1),
        ("bool-closed-pid", 1, {"pid": 1, "start_ticks": "0", "boot_id": boot_id}, True),
        ("bool-started-pid", True, {"pid": 1, "start_ticks": "0", "boot_id": boot_id}, 1),
        # Non-positive pids must fail closed rather than falling through processes.identity() ValueError.
        ("zero-pid", 0, {"pid": 0, "start_ticks": "0", "boot_id": boot_id}, 0),
        ("negative-pid", -1, {"pid": -1, "start_ticks": "0", "boot_id": boot_id}, -1),
        # Truncated or malformed identities for a live PID must fail closed before liveness comparison.
        ("missing-start-ticks", live_pid, {"pid": live_pid, "boot_id": boot_id}, live_pid),
        ("missing-boot-id", live_pid, {"pid": live_pid, "start_ticks": live_identity["start_ticks"]}, live_pid),
        ("pid-only-identity", live_pid, {"pid": live_pid}, live_pid),
        ("non-numeric-start-ticks", live_pid, {**live_identity, "start_ticks": "abc"}, live_pid),
        ("empty-start-ticks", live_pid, {**live_identity, "start_ticks": ""}, live_pid),
        ("int-start-ticks", live_pid, {**live_identity, "start_ticks": int(live_identity["start_ticks"])}, live_pid),
        ("non-ascii-start-ticks", live_pid, {**live_identity, "start_ticks": "١٢٣"}, live_pid),
        ("leading-zero-start-ticks", live_pid, {**live_identity, "start_ticks": "0" + live_identity["start_ticks"]}, live_pid),
        ("empty-boot-id", live_pid, {**live_identity, "boot_id": ""}, live_pid),
        ("non-uuid-boot-id", live_pid, {**live_identity, "boot_id": "not-a-uuid"}, live_pid),
        ("uppercase-boot-id", live_pid, {**live_identity, "boot_id": "00000000-0000-0000-0000-00000000000A"}, live_pid),
        ("extra-identity-key", live_pid, {**live_identity, "extra": 1}, live_pid),
    ]

    # Prove every forged payload fails BEFORE processes.identity() is even probed.
    monkeypatch.setattr(
        processes,
        "identity",
        lambda pid: pytest.fail(f"verify_cleanup must reject forged pid/identity before probing /proc for {pid!r}"),
    )
    for case, started_pid, identity, closed_pid in forged_cases:
        with pytest.raises(ValueError) as exc_info:
            task_mcp.verify_cleanup(_encode(started_pid, identity, closed_pid), scope_sha)
        assert "still alive" not in str(exc_info.value), f"{case} unexpectedly reached liveness check"


@pytest.fixture
def snapshot_scope(scoped, tmp_path: Path):
    _, prepared, _ = scoped
    run_id = "a" * 32
    runs = tmp_path / "sym_case" / "runs"
    runs.mkdir(parents=True)
    snapshot = runs / f"{run_id}.input"
    shutil.copytree(prepared["path"], snapshot)
    prepared = {**prepared, "path": str(snapshot)}
    path = runs / f"{run_id}.scope.json"
    scope = task_mcp.freeze(prepared, run_id, path, reference_input=True)
    return prepared, run_id, path, scope["sha256"]


@pytest.mark.parametrize("operation", ["load", "read", "freeze"])
def test_snapshot_rejects_symlink_above_runs(scoped, snapshot_scope, operation: str):
    import errno

    prepared, run_id, path, digest = snapshot_scope
    view = task_mcp.ResourceView.load(path, digest)
    if operation == "load":
        # An inline scope has no asset reads that could mask an unsafe scope-file open.
        _, _, inline = scoped
        path.write_bytes(Path(inline["path"]).read_bytes())
        digest = inline["sha256"]
    elif operation == "freeze":
        path.unlink()

    case = path.parent.parent
    original = case.with_name("original_case")
    case.rename(original)
    case.symlink_to(original, target_is_directory=True)
    with pytest.raises(OSError) as exc_info:
        if operation == "load":
            task_mcp.ResourceView.load(path, digest)
        elif operation == "read":
            view.read(next(iter(view.contents)))
        else:
            task_mcp.freeze(prepared, run_id, path, reference_input=True)
    assert exc_info.value.errno in {errno.ELOOP, errno.ENOTDIR}


def test_snapshot_accepts_traverse_only_ancestor_above_runs(snapshot_scope):
    prepared, run_id, path, digest = snapshot_scope
    original = task_mcp.ResourceView.load(path, digest)
    uri = next(name for name in original.contents if name.endswith("/leaf.bin"))
    expected = original.read(uri)
    ancestor = path.parent.parent
    ancestor.chmod(0o111)
    try:
        view = task_mcp.ResourceView.load(path, digest)
        assert view.read(uri) == expected
        path.unlink()
        frozen = task_mcp.freeze(prepared, run_id, path, reference_input=True)
        assert frozen["sha256"] == digest
    finally:
        ancestor.chmod(0o700)


@pytest.mark.skipif(sys.platform != "linux", reason="Requires Linux snapshot reads")
def test_snapshot_rejects_non_directory_ancestor(tmp_path: Path):
    ancestor = tmp_path / "not-a-directory"
    ancestor.touch()
    with pytest.raises(NotADirectoryError) as exc_info:
        task_mcp.ResourceView.load(ancestor / "runs" / "scope.json", "0" * 64)
    assert exc_info.value.filename == ancestor.name


@pytest.mark.parametrize("reference_input", [False, True])
def test_freeze_rejects_symlinked_assets(snapshot_scope, reference_input: bool):
    prepared, run_id, path, _ = snapshot_scope
    path.unlink()
    assets = Path(prepared["path"]) / "assets"
    original = assets.rename(assets.with_name("original-assets"))
    assets.symlink_to(original, target_is_directory=True)
    if reference_input:
        leaf = {"path": prepared["request"]["instance"], "resources": []}
        prepared = {**prepared, "composition": {"instances": [leaf]}}
        with pytest.raises(NotADirectoryError) as exc_info:
            task_mcp.freeze(prepared, run_id, path, reference_input=True)
        assert exc_info.value.filename == assets.name
    else:
        with pytest.raises(ValueError, match="real directory without symlinks"):
            task_mcp.freeze(prepared, run_id, path)
    assert not path.exists()


@pytest.mark.skipif(sys.platform != "linux", reason="Requires Linux pinned audit reads")
def test_verify_native_rejects_symlinked_receipt_parent(tmp_path: Path):
    scope_sha = "c" * 64
    real_parent = tmp_path / "receipts"
    real_parent.mkdir()
    receipt = real_parent / "native.jsonl"
    receipt.write_text("".join(json.dumps(event) + "\n" for event in _valid_native_events(scope_sha)), encoding="utf-8")
    assert task_mcp.verify_native(receipt, scope_sha)["ready"]
    link = tmp_path / "linked-receipts"
    link.symlink_to(real_parent, target_is_directory=True)
    with pytest.raises(ValueError, match="Refusing symlink or non-directory ancestor"):
        task_mcp.verify_native(link / receipt.name, scope_sha)


def test_snapshot_scope_rejects_parent_traversal(snapshot_scope):
    _, _, path, digest = snapshot_scope
    with pytest.raises(ValueError, match="without traversal segments"):
        task_mcp.ResourceView.load(path.parent / ".." / "runs" / path.name, digest)


@pytest.mark.skipif(sys.platform != "linux", reason="Requires Linux snapshot reads")
def test_snapshot_scope_rejects_drive_relative_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.chdir(tmp_path)
    path = Path("C:relative") / "scope.json"
    path.parent.mkdir()
    data = b"{}"
    path.write_bytes(data)
    with pytest.raises(ValueError, match="without traversal segments"):
        task_mcp.ResourceView.load(path, hashlib.sha256(data).hexdigest())


@pytest.mark.parametrize("kind", ["hardlink", "fifo", "symlink"])
def test_snapshot_rejects_replaced_asset_leaf(snapshot_scope, monkeypatch: pytest.MonkeyPatch, kind: str):
    import errno

    _, run_id, path, digest = snapshot_scope
    view = task_mcp.ResourceView.load(path, digest)
    uri = next(name for name in view.contents if name.endswith("/leaf.bin"))
    asset = path.with_name(f"{run_id}.input") / "assets" / view.document["files"][uri]["asset_path"]
    original = asset.rename(asset.with_name("original.bin"))
    if kind == "hardlink":
        os.link(original, asset)
    elif kind == "symlink":
        asset.symlink_to(original)
    else:
        os.mkfifo(asset)
        open_file = os.open

        def check_nonblocking(name: str, flags: int, mode: int = 0o777, *, dir_fd: int | None = None) -> int:
            if Path(name).name == asset.name:
                assert flags & os.O_NONBLOCK
            return open_file(name, flags, mode, dir_fd=dir_fd)

        monkeypatch.setattr(os, "open", check_nonblocking)

    if kind == "symlink":
        with pytest.raises(OSError) as read_error:
            view.read(uri)
        assert read_error.value.errno == errno.ELOOP
        with pytest.raises(OSError) as load_error:
            task_mcp.ResourceView.load(path, digest)
        assert load_error.value.errno == errno.ELOOP
    else:
        with pytest.raises(ValueError):
            view.read(uri)
        with pytest.raises(ValueError):
            task_mcp.ResourceView.load(path, digest)


@pytest.mark.skipif(sys.platform != "linux", reason="Requires Linux snapshot reads and descriptor inspection")
def test_snapshot_scope_closes_descriptors_when_fdopen_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import errno

    path = tmp_path / "scope.json"
    path.write_bytes(b"{}")
    opened: list[int] = []

    def fail_fdopen(fd: int, mode: str) -> None:
        opened.append(fd)
        raise RuntimeError("injected fdopen failure")

    before = len(os.listdir("/proc/self/fd"))
    monkeypatch.setattr(os, "fdopen", fail_fdopen)
    for _ in range(5):
        with pytest.raises(RuntimeError, match="injected fdopen failure"):
            task_mcp.ResourceView.load(path, "0" * 64)
        with pytest.raises(OSError) as closed:
            os.fstat(opened[-1])
        assert closed.value.errno == errno.EBADF
    assert len(os.listdir("/proc/self/fd")) == before


@pytest.mark.parametrize("missing_flag", [None, "O_PATH", "O_DIRECTORY", "O_NOFOLLOW"])
def test_snapshot_scope_requires_linux_descriptors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                  missing_flag: str | None):
    with monkeypatch.context() as platform:
        if missing_flag is not None:
            platform.setattr(sys, "platform", "linux")
            platform.delattr(os, missing_flag, raising=False)
        else:
            platform.setattr(sys, "platform", "win32")
        with pytest.raises(ValueError, match="require Linux no-follow directory descriptors"):
            task_mcp.ResourceView.load(tmp_path / "scope.json", "0" * 64)


def test_snapshot_block_reassembles_short_reads_and_rejects_eof(snapshot_scope, monkeypatch: pytest.MonkeyPatch):
    _, _, path, digest = snapshot_scope
    view = task_mcp.ResourceView.load(path, digest)
    uri = next(name for name in view.contents if name.endswith("/leaf.bin"))
    expected = view.read(uri)
    pread = os.pread

    def short_read(fd: int, count: int, offset: int) -> bytes:
        return pread(fd, min(count, 3), offset)

    monkeypatch.setattr(os, "pread", short_read)
    assert view.read(uri) == expected
    monkeypatch.setattr(os, "pread", lambda fd, count, offset: b"")
    with pytest.raises(ValueError, match="snapshot resource size changed"):
        view.read(uri)
