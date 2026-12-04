"""Per-call MCP projection of fixed declared resources; no workspace or host-path tools."""

import base64
import hashlib
import importlib.util
import json
import os
import stat
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import ergora.definitions.bundles as definition_bundles
from ergora._paths import DATA_ROOT
from ergora.configuration import validation as contracts
from ergora.definitions.workflows import operator_evidence_uri
from ergora.storage.assets import inventory_tree, write_atomic_bytes

MAX_SCOPE_BYTES = 16_000_000
_MAX_RESOURCE_BYTES = 10_000_000
_PAGE_BYTES = 65_536
TOOLS = ["list", "read"]
_SCHEMA = json.loads((DATA_ROOT / "schemas/task-mcp-scope.json").read_text(encoding="utf-8"))


def check_available() -> None:
    if sys.platform != "linux":
        raise ValueError("Task MCP scope creation currently requires Linux no-follow file descriptors; use WSL2")
    if importlib.util.find_spec("mcp") is None:
        raise ValueError("Task MCP requires the optional dependency: pip install 'ergora[task-mcp]'")


def _verified_bundle_files(
    store_root: Path,
    ref: object,
    cache: dict[tuple[str, str], dict[str, Any]],
    label: str,
    *,
    reject_symlink_ancestors: bool,
) -> tuple[Path, dict[str, Any]]:
    if not isinstance(ref, dict):
        raise ValueError(f"Unsupported definition reference for {label} lookup: {ref!r}")
    kind = ref.get("kind")
    digest_value = ref.get("digest")
    if kind not in ("agent", "workflow") or not isinstance(digest_value, str):
        raise ValueError(f"Unsupported definition reference for {label} lookup: {ref!r}")
    digest_rel = definition_bundles.relative_path(digest_value, label)
    if len(digest_rel.parts) != 1:
        raise ValueError(f"Invalid definition digest for {label} lookup: {digest_value!r}")
    key = (kind, digest_value)
    bundle = store_root / f"{kind}-definitions" / "objects" / digest_value
    cached = cache.get(key)
    if cached is not None:
        return bundle, cached
    digest, files, _ = inventory_tree(
        bundle, label=label, max_directories=500, max_depth=32,
        reject_symlink_ancestors=reject_symlink_ancestors,
    )
    if digest != digest_value:
        raise ValueError(f"{label} definition identity changed")
    cache[key] = files
    return bundle, files


def _resolve_origin(
    root: Path, origin: object, cache: dict[tuple[str, str], dict[str, Any]], label: str, for_scope: bool,
) -> tuple[Path, dict[str, Any], str, str, dict[str, Any]]:
    if not isinstance(origin, dict):
        raise ValueError(f"Invalid {label} source entry: {origin!r}")
    definition_ref, raw_path = origin.get("definition"), origin.get("path")
    if not isinstance(definition_ref, dict) or not isinstance(raw_path, str):
        raise ValueError(f"Invalid {label} source metadata: {origin!r}")
    bundle, files = _verified_bundle_files(root, definition_ref, cache, label, reject_symlink_ancestors=for_scope)
    origin_path = definition_bundles.relative_path(raw_path, label).as_posix()
    if "uri" not in origin and not for_scope:
        base_uri = f"definitions/{definition_ref['kind']}/{definition_ref['digest']}/{origin_path}"
        return bundle, files, origin_path, base_uri, {**origin, "uri": base_uri}
    raw_uri = origin.get("uri")
    if not isinstance(raw_uri, str):
        raise ValueError(f"Invalid {label} source metadata: {origin!r}")
    return bundle, files, origin_path, definition_bundles.relative_path(raw_uri, label).as_posix(), origin


def _origin_names(files: dict[str, Any], kind: str, origin_path: str, label: str) -> list[str]:
    if kind == "skill":
        prefix = origin_path + "/"
        if prefix + "SKILL.md" not in files:
            raise ValueError(f"{label} lookup missing required SKILL.md: {prefix}SKILL.md")
        return [name for name in files if name.startswith(prefix)]
    if origin_path not in files:
        raise ValueError(f"{label} lookup missing resource file: {origin_path}")
    return [origin_path]


