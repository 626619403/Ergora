"""Project memories are canonical here; ReMe is an optional retrieval projection."""

import json
import os
import uuid
from datetime import UTC, datetime
from types import EllipsisType
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from ergora.configuration import catalog as components
from ergora.storage.state import State, file_lock, now


def parse_expiry(value: str | None) -> datetime | None:
    if value is None:
        return None
    try:
        instant = datetime.fromisoformat(value)
        if instant.tzinfo is None or instant.utcoffset() is None:
            raise ValueError("Timezone is required")
        return instant.astimezone(UTC)
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError("Memory expires_at must be an ISO 8601 timestamp with timezone, or null") from error


def _validity(document: dict, observed: datetime) -> str:
    if document["status"] == "deleted":
        return "deleted"
    expiry = parse_expiry(document.get("expires_at"))
    return "expired" if expiry is not None and observed >= expiry else "valid"


def catalog(state: State, project_id: str) -> dict:
    """Review all latest revisions at one server time; this is not a recall source."""
    state.project(project_id)
    with state.connect() as db:
        rows = db.execute("""SELECT document FROM memories m WHERE project=? AND revision=(
            SELECT MAX(revision) FROM memories WHERE project=m.project AND id=m.id) ORDER BY rowid DESC""", (project_id,))
        documents = [json.loads(row[0]) for row in rows]
    observed = now()
    instant = datetime.fromisoformat(observed)
    return {"project": project_id, "observed_at": observed,
            "records": [{"record": doc, "validity": _validity(doc, instant)} for doc in documents]}


def records(state: State, project_id: str, include_deleted: bool = False) -> list[dict]:
    return [item["record"] for item in catalog(state, project_id)["records"]
            if item["validity"] == "valid" or (include_deleted and item["validity"] == "deleted")]


def history(state: State, project_id: str, memory_id: str) -> list[dict]:
    state.project(project_id)
    with state.connect() as db:
        result = [json.loads(row[0]) for row in db.execute(
            "SELECT document FROM memories WHERE project=? AND id=? ORDER BY revision", (project_id, memory_id))]
    if not result:
        raise ValueError("Unknown memory in this project")
    return result


def validate_source(source: dict) -> None:
    if not isinstance(source, dict) or set(source) != {"uri", "revision"} or any(
        not isinstance(source[k], str) or not source[k].strip() for k in ("uri", "revision")
    ):
        raise ValueError("Source must contain nonempty uri and revision strings")


def save(state: State, project_id: str, text: str, source: dict, memory_id: str | None = None,
         expected_revision: int = 0, *, expires_at: str | None | EllipsisType = ...) -> dict:
    """Omitted expiry preserves the latest revision's limit; explicit null clears it."""
    state.project(project_id)
    if not isinstance(text, str) or not text.strip() or len(text) > 100_000:
        raise ValueError("Memory requires 1–100000 characters")
    validate_source(source)
    if expires_at is not ...:
        expiry = parse_expiry(expires_at)
        expires_at = expiry.isoformat() if expiry is not None else None
    is_correction = memory_id is not None
    memory_id = memory_id or uuid.uuid4().hex
    with state.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        latest = db.execute("SELECT MAX(revision) FROM memories WHERE project=? AND id=?", (project_id, memory_id)).fetchone()[0]
        if is_correction and latest is None:
            raise ValueError("Unknown memory in this project")
        if (latest or 0) != expected_revision:
            raise ValueError("Memory revision changed; reload before saving")
        if expires_at is ...:
            previous = db.execute("SELECT document FROM memories WHERE project=? AND id=? AND revision=?",
                                  (project_id, memory_id, latest)).fetchone()
            expires_at = json.loads(previous[0]).get("expires_at") if previous else None
        document = {"project": project_id, "id": memory_id, "revision": expected_revision + 1,
                    "text": text, "source": source, "observed": now(), "status": "active"}
        if expires_at is not None:
            document["expires_at"] = expires_at
        db.execute("INSERT INTO memories VALUES (?, ?, ?, ?)",
                   (project_id, memory_id, document["revision"], json.dumps(document)))
    return document


