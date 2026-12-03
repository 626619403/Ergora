"""DeepSeek Harness and headless CLI commands and results."""

import hashlib
import json
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

from ergora._paths import DATA_ROOT
from ergora.agents import native_sources
from ergora.agents.backend_adapters.base import AgentBackend, Invocation, restricted_policy
from ergora.agents.backend_adapters.headless import HeadlessCliBackend, check_headless_cwd, headless_turn, read_events
from ergora.data.drivers.deepseek import native_history_page
from ergora.definitions.bundles import parse_json
from ergora.runtime import processes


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

        base_url = self.binding["base_url"]
        if (not isinstance(base_url, str) or not base_url
                or any(ch.isspace() or ord(ch) < 0x20 or 0x7F <= ord(ch) <= 0x9F for ch in base_url)):
            raise ValueError("DeepSeek base_url requires HTTP(S), without whitespace or control characters")
        url = urlsplit(base_url)
        if (url.scheme not in ("http", "https") or not url.hostname
                or url.username is not None or url.password is not None or url.query or url.fragment):
            raise ValueError("DeepSeek base_url requires HTTP(S), without credentials, query or fragment")
        _ = url.port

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
        policy = restricted_policy(mode, [], "Only the named API environment credential; not checked",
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


class DeepSeekCliBackend(HeadlessCliBackend):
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
        for event in read_events(output):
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
        opening, terminal = headless_turn(DeepSeekCliBackend._stream(output), "type", "session", "final")
        check_headless_cwd(opening.get("cwd"), request.cwd)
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