def _projected_resources(
    store_root: Path, leaf: object, cache: dict[tuple[str, str], dict[str, Any]],
    label: str = "Skill attachment", *, for_scope: bool = False,
) -> dict[str, dict[str, Any]]:
    if not isinstance(leaf, dict):
        raise ValueError(f"Invalid leaf metadata for {label} lookup: {leaf!r}")
    resources = leaf.get("resources")
    if resources is None:
        return {}
    if not isinstance(resources, list):
        raise ValueError(f"Invalid leaf resources for {label} lookup: {resources!r}")
    projected: dict[str, dict[str, Any]] = {}
    for resource in resources:
        if not isinstance(resource, dict) or resource.get("kind") not in ("instructions", "context", "skill"):
            raise ValueError(f"Invalid resource entry for {label} lookup: {resource!r}")
        kind, sources = resource["kind"], resource.get("sources")
        if not isinstance(sources, list) or not sources:
            raise ValueError(f"{'Skill resource' if kind == 'skill' else 'Resource'} is missing a valid sources list: {resource!r}")
        for origin in sources:
            bundle, files, origin_path, base_uri, source_entry = _resolve_origin(store_root, origin, cache, label, for_scope)
            for name in _origin_names(files, kind, origin_path, label):
                uri = base_uri + name[len(origin_path):]
                definition_bundles.relative_path(uri, label)
                entry = projected.setdefault(uri, {"bundle": bundle, "name": name, "sha256": files[name]["sha256"], "sources": []})
                if source_entry not in entry["sources"]:
                    entry["sources"].append(source_entry)
    return projected


def _attachment_labels(uninlined: list[tuple[str, str]]) -> list[str]:
    """Keep plain bundle-relative paths unless uninlined URIs collide on name."""
    counts: dict[str, int] = {}
    for _, name in uninlined:
        counts[name] = counts.get(name, 0) + 1
    disambiguated = {uri for uri, name in uninlined if counts[name] > 1}
    pending = set(disambiguated)
    while pending:
        pending = {uri for uri, name in uninlined if uri not in disambiguated and name in pending}
        disambiguated.update(pending)
    return sorted(uri if uri in disambiguated else name for uri, name in uninlined)


def uninlined_skill_attachments(
    store_root: Path | str,
    leaf: dict[str, Any],
    *,
    bundle_cache: dict[tuple[str, str], dict[str, Any]] | None = None,
) -> list[str]:
    """Deterministically list non-inlined Skill attachment paths without Linux-only checks."""
    cache = {} if bundle_cache is None else bundle_cache
    projected = _projected_resources(Path(store_root), leaf, cache)
    uninlined: list[tuple[str, str]] = [
        (uri, str(item["name"]))
        for uri, item in projected.items()
        if not _is_inlined_in_prompt(uri, item)
    ]
    return _attachment_labels(uninlined)


def _backend_modes(label: str, supported_modes: tuple[str, ...] | list[str] | None) -> tuple[str, ...]:
    if supported_modes is not None:
        return tuple(supported_modes)
    import ergora.agents.backends as agent_backends

    try:
        return agent_backends.supported_modes(label)
    except ValueError:
        return ()


