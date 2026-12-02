"""Native Agent adapters; the local mapping selects execution, not public schemas."""

import hashlib
import json
import os
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import tomllib
import uuid
from abc import ABC, abstractmethod
from collections.abc import Iterable, Iterator
from contextlib import suppress
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from stat import S_ISREG
from typing import NoReturn, cast
from urllib.parse import unquote, urlsplit

from ergora._paths import DATA_ROOT
from ergora.agents import native_sources
from ergora.configuration import catalog as components
from ergora.configuration import validation as contracts
from ergora.data.drivers.deepseek import native_history_page
from ergora.definitions.bundles import parse_json
from ergora.runtime import landlock, processes


def _events(output: Path):
    with (output / "stdout.txt").open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def _headless_turn(events: Iterable[object], event_key: str, opening_name: str, terminal_name: str) -> tuple[dict, dict]:
    opening = None
    terminal = None
    for event in events:
        if not isinstance(event, dict):
            raise ValueError("Headless output contains an invalid event")
        kind = event.get(event_key)
        if kind == opening_name:
            if opening is not None or terminal is not None:
                raise ValueError("Headless output contains more than one invocation")
            opening = event
        elif kind == terminal_name:
            if opening is None or terminal is not None:
                raise ValueError("Headless output contains an unexpected terminal event")
            terminal = event
    if opening is None or terminal is None:
        raise ValueError("Headless output has no complete invocation and terminal event")
    return opening, terminal


def _check_headless_cwd(observed: object, request_cwd: Path) -> None:
    if not isinstance(observed, str) or Path(observed) != request_cwd.resolve():
        raise ValueError("Headless output does not report the original working directory")


def _restricted_policy(mode: str, native_tools: list[str], credentials: str, sandbox: dict) -> dict:
    task = mode == "task-mcp"
    return {"mode": mode,
        "basis": "Backend implementation contract; installed CLI, authentication and provider capacity have not been probed",
        "model_tools": ("explicit task MCP list/read; " if task else "no file, shell, web or MCP tools; ") +
                       "native response/interaction tools may remain",
        "native_companion_tools": native_tools,
        "resources": "complete inline instructions/context; declared fixed resources via MCP" if task else
                     "complete inline instructions/context; Skill attachments unavailable to this mode",
        "ambient_configuration": "disabled by native CLI options",
        "authentication": credentials, "host_isolation": "not provided",
        "capabilities": {
            "inline_material": {"status": "enforced", "effective": "complete inherited instructions/context and operator prompt",
                                "scope": "byte delivery, not model understanding or a provider context-window guarantee"},
            "fixed_resource_read": {"status": "enforced" if task else "unsupported",
                                    "effective": "selected structural chain's declared fixed resources" if task else []},
            "workspace_read": {"status": "unsupported", "effective": []},
            "write": {"status": "unsupported", "effective": []},
            "shell": {"status": "unsupported", "effective": False},
            "tool_network_origins": {"status": "unsupported", "effective": []},
            "task_mcp": {"status": "enforced" if task else "unsupported", "tools": ["list", "read"] if task else []},
            "external_mcp": {"status": "unsupported", "effective": []},
            "backend_sandbox": sandbox,
            "host_isolation": {"status": "unsupported", "effective": "trusted user/process boundary"}},
        "infrastructure": "Inference HTTP, stdio subprocesses, logs and State writes remain trusted infrastructure"}


@dataclass(frozen=True)
class Invocation:
    role: str
    prompt: str
    cwd: Path
    protocol: Path
    timeout: float | None
    schema: dict | None
    mode: str = "native"
    task_mcp: dict | None = None
    session: dict | None = None


class AgentBackend(ABC):
    authentication = "not_checked"
    guidance: tuple[str, ...] = ()
    invocation_modes = ("native",)

    def __init__(self, binding: dict, options: dict):
        self.binding = binding
        self.options = options

    def validate_binding(self, role: str, *, formal: bool = False) -> None:
        contracts.validate(self.binding, components.COMPONENTS[self.binding["tool"]]["configuration"], f"{role} binding")

    @abstractmethod
    def executable(self) -> str:
        """Return the executable selected by this binding."""

    def available(self, cwd: Path) -> bool:
        try:
            processes.resolve_program(self.executable(), cwd)
        except (OSError, ValueError):
            return False
        return True

    def check_invocation(self) -> None:
        """Reject unsupported runtime modes before creating protocol files."""
        return None

    def check_mode(self, mode: str) -> None:
        if mode not in self.invocation_modes:
            raise ValueError(f"{self.binding['tool']} does not support {mode} composition calls")

    def composition_policy(self, mode: str) -> dict:
        """Describe an admitted restricted mode; declaring its name is insufficient."""
        raise ValueError(f"{self.binding['tool']} has no composition capability contract for {mode}")

    def inference_routing(self, mode: str) -> dict | None:
        """Return sanitized inference-routing diagnostics for restricted calls when supported."""
        return None

    @abstractmethod
    def command(self, request: Invocation) -> tuple[list[str], str]:
        """Prepare the native command and stdin in an existing protocol directory."""

    def read_result(self, output: Path, request: Invocation) -> dict:
        return json.loads((output / "stdout.txt").read_text(encoding="utf-8"))

    def validate_native_completion(self, output: Path, request: Invocation) -> None:
        """Check any backend-specific completion evidence for a plain invocation."""
        return None

    def native_usage(self, protocol: Path, mode: str, *, expected_sha256: str | None = None) -> dict | None:
        """Observe supported usage from the original invocation artifacts."""
        return None

    def archived_history(self, protocol: Path, *, cwd: Path, offset: int,
                         limit: int, revision: str | None) -> dict:
        """Observe saved native bytes without starting an interpreter or SDK."""
        return {"available": False, "reason": "This backend has no native archive reader"}

    def session_configuration(self, cwd: Path) -> dict:
        raise ValueError(f"{self.binding['tool']} does not support persistent native sessions")

    def validate_session_configuration(self, configuration: dict, cwd: Path, *, verify_executable: bool = True) -> None:
        raise ValueError(f"{self.binding['tool']} does not support persistent native sessions")

    def session_result(self, output: Path, request: Invocation, *, completed: bool = True) -> dict:
        raise ValueError(f"{self.binding['tool']} does not support persistent native sessions")

    def verify_campaign_payload(self, inference: dict) -> dict:
        """Verify and return the frozen Linux payload binary metadata for a Campaign recipient."""
        raise ValueError("Campaign requires a persistent Codex recipient from the approved project revision")

    def resolve_native_executable(self, configuration: dict) -> str:
        """Resolve the direct native binary path from a frozen session configuration."""
        return configuration["executable"]

    def cleanup_invocation(self, request: Invocation) -> None:
        """Release per-call host scratch resources after child process termination or pre-spawn abort."""
        del request

    def diagnostics(self) -> dict:
        return {"authentication": self.authentication, "remediation": [
            "Run an explicitly budgeted agent invocation to verify the selected model and task; doctor never calls a model.",
            *self.guidance]}

    def probe_commands(self, cwd: Path) -> list[tuple[str, list[str]]]:
        """Only fixed local diagnostics; arbitrary bindings never execute here."""
        return []


_CODEX_RESTRICTED_TOP_KEYS = (
    "model",
    "model_provider",
    "model_reasoning_effort",
    "model_context_window",
    "service_tier",
    "model_providers",
)
_CODEX_RESTRICTED_STRING_TOP_KEYS = ("model", "model_provider", "model_reasoning_effort", "service_tier")
_CODEX_RESTRICTED_PROVIDER_KEYS = (
    "name",
    "base_url",
    "env_key",
    "wire_api",
    "requires_openai_auth",
    "supports_websockets",
    "env_http_headers",
)
_CODEX_RESTRICTED_STRING_PROVIDER_KEYS = ("name", "base_url", "wire_api")
_CODEX_RESTRICTED_BOOL_PROVIDER_KEYS = ("requires_openai_auth", "supports_websockets")
_CODEX_BUILTIN_PROVIDERS = frozenset({"openai", "oss"})
_CODEX_RESTRICTED_DEFAULTS = {
    "features.goals": False,
    "features.hooks": False,
    "features.view_image": False,
    "features.multi_agent": False,
    "features.apps": False,
    "features.plugins": False,
    "features.memories": False,
    "features.skill_mcp_dependency_install": False,
    "skills.include_instructions": False,
    "skills.bundled.enabled": False,
    "web_search": "disabled",
    "project_doc_max_bytes": 0,
}
_AMBIENT_CODEX_CONFIG_MAX_BYTES = 1024 * 1024


def _non_empty_str(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _ambient_codex_config_path() -> Path | None:
    codex_home = os.environ.get("CODEX_HOME", "").strip()
    try:
        base = Path(codex_home).expanduser() if codex_home else Path.home() / ".codex"
    except (OSError, RuntimeError, ValueError):
        return None
    return base / "config.toml"


def _open_ambient_codex_config(path: Path) -> int | None:
    leaf_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    dir_flag = getattr(os, "O_DIRECTORY", 0)
    if dir_flag and getattr(os, "O_NOFOLLOW", 0) and os.open in os.supports_dir_fd:
        dir_flags = os.O_RDONLY | dir_flag | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0)
        parent_fd = os.open(path.parent, dir_flags)
        try:
            return os.open(path.name, leaf_flags, dir_fd=parent_fd)
        finally:
            os.close(parent_fd)
    if path.parent.is_symlink() or path.is_symlink():
        return None
    return os.open(path, leaf_flags)


def _read_ambient_codex_bytes(path: Path) -> bytes | None:
    try:
        fd = _open_ambient_codex_config(path)
    except OSError:
        return None
    if fd is None:
        return None
    try:
        details = os.fstat(fd)
        if not S_ISREG(details.st_mode) or details.st_size > _AMBIENT_CODEX_CONFIG_MAX_BYTES:
            return None
        with os.fdopen(fd, "rb") as stream:
            fd = -1
            raw = stream.read(_AMBIENT_CODEX_CONFIG_MAX_BYTES + 1)
    except OSError:
        return None
    finally:
        if fd >= 0:
            os.close(fd)
    return raw if len(raw) <= _AMBIENT_CODEX_CONFIG_MAX_BYTES else None


def _peek_ambient_codex_provider() -> tuple[bool, str | None]:
    """Read-only preflight inspection of ambient user Codex config without loading it."""
    path = _ambient_codex_config_path()
    raw = _read_ambient_codex_bytes(path) if path is not None else None
    if raw is None:
        return False, None
    try:
        parsed = tomllib.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError):
        return True, None
    return True, _non_empty_str(parsed.get("model_provider"))


def _sanitize_provider_url(raw: object) -> str | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        parts = urlsplit(raw.strip())
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https") or not parts.hostname:
        return None
    host = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
    netloc = f"{host}:{port}" if port is not None else host
    clean_path = parts.path.split(";", 1)[0]
    return f"{scheme}://{netloc}{clean_path}"