def delete(state: State, project_id: str, memory_id: str, expected_revision: int) -> dict:
    state.project(project_id)
    with state.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        versions = [json.loads(row[0]) for row in db.execute(
            "SELECT document FROM memories WHERE project=? AND id=? ORDER BY revision", (project_id, memory_id))]
        if not versions:
            raise ValueError("Unknown memory in this project")
        latest = db.execute("SELECT MAX(revision) FROM memories WHERE project=? AND id=?", (project_id, memory_id)).fetchone()[0]
        if latest != expected_revision:
            raise ValueError("Memory revision changed; reload before deleting")
        for version in versions:
            version.update(text="", source={}, status="deleted")
            db.execute("UPDATE memories SET document=? WHERE project=? AND id=? AND revision=?",
                       (json.dumps(version), project_id, memory_id, version["revision"]))
        document = {"project": project_id, "id": memory_id, "revision": latest + 1,
                    "text": "", "source": {}, "observed": now(), "status": "deleted"}
        db.execute("INSERT INTO memories VALUES (?, ?, ?, ?)", (project_id, memory_id, latest + 1, json.dumps(document)))
    return {**document, "remote_deletion": "run memory sync to propagate to any configured ReMe mirrors"}


def restore(state: State, project_id: str, memory_id: str, revision: int, expected_revision: int) -> dict:
    versions = history(state, project_id, memory_id)
    selected = next((v for v in versions if v["revision"] == revision), None)
    if selected is None or selected["status"] != "active":
        raise ValueError("Revision unavailable; deleted content cannot be restored")
    return save(state, project_id, selected["text"], selected["source"], memory_id, expected_revision,
                expires_at=selected.get("expires_at"))


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _job(binding: dict, operation: str, payload: dict) -> dict:
    from ergora.configuration.bindings import validate_binding

    # Saved mirrors can outlive a project binding and its original validation.
    validate_binding("memory", binding)
    headers = {"Content-Type": "application/json"}
    if binding.get("token_env"):
        token = os.environ.get(binding["token_env"])
        if not token:
            raise ValueError(f"ReMe credential variable is unavailable: {binding['token_env']}")
        headers["Authorization"] = f"Bearer {token}"
    request = Request(binding["endpoint"].rstrip("/") + "/" + operation,
                      data=json.dumps(payload).encode(), headers=headers)
    try:
        with build_opener(ProxyHandler({}), _NoRedirectHandler()).open(request, timeout=15) as response:
            data = response.read(2_000_001)
    except HTTPError as error:
        if 300 <= error.code < 400:
            error.close()
            raise ValueError(f"ReMe {operation} refused HTTP redirect ({error.code})") from None
        raise
    if len(data) > 2_000_000:
        raise ValueError("ReMe response exceeded 2 MB")
    result = json.loads(data)
    if not result["success"]:
        if operation == "delete" and result.get("metadata", {}).get("error") == "not found":
            return result
        raise ValueError(f"ReMe {operation} failed; local canonical memory remains intact")
    return result