def text_only_skill_attachment_remediation(
    tool: str,
    *,
    supported_modes: tuple[str, ...] | list[str] | None = None,
    platform: str | None = None,
    task_mcp_available: bool | None = None,
) -> str:
    """Return accurate backend- and OS-aware remediation for unreadable text-only Skill attachments."""
    current_platform = sys.platform if platform is None else platform
    label = tool.strip() if isinstance(tool, str) and tool.strip() else "the selected backend"
    modes = _backend_modes(label, supported_modes)
    if current_platform != "linux":
        if "task-mcp" in modes:
            return (
                "Inline required guidance into SKILL.md for portable text-only execution, "
                "or run on Linux/WSL2 where attachment delivery modes are available."
            )
        return (
            "Inline required guidance into SKILL.md for portable text-only execution, "
            "or run on Linux/WSL2 with an attachment-capable backend such as codex or claude-code "
            f"({label} does not expose fixed Skill attachments)."
        )
    mcp_installed = (importlib.util.find_spec("mcp") is not None) if task_mcp_available is None else task_mcp_available
    if "task-mcp" in modes:
        action = (
            f"Use --mode task-mcp with {label}"
            if mcp_installed
            else f"Install 'ergora[task-mcp]' (pip install 'ergora[task-mcp]') and use --mode task-mcp with {label}"
        )
        return (
            f"{action} on Linux to expose fixed Skill attachments, "
            "or inline required guidance into SKILL.md for portable text-only execution."
        )
    prereq = "" if mcp_installed else "install the optional MCP extra and "
    return (
        f"Inline required guidance into SKILL.md for portable text-only execution "
        f"({label} does not expose fixed Skill attachments; {prereq}use a Linux attachment-capable backend "
        "such as codex or claude-code if attachments must remain external)."
    )


def text_only_skill_attachment_diagnostic(
    leaf_path: str,
    attachments: list[str],
    *,
    tool: str,
    platform: str | None = None,
    task_mcp_available: bool | None = None,
) -> dict[str, Any]:
    """Build a non-blocking diagnostic entry for Skill attachments unreadable in text-only mode."""
    shown = ", ".join(attachments[:6])
    extra = f" (+{len(attachments) - 6} more)" if len(attachments) > 6 else ""
    return {
        "code": "text_only_unreadable_skill_attachments",
        "severity": "warning",
        "leaf": leaf_path,
        "tool": tool,
        "attachments": list(attachments),
        "message": (
            f"Leaf {leaf_path} in text-only mode cannot read {len(attachments)} uninlined "
            f"Skill attachment(s): {shown}{extra}."
        ),
        "remediation": text_only_skill_attachment_remediation(
            tool, platform=platform, task_mcp_available=task_mcp_available,
        ),
    }


def _open_fixed_dir(root: Path) -> int:
    if (sys.platform != "linux" or not hasattr(os, "O_PATH")
            or not hasattr(os, "O_DIRECTORY") or not hasattr(os, "O_NOFOLLOW")):
        raise ValueError("Task MCP snapshot reads require Linux no-follow directory descriptors")
    prefix = root.as_posix()[:2]
    drive_prefix = prefix.endswith(":") and prefix[0].isascii() and prefix[0].isalpha()
    if ".." in root.parts or drive_prefix or (root.anchor and not root.is_absolute()):
        raise ValueError("Task MCP requires a complete directory path without traversal segments")
    absolute = root.absolute()
    directory_flags = os.O_PATH | os.O_DIRECTORY | getattr(os, "O_CLOEXEC", 0)
    descriptor = os.open(absolute.anchor, directory_flags)
    try:
        for part in absolute.parts[1:]:
            parent = descriptor
            descriptor = os.open(part, directory_flags | os.O_NOFOLLOW, dir_fd=parent)
            os.close(parent)
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


@contextmanager
def _fixed_file(root: Path, name: str):
    """Open one ordinary file without following replaced or linked components."""
    relative = definition_bundles.relative_path(name, "Task MCP")
    descriptor = _open_fixed_dir(root / relative.parent)
    try:
        file = os.open(relative.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=descriptor)
        try:
            stream = os.fdopen(file, "rb")
        except BaseException:
            os.close(file)
            raise
        with stream:
            details = os.fstat(stream.fileno())
            if not stat.S_ISREG(details.st_mode) or details.st_nlink != 1:
                raise ValueError("Task MCP resources must be ordinary files without hard links")
            yield stream, details.st_size
    finally:
        os.close(descriptor)


def _fixed_bytes(root: Path, name: str, expected: str, limit: int = _MAX_RESOURCE_BYTES) -> bytes:
    with _fixed_file(root, name) as (stream, size):
        if size > limit:
            raise ValueError(f"Task MCP resource identity changed: {name}")
        content = stream.read(size + 1)
    if len(content) != size or hashlib.sha256(content).hexdigest() != expected:
        raise ValueError(f"Task MCP resource identity changed: {name}")
    return content