def _ensure_json_compatible(name: str, value: object) -> None:
    try:
        json.dumps(value, allow_nan=False)
    except (TypeError, ValueError) as error:
        raise ValueError(f"Codex configuration field is not JSON-compatible: {name}") from error


def _validate_codex_string_field(name: str, value: object) -> str:
    if not isinstance(value, dict):
        _ensure_json_compatible(name, value)
    if not isinstance(value, str):
        raise ValueError(f"Codex configuration field must be a string: {name}")
    return value


def _validate_codex_bool_field(name: str, value: object) -> bool:
    if not isinstance(value, dict):
        _ensure_json_compatible(name, value)
    if not isinstance(value, bool):
        raise ValueError(f"Codex configuration field must be a boolean: {name}")
    return value


def _validate_codex_context_window(value: object) -> int:
    if not isinstance(value, dict):
        _ensure_json_compatible("model_context_window", value)
    if type(value) is not int or value <= 0:
        raise ValueError("Codex model_context_window must be a positive integer")
    return value


def _validate_codex_env_name(name: str, value: object) -> str:
    if not isinstance(value, dict):
        _ensure_json_compatible(name, value)
    if not isinstance(value, str) or not value.isidentifier():
        raise ValueError("Codex credentials require environment variable names")
    return value


def _validate_codex_env_headers(name: str, value: object) -> dict[str, str]:
    if not isinstance(value, dict):
        _ensure_json_compatible(name, value)
        raise ValueError(f"Codex configuration field must be a table: {name}")
    validated: dict[str, str] = {}
    for header, env_name in value.items():
        if not isinstance(header, str) or not header.strip():
            raise ValueError(f"Codex configuration header name must be a non-empty string: {name}")
        validated[header] = _validate_codex_env_name(f"{name}.{header}", env_name)
    return validated


def _validate_codex_provider_table(provider_name: object, provider: object) -> dict:
    if not isinstance(provider_name, str) or not provider_name.strip() or not isinstance(provider, dict):
        raise ValueError("Codex inference providers must be TOML tables")
    prefix = f"model_providers.{provider_name}."
    filtered: dict[str, object] = {}
    for key, value in provider.items():
        if key not in _CODEX_RESTRICTED_PROVIDER_KEYS:
            continue
        if key in _CODEX_RESTRICTED_STRING_PROVIDER_KEYS:
            filtered[key] = _validate_codex_string_field(prefix + key, value)
        elif key in _CODEX_RESTRICTED_BOOL_PROVIDER_KEYS:
            filtered[key] = _validate_codex_bool_field(prefix + key, value)
        elif key == "env_key":
            filtered[key] = _validate_codex_env_name(prefix + key, value)
        elif key == "env_http_headers":
            filtered[key] = _validate_codex_env_headers(prefix + key, value)
    return filtered


def _filter_codex_restricted_config(raw: dict) -> dict:
    config: dict[str, object] = {}
    for key, value in raw.items():
        if key not in _CODEX_RESTRICTED_TOP_KEYS:
            continue
        if key in _CODEX_RESTRICTED_STRING_TOP_KEYS:
            config[key] = _validate_codex_string_field(key, value)
        elif key == "model_context_window":
            config[key] = _validate_codex_context_window(value)
        elif key == "model_providers":
            if not isinstance(value, dict):
                raise ValueError("Codex inference providers must be TOML tables")
            config[key] = {
                name: _validate_codex_provider_table(name, provider)
                for name, provider in value.items()
            }
    return config


def _append_codex_config_args(options: list[str], table: dict, prefix: str = "") -> None:
    for key, value in table.items():
        name = prefix + key
        if isinstance(value, dict):
            _append_codex_config_args(options, value, name + ".")
        elif name != "approval_policy" and not name.startswith("sandbox_"):
            try:
                encoded = json.dumps(value, allow_nan=False)
            except (TypeError, ValueError) as error:
                raise ValueError(f"Codex configuration field is not JSON-compatible: {name}") from error
            options.extend(["-c", name + "=" + encoded])


def _missing_codex_env_vars(
    env_key: str | None,
    env_key_configured: bool | None,
    env_headers_configured: dict[str, bool],
) -> list[str]:
    missing: list[str] = []
    if env_key and not env_key_configured:
        missing.append(env_key)
    for var, configured in env_headers_configured.items():
        if not configured and var not in missing:
            missing.append(var)
    return missing


def _codex_routing_guidance(
    *,
    explicit: bool,
    provider_name: str | None,
    provider_table_missing: bool,
    missing_env_vars: list[str],
    ambient_provider: str | None,
) -> tuple[str | None, str | None]:
    if not explicit and ambient_provider:
        return (
            (
                "Restricted Codex calls pass --ignore-user-config and ignore ambient "
                f"model_provider {ambient_provider!r} from user Codex config"
            ),
            "Pass --codex-config <path/to/config.toml> to supply explicit inference routing for restricted workflow calls",
        )
    if not explicit:
        return (
            "Restricted Codex calls pass --ignore-user-config; custom provider routing requires --codex-config",
            "Pass --codex-config <path/to/config.toml> if this environment uses a custom Codex model_provider",
        )
    if provider_table_missing and provider_name:
        return (
            f"Selected Codex model_provider {provider_name!r} has no [model_providers.{provider_name}] table in --codex-config",
            f"Add a [model_providers.{provider_name}] table to the explicit Codex configuration or select a built-in provider",
        )
    if len(missing_env_vars) == 1:
        var = missing_env_vars[0]
        return (
            f"Selected Codex model_provider {provider_name!r} requires environment variable {var!r}, which is currently unset",
            f"Export {var} in the execution environment before running restricted Codex calls",
        )
    if missing_env_vars:
        joined = ", ".join(missing_env_vars)
        return (
            f"Selected Codex model_provider {provider_name!r} requires unset environment variables: {joined}",
            f"Export {joined} in the execution environment before running restricted Codex calls",
        )
    return None, None


