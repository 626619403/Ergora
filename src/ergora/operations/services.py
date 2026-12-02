"""Explicit local service operations; Supervisor owns process lifetime and logs."""

import codecs
import configparser
import errno
import glob
import http.client
import importlib.util
import io
import json
import os
import shlex
import socket
import stat
import subprocess
import sys
import time
import xmlrpc.client
from contextlib import nullcontext
from pathlib import Path
from xml.parsers.expat import ExpatError

import ergora.configuration.registrations as registrations
import ergora.native.commands as native_commands
import ergora.native.resources as native_resources
from ergora._paths import IMPORT_ROOT
from ergora.storage.assets import decode_record, read_regular_bytes, write_atomic_text
from ergora.storage.state import State, file_lock

CAMPAIGN_WORKER = "campaign-worker"
NAMES = ("temporal", "mlflow", "worker", "executor", "a2a", "training-worker", "training-budget-worker", "training-cycle-worker")
_COMMUNICATION_ERRORS = (OSError, http.client.HTTPException, xmlrpc.client.ProtocolError, xmlrpc.client.ResponseError, ExpatError)
_STOPPED = {"STOPPED", "EXITED", "FATAL"}
_UNIX_SOCKET_PATH_BYTES = 107
_PID_MAX_PATH = Path("/proc/sys/kernel/pid_max")
_LINUX_PID_MAX_LIMIT = 4 * 1024 * 1024  # Linux PID_MAX_LIMIT on supported 64-bit hosts.


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, path: Path, timeout: float):
        super().__init__("localhost", timeout=timeout)
        self.path = str(path)

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


class _UnixTransport(xmlrpc.client.Transport):
    def __init__(self, path: Path, timeout: float):
        super().__init__()
        self.path, self.timeout = path, timeout

    def make_connection(self, host):
        self._connection = host, _UnixConnection(self.path, self.timeout)
        return self._connection[1]

    def request(self, host, handler, request_body, verbose=False):
        # The stdlib retries a lost response once, which can replay a mutating RPC.
        return self.single_request(host, handler, request_body, verbose)


def _rpc(path: Path, method: str, *args, timeout: float = 1):
    with xmlrpc.client.ServerProxy("http://localhost/RPC2", transport=_UnixTransport(path, timeout)) as proxy:
        return getattr(proxy.supervisor, method)(*args)


def _context(state: State, project_id: str) -> tuple[dict, dict, Path]:
    if sys.platform != "linux":
        raise ValueError("Local Supervisor service management requires Linux; use WSL2")
    project = state.project(project_id)
    registration = project.get("registration")
    if not registration or registration["status"] != "published":
        raise ValueError("Services require a published unified project registration")
    execution = registration["definition"]["execution"]
    native_resources.validate_installation(Path(execution["installation"]))
    return project, execution, Path(execution["state_directory"]) / "ergora-services"


def _snapshot(folder: Path) -> dict:
    path = folder / "s.sock"
    if not path.exists():
        return {"daemon": "unconfirmed" if (folder / "supervisord.pid").exists() else "not_running", "services": []}
    try:
        processes = _rpc(path, "getAllProcessInfo")
        return {"daemon": "running", "services": [
            {key: item[key] for key in ("name", "statename", "pid", "exitstatus", "start", "stop")}
            for item in processes if item["name"] in (*NAMES, CAMPAIGN_WORKER)]}
    except xmlrpc.client.Fault as error:
        return {"daemon": "stopping" if error.faultCode == 6 else "unconfirmed", "services": []}
    except _COMMUNICATION_ERRORS:
        return {"daemon": "unconfirmed", "services": [],
                "remediation": "The socket exists but Supervisor did not answer; reconcile its process before restarting. Do not remove a live socket."}


def status(state: State, project_id: str) -> dict:
    project, execution, folder = _context(state, project_id)
    return {"project": project_id, "project_revision": project["revision"], "execution": execution,
            "scope": "ergora-managed-stack", "shared_stack": True,
            "legacy_socket_present": (Path(execution["state_directory"]) / "supervisor.sock").exists(),
            "task_readiness": "not_checked", **_snapshot(folder)}