def _snapshot_assets(scope: Path, run_id: str) -> Path:
    if scope.name != f"{run_id}.scope.json":
        raise ValueError("Task MCP scope path differs from its original run")
    return scope.with_name(f"{run_id}.input") / "assets"


def _scope_resources(assets: Path, leaf: dict, request: dict) -> dict:
    projected = _projected_resources(assets, leaf, {}, "Task MCP", for_scope=True)
    for ordinal, evidence in enumerate(request.get("operator_evidence", ()), 1):
        uri = evidence["uri"]
        if (uri != operator_evidence_uri(ordinal, evidence["sha256"]) or evidence["ordinal"] != ordinal
                or uri in projected):
            raise ValueError("Task MCP operator evidence URI differs from its unique sealed member")
        source = {key: evidence[key] for key in ("ordinal", "name", "sha256", "size")}
        projected[uri] = {"bundle": assets, "name": uri, "sha256": evidence["sha256"],
                          "sources": [{"kind": "operator_evidence", **source}]}
    return projected


def freeze(prepared: dict, run_id: str, destination: Path, *, reference_input: bool = False) -> dict:
    """Consume an already-verified input and freeze only the selected structural chain."""
    check_available()
    leaf = next(item for item in prepared["composition"]["instances"] if item["path"] == prepared["request"]["instance"])
    assets = Path(prepared["path"]) / "assets"
    if reference_input:
        if assets.absolute() != _snapshot_assets(destination, run_id).absolute():
            raise ValueError("Task MCP file-backed scope requires the original run input snapshot")
        os.close(_open_fixed_dir(destination.parent))
        os.close(_open_fixed_dir(assets))
    projected = _scope_resources(assets, leaf, prepared["request"])
    entries = {}
    for uri, item in projected.items():
        if reference_input:
            path = item["bundle"] / item["name"]
            asset_path = path.relative_to(assets).as_posix()
            name = (Path(f"{run_id}.input") / "assets" / asset_path).as_posix()
            with _fixed_file(destination.parent, name) as (_, size):
                entry = {"size": size, "asset_path": asset_path}
        else:
            content = _fixed_bytes(item["bundle"], item["name"], item["sha256"])
            entry = {"size": len(content), "content_base64": base64.b64encode(content).decode("ascii")}
        entries[uri] = {**entry, "sha256": item["sha256"], "sources": item["sources"]}
    document = {"schema_version": 1, "kind": "task-mcp-scope", "run_id": run_id,
                "input_digest": prepared["digest"], "instance": leaf["path"], "tools": TOOLS,
                "files": dict(sorted(entries.items()))}
    ResourceView(document, scope=destination)
    encoded = json.dumps(document, sort_keys=True, ensure_ascii=False).encode("utf-8")
    if len(encoded) > MAX_SCOPE_BYTES:
        raise ValueError("Complete task MCP scope exceeds 16 MB; resources were not truncated")
    write_atomic_bytes(destination, encoded, mode=0o600, exclusive=True)
    return {"path": str(destination), "sha256": hashlib.sha256(encoded).hexdigest(),
            "files": len(entries), "input_digest": prepared["digest"], "instance": leaf["path"]}


def _is_inlined_in_prompt(uri: str, details: dict) -> bool:
    """Return True when a scope URI is already delivered verbatim in the sealed prompt."""
    return any("definition" in source and uri in (source["uri"], source["uri"] + "/SKILL.md")
               for source in details["sources"])


def _check_resource_sources(uri: str, details: dict) -> None:
    sources = details["sources"]
    evidence = [source for source in sources if source.get("kind") == "operator_evidence"]
    if not evidence and not uri.startswith("operator-evidence/"):
        return
    if len(evidence) != 1 or len(sources) != 1:
        raise ValueError("Task MCP operator evidence requires its own read-only source")
    source = evidence[0]
    if (uri != operator_evidence_uri(source["ordinal"], source["sha256"])
            or source["sha256"] != details["sha256"] or source["size"] != details["size"]
            or details.get("asset_path", uri) != uri):
        raise ValueError("Task MCP operator evidence differs from its sealed source")


