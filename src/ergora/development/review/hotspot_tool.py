"""Run and read the bounded hotspot report against one original local review packet."""

import hashlib
import json
import re
import sys
from pathlib import Path

from ergora._paths import IMPORT_ROOT
from ergora.development.review import hotspots, packets
from ergora.runtime import processes
from ergora.storage.assets import canonical_json_bytes, check_input_path, read_regular_bytes, write_atomic_bytes

WORKFLOW_NODE = {
    "capability": "review.hotspots",
    "label": "Inspect review hotspots",
    "label_zh": "检查评审热点",
    "input": "request",
    "output": "result",
    "authorization": "selected_review_packet",
    "stop": "local_process_only",
}

_DRIVER = (
    "import sys; sys.path.insert(0, sys.argv.pop(1)); "
    "from ergora.development.review.hotspot_tool import main; main()"
)
_STATUSES = ("succeeded", "failed", "cancelled", "timed_out")


def render(directory: Path, *, sha256: str | None = None) -> str:
    material = packets.read(directory, sha256=sha256)
    identity = {"packet_sha256": material["packet_sha256"]}
    # Retain room for the identity, its separator and the platform newline.
    budget = hotspots.DEFAULT_MAX_OUTPUT_BYTES - len(hotspots.format_hotspots_json(identity).encode("utf-8")) - 1
    report = hotspots.analyze_review_packet(material["packet"], max_output_bytes=budget)
    return hotspots.format_hotspots_json({**report, **identity})


def main() -> None:
    sys.stdout.buffer.write((render(Path(sys.argv[1]), sha256=sys.argv[2]) + "\n").encode("utf-8"))


def _selection(request):
    if (not isinstance(request, dict) or request.keys() != {"directory", "packet_sha256"}
            or not isinstance(request["directory"], str) or not isinstance(request["packet_sha256"], str)
            or re.fullmatch(r"[a-f0-9]{64}", request["packet_sha256"]) is None):
        raise ValueError("Hotspot analysis requires a local review packet directory and its exact SHA-256")
    directory = Path(request["directory"])
    if not directory.is_absolute() or ".." in directory.parts:
        raise ValueError("Select an absolute review packet directory without traversal segments")
    if sys.platform == "linux" and directory.anchor == "//":
        directory = Path("/", *directory.parts[1:])
    spelling = str(directory)
    drive = directory.drive
    if re.fullmatch(r"(?:\\\\[?.]\\)?[A-Za-z]:", drive):
        spelling = drive[:-2] + drive[-2:].upper() + spelling[len(drive):]
    return {"directory": spelling, "packet_sha256": request["packet_sha256"]}


def prepare(state, project, revision, request):
    selection = _selection(request)
    directory = Path(selection["directory"])
    check_input_path(directory / "packet.json", directory)
    material = packets.read(directory, sha256=selection["packet_sha256"])
    return {**selection, "head": material["packet"]["repository"]["head"]}


def _operation(state, operation_id):
    if re.fullmatch(r"[a-f0-9]{32}", operation_id) is None:
        raise ValueError("Invalid original hotspot operation ID")
    return check_input_path(state.root / "review-hotspots" / operation_id, state.root)


def _identity(project, revision, intent, operation_id):
    return {"project": project, "project_revision": revision, "intent": intent, "operation_id": operation_id}


def run(state, project, revision, intent, operation_id, timeout, stop_requested):
    if state.project(project)["revision"] != revision:
        raise ValueError("Project revision changed before hotspot dispatch")
    operation = _operation(state, operation_id)
    operation.mkdir(parents=True, mode=0o700)
    identity = _identity(project, revision, intent, operation_id)
    write_atomic_bytes(operation / "intent.json", canonical_json_bytes(identity))
    argv = [sys.executable, "-I", "-B", "-c", _DRIVER, str(IMPORT_ROOT), intent["directory"], intent["packet_sha256"]]
    process = processes.run(argv, operation, operation / "process", timeout, stop_requested=stop_requested)
    terminal = {"operation_id": operation_id, "status": process["status"], "returncode": process["returncode"]}
    if process["status"] == "succeeded":
        terminal["output_sha256"] = hashlib.sha256(_output(operation)).hexdigest()
    write_atomic_bytes(operation / "result.json", canonical_json_bytes(terminal))
    return terminal


def _output(operation):
    path = check_input_path(operation / "process" / "stdout.txt", operation)
    return read_regular_bytes(path, max_bytes=hotspots.DEFAULT_MAX_OUTPUT_BYTES)


def result(state, original):
    if original["status"] != "succeeded":
        raise ValueError(f'Hotspot analysis ended with {original["status"]}')
    raw = _output(_operation(state, original["operation_id"]))
    if hashlib.sha256(raw).hexdigest() != original["output_sha256"]:
        raise ValueError("Original hotspot report differs from its saved digest")
    return json.loads(raw)


def observe(state, project, revision, request, intent, operation_id):
    operation = _operation(state, operation_id)
    if _selection(request) != _selection({key: intent[key] for key in ("directory", "packet_sha256")}):
        raise ValueError("Saved hotspot intent differs from its original input")
    expected = _identity(project, revision, intent, operation_id)
    try:
        raw = read_regular_bytes(check_input_path(operation / "intent.json", operation), max_bytes=65_536)
    except FileNotFoundError:
        return {"native_status": "unconfirmed"}
    if raw != canonical_json_bytes(expected):
        raise ValueError("Saved hotspot attempt differs from the original graph operation")
    try:
        raw = read_regular_bytes(check_input_path(operation / "result.json", operation), max_bytes=2_048)
    except FileNotFoundError:
        return {"native_status": "outcome_unknown"}
    original = json.loads(raw)
    if original.get("operation_id") != operation_id or original.get("status") not in _STATUSES:
        raise ValueError("Saved hotspot result differs from its original operation")
    answer = {"native_status": original["status"], "returncode": original["returncode"]}
    if original["status"] == "succeeded":
        try:
            answer["result"] = result(state, original)
        except (OSError, ValueError) as error:
            answer["result_evidence"] = {"status": "unavailable", "reason": str(error)}
    return answer