def local_temporal_recovery(state: State, project_id: str) -> tuple[dict, Path]:
    """Select the original SQLite input of the supported local Supervisor service."""
    project, execution, _ = _context(state, project_id)
    # The verified native agent_platform.service passes this path to --db-filename.
    return project, Path(execution["state_directory"]) / "temporal.sqlite3"


def _write(path: Path, content: str) -> None:
    write_atomic_text(path, content)


def _save_config(folder: Path, configuration, identity: dict) -> Path:
    serialized = io.StringIO()
    configuration.write(serialized)
    _write(folder / "supervisord.ini", serialized.getvalue())
    _write(folder / "owner.json", json.dumps(identity, ensure_ascii=False, indent=2) + "\n")
    return folder / "supervisord.ini"


def _launch(installation, configuration, environment, timeout):
    executable = Path(installation) / ".venv/bin/supervisord"
    return subprocess.run([str(executable), "-c", str(configuration)], env=environment,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout)


def _prepare(state: State, execution: dict, folder: Path, identity: dict) -> Path:
    path = folder / "s.sock"
    configuration = Path(execution["config_directory"])
    original = configuration / "supervisord.ini"
    parser = configparser.ConfigParser(interpolation=None)
    with original.open(encoding="utf-8") as stream:
        parser.read_file(stream)
    if parser.has_section("include") and parser.has_option("include", "files"):
        config_root = configuration.resolve()
        for pattern in shlex.split(parser["include"]["files"]):
            for matched in sorted(glob.glob(str(configuration / pattern))):
                resolved_match = Path(matched).resolve()
                if not resolved_match.is_relative_to(config_root):
                    raise ValueError(f"Reference Supervisor include escapes config directory: {matched}")
                parser.read([str(resolved_match)], encoding="utf-8")
    output = configparser.ConfigParser(interpolation=None)
    for section in ("supervisord", "unix_http_server", "rpcinterface:supervisor", "supervisorctl"):
        if section not in parser:
            raise ValueError(f"Reference Supervisor configuration is incomplete: {section}; initialize the selected reference config directory first")
        output[section] = dict(parser[section])
    if Path(parser["unix_http_server"]["file"]).resolve() != (Path(execution["state_directory"]) / "supervisor.sock").resolve():
        raise ValueError("Reference Supervisor configuration belongs to another state directory; initialize the selected execution configuration first")
    output["supervisord"].update(logfile=str(folder / "supervisord.log"), pidfile=str(folder / "supervisord.pid"), nodaemon="false")
    output["unix_http_server"].update(file=str(path), chmod="0700")
    output["supervisorctl"]["serverurl"] = "unix://" + str(path)
    for name in NAMES:
        section = "program:" + name
        source = "program:training-worker" if name == "training-cycle-worker" or (name == "training-budget-worker" and section not in parser) else section
        if source not in parser:
            continue
        output[section] = dict(parser[source])
        output[section]["autostart"] = "false"
        command = [str(Path(execution["installation"]) / ".venv/bin/python"), "-m", "agent_platform.service", name]
        if name == "executor":
            command = [sys.executable, "-m", "ergora", "--home", str(state.root), "ops", "reference", "executor",
                       "--installation", execution["installation"]]
        elif name == "worker":
            command = native_commands.worker_command(Path(execution["installation"]))
        elif name == "training-budget-worker":
            command = native_commands.training_budget_worker_command(Path(execution["installation"]))
            output[section]["stdout_logfile"] = str(Path(execution["state_directory"]) / "logs/training-budget-worker.log")
            output[section]["stderr_logfile"] = str(Path(execution["state_directory"]) / "logs/training-budget-worker.err.log")
        elif name == "training-cycle-worker":
            command = native_commands.training_cycle_worker_command(Path(execution["installation"]))
            output[section]["stdout_logfile"] = str(Path(execution["state_directory"]) / "logs/training-cycle-worker.log")
            output[section]["stderr_logfile"] = str(Path(execution["state_directory"]) / "logs/training-cycle-worker.err.log")
            output[section]["stopwaitsecs"] = "70"
        output[section]["command"] = shlex.join(command).replace("%", "%%")
        output[section]["directory"] = execution["installation"]
    return _save_config(folder, output, identity)