class _SnapshotResource:
    """Verify an entire asset once, then check only the blocks touched by each byte range."""

    def __init__(self, root: Path, name: str, size: int, expected: str):
        self.root, self.name, self.size = root, name, size
        self.blocks: list[bytes] = []
        digest = hashlib.sha256()
        with self._open() as stream:
            for offset in range(0, size, _PAGE_BYTES):
                block = self._block(stream, offset)
                digest.update(block)
                self.blocks.append(hashlib.sha256(block).digest())
        if digest.hexdigest() != expected:
            raise ValueError("Task MCP snapshot resource differs from its scope identity")

    @contextmanager
    def _open(self):
        with _fixed_file(self.root, self.name) as (stream, actual_size):
            if actual_size != self.size:
                raise ValueError("Task MCP snapshot resource size changed")
            yield stream

    def _block(self, stream, offset: int) -> bytes:
        remaining = min(_PAGE_BYTES, self.size - offset)
        chunks = []
        while remaining:
            chunk = os.pread(stream.fileno(), remaining, offset)
            if not chunk:
                raise ValueError("Task MCP snapshot resource size changed")
            chunks.append(chunk)
            remaining -= len(chunk)
            offset += len(chunk)
        return b"".join(chunks)

    def read(self, start: int, end: int) -> bytes:
        with self._open() as stream:
            if start == end:
                return b""
            first = start // _PAGE_BYTES
            blocks = []
            for index in range(first, (end - 1) // _PAGE_BYTES + 1):
                block = self._block(stream, index * _PAGE_BYTES)
                if hashlib.sha256(block).digest() != self.blocks[index]:
                    raise ValueError("Task MCP snapshot resource block changed")
                blocks.append(block)
        start_in_block = start % _PAGE_BYTES
        return b"".join(blocks)[start_in_block:start_in_block + end - start]


class ResourceView:
    """A bounded, verified URI table. Tool arguments never address host files."""

    def __init__(self, document: dict, *, scope: Path | None = None):
        contracts.validate(document, _SCHEMA, "Task MCP scope")
        self.document = document
        self.contents: dict[str, bytes | _SnapshotResource] = {}
        total = 0
        for uri, details in document["files"].items():
            definition_bundles.relative_path(uri, "Task MCP")
            _check_resource_sources(uri, details)
            size = details["size"]
            total += size
            if total > _MAX_RESOURCE_BYTES:
                raise ValueError("Task MCP scope content is oversized or differs from its identity")
            if "asset_path" in details:
                if scope is None:
                    raise ValueError("Task MCP file-backed scope requires its original run path")
                relative = definition_bundles.relative_path(details["asset_path"], "Task MCP asset")
                assets = _snapshot_assets(scope, document["run_id"])
                name = (assets / relative).relative_to(scope.parent).as_posix()
                self.contents[uri] = _SnapshotResource(scope.parent, name, size, details["sha256"])
                continue
            content = base64.b64decode(details["content_base64"], validate=True)
            if len(content) != size or hashlib.sha256(content).hexdigest() != details["sha256"]:
                raise ValueError("Task MCP scope content is oversized or differs from its identity")
            self.contents[uri] = content

    @classmethod
    def load(cls, path: Path, expected: str):
        encoded = _fixed_bytes(path.parent, path.name, expected, MAX_SCOPE_BYTES)
        return cls(json.loads(encoded), scope=path)

    def _list_entry(self, name: str) -> dict:
        raw = self.document["files"][name]
        details = {key: raw[key] for key in ("sha256", "size", "sources")}
        return {"uri": name, **details, "inlined_in_prompt": _is_inlined_in_prompt(name, raw)}

    def list(self, path: str = "", offset: int = 0, max_entries: int = 100) -> dict:
        if path:
            definition_bundles.relative_path(path, "Task MCP")
        contracts.validate(offset, {"type": "integer", "minimum": 0}, "List offset")
        contracts.validate(max_entries, {"type": "integer", "minimum": 1, "maximum": 100}, "List page size")
        names = [name for name in sorted(self.contents) if not path or name.startswith(path + "/")]
        if path and not names:
            raise ValueError("Unknown task resource directory")
        if offset > len(names):
            raise ValueError("List offset exceeds the selected directory")
        selected, size = [], 0
        for name in names[offset:offset + max_entries]:
            entry = self._list_entry(name)
            size += len(json.dumps(entry, ensure_ascii=False).encode("utf-8"))
            if size > 65536:
                if not selected:
                    raise ValueError("Task resource metadata exceeds the 64 KiB list page limit")
                break
            selected.append(entry)
        return {"files": selected,
                "next_offset": offset + len(selected) if offset + len(selected) < len(names) else None}

    def read(self, path: str, offset: int = 0, max_bytes: int = 65536) -> dict:
        definition_bundles.relative_path(path, "Task MCP")
        if path not in self.contents:
            raise ValueError("Unknown task resource")
        content = self.contents[path]
        details = self.document["files"][path]
        size = details["size"]
        contracts.validate(offset, {"type": "integer", "minimum": 0, "maximum": size}, "Read offset")
        contracts.validate(max_bytes, {"type": "integer", "minimum": 1, "maximum": _PAGE_BYTES}, "Read page size")
        end = min(offset + max_bytes, size)
        chunk = content[offset:end] if isinstance(content, bytes) else content.read(offset, end)
        try:
            text, encoding = chunk.decode("utf-8"), "utf-8"
        except UnicodeDecodeError:
            text, encoding = base64.b64encode(chunk).decode("ascii"), "base64"
        return {"uri": path, "sha256": details["sha256"], "size": size,
                "offset": offset, "encoding": encoding, "content": text,
                "next_offset": end if end < size else None}


def launch(scope: dict, audit: Path) -> dict:
    return {"command": sys.executable, "args": ["-I", "-m", "ergora.agents.mcp", scope["path"], scope["sha256"], str(audit)]}


_LIST_TOOL_DESCRIPTION = (
    "List this call's read-only resources. Entries with inlined_in_prompt=true are already in the prompt. "
    "Additional resources include Skill attachments and frozen operator evidence. Paginate with next_offset."
)
_READ_TOOL_DESCRIPTION = (
    "Read up to 64 KiB of a scoped resource by virtual URI. Use inlined_in_prompt=false entries "
    "to retrieve Skill attachments and frozen operator evidence. Paginate with next_offset."
)


def _build_server(view: ResourceView, observe=None):
    from mcp.server import MCPServer
    from mcp.types import ToolAnnotations

    middleware = [observe] if observe is not None else []
    server = MCPServer("ergora-task", version="1", middleware=middleware, log_level="ERROR")
    annotations = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)  # pyright: ignore[reportCallIssue]

    @server.tool(name="list", description=_LIST_TOOL_DESCRIPTION, annotations=annotations)
    def list_resources(path: str = "", offset: int = 0, max_entries: int = 100) -> dict:
        return view.list(path, offset, max_entries)

    @server.tool(name="read", description=_READ_TOOL_DESCRIPTION, annotations=annotations)
    def read_resource(path: str, offset: int = 0, max_bytes: int = 65536) -> dict:
        return view.read(path, offset, max_bytes)

    return server