class CodexBackend(AgentBackend):
    invocation_modes = ("native", "text-only", "task-mcp", "workspace-task-mcp")
    guidance = ("Use codex login, then tools doctor PROJECT --probe; stored credentials do not verify account access or quota.",)

    def executable(self) -> str:
        return self.options.get("executable") or "codex"

    def resolve_native_executable(self, configuration: dict) -> str:
        executable = configuration["executable"]
        if Path(executable).name == "codex.js":
            executable, = (file for file in configuration["executable_files"] if Path(file).name == "codex")
        return executable

    def verify_campaign_payload(self, inference: dict) -> dict:
        candidates = []
        for path, expected in inference["executable_files"].items():
            with open(path, "rb") as stream:
                if stream.read(4) == b"\x7fELF":
                    stream.seek(0)
                    details = os.fstat(stream.fileno())
                    if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                        raise ValueError("Selected native Codex executable changed while freezing Campaign authority")
                    candidates.append((path, expected, details))
        if len(candidates) != 1:
            raise ValueError("Campaign recipient requires one frozen installed Codex ELF and protected Linux descriptor exec")
        path, digest, details = candidates[0]
        return {"payload_executable": path, "payload_sha256": digest,
                "device": details.st_dev, "inode": details.st_ino, "size": details.st_size}

    def _config_path(self) -> Path | None:
        raw = self.options.get("config")
        if raw is None:
            return None
        try:
            return Path(raw).expanduser()
        except (OSError, RuntimeError, ValueError) as error:
            raise ValueError(f"Invalid Codex configuration path: {raw}") from error

    def _parsed_config(self) -> dict:
        config_path = self._config_path()
        if config_path is None:
            return {}
        if "parsed_config" in self.options:
            return json.loads(json.dumps(self.options["parsed_config"]))
        return tomllib.loads(config_path.read_text(encoding="utf-8"))

    def _inference_routing_summary(self, restricted_config: dict) -> dict:
        config_path = self._config_path()
        explicit = config_path is not None
        provider_name = _non_empty_str(restricted_config.get("model_provider"))
        providers = restricted_config.get("model_providers")
        provider_entry = providers.get(provider_name) if isinstance(providers, dict) and provider_name else None
        entry = provider_entry if isinstance(provider_entry, dict) else {}
        env_key = _non_empty_str(entry.get("env_key"))
        env_key_configured = bool(os.environ.get(env_key)) if env_key else None
        raw_headers = entry.get("env_http_headers")
        env_headers_configured = (
            {var: bool(os.environ.get(var)) for var in sorted(set(raw_headers.values()))}
            if isinstance(raw_headers, dict) and raw_headers
            else {}
        )
        provider_table_missing = bool(
            explicit and provider_name and provider_entry is None and provider_name not in _CODEX_BUILTIN_PROVIDERS
        )
        ambient_detected, ambient_provider = (False, None) if explicit else _peek_ambient_codex_provider()
        warning, remediation = _codex_routing_guidance(
            explicit=explicit,
            provider_name=provider_name,
            provider_table_missing=provider_table_missing,
            missing_env_vars=_missing_codex_env_vars(env_key, env_key_configured, env_headers_configured),
            ambient_provider=ambient_provider,
        )
        raw_ws = entry.get("supports_websockets")
        raw_ctx = restricted_config.get("model_context_window")
        return {
            "source": "explicit-codex-config" if explicit else "default-ignore-user-config",
            "user_config_ignored": True,
            "config_path": str(config_path) if config_path is not None else None,
            "effective_model": _non_empty_str(self.binding.get("model")) or _non_empty_str(restricted_config.get("model")),
            "effective_reasoning_effort": (
                _non_empty_str(self.binding.get("reasoning_effort"))
                or _non_empty_str(restricted_config.get("model_reasoning_effort"))
            ),
            "model_provider": provider_name,
            "provider_base_url": _sanitize_provider_url(entry.get("base_url")),
            "wire_api": entry.get("wire_api") if isinstance(entry.get("wire_api"), str) else None,
            "supports_websockets": raw_ws if isinstance(raw_ws, bool) else None,
            "model_context_window": raw_ctx if type(raw_ctx) is int else None,
            "env_key": env_key,
            "env_key_configured": env_key_configured,
            "env_http_headers_configured": env_headers_configured,
            "ambient_user_config_detected": ambient_detected,
            "ambient_model_provider": ambient_provider,
            "warning": warning,
            "remediation": remediation,
        }

    def inference_routing(self, mode: str) -> dict | None:
        super().check_mode(mode)
        if mode == "native":
            return None
        _, restricted_config = self._build_options(mode, self._parsed_config())
        return self._inference_routing_summary(restricted_config)

    def composition_policy(self, mode: str) -> dict:
        self._options(mode)
        if mode == "workspace-task-mcp":
            if self.binding.get("sandbox") != "current-container" or sys.platform != "linux":
                raise ValueError("Workspace task MCP requires an explicit trusted Linux current-container binding (WSL2 uses Linux)")
            policy = _restricted_policy("task-mcp", ["command_execution", "apply_patch", "request_user_input"],
                "Codex inference provider environment credentials; not checked",
                {"status": "advisory", "requested": "current-container", "effective": "current-container",
                 "scope": "Explicit trusted current-user execution; no inter-agent OS isolation"})
            policy.update(mode=mode, model_tools="explicit workspace shell/file tools and fixed task MCP list/read",
                resources="complete inherited material and fixed Skill resources; original approved workspace checkout")
            policy['capabilities'].update(
                workspace_read={"status": "advisory", "effective": "declared read ceilings; current user can access other files"},
                write={"status": "advisory", "effective": "unit paths; trusted executor gates final Git changes before/after checks"},
                shell={"status": "enforced", "effective": True},
                tool_network_origins={"status": "advisory", "effective": "no model network origins authorized; shell egress is not isolated"})
            return policy
        native = ["request_user_input"]
        if mode == "task-mcp":
            native += ["list_mcp_resources", "list_mcp_resource_templates", "read_mcp_resource"]
        return _restricted_policy(mode, native,
            "Codex login or explicit inference provider environment credential references; not checked",
            {"status": "advisory", "requested": self.binding.get("sandbox"), "effective": "read-only",
             "scope": "Codex CLI request; does not establish host isolation"})

    def check_invocation(self) -> None:
        if sys.platform != "linux" and self.binding.get("sandbox") == "current-container":
            raise ValueError("current-container requires the trusted Linux container configuration; use the native Codex sandbox on Windows")
        self._options("native")

    def check_mode(self, mode: str) -> None:
        super().check_mode(mode)
        if mode != 'native':
            self._options(mode)

    def _build_options(self, mode: str, raw_config: dict, task_mcp: dict | None = None) -> tuple[list[str], dict]:
        """Build inference options and return the filtered config without re-reading disk."""
        options = list(self.options.get("arguments") or [])
        config = dict(raw_config)
        if self.options.get("config") is not None:
            options += ["--ignore-user-config", "--ignore-rules", "--disable", "plugins", "--disable", "apps"]
        if mode != "native":
            if self.options.get("arguments"):
                raise ValueError("Restricted composition calls do not accept additional native arguments")
            options = ["--ignore-user-config", "--ignore-rules", "--strict-config", "--skip-git-repo-check"]
            restricted = _filter_codex_restricted_config(config)
            config = {**restricted, **_CODEX_RESTRICTED_DEFAULTS, "features.shell_tool": mode == "workspace-task-mcp"}
            if task_mcp is not None:
                config["mcp_servers"] = {"ergora_task": {**task_mcp,
                    "enabled_tools": ["list", "read"], "required": True,
                    "startup_timeout_sec": 15, "tool_timeout_sec": 15}}
        else:
            restricted = config

        if "reasoning_effort" in self.binding:
            config["model_reasoning_effort"] = self.binding["reasoning_effort"]

        _append_codex_config_args(options, config)
        return options, restricted

    def _options(self, mode: str, task_mcp: dict | None = None) -> list[str]:
        """Parse the same inference options for model-free admission and command construction."""
        options, _ = self._build_options(mode, self._parsed_config(), task_mcp)
        return options

    @staticmethod
    def _output_schema(schema: dict) -> dict:
        """Conjoin the demonstrated array-ref bound without changing the canonical contract."""
        scope_keys = {'$id', '$anchor', '$dynamicAnchor', '$dynamicRef', '$schema', '$vocabulary'}

        def walk(node, pointer='', scoped=False):
            if not isinstance(node, dict):
                return
            scoped = scoped or bool(scope_keys & node.keys())
            yield node, pointer, scoped
            for key in ('$defs', 'properties', 'patternProperties', 'dependentSchemas'):
                if isinstance(node.get(key), dict):
                    for name, child in node[key].items():
                        escaped = name.replace('~', '~0').replace('/', '~1')
                        yield from walk(child, pointer + '/' + key + '/' + escaped, scoped)
            for key in ('allOf', 'anyOf', 'oneOf', 'prefixItems'):
                if isinstance(node.get(key), list):
                    for index, child in enumerate(node[key]):
                        yield from walk(child, pointer + '/' + key + '/' + str(index), scoped)
            for key in ('items', 'contains', 'additionalProperties', 'unevaluatedProperties',
                        'unevaluatedItems', 'propertyNames', 'not', 'if', 'then', 'else', 'contentSchema'):
                yield from walk(node.get(key), pointer + '/' + key, scoped)

        if not any('$ref' in node and 'minItems' in node for node, _, _ in walk(schema)):
            return schema
        converted = deepcopy(schema)
        definitions = schema.get('$defs', {})
        for node, pointer, scoped in list(walk(converted)):
            if '$ref' not in node or 'minItems' not in node:
                continue

            def unsupported(reason, *, current_pointer=pointer, current_node=node) -> NoReturn:
                raise ValueError(f"Codex schema conversion unsupported at {current_pointer or '/'}: "
                                 f"$ref={current_node['$ref']!r}, keywords={sorted(current_node)}; {reason}")

            def resolve(reference):
                if not isinstance(reference, str) or not reference.startswith('#'):
                    unsupported('only local root $defs references can be expanded')
                try:
                    parts = unquote(reference[1:], errors='strict').split('/')
                except UnicodeDecodeError:
                    unsupported('the local reference has invalid UTF-8 fragment encoding')
                if (len(parts) != 3 or parts[:2] != ['', '$defs']
                        or '~' in parts[2].replace('~0', '').replace('~1', '')):
                    unsupported('only local root $defs references can be expanded')
                name = parts[2].replace('~1', '/').replace('~0', '~')
                if not isinstance(definitions, dict) or not isinstance(definitions.get(name), dict):
                    unsupported('the referenced definition is missing or is not a concrete schema')
                return name, definitions[name]

            if scoped or set(node) != {'$ref', 'minItems'}:
                unsupported('conversion requires a scope-free reference with only a minItems sibling')
            name, target = resolve(node['$ref'])
            if target.get('type') != 'array' or '$ref' in target:
                unsupported('the referenced definition is not a concrete bounded array')
            if any(type(value) is not int or value < 0 for value in (
                    node['minItems'], target.get('minItems', 0), target.get('maxItems'))):
                unsupported('conversion requires nonnegative integer bounds and an explicit maxItems')

            # Copying a reference closure requires unchanged reference scope and
            # no recursive or nested expansion. Pure refs outside it stay native.
            pending, active, checked = [(name, False)], set(), set()
            while pending:
                current, finished = pending.pop()
                if finished:
                    active.remove(current)
                    checked.add(current)
                    continue
                if current in active:
                    unsupported('the replacement reference closure is recursive')
                if current in checked:
                    continue
                active.add(current)
                pending.append((current, True))
                for child, _, child_scoped in walk(definitions[current], scoped=bool(scope_keys & schema.keys())):
                    if child_scoped:
                        unsupported('the replacement reference closure changes schema scope or dialect')
                    if '$ref' in child:
                        if 'minItems' in child:
                            unsupported('the replacement closure itself requires array-reference conversion')
                        child_name, _ = resolve(child['$ref'])
                        pending.append((child_name, False))
            minimum = max(target.get('minItems', 0), node['minItems'])
            node.clear()
            node.update(deepcopy(target))
            node['minItems'] = minimum
        return converted

    def command(self, request: Invocation) -> tuple[list[str], str]:
        if request.mode == "workspace-task-mcp":
            self.composition_policy(request.mode)
        options = (list(request.session['configuration']['arguments']) if request.session is not None
                   else self._options(request.mode, request.task_mcp))
        sandbox = "read-only" if request.mode not in ("native", "workspace-task-mcp") else self.binding.get(
            "sandbox", "read-only" if request.role != "implementer" else "workspace-write")
        sandbox = "danger-full-access" if sandbox == "current-container" else sandbox
        executable = request.session['configuration']['executable'] if request.session is not None else self.executable()
        prefix = request.session['configuration']['prefix_arguments'] if request.session is not None else []
        argv = [executable, *prefix, "exec", *([] if request.session is not None else ["--ephemeral"]),
                "--sandbox", sandbox, "--json", *options]
        if "model" in self.binding:
            argv += ["--model", self.binding["model"]]
        if request.schema:
            schema_path = request.protocol / "schema.json"
            native_schema = self._output_schema(request.schema)
            if native_schema is not request.schema:
                schema_path = request.protocol / "codex-schema.json"
                schema_path.write_text(json.dumps(native_schema), encoding="utf-8", newline="\n")
            argv += ["--output-schema", str(schema_path),
                     "--output-last-message", str(request.protocol / "result.json")]
        elif request.session is not None:
            argv += ["--output-last-message", str(request.protocol / "result.txt")]
        if request.session is not None and request.session.get('native_id') is not None:
            argv += ['resume', request.session['native_id']]
        return [*argv, "-"], request.prompt

    def session_configuration(self, cwd: Path) -> dict:
        if sys.platform != 'linux':
            raise ValueError('Persistent native sessions require Linux/WSL2 process ownership')
        source = Path(self.options.get('config') or Path(os.environ.get('CODEX_HOME', str(Path.home() / '.codex'))) / 'config.toml')
        if not source.is_file():
            raise ValueError('Persistent Codex sessions require an explicit or existing trusted Codex configuration')
        raw = source.read_bytes()
        config = tomllib.loads(raw.decode('utf-8'))
        # The existing native option owner accepts inference settings. Persistent
        # sessions cannot retain literal credentials or ambient tool/profile state.
        allowed = {'model', 'model_provider', 'model_reasoning_effort', 'model_context_window',
                   'service_tier', 'model_providers', 'approval_policy', 'sandbox_mode', 'sandbox_workspace_write'}
        unsupported = set(config) - allowed
        if unsupported:
            raise ValueError('Persistent Codex configuration has unsupported settings: ' + ', '.join(sorted(unsupported)))
        for provider in config.get('model_providers', {}).values():
            if not isinstance(provider, dict) or set(provider) - {
                    'name', 'base_url', 'env_key', 'wire_api', 'requires_openai_auth',
                    'supports_websockets', 'env_http_headers'}:
                raise ValueError('Persistent Codex provider settings support credential environment references only')
            from urllib.parse import urlsplit
            url = urlsplit(provider.get('base_url', ''))
            if url.username or url.password or url.query or url.fragment:
                raise ValueError('Persistent Codex provider URL cannot contain credentials, query or fragment')
            for name in [provider.get('env_key'), *provider.get('env_http_headers', {}).values()]:
                if name is not None and (not isinstance(name, str) or not name.isidentifier()):
                    raise ValueError('Codex credentials require environment variable names')
        _filter_codex_restricted_config(config)
        effective = dict(self.binding)
        for key in ('model', 'model_reasoning_effort'):
            target = 'reasoning_effort' if key == 'model_reasoning_effort' else key
            if target not in effective and key in config:
                effective[target] = config[key]
        if not effective.get('model') or not effective.get('reasoning_effort'):
            raise ValueError('Persistent Codex sessions require an explicit model and reasoning effort')
        adapter = CodexBackend(effective, {**self.options, 'config': str(source), 'parsed_config': config})
        arguments = adapter._options('native')
        if source.read_bytes() != raw:
            raise ValueError('Codex configuration changed while freezing options')
        executable = str(Path(processes.resolve_program(self.executable(), cwd)).resolve())
        selected_files = [Path(executable)]
        if Path(executable).name == 'codex.js':
            import platform
            package = Path(executable).parent.parent
            target = {'x86_64': ('linux-x64', 'x86_64-unknown-linux-musl'),
                      'aarch64': ('linux-arm64', 'aarch64-unknown-linux-musl')}.get(platform.machine())
            if target is None:
                raise ValueError('Cannot establish native Codex binary for this architecture')
            candidates = [package / 'node_modules' / '@openai' / ('codex-' + target[0]) / 'vendor' / target[1] / 'bin' / 'codex',
                          package / 'vendor' / target[1] / 'bin' / 'codex']
            binary = next((candidate for candidate in candidates if candidate.is_file()), None)
            if binary is None:
                raise ValueError('Cannot establish the selected npm Codex native binary')
            selected_files += [package / 'package.json', binary]
        fingerprints = {}
        for path in selected_files:
            with path.open('rb') as stream:
                fingerprints[str(path.resolve())] = hashlib.file_digest(stream, 'sha256').hexdigest()
        version = subprocess.run([executable, '--version'], cwd=cwd, capture_output=True, text=True, timeout=5)
        if version.returncode or not version.stdout.startswith('codex-cli '):
            raise ValueError('Cannot establish selected Codex CLI version')
        return {'arguments': arguments, 'prefix_arguments': ['--no-daemon'],
                'binding': effective, 'executable': executable,
                'executable_files': fingerprints, 'version': version.stdout.strip(),
                'sandbox': effective.get('sandbox', 'workspace-write' if self.options.get('role') == 'implementer' else 'read-only'),
                'source_sha256': hashlib.sha256(raw).hexdigest()}

    def validate_session_configuration(self, configuration: dict, cwd: Path, *, verify_executable: bool = True) -> None:
        if self.binding != configuration['binding']:
            raise ValueError('Session binding differs from its frozen native configuration')
        if verify_executable:
            for filename, expected in configuration['executable_files'].items():
                with Path(filename).open('rb') as stream:
                    if hashlib.file_digest(stream, 'sha256').hexdigest() != expected:
                        raise ValueError('Selected native executable changed; start a new session')
        self.check_mode('native')

    def session_result(self, output: Path, request: Invocation, *, completed: bool = True) -> dict:
        thread, terminal = [], []
        session = request.session or {}
        for event in _events(output):
            if event.get('type') == 'thread.started':
                thread.append(str(uuid.UUID(event['thread_id'])))
            if event.get('type') in ('turn.completed', 'turn.failed', 'error'):
                terminal.append(event)
        if not completed and not thread and session.get('native_id') is not None:
            return {'id': session['native_id'], 'completed': False, 'observed_in_turn': False}
        if len(thread) != 1 or (completed and (len(terminal) != 1 or terminal[0]['type'] != 'turn.completed')):
            raise ValueError('Native session lacks one matching thread and completed turn')
        if session.get('native_id') not in (None, thread[0]):
            raise ValueError('Native resume returned a different session UUID')
        return {'id': thread[0], 'completed': len(terminal) == 1 and terminal[0]['type'] == 'turn.completed',
                'observed_in_turn': True, 'usage': terminal[0].get('usage') if terminal else None}

    def read_result(self, output: Path, request: Invocation) -> dict:
        if request.mode in ("task-mcp", "workspace-task-mcp"):
            for event in _events(output):
                item = event.get("item", {})
                if (event.get("type") == "item.completed" and item.get("type") == "mcp_tool_call"
                        and item.get("server") == "ergora_task" and item.get("error") is not None):
                    raise ValueError("Required task MCP transport failed; see native stdout.txt")
        return json.loads((request.protocol / "result.json").read_text(encoding="utf-8"))

    def probe_commands(self, cwd: Path) -> list[tuple[str, list[str]]]:
        program = processes.resolve_program(self.executable(), cwd)
        return [("version", [program, "--version"]), ("authentication", [program, "login", "status"])]