def control(state: State, project_id: str, action: str, names: list[str], revision: int,
            *, confirm: bool = False, timeout: int = 30) -> dict:
    if action not in ("start", "stop", "shutdown"):
        raise ValueError("Service action must be start, stop or shutdown")
    if action == "start" and any(name in names for name in ("training-budget-worker", "training-cycle-worker")) and importlib.util.find_spec("temporalio") is None:
        raise ValueError("The selected training worker requires ergora[temporal] in this application environment")
    if isinstance(timeout, bool) or not isinstance(timeout, int) or not 1 <= timeout <= 60:
        raise ValueError("Service timeout must be 1–60 seconds")
    if action in ("stop", "shutdown") and confirm is not True:
        raise ValueError("Stopping services can interrupt tasks; provide explicit confirmation")
    if (action == "shutdown" and names) or (action != "shutdown" and (not names or len(set(names)) != len(names) or any(n not in NAMES for n in names))):
        raise ValueError(f"Choose explicit distinct service names from {NAMES}; shutdown accepts no names")
    project, execution, folder = _context(state, project_id)
    if isinstance(revision, bool) or not isinstance(revision, int) or revision != project["revision"]:
        raise ValueError("Project revision changed; reload before managing services")
    publication = registrations.status(state, project_id)
    if not publication["consistent"]:
        raise ValueError("Project registration files differ; reconcile publication before managing services")
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    with file_lock(folder / "lock", blocking=False):
        # Recheck under the service lock; project binding updates can occur independently.
        if state.project(project_id)["revision"] != revision:
            raise ValueError("Project revision changed; reload before managing services")
        if (Path(execution["state_directory"]) / "supervisor.sock").exists():
            raise ValueError("An original Supervisor socket exists. Stop and reconcile that stack with its original agentflow services stop before using the managed stack; no services were taken over")
        identity = {"schema_version": 1, "control_directory": str(state.root), "execution": execution}

        def launch(remaining):
            config = _prepare(state, execution, folder, identity)
            environment = dict(os.environ, AGENTFLOW_CONFIG_DIR=execution["config_directory"],
                               AGENTFLOW_STATE_DIR=execution["state_directory"])
            environment["PYTHONPATH"] = os.pathsep.join(map(str, (
                Path(execution["installation"]) / "local", Path(execution["installation"]) / "upstream/platform",
                Path(execution["installation"]) / "upstream/temporal", Path(execution["installation"]) / "upstream")))
            return _launch(execution["installation"], config, environment, remaining)

        return _operate(folder, project_id, action, names, identity, timeout, launch,
                        socket_remedy="Use a shorter persistent execution state_directory.")


def _require_launch_socket_path(path: Path, remedy: str) -> None:
    # Supervisor binds a temporary <socket>.<pid> before linking the final socket.
    try:
        pid_max = int(_PID_MAX_PATH.read_text(encoding="ascii"))
    except (OSError, ValueError):
        pid_max = _LINUX_PID_MAX_LIMIT
    if pid_max <= 1:
        pid_max = _LINUX_PID_MAX_LIMIT
    suffix_bytes = 1 + len(str(pid_max - 1))  # Linux excludes pid_max from allocation.
    allowed_bytes = _UNIX_SOCKET_PATH_BYTES - suffix_bytes
    path_bytes = len(os.fsencode(path))
    if path_bytes > allowed_bytes:
        raise ValueError(f"Supervisor Unix socket path is too long for its temporary .PID suffix "
                         f"({path_bytes} bytes, at most {allowed_bytes} before the suffix). {remedy}")


def _read_owner(owner: Path) -> dict | None:
    try:
        raw = read_regular_bytes(owner, max_bytes=65_536)
    except FileNotFoundError:
        return None
    return decode_record(raw)