def serve(path: Path, digest: str, audit: Path) -> None:
    # -I ignores Python path/user-site injection before module execution. This
    # service has no credentials and never passes inference environment to MCP.
    environment = {key: value for key, value in os.environ.items() if key in (
        "PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "LANG", "LC_ALL", "PYTHONUTF8", "PYTHONIOENCODING")}
    os.environ.clear()
    os.environ.update(environment)

    view = ResourceView.load(path, digest)
    def record(**fields):
        with audit.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"pid": os.getpid(), "scope_sha256": digest, **fields}) + "\n")

    async def observe(ctx, call_next):
        result = await call_next(ctx)
        if ctx.method in ("initialize", "tools/list", "tools/call"):
            payload = result.model_dump(mode="json", by_alias=True) if hasattr(result, "model_dump") else result
            fields = {"method": ctx.method, "protocol_version": ctx.protocol_version,
                      "success": not payload.get("isError", False)}
            if ctx.method == "tools/list":
                fields["tools"] = sorted(tool["name"] for tool in payload["tools"])
            if ctx.method == "tools/call":
                fields["tool"] = ctx.params.get("name")
                if fields['tool'] == 'read' and fields['success']:
                    returned = json.loads(payload['content'][0]['text'])
                    content = (returned['content'].encode('utf-8') if returned['encoding'] == 'utf-8' else
                               base64.b64decode(returned['content'], validate=True))
                    fields['read'] = {key: returned[key] for key in ('uri', 'sha256', 'size', 'offset')}
                    fields['read']['bytes'] = len(content)
            record(**fields)
        return result

    server = _build_server(view, observe)

    from ergora.runtime import processes
    record(event="started", identity=processes.identity(os.getpid()), environment_keys=sorted(os.environ))
    try:
        server.run(transport="stdio")
    finally:
        record(event="closed")


