"""Antigravity CLI and restricted invocation policy."""

import json
import os
import re
import shlex
import shutil
import stat
import sys
import tempfile
from collections.abc import Iterator
from contextlib import suppress
from pathlib import Path
from typing import cast

from ergora.agents.backend_adapters.base import Invocation, ReadonlyEvidenceFiles, restricted_policy
from ergora.agents.backend_adapters.headless import HeadlessCliBackend, check_headless_cwd, headless_turn, read_events
from ergora.configuration import catalog as components
from ergora.runtime import landlock

_AGY_TEXT_ONLY_EVENTS = frozenset({"init", "result", "step_update"})
_AGY_TEXT_ONLY_STEP_TYPES = frozenset({"user_input", "agent_response", "finish", "thinking", "reasoning"})
_AGY_TEXT_ONLY_NOTICE = (
    "Ergora text-only mode. No external tools are callable in this run. Do not attempt to call tools "
    "or delegate work. Respond directly using only the task and materials below."
)
_AGY_READONLY_TOOLS_NOTICE = (
    "Ergora readonly-tools mode. Use only approved read-only file inspection tools. Do not invoke "
    "subagents, workflows, scheduling, shell commands, writes, or network tools."
)
# agy 1.5.22 truncated both restricted modes at 192,000 wrapped user-text bytes
# in loopback probes. Reserve room for the mode notice and agy's own framing.
_AGY_MAX_RESTRICTED_PROMPT_BYTES = 190_000
# Keep the manifest pointer within the framing headroom already reserved above.
_AGY_MAX_EVIDENCE_NOTICE_BYTES = 512
_AGY_READONLY_TOOLS_STEP_TYPES = _AGY_TEXT_ONLY_STEP_TYPES | frozenset({"tool"})
_AGY_READONLY_ALLOWED_TOOLS = frozenset(
    {
        "read_file",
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
_AGY_EVIDENCE_SCRATCH_PREFIX = _AGY_SCRATCH_PREFIX + "evidence-"
_AGY_EVIDENCE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,254}")
_AGY_EVIDENCE_MANIFEST = "manifest.json"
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
                "command(*)",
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


def _agy_pre_tool_hook_script(allowed_tools: frozenset[str], deny_reason: str) -> str:
    return (
        "import json, sys\n"
        "try:\n"
        "    payload = json.load(sys.stdin)\n"
        "except Exception:\n"
        "    payload = None\n"
        "tool_call = payload.get('toolCall') if isinstance(payload, dict) else None\n"
        "name = tool_call.get('name') if isinstance(tool_call, dict) else None\n"
        f"if isinstance(name, str) and name in {sorted(allowed_tools)!r}:\n"
        "    print(json.dumps({'decision': 'allow'}))\n"
        "else:\n"
        f"    print(json.dumps({{'decision': 'deny', 'reason': {deny_reason!r}}}))\n"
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


def _agy_hook_config_json(name: str, hook_script: Path) -> str:
    command = f"{shlex.quote(sys.executable)} -I {shlex.quote(str(hook_script))}"
    config = {
        name: {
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
    iso_config = iso_gemini / "config"
    os.mkdir(iso_gemini, 0o700)
    os.mkdir(iso_cli, 0o700)
    os.mkdir(iso_config, 0o700)
    # Disable agy's internal bwrap probe in print mode. Landlock restricts the
    # filesystem and the native PreToolUse hook gates tool execution.
    _write_exclusive_text(iso_cli / "settings.json", _AGY_ISOLATED_HOME_SETTINGS)
    hook_script = iso_config / "ergora-readonly-tools-hook.py"
    _write_exclusive_text(
        hook_script,
        _agy_pre_tool_hook_script(
            _AGY_READONLY_ALLOWED_TOOLS,
            "Ergora readonly-tools mode allows only approved read-only file inspection tools",
        ),
    )
    _write_exclusive_text(
        iso_config / "hooks.json",
        _agy_hook_config_json("ergora-readonly-tools-allowlist", hook_script),
    )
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


def _evidence_scratch_prefix(protocol_root: Path) -> str:
    # Bind the recoverable scratch name to the original invocation directory.
    owner = protocol_root.stat()
    return f"{_AGY_EVIDENCE_SCRATCH_PREFIX}{owner.st_dev:x}-{owner.st_ino:x}-"


def _stage_readonly_evidence(evidence: Path, files: ReadonlyEvidenceFiles) -> None:
    os.mkdir(evidence, 0o700)
    directory = os.open(evidence, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for name, content in files:
            fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o400, dir_fd=directory)
            with os.fdopen(fd, "wb") as stream:
                stream.write(content)
                os.fchmod(stream.fileno(), 0o444)
        os.fchmod(directory, 0o500)
    finally:
        os.close(directory)


def _readonly_evidence_notice(evidence: Path) -> str:
    manifest = json.dumps(str(evidence / _AGY_EVIDENCE_MANIFEST), ensure_ascii=False)
    notice = f" Read the frozen evidence manifest with read_file at {manifest}. Use it to locate the evidence files."
    if len(notice.encode("utf-8")) > _AGY_MAX_EVIDENCE_NOTICE_BYTES:
        raise ValueError("Antigravity readonly-tools evidence path is too long. Use a shorter TMPDIR.")
    return notice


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


def _recover_readonly_scratch(workspace: Path, protocol_root: Path, *, has_evidence: bool) -> Path | None:
    if has_evidence:
        scratch = workspace.parent
        if workspace.name == "runtime" and scratch.name.startswith(_evidence_scratch_prefix(protocol_root)):
            return scratch
        return None
    if workspace.name.startswith(_AGY_EVIDENCE_SCRATCH_PREFIX):
        return None
    return workspace


def _cleanup_readonly_scratch(request: Invocation) -> None:
    protocol_root = request.protocol.resolve()
    policy_file = protocol_root / "landlock-readonly.json"
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with suppress(OSError, ValueError, RecursionError):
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
            scratch = _recover_readonly_scratch(
                Path(workspace), protocol_root, has_evidence=bool(request.readonly_evidence_files),
            )
            if scratch is not None:
                _remove_readonly_scratch_dir(scratch, protocol_root, request.cwd, require_tempdir_parent=True)


def _check_readonly_path_boundaries(ws_root: Path, protocol_root: Path, writable_paths: tuple[Path, ...]) -> None:
    if ws_root == protocol_root or ws_root.is_relative_to(protocol_root) or protocol_root.is_relative_to(ws_root):
        raise ValueError("Antigravity readonly-tools workspace must not overlap with the protocol directory")
    home_root = Path.home().resolve()
    if ws_root == home_root or home_root.is_relative_to(ws_root):
        raise ValueError("Antigravity readonly-tools workspace must not be or contain the user home directory")
    for writable in writable_paths:
        if ws_root == writable or ws_root.is_relative_to(writable) or writable.is_relative_to(ws_root):
            raise ValueError("Antigravity readonly-tools workspace must not overlap with a writable runtime directory")


def audit_readonly_tool_step(step: dict) -> None:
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


class AntigravityBackend(HeadlessCliBackend):
    default_executable = "agy"
    invocation_modes = ("native", "text-only", "readonly-tools")
    guidance = ("Sign in interactively with agy before a headless call.",
                "The native sandbox is requested and requires host namespace support. Check actual edits and test results.")

    def __init__(self, binding: dict, options: dict | None = None) -> None:
        super().__init__(binding, options or {})
        self._readonly_scratches: dict[Path, Path] = {}

    def check_invocation(self) -> None:
        super().check_invocation()
        self._model_and_effort()

    def check_mode(self, mode: str) -> None:
        super().check_mode(mode)
        if mode == "readonly-tools":
            if sys.platform != "linux":
                raise ValueError("Antigravity CLI readonly-tools mode requires Linux or WSL2")
            probe = landlock.probe_landlock()
            if not probe.supported:
                raise ValueError(f"Antigravity CLI readonly-tools mode requires Linux Landlock LSM: {probe.reason}")

    def max_prompt_bytes(self, mode: str) -> int | None:
        if mode in ("text-only", "readonly-tools"):
            return _AGY_MAX_RESTRICTED_PROMPT_BYTES
        return None

    def check_prompt_size(self, mode: str, prompt_bytes: int) -> None:
        limit = self.max_prompt_bytes(mode)
        if limit is not None and prompt_bytes > limit:
            raise ValueError(
                f"Antigravity {mode} compiled prompt is {prompt_bytes:,} UTF-8 bytes, exceeding its "
                f"{limit:,}-byte limit. The agy 1.5.22 CLI truncates user text "
                "at 192,000 bytes after adding native framing. Reduce optional context and reprepare the input "
                "or explicitly select an authorized backend that can carry the complete input."
            )

    def check_readonly_evidence_files(self, mode: str, files: ReadonlyEvidenceFiles) -> None:
        if mode != "readonly-tools" or not files or type(files) is not tuple:
            super().check_readonly_evidence_files(mode, files)
            return
        names: set[str] = set()
        for entry in files:
            if not isinstance(entry, tuple) or len(entry) != 2:
                raise ValueError("Read-only evidence entries require a filename and immutable bytes")
            name, content = entry
            if not isinstance(name, str) or not _AGY_EVIDENCE_NAME.fullmatch(name) or not isinstance(content, bytes):
                raise ValueError("Read-only evidence entries require an ordinary filename and immutable bytes")
            if name in names:
                raise ValueError("Read-only evidence filenames must be unique")
            names.add(name)
        if _AGY_EVIDENCE_MANIFEST not in names:
            raise ValueError("Read-only evidence files require manifest.json")

    def composition_policy(self, mode: str) -> dict:
        if mode == "readonly-tools":
            return self._readonly_tools_policy()
        if mode != "text-only":
            raise ValueError(f"{self.binding['tool']} has no composition capability contract for {mode}")
        policy = restricted_policy(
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
                "post-run stream audit; instructions in the native request tell the model to answer without tools"
            ),
            native_errors="Any non-SUCCESS status or disallowed/malformed stream event rejects this call; no implicit retry",
        )
        return policy

    @staticmethod
    def _readonly_tools_policy() -> dict:
        probe = landlock.probe_landlock()
        sandbox_status = "enforced" if probe.supported else "unsupported"
        policy = restricted_policy(
            "readonly-tools",
            sorted(_AGY_READONLY_ALLOWED_TOOLS),
            "Native Antigravity CLI authentication staged into isolated per-call HOME; not checked",
            {
                "status": sandbox_status,
                "requested": "landlock-workspace-readonly",
                "effective": f"landlock-abi-v{probe.abi_version}" if probe.supported else None,
                "scope": (
                    "Linux Landlock LSM enforces read-only workspace access without isolating networking; "
                    "the model can write neither the workspace nor host ~/.gemini; "
                    "the CLI uses disposable per-call scratch space"
                ),
            },
        )
        policy.update(
            ambient_configuration=(
                "slash commands disabled via --disable-slash-commands; inherited ANTIGRAVITY_* env vars stripped; "
                "per-call temporary HOME outside protocol/state stages read-only auth links without host ~/.gemini "
                "write access and installs an isolated global PreToolUse allowlist; "
                "active workspace config.json/hooks/plugins/MCP/sidecars/settings entries are rejected "
                "fail-closed; session-only --settings denies command, write_file, mcp, read_url, "
                "download_url, execute_url, and unsandboxed rules"
            ),
            host_isolation=(
                f"Linux Landlock LSM filesystem read-only workspace (ABI v{probe.abi_version}); network unrestricted"
                if probe.supported
                else "unsupported (Linux Landlock LSM required)"
            ),
            model_tools=(
                "exact file inspection tool allowlist and native finish through PreToolUse in a "
                "Linux Landlock LSM read-only workspace; the native transcript is also audited"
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
            tool_network_origins={
                "status": "advisory",
                "effective": "PreToolUse allowlist and native settings restrict model tools; host network unrestricted",
            },
            host_isolation={
                "status": sandbox_status,
                "effective": (
                    f"Linux Landlock LSM ABI v{probe.abi_version} filesystem restriction; network unrestricted"
                    if probe.supported
                    else "Linux Landlock LSM unsupported on this host"
                ),
            },
        )
        return policy

    @staticmethod
    def _validate_model_value(model: object) -> str:
        if not isinstance(model, str) or not model.strip():
            raise ValueError("Antigravity model ID must be a non-empty string")
        if model != model.strip() or model.startswith("-") or any(ch in model for ch in ("\r", "\n", "\0")):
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

    def _model_and_effort(self) -> tuple[str | None, str | None]:
        model = self._validate_model_value(self.binding["model"]) if "model" in self.binding else None
        effort = self._validate_effort_value(self.binding["effort"]) if "effort" in self.binding else None
        components.validate_antigravity_model_effort(model, effort)
        return model, effort

    @staticmethod
    def _install_text_only_hook(request: Invocation) -> None:
        if sys.platform != "linux":
            raise ValueError("Antigravity CLI text-only hooks require Linux or WSL2")
        hook_script = request.protocol.resolve() / "agy-text-only-hook.py"
        config_json = _agy_hook_config_json("ergora-text-only-deny", hook_script)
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
                    _write_exclusive_text(
                        hook_script,
                        _agy_pre_tool_hook_script(
                            frozenset({"finish"}), "Ergora text-only mode forbids all external tools",
                        ),
                    )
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

    def _prepare_readonly_tools(self, request: Invocation, agy_argv: list[str]) -> tuple[list[str], str]:
        self.check_mode("readonly-tools")
        ws_root = _require_real_directory(request.cwd, "readonly-tools working directory")
        protocol_root = _require_real_directory(request.protocol, "readonly-tools protocol directory")
        _check_readonly_path_boundaries(ws_root, protocol_root, ())
        _reject_workspace_active_customizations(ws_root)
        resolved_exe = _resolve_readonly_executable(self.executable(), ws_root, protocol_root)
        if landlock.__file__ is None:
            raise ValueError("Antigravity readonly-tools requires a file-backed Landlock launcher module")
        landlock_script = Path(landlock.__file__).resolve()

        evidence_files = request.readonly_evidence_files
        prefix = _evidence_scratch_prefix(protocol_root) if evidence_files else _AGY_SCRATCH_PREFIX
        scratch = Path(tempfile.mkdtemp(prefix=prefix)).resolve()
        evidence = scratch / "evidence" if evidence_files else None
        policy_file = protocol_root / "landlock-readonly.json"
        policy_written = False
        notice = ""
        try:
            os.chmod(scratch, 0o700)
            protocol_parent = protocol_root.parent
            overlaps_protocol_parent = protocol_parent != Path("/tmp").resolve() and scratch.parent == protocol_parent
            if (
                scratch == protocol_root
                or scratch.is_relative_to(protocol_root)
                or protocol_root.is_relative_to(scratch)
                or overlaps_protocol_parent
            ):
                raise ValueError("Antigravity readonly-tools scratch directory must not overlap with the protocol directory")
            runtime = scratch
            extra_readonly = [ws_root, resolved_exe]
            if evidence is not None:
                runtime = scratch / "runtime"
                notice = _readonly_evidence_notice(evidence)
                runtime.mkdir(mode=0o700)
                extra_readonly.append(evidence)
            iso_home = runtime / "home"
            tmp_dir = runtime / "tmp"
            os.mkdir(iso_home, 0o700)
            os.mkdir(tmp_dir, 0o700)
            readonly_auth = _stage_isolated_agy_home(iso_home)
            policy = landlock.build_policy(
                "landlock-workspace",
                workspace=runtime,
                extra_readonly_paths=[*extra_readonly, *readonly_auth],
            )
            _check_readonly_path_boundaries(ws_root, protocol_root, policy.writable_paths)
            if evidence is not None and any(evidence.is_relative_to(path) for path in policy.writable_paths):
                raise ValueError("Antigravity readonly-tools evidence cannot be in a writable Landlock directory")
            _write_exclusive_text(policy_file, json.dumps(policy.to_dict(), indent=2, sort_keys=True) + "\n")
            policy_written = True
            if evidence is not None:
                # Publish the original cleanup locator before writing evidence.
                _stage_readonly_evidence(evidence, evidence_files)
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
        ], notice

    def command(self, request: Invocation) -> tuple[list[str], str]:
        model, effort = self._model_and_effort()
        self.check_prompt_size(request.mode, len(request.prompt.encode("utf-8")))
        self.check_readonly_evidence_files(request.mode, request.readonly_evidence_files)
        argv = [self.executable(), "--input-format", "stream-json", "--output-format", "stream-json"]
        prompt = request.prompt
        if request.mode != "readonly-tools":
            argv.append("--sandbox")
        if request.mode == "text-only":
            self._install_text_only_hook(request)
            argv.extend(("--disable-slash-commands", "--settings", _AGY_TEXT_ONLY_SETTINGS))
            notice = _AGY_TEXT_ONLY_NOTICE
            if request.schema is not None:
                notice += " Return the final response as JSON matching the supplied schema."
            prompt = f"{notice}\n\n{prompt}"
        elif request.mode == "readonly-tools":
            argv.extend(("--disable-slash-commands", "--settings", _AGY_READONLY_TOOLS_SETTINGS))
        if model is not None:
            argv.append(f"--model={model}")
        if effort is not None:
            argv.extend(("--effort", effort))
        if request.schema is not None:
            argv.extend(("--json-schema", json.dumps(request.schema)))
        if request.mode == "readonly-tools":
            argv, evidence_notice = self._prepare_readonly_tools(request, argv)
            prompt = f"{_AGY_READONLY_TOOLS_NOTICE}{evidence_notice}\n\n{prompt}"
        message = {"event": "user", "message": {"content": prompt}}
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
            audit_readonly_tool_step(step)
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
        _cleanup_readonly_scratch(request)

    @classmethod
    def _terminal(cls, output: Path, request: Invocation) -> dict:
        if request.mode == "readonly-tools":
            _cleanup_readonly_scratch(request)
        events = list(read_events(output))
        opening, terminal = headless_turn(events, "event", "init", "result")
        init = opening.get("init")
        check_headless_cwd(init.get("cwd") if isinstance(init, dict) else None, request.cwd)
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