def _operate(folder: Path, project_id: str, action: str, names: list[str], identity: dict, timeout: int, launch,
             *, socket_remedy: str, admit_start=nullcontext) -> dict:
    owner_record = _read_owner(folder / "owner.json")
    if owner_record is not None and owner_record != identity:
        raise ValueError("This service stack belongs to a different control directory or execution configuration")
    deadline = time.monotonic() + timeout
    before = _snapshot(folder)
    if before["daemon"] == "running" and owner_record is None:
        raise ValueError("Managed socket has no ownership record; reconcile the existing daemon before managing services")
    if before["daemon"] == "unconfirmed" or (before["daemon"] == "stopping" and action != "shutdown"):
        return {"project": project_id, "action": action, "outcome": "unconfirmed", **before}
    if before["daemon"] == "not_running" and action != "start":
        return {"project": project_id, "action": action, "outcome": "confirmed", **before}
    path = folder / "s.sock"
    if before["daemon"] == "not_running":
        try:
            with admit_start():
                _require_launch_socket_path(path, socket_remedy)
                launched = launch(max(.01, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            return {"project": project_id, "action": action, "outcome": "unconfirmed", **_snapshot(folder)}
        if launched.returncode:
            raise ValueError("Supervisor did not start; inspect the managed supervisord.log and installed Supervisor package")
    try:
        if action == "shutdown" and before["daemon"] != "stopping":
            _rpc(path, "shutdown")
        elif action != "shutdown":
            current = {item["name"]: item["statename"] for item in _snapshot(folder)["services"]}
            for name in names:
                if name not in current:
                    if name == "training-cycle-worker" and before["daemon"] == "running":
                        raise ValueError("Running Supervisor lacks training-cycle-worker; explicitly stop services, shutdown the managed daemon, then restart the selected services. No reload or takeover was performed")
                    raise ValueError(f"Selected service is absent from the reference Supervisor config: {name}")
                if action == "start" and current[name] == "STOPPING":
                    raise ValueError("Stop is not confirmed; wait for STOPPED before starting again")
            for name in names:
                if action == "start" and current[name] not in {"RUNNING", "STARTING", "BACKOFF"}:
                    with admit_start():
                        _rpc(path, "startProcess", name, False, timeout=max(.01, min(1, deadline - time.monotonic())))
                elif action == "stop" and current[name] not in _STOPPED | {"STOPPING"}:
                    _rpc(path, "stopProcess", name, False, timeout=max(.01, min(1, deadline - time.monotonic())))
        while time.monotonic() < deadline:
            observed = _snapshot(folder)
            statuses = {item["name"]: item["statename"] for item in observed["services"]}
            confirmed = observed["daemon"] == "not_running" if action == "shutdown" else (
                observed["daemon"] == "running" and all(statuses.get(name) == "RUNNING" if action == "start"
                                                        else statuses.get(name) in _STOPPED for name in names))
            if confirmed:
                return {"project": project_id, "action": action, "selected": names, "outcome": "confirmed",
                        "task_readiness": "not_checked", **observed}
            if action == "start" and any(statuses.get(name) == "FATAL" for name in names):
                return {"project": project_id, "action": action, "selected": names, "outcome": "failed",
                        "task_readiness": "not_checked", **observed}
            time.sleep(.1)
    except _COMMUNICATION_ERRORS:
        pass  # A request may have reached Supervisor; only observation can confirm it.
    except xmlrpc.client.Fault as error:
        raise ValueError(f"Supervisor rejected the service operation (fault {error.faultCode})") from error
    return {"project": project_id, "action": action, "selected": names, "outcome": "unconfirmed",
            "task_readiness": "not_checked", **_snapshot(folder)}


def campaign_worker_status(folder: Path, binding: dict | None) -> dict:
    snapshot = _snapshot(folder)
    owner_record = _read_owner(folder / "owner.json")
    if owner_record is not None:
        if binding is None or owner_record != binding:
            raise ValueError("Managed Campaign Worker belongs to another original run")
    elif snapshot["daemon"] != "not_running":
        raise ValueError("Managed Campaign Worker socket has no original ownership record")
    return snapshot


def control_campaign_worker(folder: Path, binding: dict, action: str, *, timeout: int, admit_start) -> dict:
    """Operate only the one original Campaign program in its own Supervisor scope."""
    if action not in ("start", "stop"):
        raise ValueError("Choose start or stop for the managed Campaign Worker")
    path = folder / "s.sock"
    if action == "stop" and not folder.exists():
        return {"outcome": "confirmed"}

    def launch(remaining):
        folder.mkdir(exist_ok=True, mode=0o700)
        configuration = configparser.ConfigParser(interpolation=None)
        configuration["supervisord"] = {
            "logfile": str(folder / "supervisord.log"), "pidfile": str(folder / "supervisord.pid"),
            "childlogdir": str(folder), "nodaemon": "false",
        }
        configuration["unix_http_server"] = {"file": str(path), "chmod": "0700"}
        configuration["rpcinterface:supervisor"] = {
            "supervisor.rpcinterface_factory": "supervisor.rpcinterface:make_main_rpcinterface",
        }
        command = [sys.executable, "-P", "-m", "ergora", "--home", binding["control_home"],
                   "run", "campaign", "worker", binding["project"], binding["campaign"]]
        configuration["program:" + CAMPAIGN_WORKER] = {
            "command": shlex.join(command).replace("%", "%%"), "autostart": "false",
            "autorestart": "unexpected", "exitcodes": "0,1,2,130", "startsecs": "1", "startretries": "0",
            "stopwaitsecs": "70", "stdout_logfile": str(folder / "worker.log"),
            "stderr_logfile": str(folder / "worker.err.log"),
        }
        config = _save_config(folder, configuration, binding)
        environment = dict(os.environ, PYTHONPATH=str(IMPORT_ROOT))
        return _launch(binding["installation"], config, environment, remaining)

    # Exiting this private daemon drains its single original Worker as well.
    return _operate(folder, binding["project"], "start" if action == "start" else "shutdown",
                    [CAMPAIGN_WORKER] if action == "start" else [], binding, timeout, launch,
                    socket_remedy="Use a shorter Ergora control home or Campaign ID.", admit_start=admit_start)


def logs(state: State, project_id: str, name: str, *, offset: int = 0,
         limit: int = 8192, stderr: bool = False) -> dict:
    if name not in NAMES or isinstance(limit, bool) or not isinstance(limit, int) or not 4 <= limit <= 65536:
        raise ValueError("Choose a supported service and a text log window of 4–65536 bytes")
    if isinstance(offset, bool) or not isinstance(offset, int) or not 0 <= offset <= 2**63 - 1:
        raise ValueError("Log offset must be a nonnegative 64-bit file offset")
    _, execution, folder = _context(state, project_id)
    identity = {"schema_version": 1, "control_directory": str(state.root), "execution": execution}
    owner_record = _read_owner(folder / "owner.json")
    if owner_record is not None:
        if owner_record != identity:
            raise ValueError("This service stack belongs to a different control directory or execution configuration")
    elif (folder / "s.sock").exists():
        raise ValueError("Managed socket has no ownership record; reconcile the existing daemon before reading logs")
    try:
        process = _rpc(folder / "s.sock", "getProcessInfo", name)
        filename = process["stderr_logfile" if stderr else "stdout_logfile"]
        if not filename:
            raise ValueError("The selected service has no native log file")
        log_path = Path(filename)
        if not log_path.is_symlink() and not log_path.resolve().is_relative_to(Path(execution["state_directory"]).resolve()):
            raise ValueError("Service log path must stay inside the managed state directory")
        # Supervisor decodes its RPC byte slices before returning them, which can split UTF-8.
        # Query its path, then perform one bounded local read instead.
        try:
            descriptor = os.open(filename, os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0))
        except OSError as error:
            if error.errno == errno.ELOOP:
                raise ValueError("Service logs require a regular native file") from error
            raise
        with os.fdopen(descriptor, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError("Service logs require a regular native file")
            size = stream.seek(0, os.SEEK_END)
            rotated = offset > size
            start = 0 if rotated else offset
            overflow = size - start > limit
            if overflow:
                start = size - limit
            stream.seek(start)
            raw = stream.read(limit)
        read_bytes = len(raw)
        if start:
            prefix = 0
            while prefix < min(3, len(raw)) and raw[prefix] & 0xC0 == 0x80:
                prefix += 1
            start += prefix
            raw = raw[prefix:]
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        text = decoder.decode(raw, final=False)
        pending = len(decoder.getstate()[0])
        following = start + len(raw) - pending
    except (*_COMMUNICATION_ERRORS, xmlrpc.client.Fault) as error:
        raise ValueError("Service log is unavailable; inspect managed services status and the native log file") from error
    return {"project": project_id, "service": name, "stream": "stderr" if stderr else "stdout",
            "text": text, "next_offset": following, "overflow": overflow, "rotated": rotated,
            "requested_bytes": limit, "bytes_read": read_bytes, "pending_bytes": pending}