async def _cancel_probe_on_stop(scope, stop_requested, remaining) -> None:
    import anyio

    while True:
        if stop_requested() or (remaining is not None and remaining() <= 0):
            scope.cancel()
            return
        await anyio.sleep(.05)


async def probe(configuration: dict, stderr: Path, *, stop_requested=None, remaining=None) -> dict:
    try:
        import anyio
        from mcp import ClientSession
        from mcp.client.stdio import StdioServerParameters, stdio_client
        from mcp.shared.exceptions import MCPError
    except ImportError as error:
        raise ValueError("Task MCP requires a working mcp 2.3.0 installation; reinstall 'ergora[task-mcp]'") from error

    stopped = stop_requested or (lambda: False)
    try:
        if stopped():
            raise ValueError('Parent stopped before task MCP preflight')
        limit = min(15, remaining()) if remaining is not None else 15
        with stderr.open("w", encoding="utf-8") as errors:
            with anyio.fail_after(limit):
                async with anyio.create_task_group() as group:
                    if stop_requested is not None:
                        group.start_soon(_cancel_probe_on_stop, group.cancel_scope, stopped, remaining)
                    async with (
                        stdio_client(StdioServerParameters(**configuration), errlog=errors) as (reader, writer),
                        ClientSession(reader, writer, read_timeout_seconds=5) as session,
                    ):
                        await session.initialize()
                        tools = await session.list_tools()
                        if sorted(tool.name for tool in tools.tools) != TOOLS:
                            raise ValueError("Task MCP did not expose exactly list/read")
                        result = await session.call_tool("list", {})
                        if result.is_error:
                            raise ValueError("Task MCP resource probe failed")
                    group.cancel_scope.cancel()
                if stopped():
                    raise ValueError('Parent stopped during task MCP preflight')
                return {"initialized": True, "tools": TOOLS, "read_only_probe": "succeeded"}
    except (OSError, ValueError, TimeoutError, ExceptionGroup, MCPError) as error:
        raise ValueError(f"Task MCP preflight failed; see {stderr.name}: {error}") from error


_MAX_AUDIT_BYTES = 1_000_000


def _read_audit_bytes(audit: Path) -> bytes:
    """Read a native MCP audit file once without following symlinks or blocking on FIFOs."""
    import errno

    from ergora.storage.assets import read_regular_bytes

    try:
        return read_regular_bytes(Path(audit), max_bytes=_MAX_AUDIT_BYTES, reject_symlink_ancestors=True)
    except (FileNotFoundError, NotADirectoryError) as error:
        raise ValueError("Required native task MCP connection receipt is missing or oversized") from error
    except OSError as error:
        if error.errno == errno.ENXIO:
            raise ValueError("Required native task MCP connection receipt is missing or oversized") from error
        raise


