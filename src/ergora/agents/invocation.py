"""Agent capabilities and native invocations, independent of workflow templates."""

import hashlib
import json
from pathlib import Path
from typing import Any

import ergora.agents.backends as agent_backends
from ergora.agents import native_sources
from ergora.configuration import bindings as layer_bindings
from ergora.configuration import catalog as components
from ergora.configuration import validation as contracts
from ergora.configuration.catalog import (
    CHOICES as CHOICES,
)
from ergora.configuration.catalog import (
    GENERAL_CAPABILITIES as GENERAL_CAPABILITIES,
)
from ergora.configuration.catalog import (
    ROLE_CAPABILITIES,
)
from ergora.configuration.catalog import (
    TOOL_CAPABILITIES as TOOL_CAPABILITIES,
)
from ergora.runtime import processes
from ergora.storage.assets import write_atomic_bytes


def binding_for(project: dict, role: str) -> dict:
    if role not in ROLE_CAPABILITIES:
        raise ValueError(f"Unknown agent role: {role}")
    return components.resolve_binding(project, role)["binding"]


def validate_binding(role: str, binding: dict, *, formal: bool = False) -> None:
    layer_bindings.validate_agent_binding(role, binding, formal=formal)


def executable(binding: dict) -> str:
    return agent_backends.for_binding(binding).executable()


def available(binding: dict, cwd: Path) -> bool:
    return agent_backends.for_binding(binding).available(cwd)


def result_schema(names: list[str], review: bool = False) -> dict:
    properties = {"summary": {"type": "string", "pattern": r"\S"}, "artifacts": {"type": "object", "properties":
                  {name: {"type": "string", "pattern": r"\S"} for name in names}, "required": names, "additionalProperties": False}}
    if review:
        properties["decision"] = {"type": "string", "enum": ["approve", "request-changes"]}
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


def validate_result(result: dict, schema: dict, *, allow_omitted_response: bool = False) -> dict:
    candidate = result
    if allow_omitted_response:
        artifacts = result.get("artifacts") if isinstance(result, dict) else None
        if isinstance(artifacts, dict) and "response" not in artifacts:
            # Validate missing evidence through the declared nullable field, preserving the original result.
            candidate = {**result, "artifacts": {**artifacts, "response": None}}
    contracts.validate(candidate, schema, "Agent result")
    return result


def invoke(binding: dict, role: str, prompt: str, cwd: Path, output: Path, timeout: int,
           schema: dict | None = None, *, env: dict | None = None,
           codex_options: list[str] | None = None, codex_bin: str = "codex", supervised: bool = False,
           codex_config: str | Path | None = None, mode: str = "native", task_mcp: dict | None = None,
           lock_fd: int | None = None,
           session: dict | None = None, stop_requested=None, record_lifecycle: bool = False,
           deadline: float | None = None, on_start=None, observe_direct_child_start: bool = False,
           launch_prefix: list[str] | None = None, payload_executable: tuple[int, int] | None = None,
           allow_omitted_response: bool = False) -> dict:
    """A successful process is not evidence acceptance; structured consumers validate separately."""
    validate_binding(role, binding, formal=bool(schema))
    backend = agent_backends.for_binding(binding, {"codex": {
        "arguments": codex_options, "executable": codex_bin, "config": codex_config}})
    if session is None:
        backend.check_invocation()
    else:
        backend.validate_session_configuration(session['configuration'], cwd)
    backend.check_mode(mode)
    if (mode in ("task-mcp", "workspace-task-mcp")) != (task_mcp is not None):
        raise ValueError("Task MCP mode requires its explicit per-call server configuration")
    protocol = output.with_name(output.name + ".protocol")
    protocol.mkdir(parents=True, exist_ok=False, mode=0o700)
    (protocol / "prompt.txt").write_text(prompt, encoding="utf-8", newline="\n")
    if schema:
        (protocol / "schema.json").write_text(json.dumps(schema), encoding="utf-8", newline="\n")
    request = agent_backends.Invocation(role, prompt, cwd, protocol, timeout, schema, mode, task_mcp, session)
    argv, stdin = backend.command(request)
    if launch_prefix is not None:
        if session is None or on_start is None or payload_executable is None:
            raise ValueError('Protected launch requires one original native continuation and its payload witness')
        argv = [*launch_prefix, *argv]
    if stop_requested is not None and stop_requested():
        return {'status': 'cancelled', 'returncode': None, 'error': 'Parent stopped before native spawn'}
    run_kwargs: dict[str, Any] = {
        "supervised": supervised,
        "command_record": protocol / "command.json" if mode != "native" or session is not None else None,
    }
    if deadline is not None:
        run_kwargs["deadline"] = deadline
    if on_start is not None:
        run_kwargs["on_start"] = on_start
    if payload_executable is not None:
        run_kwargs["payload_executable"] = payload_executable
    if observe_direct_child_start:
        run_kwargs["observe_direct_child_start"] = True
    if stop_requested is not None:
        run_kwargs["stop_requested"] = stop_requested
    if record_lifecycle:
        run_kwargs["record_lifecycle"] = True
    if lock_fd is not None:
        run_kwargs["lock_fd"] = lock_fd
    document = processes.run(argv, cwd, output, timeout, stdin, env, **run_kwargs)
    process_succeeded = document["status"] == "succeeded"
    if process_succeeded and schema:
        try:
            if stop_requested is not None and stop_requested():
                raise ValueError('Parent stopped before structured result synchronization')
            result = backend.read_result(output, request)
            validate_result(result, schema, allow_omitted_response=allow_omitted_response)
            content = json.dumps(result, ensure_ascii=False, sort_keys=True).encode()
            write_atomic_bytes(output / "result.json", content)
            if stop_requested is not None and stop_requested():
                raise ValueError('Parent stopped during structured result synchronization')
            document.update(result=str(output / "result.json"), result_sha256=hashlib.sha256(content).hexdigest())
        except (OSError, ValueError, TypeError, AttributeError, KeyError, RecursionError) as error:
            document.update(status="failed", error=f"Invalid structured agent result: {error}")
    elif process_succeeded and session is None:
        try:
            backend.validate_native_completion(output, request)
        except (OSError, ValueError, RecursionError) as error:
            document.update(status="failed", error=f"Invalid native agent result: {error}")
    if session is not None:
        try:
            document['native_session'] = backend.session_result(output, request, completed=document['status'] == 'succeeded')
            if document['status'] == 'succeeded' and schema is None:
                raw = (protocol / 'result.txt').read_bytes()
                if not raw.strip() or len(raw) > 8_388_608:
                    raise ValueError('Native session final message is empty or exceeds 8 MiB')
                raw.decode('utf-8')
                write_atomic_bytes(output / 'result.txt', raw)
                document.update(result=str(output / 'result.txt'), result_sha256=hashlib.sha256(raw).hexdigest())
        except (OSError, ValueError, TypeError, KeyError) as error:
            document['native_observation_error'] = str(error)
            if document['status'] == 'succeeded':
                document.update(status='failed', error=f'Invalid native session result: {error}')
    if process_succeeded:
        try:
            usage = backend.native_usage(protocol, mode)
        except (OSError, ValueError, RecursionError) as error:
            usage = {"available": False, **native_sources.observation_failure(error)}
        if usage is not None:
            document["native_usage"] = usage
    return document