def sync(state: State, project_id: str, rebuild: bool = False, *, project: dict | None = None) -> dict:
    from ergora.configuration.bindings import validate_binding

    project = state.project(project_id) if project is None else project
    binding = components.resolve_binding(project, "memory")["binding"]
    validate_binding("memory", binding)
    # A per-project file lock spans remote requests, without holding a SQLite write transaction.
    lockdir = state.root / "locks"
    lockdir.mkdir(exist_ok=True)
    with file_lock(lockdir / f"memory-{project_id}.lock"):
        current = {item["record"]["id"]: item for item in catalog(state, project_id)["records"]}
        with state.connect() as db:
            if binding["tool"] == "reme":
                db.execute("BEGIN IMMEDIATE")
                for item in current.values():
                    if item["validity"] != "valid":
                        continue
                    doc = item["record"]
                    db.execute("INSERT OR IGNORE INTO memory_mirrors VALUES (?, ?, ?, 0, ?)",
                               (project_id, binding["endpoint"], doc["id"], json.dumps(binding)))
            mirrors = list(db.execute("SELECT * FROM memory_mirrors WHERE project=?", (project_id,)))
        changed = 0
        for row in mirrors:
            doc = current[row["id"]]["record"]
            remote_binding = json.loads(row["binding"])
            if binding["tool"] == "reme" and binding["endpoint"] == row["endpoint"]:
                remote_binding = binding
                with state.connect() as db:
                    db.execute("UPDATE memory_mirrors SET binding=? WHERE project=? AND endpoint=? AND id=?",
                               (json.dumps(binding), project_id, row["endpoint"], doc["id"]))
            path = f"digest/ergora/{project_id}/{doc['id']}.md"
            if _validity(doc, datetime.fromisoformat(now())) != "valid":
                _job(remote_binding, "delete", {"path": path})
                with state.connect() as db:
                    db.execute("DELETE FROM memory_mirrors WHERE project=? AND endpoint=? AND id=?",
                               (project_id, row["endpoint"], doc["id"]))
                changed += 1
            elif rebuild or row["revision"] != doc["revision"]:
                _job(remote_binding, "write", {"path": path, "name": doc["id"], "content": doc["text"],
                     "metadata": {"ergora_project": project_id, "ergora_revision": doc["revision"],
                                  "source": doc["source"], "expires_at": doc.get("expires_at")}})
                with state.connect() as db:
                    db.execute("UPDATE memory_mirrors SET revision=?, binding=? WHERE project=? AND endpoint=? AND id=?",
                               (doc["revision"], json.dumps(remote_binding), project_id, row["endpoint"], doc["id"]))
                changed += 1
    return {"project": project_id, "changes_acknowledged": changed, "index_visibility": "eventual; controlled by ReMe watcher"}


def search(state: State, project_id: str, query: str, limit: int = 10, *, project: dict | None = None) -> dict:
    if not query.strip() or not 1 <= limit <= 100:
        raise ValueError("Require a query and limit of 1–100")
    project = state.project(project_id) if project is None else project
    binding = components.resolve_binding(project, "memory")["binding"]
    if binding["tool"] == "sqlite":
        view = catalog(state, project_id)
        docs = [item["record"] for item in view["records"] if item["validity"] == "valid"]
        terms = query.casefold().split()
        scored = [(sum(term in doc["text"].casefold() for term in terms), doc) for doc in docs]
        matches = [doc for score, doc in sorted(scored, key=lambda pair: pair[0], reverse=True) if score > 0][:limit]
    else:
        sync(state, project_id, project=project)
        by_path = {f"digest/ergora/{project_id}/{doc['id']}.md": doc for doc in records(state, project_id)}
        if not by_path:
            return {"project": project_id, "backend": "reme", "observed_at": now(), "results": []}
        response = _job(binding, "search", {"query": query, "limit": limit, "expand_links": False,
                                          "search_filter": {"paths": list(by_path)}})
        # RPC may outlive expiry or a local correction/deletion. Remote text and
        # ranking never authorize a stale or newly substituted local revision.
        view = catalog(state, project_id)
        current = {f"digest/ergora/{project_id}/{item['record']['id']}.md": item["record"]
                   for item in view["records"] if item["validity"] == "valid"}
        matches = []
        seen = set()
        for hit in response["metadata"]["results"]:
            path = hit["path"]
            if (path in by_path and path in current and path not in seen
                    and current[path]["revision"] == by_path[path]["revision"]):
                matches.append(current[path])
                seen.add(path)
    return {"project": project_id, "backend": binding["tool"], "observed_at": view["observed_at"], "results": matches[:limit]}