def _parse_audit_events(raw: bytes, label: str) -> list[dict]:
    """Decode bounded LF-framed NDJSON audit records with strict finite/unique-key JSON parsing."""
    from io import StringIO

    if len(raw) > _MAX_AUDIT_BYTES:
        raise ValueError(f"{label} exceeds {_MAX_AUDIT_BYTES} byte limit")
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
            event = definition_bundles.parse_json(line, label, finite=True, bounded=True)
        except RecursionError as error:
            raise ValueError(f"{label} exceeds maximum JSON nesting depth") from error
        if not isinstance(event, dict):
            raise ValueError(f"{label} records must be JSON objects")
        events.append(event)
    return events


def verify_native(audit: Path, scope_sha256: str) -> dict:
    raw = _read_audit_bytes(audit)
    events = _parse_audit_events(raw, "Native task MCP receipt")
    ready = next(
        (
            event
            for event in events
            if event.get("method") == "tools/list" and event.get("success") is True and event.get("tools") == TOOLS
        ),
        None,
    )
    if not events or any(event.get("scope_sha256") != scope_sha256 for event in events) or ready is None:
        raise ValueError("Required native task MCP tools/list did not succeed")
    # SDK v2 also accepts protocol-valid stateless requests without initialize.
    # Its successful tools/list response is readiness evidence for both eras.
    return {
        "ready": True,
        "handshake_observed": any(
            event.get("method") == "initialize" and event.get("success") is True for event in events
        ),
        "protocol_version": ready.get("protocol_version"),
        "tools": TOOLS,
        "receipt": str(audit),
        "receipt_sha256": hashlib.sha256(raw).hexdigest(),
    }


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

    events = _parse_audit_events(raw, 'Task MCP lifecycle')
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


def _validated_read_range(files: dict, event: dict) -> tuple[str, tuple[int, int]] | None:
    if event.get('method') != 'tools/call' or event.get('success') is not True or event.get('tool') != 'read':
        return None
    read = event.get('read')
    if read is None:  # Earlier audit versions prove readiness only.
        return None
    if not isinstance(read, dict):
        raise ValueError('Native resource read differs from its fixed scope')
    uri = read.get('uri')
    if not isinstance(uri, str) or uri not in files:
        raise ValueError('Native resource read differs from its fixed scope')
    expected = files[uri]
    size, offset, count = read.get('size'), read.get('offset'), read.get('bytes')
    if (read.get('sha256') != expected['sha256'] or type(size) is not int or size != expected['size']
            or type(offset) is not int or type(count) is not int
            or not 0 <= offset <= offset + count <= expected['size']):
        raise ValueError('Native resource read differs from its fixed scope')
    return uri, (offset, offset + count)


def verify_reads(scope: dict, audit: bytes) -> dict:
    """Require continuous byte delivery of resources absent from the inline prompt.

    The original invocation owns the scope/audit identities. These successful
    server responses prove delivered ranges, not that a model understood them.
    Inline instructions, context and SKILL.md are already in the sealed prompt.
    """
    files = scope['files']
    required = {uri: details for uri, details in files.items() if not _is_inlined_in_prompt(uri, details)}
    ranges = {uri: [] for uri in required}
    for event in _parse_audit_events(audit, 'Native resource read audit'):
        delivered = _validated_read_range(files, event)
        if delivered is not None and delivered[0] in ranges:
            ranges[delivered[0]].append(delivered[1])
    coverage = {}
    for uri, intervals in ranges.items():
        end = 0
        for start, finish in sorted(intervals):
            if start > end:
                break
            end = max(end, finish)
        if not intervals or end != required[uri]['size']:
            raise ValueError('Required scoped resource was not completely read: ' + uri)
        coverage[uri] = {'sha256': required[uri]['sha256'], 'size': required[uri]['size'], 'covered_bytes': end}
    return {'schema_version': 1, 'kind': 'complete-resource-coverage', 'attachments': coverage,
            'basis': 'Complete sealed inline material and continuous successful native read responses'}


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("Usage: python -m ergora.agents.mcp SCOPE SHA256 AUDIT")
    serve(Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]))
