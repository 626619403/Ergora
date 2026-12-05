"""Bounded MCP audit and original process cleanup evidence."""

import hashlib

from ergora.storage.assets import parse_json

MAX_AUDIT_BYTES = 1_000_000


def parse_audit_events(raw: bytes, label: str) -> list[dict]:
    """Decode bounded LF-framed NDJSON audit records with strict finite/unique-key JSON parsing."""
    from io import StringIO

    if len(raw) > MAX_AUDIT_BYTES:
        raise ValueError(f"{label} exceeds {MAX_AUDIT_BYTES} byte limit")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ValueError(f"{label} is not valid UTF-8") from error
    events: list[dict] = []
    # Audit JSONL uses LF framing; Unicode separators can occur inside JSON string values.
    for raw_line in StringIO(text, newline="\n"):
        line = raw_line[:-2] if raw_line.endswith("\r\n") else raw_line.removesuffix("\n")
        if "\r" in line:
            raise ValueError(f"{label} contains an invalid non-LF record separator")
        try:
            event = parse_json(line, label, finite=True, bounded=True)
        except RecursionError as error:
            raise ValueError(f"{label} exceeds maximum JSON nesting depth") from error
        if not isinstance(event, dict):
            raise ValueError(f"{label} records must be JSON objects")
        events.append(event)
    return events


def _is_valid_process_identity(expected: object, pid: int) -> bool:
    """Validate a canonical Linux process identity matching processes.identity()."""
    import uuid

    if (
        not isinstance(expected, dict)
        or expected.keys() != {"pid", "start_ticks", "boot_id"}
        or type(pid) is not int
        or pid < 1
        or type(expected["pid"]) is not int
        or expected["pid"] != pid
    ):
        return False
    ticks, boot_id = expected["start_ticks"], expected["boot_id"]
    if (
        not isinstance(ticks, str)
        or not (1 <= len(ticks) <= 20 and ticks.isascii() and ticks.isdecimal())
        or (ticks != "0" and ticks.startswith("0"))
        or not isinstance(boot_id, str)
        or len(boot_id) != 36
    ):
        return False
    try:
        return str(uuid.UUID(boot_id)) == boot_id
    except ValueError:
        return False


def verify_cleanup(raw: bytes, scope_sha256: str) -> dict:
    """Bind a closed server audit to its actual original Linux process."""
    from ergora.runtime import processes

    events = parse_audit_events(raw, 'Task MCP lifecycle')
    starts = [event for event in events if event.get('event') == 'started']
    pid = starts[0].get('pid') if len(starts) == 1 else None
    if (
        len(starts) != 1
        or not events
        or events[-1].get('event') != 'closed'
        or type(pid) is not int
        or pid < 1
        or any(
            event.get('scope_sha256') != scope_sha256
            or type(event.get('pid')) is not int
            or event.get('pid') != pid
            for event in events
        )
    ):
        raise ValueError('Original task MCP server has no complete closed lifecycle')
    expected = starts[0].get('identity')
    if not _is_valid_process_identity(expected, pid):
        raise ValueError('Task MCP lifecycle differs from its original process')
    try:
        current = processes.identity(pid)
    except (FileNotFoundError, ProcessLookupError, ValueError):
        current = None
    if current == expected:
        raise ValueError('Original task MCP server is still alive')
    return {'state': 'closed', 'process': expected, 'audit_sha256': hashlib.sha256(raw).hexdigest()}