class ClaudeCodeBackend(AgentBackend):
    invocation_modes = ("native", "text-only", "task-mcp")
    guidance = ("Use claude auth login; authentication is not checked by this driver.",
                "Task MCP uses --bare: configure its supported API environment credentials; stored OAuth/keychain credentials are not read.")

    def executable(self) -> str:
        return "claude"

    def composition_policy(self, mode: str) -> dict:
        credentials = ("Bare mode API environment credentials; stored OAuth/keychain are not read" if mode == "task-mcp" else
                       "Native Claude authentication or its supported environment credentials; not checked")
        return _restricted_policy(mode, ["StructuredOutput"], credentials,
            {"status": "unsupported", "requested": None, "effective": None,
             "scope": "Native tools are disabled; this mode does not request an OS sandbox"})

    def command(self, request: Invocation) -> tuple[list[str], str]:
        argv = ["claude", "--print", "--output-format", "json", "--no-session-persistence"]
        if request.mode != "native":
            servers = {} if request.task_mcp is None else {"ergora_task": {"type": "stdio", **request.task_mcp}}
            argv += ["--setting-sources", "", "--restricted", "--tools", "", "--strict-mcp-config",
                     "--mcp-config", json.dumps({"mcpServers": servers}), "--max-turns", "24" if servers else "3"]
            if servers:
                argv[argv.index("--output-format") + 1] = "stream-json"
                argv += ["--verbose", "--bare", "--allowedTools", "mcp__ergora_task__list", "mcp__ergora_task__read"]
            else:
                argv += ["--safe-mode"]
        elif request.role != "implementer":
            argv += ["--tools", "Read,Grep,Glob", "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}']
        if "model" in self.binding:
            argv += ["--model", self.binding["model"]]
        if "effort" in self.binding:
            argv += ["--effort", self.binding["effort"]]
        if request.schema:
            argv += ["--json-schema", json.dumps(request.schema)]
        return argv, request.prompt

    def read_result(self, output: Path, request: Invocation) -> dict:
        if request.mode == "task-mcp":
            calls, result = set(), None
            for event in _events(output):
                if event.get("type") in ("assistant", "user"):
                    for block in event["message"]["content"]:
                        if block.get("type") == "tool_use" and block.get("name") in (
                                "mcp__ergora_task__list", "mcp__ergora_task__read"):
                            calls.add(block["id"])
                        if (block.get("type") == "tool_result" and block.get("tool_use_id") in calls
                                and block.get("is_error") and not isinstance(event.get("tool_use_result"), dict)):
                            # Server CallToolResult errors remain recoverable; native
                            # connection failures have no server result payload.
                            raise ValueError("Required task MCP transport failed; see native stdout.txt")
                elif event.get("type") == "result":
                    result = event
            if result is None:
                raise ValueError("Claude Code stream has no terminal result")
        else:
            result = super().read_result(output, request)
        if result.get("is_error"):
            raise ValueError("Claude Code reported an error")
        return cast(dict, result.get("structured_output"))

    def probe_commands(self, cwd: Path) -> list[tuple[str, list[str]]]:
        return [("version", [processes.resolve_program(self.executable(), cwd), "--version"])]


class MiniSweBackend(AgentBackend):
    def executable(self) -> str:
        return self.binding.get("python", sys.executable)

    def check_invocation(self) -> None:
        if sys.platform != "linux":
            raise ValueError("This mini-swe-agent driver requires Linux/bash; use WSL2")

    def available(self, cwd: Path) -> bool:
        if sys.platform != "linux":
            return False
        try:
            program = processes.resolve_program(self.executable(), cwd)
            result = subprocess.run([program, "-c", "import importlib.util;raise SystemExit(0 if importlib.util.find_spec('minisweagent') else 1)"],
                                    cwd=cwd, capture_output=True, timeout=5)
        except (OSError, ValueError, subprocess.SubprocessError):
            return False
        return result.returncode == 0

    def command(self, request: Invocation) -> tuple[list[str], str]:
        document = {"binding": self.binding, "prompt": request.prompt, "cwd": str(request.cwd),
                    "timeout": request.timeout, "trajectory": str(request.protocol / "trajectory.json")}
        path = request.protocol / "request.json"
        path.write_text(json.dumps(document), encoding="utf-8", newline="\n")
        return [self.executable(), str(DATA_ROOT / "drivers/mini.py"), str(path)], ""

    def probe_commands(self, cwd: Path) -> list[tuple[str, list[str]]]:
        return [("version", [self.executable(), "-c",
                "from importlib.metadata import version; print(version('mini-swe-agent'))"])]


class DeepSeekHarnessBackend(AgentBackend):
    """Optional SDK environment, admitted only for fixed-resource read-only calls."""

    invocation_modes = ("text-only", "task-mcp")
    guidance = ("Install the pinned DeepSeek SDK/runtime in a separate Python environment and select its interpreter.",
                "Configure the OpenAI-compatible base_url, model and api_key_env; native/workspace calls are unsupported.")

    def executable(self) -> str:
        return self.binding["python"]

    def validate_binding(self, role: str, *, formal: bool = False) -> None:
        super().validate_binding(role, formal=formal)
        from urllib.parse import urlsplit

        url = urlsplit(self.binding["base_url"])
        if url.scheme not in ("http", "https") or not url.hostname or url.username or url.password or url.query or url.fragment:
            raise ValueError("DeepSeek base_url requires HTTP(S), without credentials, query or fragment")

    def check_invocation(self) -> None:
        if sys.platform != "linux":
            raise ValueError("This DeepSeek Harness adapter currently requires Linux; use WSL2")

    def probe_commands(self, cwd: Path) -> list[tuple[str, list[str]]]:
        return [("version", [processes.resolve_program(self.executable(), cwd), "-I",
                             str(DATA_ROOT / "drivers/deepseek.py"), "--check"])]

    def available(self, cwd: Path) -> bool:
        if sys.platform != "linux":
            return False
        try:
            result = subprocess.run(self.probe_commands(cwd)[0][1], cwd=cwd, capture_output=True, timeout=5)
        except (OSError, ValueError, subprocess.SubprocessError):
            return False
        return result.returncode == 0

    def composition_policy(self, mode: str) -> dict:
        policy = _restricted_policy(mode, [], "Only the named API environment credential; not checked",
            {"status": "unsupported", "requested": None, "effective": None,
             "scope": "Fixed model tools; no OS sandbox is requested"})
        policy.update(ambient_configuration="fresh explicit SDK home and fixed sdk-minimal invocation patch",
            model_tools="only fixed task MCP list/read" if mode == "task-mcp" else "no model tools",
            native_errors="Any native tool error rejects this call; no implicit retry or session resume")
        return policy

    def command(self, request: Invocation) -> tuple[list[str], str]:
        document = {"binding": self.binding, "prompt": request.prompt, "cwd": str(request.cwd),
                    "schema": request.schema, "mode": request.mode, "task_mcp": request.task_mcp}
        path = request.protocol / "request.json"
        path.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8", newline="\n")
        return [self.executable(), "-I", str(DATA_ROOT / "drivers/deepseek.py"), str(path)], ""

    def read_result(self, output: Path, request: Invocation) -> dict:
        native = json.loads((request.protocol / "native-result.json").read_text(encoding="utf-8"))
        if native["finish_reason"] != "completed":
            raise ValueError("DeepSeek Harness input did not complete")
        if any(event.get("type") == "tool/result" and event["data"]["message"].get("isError")
               for event in native["events"]):
            raise ValueError("DeepSeek Harness reported a tool error; see native-events.jsonl")
        return json.loads(native["final_response"])

    def native_usage(self, protocol: Path, mode: str, *, expected_sha256: str | None = None) -> dict | None:
        if mode != "text-only" or self.binding.get("api", "openai-completions") != "openai-completions":
            return None
        raw = native_sources.artifact(protocol, "native-result.json", 8_388_608)
        digest = hashlib.sha256(raw).hexdigest()
        if expected_sha256 is not None and digest != expected_sha256:
            raise native_sources.ArtifactIdentityError("DeepSeek Harness native result differs from its recorded SHA256")
        try:
            native = parse_json(raw.decode("utf-8"), "DeepSeek Harness native result", finite=True, bounded=True)
        except (ValueError, RecursionError):
            return {"available": False, "state": "invalid", "source_sha256": digest,
                    "error": "Malformed DeepSeek Harness native result JSON"}
        if (not isinstance(native, dict) or not isinstance(native.get("finish_reason"), str)
                or not isinstance(native.get("events"), list)):
            raise ValueError("Invalid DeepSeek Harness native result for usage observation")
        if native["finish_reason"] != "completed":
            return {"available": False, "state": "incomplete", "source_sha256": digest}
        assistant_events = [(index, event) for index, event in enumerate(native["events"])
                            if isinstance(event, dict) and event.get("type") == "assistant/message"]
        if len(assistant_events) != 1 or not isinstance(assistant_events[0][1].get("data"), dict):
            raise ValueError("DeepSeek Harness usage requires one completed native assistant message")
        index, event = assistant_events[0]
        source = {"source_sha256": digest, "event_index": index}
        usage = event["data"].get("usage")
        if usage is None:
            return {"available": False, "state": "unreported", **source}
        required = ("inputTokens", "outputTokens", "totalTokens")
        optional = ("cacheReadTokens", "cacheWriteTokens")
        if not isinstance(usage, dict) or not set(required) <= usage.keys():
            raise ValueError("DeepSeek Harness native usage lacks required token counters")
        tokens = {field: usage[field] for field in (*required, *optional) if field in usage}
        if any(type(value) is not int or value < 0 for value in tokens.values()):
            raise ValueError("DeepSeek Harness native usage has invalid token counters")
        if not any(tokens.values()):
            # This SDK emits the same all-zero counters when the provider omitted usage.
            return {"available": False, "state": "zero_or_unreported", **source}
        return {"available": True, "state": "observed", **source, "sdk_tokens": tokens}

    def archived_history(self, protocol: Path, *, cwd: Path, offset: int,
                         limit: int, revision: str | None) -> dict:
        return native_history_page(protocol, cwd=cwd, offset=offset, limit=limit, revision=revision)


class CommandBackend(AgentBackend):
    authentication = "external"
    guidance = ("Verify the configured command's credentials and protocol separately; doctor does not execute arbitrary argv.",)

    def validate_binding(self, role: str, *, formal: bool = False) -> None:
        super().validate_binding(role, formal=formal)
        if ("protocol" in self.binding and not set(components.ROLE_CAPABILITIES[role]) <=
                set(self.binding.get("capabilities", []))):
            raise ValueError(f"Command lacks capabilities for {role}: {components.ROLE_CAPABILITIES[role]}")
        if formal and self.binding.get("protocol") != "stage-json":
            raise ValueError("Formal stages require command protocol stage-json and capabilities")

    def executable(self) -> str:
        return self.binding["argv"][0]

    def command(self, request: Invocation) -> tuple[list[str], str]:
        stdin = request.prompt
        if self.binding.get("protocol") == "stage-json":
            stdin = json.dumps({"schema_version": 1, "role": request.role, "prompt": request.prompt,
                                "result_schema": request.schema}, ensure_ascii=False)
        return self.binding["argv"], stdin


class _HeadlessCliBackend(AgentBackend):
    default_executable: str

    def executable(self) -> str:
        return self.binding.get("executable", self.default_executable)

    def check_invocation(self) -> None:
        if sys.platform != "linux":
            raise ValueError(f"{self.binding['tool']} native invocation requires Linux or WSL2")

    def probe_commands(self, cwd: Path) -> list[tuple[str, list[str]]]:
        return [("version", [processes.resolve_program(self.executable(), cwd), "--version"])]


_AGY_TEXT_ONLY_EVENTS = frozenset({"init", "result", "step_update"})
_AGY_TEXT_ONLY_STEP_TYPES = frozenset({"user_input", "agent_response", "finish", "thinking", "reasoning"})
_AGY_READONLY_TOOLS_STEP_TYPES = _AGY_TEXT_ONLY_STEP_TYPES | frozenset({"tool"})
_AGY_READONLY_ALLOWED_TOOLS = frozenset(
    {
        "read_file",
        "run_command",
        "list_dir",
        "find_by_name",
        "grep_search",
        "view_file",
        "view_file_outline",
        "view_code_item",
        "glob",
        "grep",
        "ls",
        "finish",
    }
)
_AGY_ISOLATED_EXEC_CODE = (
    "import os, shutil, subprocess, sys\n"
    "home, tmp = sys.argv[1], sys.argv[2]\n"
    "for key in list(os.environ):\n"
    "    if key.startswith('ANTIGRAVITY_') or key == 'ERGORA_A2A_PEER_TOKEN':\n"
    "        os.environ.pop(key, None)\n"
    "os.environ['HOME'] = home\n"
    "os.environ['TMPDIR'] = os.environ['TMP'] = os.environ['TEMP'] = tmp\n"
    "os.environ['XDG_CONFIG_HOME'] = os.path.join(home, '.config')\n"
    "os.environ['XDG_CACHE_HOME'] = os.path.join(home, '.cache')\n"
    "os.environ['XDG_DATA_HOME'] = os.path.join(home, '.local', 'share')\n"
    "os.environ['XDG_STATE_HOME'] = os.path.join(home, '.local', 'state')\n"
    "try:\n"
    "    raise SystemExit(subprocess.run(sys.argv[3:]).returncode)\n"
    "finally:\n"
    "    for target in (home, tmp):\n"
    "        try:\n"
    "            shutil.rmtree(target, ignore_errors=True)\n"
    "        except Exception:\n"
    "            pass\n"
)
_AGY_ISOLATED_HOME_SETTINGS = json.dumps(
    {"enableTerminalSandbox": False, "toolPermission": "always-proceed"},
    separators=(",", ":"),
) + "\n"
_AGY_AUTH_FILENAMES = ("antigravity-oauth-token", "installation_id")
_AGY_AUTH_MAX_BYTES = 1024 * 1024
_AGY_SCRATCH_PREFIX = "ergora-agy-ro-"
_AGY_WORKSPACE_CUSTOMIZATION_DIRS = (".agents", ".agent", "_agents", "_agent")
_AGY_WORKSPACE_FORBIDDEN_CUSTOMIZATION_ENTRIES = (
    "config.json",
    "hooks.json",
    "plugins",
    "plugins.json",
    "plugins.txt",
    "agents",
    "agents.json",
    "agents.txt",
    "skills.json",
    "skills.txt",
    "rules.json",
    "workflows.json",
    "mcp_config.json",
    "sidecars",
    "sidecars.json",
)
_AGY_WORKSPACE_FORBIDDEN_GEMINI_ENTRIES = (
    "config.json",
    "settings.json",
    "config",
    "antigravity-cli",
    "hooks.json",
    "mcp_config.json",
    "plugins",
    "plugins.json",
    "plugins.txt",
    "agents",
    "agents.json",
    "agents.txt",
    "skills.json",
    "skills.txt",
    "rules.json",
    "workflows.json",
    "sidecars",
    "sidecars.json",
)
_AGY_TEXT_ONLY_SETTINGS = json.dumps(
    {
        "permissions": {
            "deny": [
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
            ]
        }
    },
    separators=(",", ":"),
)
_AGY_READONLY_TOOLS_SETTINGS = json.dumps(
    {
        "permissions": {
            "deny": [
                "write_file(*)",
                "write_file(/)",
                "mcp(*)",
                "read_url(*)",
                "download_url(*)",
                "execute_url(*)",
                "unsandboxed(*)",
            ]
        }
    },
    separators=(",", ":"),
)
_AGY_TEXT_ONLY_HOOK_SCRIPT = (
    "import json, sys\n"
    "try:\n"
    "    payload = json.loads(sys.stdin.read())\n"
    "except Exception:\n"
    "    payload = None\n"
    "tool_call = payload.get('toolCall') if isinstance(payload, dict) else None\n"
    "name = tool_call.get('name') if isinstance(tool_call, dict) else None\n"
    "if isinstance(name, str) and name == 'finish':\n"
    "    print(json.dumps({'decision': 'allow'}))\n"
    "else:\n"
    "    print(json.dumps({'decision': 'deny', 'reason': 'Ergora text-only mode forbids all external tools'}))\n"
)


def _write_exclusive_text(path_or_name: Path | str, content: str, *, dir_fd: int | None = None) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    fd = os.open(path_or_name, flags, 0o600, dir_fd=dir_fd)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
    except OSError:
        with suppress(OSError):
            os.unlink(path_or_name, dir_fd=dir_fd)
        raise


def _agy_hook_config_json(hook_script: Path) -> str:
    command = f"{shlex.quote(sys.executable)} -I {shlex.quote(str(hook_script))}"
    config = {
        "ergora-text-only-deny": {
            "PreToolUse": [
                {
                    "matcher": "*",
                    "hooks": [{"type": "command", "command": command, "timeout": 5}],
                }
            ]
        }
    }
    return json.dumps(config, indent=2) + "\n"


def _require_real_directory(path: Path, label: str) -> Path:
    dir_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    try:
        fd = os.open(path, dir_flags)
    except OSError as error:
        raise ValueError(f"Antigravity {label} requires an existing non-symlink directory") from error
    os.close(fd)
    return path.resolve()


def _reject_workspace_entries(parent_fd: int, dirname: str, forbidden: tuple[str, ...]) -> None:
    try:
        entry_stat = os.lstat(dirname, dir_fd=parent_fd)
    except FileNotFoundError:
        return
    if stat.S_ISLNK(entry_stat.st_mode):
        raise ValueError(f"Antigravity readonly-tools refuses symlink workspace customization path: {dirname}")
    if not stat.S_ISDIR(entry_stat.st_mode):
        return
    sub_fd = os.open(dirname, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
    try:
        for name in forbidden:
            try:
                os.lstat(name, dir_fd=sub_fd)
            except FileNotFoundError:
                continue
            raise ValueError(
                f"Antigravity readonly-tools refuses active workspace customization entry: {dirname}/{name}"
            )
    finally:
        os.close(sub_fd)


def _reject_workspace_active_customizations(ws_root: Path) -> None:
    ws_fd = os.open(ws_root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for dirname in _AGY_WORKSPACE_CUSTOMIZATION_DIRS:
            _reject_workspace_entries(ws_fd, dirname, _AGY_WORKSPACE_FORBIDDEN_CUSTOMIZATION_ENTRIES)
        _reject_workspace_entries(ws_fd, ".gemini", _AGY_WORKSPACE_FORBIDDEN_GEMINI_ENTRIES)
    finally:
        os.close(ws_fd)


def _link_regular_auth_file(host_cli_fd: int, host_cli: Path, filename: str, dest_dir: Path) -> Path | None:
    try:
        src_fd = os.open(filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=host_cli_fd)
    except FileNotFoundError:
        return None
    except OSError as error:
        raise ValueError(f"Antigravity readonly-tools refuses non-regular auth entry: {filename}") from error
    try:
        st = os.fstat(src_fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > _AGY_AUTH_MAX_BYTES:
            raise ValueError(f"Antigravity readonly-tools refuses invalid auth file: {filename}")
    finally:
        os.close(src_fd)
    resolved = host_cli / filename
    os.symlink(resolved, dest_dir / filename)
    return resolved


def _stage_isolated_agy_home(iso_home: Path) -> list[Path]:
    iso_gemini = iso_home / ".gemini"
    iso_cli = iso_gemini / "antigravity-cli"
    os.mkdir(iso_gemini, 0o700)
    os.mkdir(iso_cli, 0o700)
    # Disable agy's internal bwrap probe in headless print mode; Linux Landlock LSM,
    # session --settings permissions.deny, and post-run audit enforce the read-only boundary.
    _write_exclusive_text(iso_cli / "settings.json", _AGY_ISOLATED_HOME_SETTINGS)
    dir_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    host_gemini = Path.home() / ".gemini"
    try:
        host_gemini_fd = os.open(host_gemini, dir_flags)
    except OSError:
        return []
    try:
        try:
            host_cli_fd = os.open("antigravity-cli", dir_flags, dir_fd=host_gemini_fd)
        except OSError:
            return []
        try:
            host_cli = (host_gemini / "antigravity-cli").resolve()
            readonly_auth: list[Path] = []
            for filename in _AGY_AUTH_FILENAMES:
                linked = _link_regular_auth_file(host_cli_fd, host_cli, filename, iso_cli)
                if linked is not None:
                    readonly_auth.append(linked)
            return readonly_auth
        finally:
            os.close(host_cli_fd)
    finally:
        os.close(host_gemini_fd)


def _resolve_readonly_executable(executable: str, ws_root: Path, protocol_root: Path) -> Path:
    is_bare = os.sep not in executable and not executable.startswith("~")
    if is_bare:
        located = shutil.which(executable)
        if not located:
            raise ValueError(f"Antigravity readonly-tools executable could not be resolved: {executable!r}")
        resolved = Path(located).expanduser().resolve()
    else:
        try:
            expanded = Path(executable).expanduser()
        except (OSError, RuntimeError, ValueError) as error:
            raise ValueError(f"Antigravity readonly-tools executable path is invalid: {executable!r}") from error
        resolved = (expanded if expanded.is_absolute() else ws_root / expanded).resolve()
    if not resolved.exists() or not resolved.is_file() or not os.access(resolved, os.X_OK):
        raise ValueError(f"Antigravity readonly-tools executable is not an existing executable file: {executable!r}")
    if resolved == protocol_root or resolved.is_relative_to(protocol_root):
        raise ValueError("Antigravity readonly-tools executable must not reside inside the protocol directory")
    if is_bare and (resolved == ws_root or resolved.is_relative_to(ws_root)):
        raise ValueError("Antigravity readonly-tools refuses bare executable resolved inside the workspace")
    return resolved


def _open_scratch_dir_fd(name: str | Path, *, dir_fd: int | None = None) -> int | None:
    o_cloexec = getattr(os, "O_CLOEXEC", 0)
    o_nonblock = getattr(os, "O_NONBLOCK", 0)
    dir_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | o_nonblock | o_cloexec
    try:
        fd = os.open(name, dir_flags) if dir_fd is None else os.open(name, dir_flags, dir_fd=dir_fd)
    except PermissionError:
        o_path = getattr(os, "O_PATH", 0)
        if not o_path:
            return None
        path_flags = o_path | os.O_DIRECTORY | os.O_NOFOLLOW | o_cloexec
        try:
            pfd = os.open(name, path_flags) if dir_fd is None else os.open(name, path_flags, dir_fd=dir_fd)
        except OSError:
            return None
        try:
            proc_fd = f"/proc/self/fd/{pfd}"
            os.chmod(proc_fd, 0o700)
            fd = os.open(proc_fd, os.O_RDONLY | os.O_DIRECTORY | o_nonblock | o_cloexec)
        except OSError:
            return None
        finally:
            os.close(pfd)
    except OSError:
        return None
    try:
        with suppress(OSError):
            os.fchmod(fd, 0o700)
    except BaseException:
        os.close(fd)
        raise
    return fd


def _ascend_scratch_dir(cur_fd: int, parent_st: os.stat_result, child_name: str, up_flags: int) -> int | None:
    try:
        up_fd = os.open("..", up_flags, dir_fd=cur_fd)
    except OSError:
        return None
    finally:
        os.close(cur_fd)
    try:
        if not os.path.samestat(parent_st, os.fstat(up_fd)):
            os.close(up_fd)
            return None
        with suppress(OSError):
            os.rmdir(child_name, dir_fd=up_fd)
    except OSError:
        os.close(up_fd)
        return None
    except BaseException:
        os.close(up_fd)
        raise
    return up_fd


def _descend_scratch_dir(cur_fd: int, name: str) -> tuple[int, os.stat_result, list[str]] | None:
    child_fd = _open_scratch_dir_fd(name, dir_fd=cur_fd)
    if child_fd is None:
        with suppress(OSError):
            os.rmdir(name, dir_fd=cur_fd)
        return None
    try:
        cur_st = os.fstat(cur_fd)
        child_names = os.listdir(child_fd)
    except OSError:
        os.close(child_fd)
        return None
    except BaseException:
        os.close(child_fd)
        raise
    return child_fd, cur_st, child_names


def _clear_scratch_dir_fd(root_fd: int) -> None:
    """Iteratively clear a scratch directory tree using O(1) open file descriptors."""
    up_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
    cur_fd: int | None = root_fd
    try:
        stack: list[tuple[os.stat_result, Iterator[str], str]] = []
        pending: Iterator[str] = iter(os.listdir(cur_fd))
        while cur_fd is not None:
            name = next(pending, None)
            if name is None:
                if not stack:
                    return
                parent_st, parent_pending, child_name = stack.pop()
                old_fd, cur_fd = cur_fd, None
                cur_fd = _ascend_scratch_dir(old_fd, parent_st, child_name, up_flags)
                pending = parent_pending
                continue
            try:
                entry_st = os.lstat(name, dir_fd=cur_fd)
            except OSError:
                continue
            if not stat.S_ISDIR(entry_st.st_mode):
                with suppress(OSError):
                    os.unlink(name, dir_fd=cur_fd)
                continue
            descended = _descend_scratch_dir(cur_fd, name)
            if descended is None:
                continue
            child_fd, cur_st, child_names = descended
            old_fd, cur_fd = cur_fd, child_fd
            os.close(old_fd)
            stack.append((cur_st, pending, name))
            pending = iter(child_names)
    except OSError:
        return
    finally:
        if cur_fd is not None:
            os.close(cur_fd)


def _rmtree_readonly_scratch(scratch: Path) -> None:
    root_fd = _open_scratch_dir_fd(scratch)
    if root_fd is not None:
        _clear_scratch_dir_fd(root_fd)
    with suppress(OSError):
        os.rmdir(scratch)


def _remove_readonly_scratch_dir(
    scratch: Path,
    protocol_root: Path,
    cwd: Path | None = None,
    *,
    require_tempdir_parent: bool = False,
) -> None:
    if not scratch.is_absolute() or not scratch.name.startswith(_AGY_SCRATCH_PREFIX):
        return
    with suppress(OSError):
        if scratch.is_symlink() or not scratch.is_dir():
            return
        resolved_scratch = scratch.resolve()
        if resolved_scratch != scratch:
            return
        if require_tempdir_parent and resolved_scratch.parent != Path(tempfile.gettempdir()).resolve():
            return
        resolved_protocol = protocol_root.resolve()
        if resolved_scratch == resolved_protocol or resolved_scratch.is_relative_to(resolved_protocol) or resolved_protocol.is_relative_to(resolved_scratch):
            return
        if cwd is not None:
            resolved_cwd = cwd.resolve()
            if resolved_scratch == resolved_cwd or resolved_scratch.is_relative_to(resolved_cwd) or resolved_cwd.is_relative_to(resolved_scratch):
                return
        _rmtree_readonly_scratch(resolved_scratch)


def _cleanup_readonly_scratch(protocol_root: Path, cwd: Path | None = None) -> None:
    policy_file = protocol_root / "landlock-readonly.json"
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with suppress(OSError, ValueError):
        fd = os.open(policy_file, flags)
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_size > _AGY_AUTH_MAX_BYTES:
                return
            with os.fdopen(fd, "rb") as stream:
                fd = -1
                raw = stream.read(_AGY_AUTH_MAX_BYTES + 1)
        finally:
            if fd >= 0:
                os.close(fd)
        if len(raw) > _AGY_AUTH_MAX_BYTES:
            return
        saved = json.loads(raw.decode("utf-8"))
        workspace = saved.get("workspace") if isinstance(saved, dict) else None
        if isinstance(workspace, str):
            _remove_readonly_scratch_dir(Path(workspace), protocol_root, cwd, require_tempdir_parent=True)


def _check_readonly_path_boundaries(ws_root: Path, protocol_root: Path, writable_paths: tuple[Path, ...]) -> None:
    if ws_root == protocol_root or ws_root.is_relative_to(protocol_root) or protocol_root.is_relative_to(ws_root):
        raise ValueError("Antigravity readonly-tools workspace must not overlap with the protocol directory")
    home_root = Path.home().resolve()
    if ws_root == home_root or home_root.is_relative_to(ws_root):
        raise ValueError("Antigravity readonly-tools workspace must not be or contain the user home directory")
    for writable in writable_paths:
        if ws_root == writable or ws_root.is_relative_to(writable) or writable.is_relative_to(ws_root):
            raise ValueError("Antigravity readonly-tools workspace must not overlap with a writable runtime directory")


def _audit_readonly_tool_step(step: dict) -> None:
    tool_name = step.get("tool_name")
    if not isinstance(tool_name, str) or not tool_name.strip():
        raise ValueError("Antigravity readonly-tools tool step is missing a valid tool_name")
    tool_info = step.get("tool_info")
    if tool_info is not None and not isinstance(tool_info, dict):
        raise ValueError("Antigravity readonly-tools tool step has malformed tool_info")
    if isinstance(tool_info, dict) and "name" in tool_info and tool_info["name"] != tool_name:
        raise ValueError("Antigravity readonly-tools tool step has conflicting tool_name and tool_info.name")
    if tool_name not in _AGY_READONLY_ALLOWED_TOOLS:
        raise ValueError(f"Antigravity readonly-tools call invoked disallowed tool: {tool_name!r}")


class AntigravityBackend(_HeadlessCliBackend):
    default_executable = "agy"
    invocation_modes = ("native", "text-only", "readonly-tools")
    guidance = ("Sign in interactively with agy before a headless call.",
                "The native sandbox is requested and requires host namespace support. Check actual edits and test results.")

    def __init__(self, binding: dict, options: dict | None = None) -> None:
        super().__init__(binding, options or {})
        self._readonly_scratches: dict[Path, Path] = {}

    def check_invocation(self) -> None:
        super().check_invocation()
        if "effort" in self.binding:
            self._validate_effort_value(self.binding["effort"])

    def check_mode(self, mode: str) -> None:
        super().check_mode(mode)
        if mode == "readonly-tools":
            if sys.platform != "linux":
                raise ValueError("Antigravity CLI readonly-tools mode requires Linux or WSL2")
            probe = landlock.probe_landlock()
            if not probe.supported:
                raise ValueError(f"Antigravity CLI readonly-tools mode requires Linux Landlock LSM: {probe.reason}")

    def composition_policy(self, mode: str) -> dict:
        if mode == "readonly-tools":
            return self._readonly_tools_policy()
        if mode != "text-only":
            raise ValueError(f"{self.binding['tool']} has no composition capability contract for {mode}")
        policy = _restricted_policy(
            mode,
            [],
            "Native Antigravity CLI authentication; not checked",
            {
                "status": "advisory",
                "requested": "native-sandbox",
                "effective": None,
                "scope": "Native --sandbox requested; host namespace support required",
            },
        )
        policy.update(
            ambient_configuration=(
                "slash commands disabled via --disable-slash-commands; pre-tool deny hook installed in "
                "isolated cwd and permissions denied via session-only --settings; native account session remains active"
            ),
            model_tools=(
                "agy CLI has no pre-execution tool-disable flag; enforces pre-execution .agents/hooks.json "
                "PreToolUse deny hook (allowing only finish) and session-only --settings permissions.deny rules "
                "alongside --sandbox, --disable-slash-commands, isolated working directory, and fail-closed "
                "post-run stream audit"
            ),
            native_errors="Any non-SUCCESS status or disallowed/malformed stream event rejects this call; no implicit retry",
        )
        return policy

    @staticmethod
    def _readonly_tools_policy() -> dict:
        probe = landlock.probe_landlock()
        sandbox_status = "enforced" if probe.supported else "unsupported"
        policy = _restricted_policy(
            "readonly-tools",
            sorted(_AGY_READONLY_ALLOWED_TOOLS),
            "Native Antigravity CLI authentication staged into isolated per-call HOME; not checked",
            {
                "status": sandbox_status,
                "requested": "landlock-workspace-readonly",
                "effective": f"landlock-abi-v{probe.abi_version}" if probe.supported else None,
                "scope": (
                    "Linux Landlock LSM enforces read-only workspace access without isolating networking; "
                    "only isolated per-call scratch/home/tmp and PTY devices (/dev/ptmx, /dev/pts; same-user "
                    "PTY visibility required by agy run_command) are writable; host ~/.gemini is never writable"
                ),
            },
        )
        policy.update(
            ambient_configuration=(
                "slash commands disabled via --disable-slash-commands; inherited ANTIGRAVITY_* env vars stripped; "
                "per-call temporary HOME outside protocol/state stages read-only auth links without host ~/.gemini "
                "write access; active workspace config.json/hooks/plugins/MCP/sidecars/settings entries are rejected "
                "fail-closed; session-only --settings denies write_file, mcp, read_url, download_url, execute_url, "
                "and unsandboxed rules without writing into the workspace"
            ),
            host_isolation=(
                f"Linux Landlock LSM filesystem read-only workspace (ABI v{probe.abi_version}); network unrestricted; "
                "same-user /dev/pts PTY access required by agy run_command"
                if probe.supported
                else "unsupported (Linux Landlock LSM required)"
            ),
            model_tools=(
                "read-only inspection tools and read-only shell commands are permitted inside a Linux Landlock "
                "LSM read-only workspace alongside isolated per-call HOME/TMPDIR, workspace hook/plugin/MCP "
                "rejection, session-only --settings write/MCP/URL deny rules, and fail-closed post-run audit"
            ),
            native_errors="Any non-SUCCESS status or disallowed/malformed tool or stream event rejects this call; no implicit retry",
        )
        policy["capabilities"].update(
            workspace_read={
                "status": sandbox_status,
                "effective": "read-only workspace enforced by Linux Landlock LSM" if probe.supported else [],
            },
            write={
                "status": "unsupported",
                "effective": [],
                "scope": (
                    "workspace writes denied by Linux Landlock LSM and session --settings write_file deny rules"
                    if probe.supported
                    else "Linux Landlock LSM unsupported on this host"
                ),
            },
            shell={
                "status": sandbox_status,
                "effective": (
                    "read-only commands permitted inside Linux Landlock LSM read-only workspace"
                    if probe.supported
                    else False
                ),
            },
            tool_network_origins={
                "status": "advisory",
                "effective": "URL and MCP tools denied via session --settings and post-run audit; shell egress is not isolated",
            },
            host_isolation={
                "status": sandbox_status,
                "effective": (
                    f"Linux Landlock LSM ABI v{probe.abi_version} filesystem restriction; network unrestricted; "
                    "same-user /dev/pts PTY access required by agy run_command"
                    if probe.supported
                    else "Linux Landlock LSM unsupported on this host"
                ),
            },
        )
        return policy

    @staticmethod
    def _validate_model_value(model: str) -> str:
        if not model or model != model.strip() or model.startswith("-") or any(ch in model for ch in ("\r", "\n", "\0")):
            raise ValueError("Antigravity model ID must not start with '-' or contain leading/trailing whitespace or newlines")
        return model

    @staticmethod
    def _validate_effort_value(effort: object) -> str:
        spec = components.tool_effort_spec("antigravity-cli")
        if spec is None:
            raise ValueError("Antigravity CLI effort configuration is unavailable")
        _, supported = spec
        if not isinstance(effort, str) or effort not in supported:
            raise ValueError(
                f"Antigravity CLI effort {effort!r} is not supported; choose one of {', '.join(supported)}"
            )
        return effort

    @staticmethod
    def _install_text_only_hook(request: Invocation) -> None:
        if sys.platform != "linux":
            raise ValueError("Antigravity CLI text-only hooks require Linux or WSL2")
        hook_script = request.protocol.resolve() / "agy-text-only-hook.py"
        config_json = _agy_hook_config_json(hook_script)
        dir_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        try:
            cwd_fd = os.open(request.cwd, dir_flags)
        except OSError as error:
            raise ValueError(
                "Antigravity text-only mode requires an existing non-symlink working directory"
            ) from error
        try:
            if os.listdir(cwd_fd):
                raise ValueError("Antigravity text-only mode requires an empty isolated working directory")
            os.mkdir(".agents", 0o700, dir_fd=cwd_fd)
            script_created = False
            try:
                agents_fd = os.open(".agents", dir_flags, dir_fd=cwd_fd)
                try:
                    _write_exclusive_text(hook_script, _AGY_TEXT_ONLY_HOOK_SCRIPT)
                    script_created = True
                    _write_exclusive_text("hooks.json", config_json, dir_fd=agents_fd)
                finally:
                    os.close(agents_fd)
            except OSError as error:
                if script_created:
                    with suppress(OSError):
                        hook_script.unlink()
                with suppress(OSError):
                    os.rmdir(".agents", dir_fd=cwd_fd)
                raise ValueError("Failed to install Antigravity text-only hooks safely") from error
        finally:
            os.close(cwd_fd)

    def _prepare_readonly_tools(self, request: Invocation, agy_argv: list[str]) -> list[str]:
        self.check_mode("readonly-tools")
        ws_root = _require_real_directory(request.cwd, "readonly-tools working directory")
        protocol_root = _require_real_directory(request.protocol, "readonly-tools protocol directory")
        _check_readonly_path_boundaries(ws_root, protocol_root, ())
        _reject_workspace_active_customizations(ws_root)
        resolved_exe = _resolve_readonly_executable(self.executable(), ws_root, protocol_root)
        if landlock.__file__ is None:
            raise ValueError("Antigravity readonly-tools requires a file-backed Landlock launcher module")
        landlock_script = Path(landlock.__file__).resolve()

        extra_writable: list[Path] = []
        for device_path in (Path("/dev/ptmx"), Path("/dev/pts")):
            if device_path.exists():
                resolved_device = device_path.resolve()
                if resolved_device not in extra_writable:
                    extra_writable.append(resolved_device)

        scratch = Path(tempfile.mkdtemp(prefix=_AGY_SCRATCH_PREFIX)).resolve()
        policy_file = protocol_root / "landlock-readonly.json"
        policy_written = False
        try:
            os.chmod(scratch, 0o700)
            iso_home = scratch / "home"
            tmp_dir = scratch / "tmp"
            protocol_parent = protocol_root.parent
            overlaps_protocol_parent = protocol_parent != Path("/tmp").resolve() and scratch.parent == protocol_parent
            if (
                scratch == protocol_root
                or scratch.is_relative_to(protocol_root)
                or protocol_root.is_relative_to(scratch)
                or overlaps_protocol_parent
            ):
                raise ValueError("Antigravity readonly-tools scratch directory must not overlap with the protocol directory")
            os.mkdir(iso_home, 0o700)
            os.mkdir(tmp_dir, 0o700)
            readonly_auth = _stage_isolated_agy_home(iso_home)
            policy = landlock.build_policy(
                "landlock-workspace",
                workspace=scratch,
                extra_writable_paths=extra_writable,
                extra_readonly_paths=[ws_root, resolved_exe, *readonly_auth],
            )
            _check_readonly_path_boundaries(ws_root, protocol_root, policy.writable_paths)
            _write_exclusive_text(policy_file, json.dumps(policy.to_dict(), indent=2, sort_keys=True) + "\n")
            policy_written = True
        except BaseException:
            _rmtree_readonly_scratch(scratch)
            if policy_written:
                with suppress(OSError):
                    policy_file.unlink()
            raise
        self._readonly_scratches[protocol_root] = scratch

        pinned_argv = [str(resolved_exe), *agy_argv[1:]]
        isolated_exec = [
            sys.executable,
            "-I",
            "-c",
            _AGY_ISOLATED_EXEC_CODE,
            str(iso_home),
            str(tmp_dir),
            *pinned_argv,
        ]
        return [
            sys.executable,
            "-I",
            str(landlock_script),
            "--policy-json",
            str(policy_file),
            "--",
            *isolated_exec,
        ]

    def command(self, request: Invocation) -> tuple[list[str], str]:
        argv = [self.executable(), "--input-format", "stream-json", "--output-format", "stream-json"]
        if request.mode != "readonly-tools":
            argv.append("--sandbox")
        if request.mode == "text-only":
            self._install_text_only_hook(request)
            argv.extend(("--disable-slash-commands", "--settings", _AGY_TEXT_ONLY_SETTINGS))
        elif request.mode == "readonly-tools":
            argv.extend(("--disable-slash-commands", "--settings", _AGY_READONLY_TOOLS_SETTINGS))
        if "model" in self.binding:
            argv.append(f"--model={self._validate_model_value(self.binding['model'])}")
        if "effort" in self.binding:
            argv.extend(("--effort", self._validate_effort_value(self.binding["effort"])))
        if request.schema is not None:
            argv.extend(("--json-schema", json.dumps(request.schema)))
        if request.mode == "readonly-tools":
            argv = self._prepare_readonly_tools(request, argv)
        message = {"event": "user", "message": {"content": request.prompt}}
        return argv, json.dumps(message, ensure_ascii=False) + "\n"

    @staticmethod
    def _audit_step_entry(step: object, identity: str, request: Invocation, allowed_steps: frozenset[str]) -> str:
        if not isinstance(step, dict):
            raise ValueError("Antigravity emitted a malformed step_update event")
        step_cid = step.get("conversation_id")
        if step_cid is not None and step_cid != identity:
            raise ValueError("Antigravity step_update belongs to an unknown conversation")
        step_type = step.get("step_type")
        if not isinstance(step_type, str) or not step_type.strip():
            raise ValueError("Antigravity step_update is missing a valid step_type")
        restricted = request.mode in ("text-only", "readonly-tools")
        if restricted and step_type not in allowed_steps:
            raise ValueError(f"Antigravity {request.mode} call executed disallowed step: {step_type}")
        if request.mode == "readonly-tools" and step_type == "tool":
            _audit_readonly_tool_step(step)
        elif restricted and (step.get("tool_name") is not None or step.get("tool_info") is not None):
            raise ValueError(f"Antigravity {request.mode} non-tool step carried unexpected tool metadata")
        return step_type

    @classmethod
    def _audit_steps(cls, events: list[dict], identity: str, request: Invocation) -> list[str]:
        restricted = request.mode in ("text-only", "readonly-tools")
        allowed_steps = _AGY_READONLY_TOOLS_STEP_TYPES if request.mode == "readonly-tools" else _AGY_TEXT_ONLY_STEP_TYPES
        step_types: list[str] = []
        for event in events:
            top_cid = event.get("conversation_id")
            if top_cid is not None and top_cid != identity:
                raise ValueError("Antigravity event belongs to an unknown conversation")
            kind = event.get("event")
            if restricted and kind not in _AGY_TEXT_ONLY_EVENTS:
                raise ValueError(f"Antigravity {request.mode} call emitted disallowed event: {kind!r}")
            if kind == "step_update":
                step_types.append(cls._audit_step_entry(event.get("step_update"), identity, request, allowed_steps))
        return step_types

    def cleanup_invocation(self, request: Invocation) -> None:
        if request.mode != "readonly-tools":
            return
        protocol_root = request.protocol.resolve()
        tracked = self._readonly_scratches.pop(protocol_root, None)
        if tracked is not None:
            _remove_readonly_scratch_dir(tracked, protocol_root, request.cwd)
        _cleanup_readonly_scratch(protocol_root, request.cwd)

    @classmethod
    def _terminal(cls, output: Path, request: Invocation) -> dict:
        if request.mode == "readonly-tools":
            _cleanup_readonly_scratch(request.protocol.resolve(), request.cwd)
        events = list(_events(output))
        opening, terminal = _headless_turn(events, "event", "init", "result")
        init = opening.get("init")
        _check_headless_cwd(init.get("cwd") if isinstance(init, dict) else None, request.cwd)
        result = terminal.get("result")
        identity = opening.get("conversation_id")
        if not isinstance(identity, str) or not identity or not isinstance(result, dict) or result.get("conversation_id") != identity:
            raise ValueError("Antigravity result belongs to an unknown conversation")
        if result.get("status") != "SUCCESS":
            raise ValueError("Antigravity did not report a successful turn; see native stdout and stderr")
        step_types = cls._audit_steps(events, identity, request)
        if request.mode in ("text-only", "readonly-tools") and not step_types:
            raise ValueError(f"Antigravity {request.mode} call emitted no auditable step_update events")
        turns = result.get("num_turns")
        internal_schema_turn = (
            turns == 2
            and request.schema is not None
            and isinstance(result.get("structured_output"), dict)
            and "finish" in step_types
            and step_types.count("user_input") <= 2
        )
        if type(turns) is not int or (turns != 1 and not internal_schema_turn):
            raise ValueError("Antigravity did not report exactly one user turn")
        return result

    def read_result(self, output: Path, request: Invocation) -> dict:
        return cast(dict, self._terminal(output, request).get("structured_output"))

    def validate_native_completion(self, output: Path, request: Invocation) -> None:
        response = self._terminal(output, request).get("response")
        if not isinstance(response, str) or not response.strip():
            raise ValueError("Antigravity final response is empty")


class DeepSeekCliBackend(_HeadlessCliBackend):
    default_executable = "dsh"
    guidance = ("Configure the default model and headless credentials in DeepSeek Harness.",
                "The headless profile runs with workspace-write and uses the native approval policy.")

    def command(self, request: Invocation) -> tuple[list[str], str]:
        prompt = request.prompt
        if request.schema is not None:
            prompt += ("\n\nReturn only the final JSON object, without Markdown, matching this JSON Schema:\n"
                       + json.dumps(request.schema, ensure_ascii=False))
        # User profile layers can replace the runner's entire config row. Restore the original
        # startup links in the final CLI overlay, keeping the other deployment rows selected.
        overlay = request.protocol.resolve() / "dsh-headless.patch.yml"
        overlay.write_text(
            "- id: headless-runner\n"
            "  inject: [headlessStartup]\n"
            "  config:\n"
            "    task: !!js ctx.headlessStartup.task\n"
            "    sessionId: !!js ctx.headlessStartup.sessionId\n"
            "    json: !!js ctx.headlessStartup.json\n",
            encoding="utf-8", newline="\n",
        )
        return [self.executable(), "--profile", "headless", "--patch", str(overlay),
                "--permission-mode", "workspace-write", "--json", "-"], prompt

    @staticmethod
    def _stream(output: Path) -> Iterator[object]:
        session_opened = False
        observed_turns: set[int] = set()
        active_turn = None
        last_reason = None
        finished = False
        for event in _events(output):
            if not isinstance(event, dict):
                raise ValueError("Headless output contains an invalid event")
            kind = event.get("type")
            if kind == "error":
                raise ValueError("DeepSeek CLI reported a fatal error; see native stdout and stderr")
            if finished:
                raise ValueError("DeepSeek CLI reported data after the final event")
            if kind == "session":
                session_opened = True
            elif kind == "status":
                if not session_opened:
                    raise ValueError("DeepSeek CLI reported status before opening the native session")
                phase, turn = event.get("phase"), event.get("turn")
                if phase == "turn_start":
                    if active_turn is not None or type(turn) is not int or turn in observed_turns:
                        raise ValueError("DeepSeek CLI reported an unexpected turn start")
                    observed_turns.add(turn)
                    active_turn = turn
                elif phase == "turn_end":
                    if active_turn is None or type(turn) is not int or turn != active_turn:
                        raise ValueError("DeepSeek CLI reported an unexpected turn end")
                    active_turn = None
                    last_reason = event.get("reason")
            elif kind == "final":
                if active_turn is not None or not isinstance(last_reason, dict) or event.get("reason") != last_reason:
                    raise ValueError("DeepSeek CLI final reason disagrees with the last completed native turn")
                finished = True
            yield event

    @staticmethod
    def _answer(output: Path, request: Invocation) -> str:
        opening, terminal = _headless_turn(DeepSeekCliBackend._stream(output), "type", "session", "final")
        _check_headless_cwd(opening.get("cwd"), request.cwd)
        identity = opening.get("sessionId")
        if not isinstance(identity, str) or not identity or terminal.get("sessionId") != identity:
            raise ValueError("DeepSeek CLI result belongs to an unknown session")
        reason = terminal.get("reason")
        if not isinstance(reason, dict) or reason.get("kind") != "completed":
            raise ValueError("DeepSeek CLI did not report a completed turn; see native stdout and stderr")
        answer = terminal.get("text")
        if not isinstance(answer, str) or not answer.strip():
            raise ValueError("DeepSeek CLI final response is empty")
        return answer

    def read_result(self, output: Path, request: Invocation) -> dict:
        return parse_json(self._answer(output, request), "DeepSeek CLI final response", finite=True, bounded=True)

    def validate_native_completion(self, output: Path, request: Invocation) -> None:
        self._answer(output, request)


_BACKENDS = {"codex": CodexBackend, "claude-code": ClaudeCodeBackend,
             "mini-swe-agent": MiniSweBackend, "deepseek-harness": DeepSeekHarnessBackend, "command": CommandBackend,
             "antigravity-cli": AntigravityBackend, "deepseek-cli": DeepSeekCliBackend}


def supported_modes(tool: str) -> tuple[str, ...]:
    """Read the registered backend's exact declared invocation modes without constructing it."""
    component = components.COMPONENTS.get(tool)
    if component is None or component.get("kind") != "agent":
        raise ValueError(f"Unknown agent backend: {tool!r}")
    implementation = component["implementation"]
    return _BACKENDS[implementation].invocation_modes


def supports_mode(tool: str, mode: str) -> bool:
    """Read the registered backend's mode declaration without constructing it."""
    return mode in supported_modes(tool)


def for_binding(binding: dict, configurations: dict | None = None) -> AgentBackend:
    implementation = components.COMPONENTS[binding["tool"]]["implementation"]
    return _BACKENDS[implementation](binding, (configurations or {}).get(implementation, {}))


def attach_inference_routing(admission: dict, *, mode: str, codex_config: Path | str | None = None) -> dict:
    """Attach read-only inference routing diagnostics to a composition admission report."""
    routing = for_binding(admission["binding"], {"codex": {"config": codex_config}}).inference_routing(mode)
    if routing is not None:
        admission["inference_routing"] = routing
    return admission
