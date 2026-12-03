"""Shared native Agent backend invocation contract."""

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path

from ergora.configuration import catalog as components
from ergora.configuration import validation as contracts
from ergora.runtime import processes

ReadonlyEvidenceFiles = tuple[tuple[str, bytes], ...]


def restricted_policy(mode: str, native_tools: list[str], credentials: str, sandbox: dict) -> dict:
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
    readonly_evidence_files: ReadonlyEvidenceFiles = ()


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

    def max_prompt_bytes(self, mode: str) -> int | None:
        """Return the adapter's compiled UTF-8 prompt limit for this mode, if defined."""
        return None

    def check_prompt_size(self, mode: str, prompt_bytes: int) -> None:
        """Check the complete compiled UTF-8 length against the selected mode's transport limit."""
        return None

    def check_readonly_evidence_files(self, mode: str, files: ReadonlyEvidenceFiles) -> None:
        """Require an explicit backend and mode with a per-call read-only evidence transport."""
        if type(files) is not tuple:
            raise ValueError("Read-only evidence files require an immutable tuple")
        if files:
            raise ValueError("Read-only evidence files require antigravity-cli in readonly-tools mode")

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
