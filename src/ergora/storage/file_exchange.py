import hashlib
import json
import re
import sys
from pathlib import Path, PurePosixPath

from ergora.storage.assets import canonical_json_bytes as canonical
from ergora.storage.assets import canonical_sha256 as sha
from ergora.storage.assets import fsync_directory, read_raw, read_windows_contract, write_atomic_bytes


class ContractViolation(ValueError):
    pass


def require(ok, message):
    if not ok:
        raise ContractViolation(message)


MAX_RECEIPT_BYTES = 32_768
MAX_CONTEXT_BYTES = 1_000_000


def identifier(value):
    require(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,159}", value), "Invalid identifier")
    return value


def safe_file(root, relative):
    require(isinstance(relative, str) and relative and "\\" not in relative, "Invalid relative path")
    p = PurePosixPath(relative)
    require(
        not p.is_absolute() and all(x not in ("", ".", "..") for x in relative.split("/")), "Noncanonical artifact path"
    )
    target = root / relative
    require(target.resolve().is_relative_to(root), "Path escapes trusted root")
    # Reject symlinks even if they point back inside the root.
    for parent in [target, *target.parents]:
        if parent == root:
            break
        require(not parent.is_symlink(), "Symlinks are not accepted")
    return target


if sys.platform == 'win32':
    read_raw = read_windows_contract


def read_json(path):
    return json.loads(read_raw(path))


def publish(path, value, *, read_limit=1_048_576):
    """Create immutable complete JSON. Retrying equal bytes is idempotent."""
    raw = canonical(value) + b"\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        write_atomic_bytes(path, raw, exclusive=True)
    except FileExistsError:
        require(read_raw(path, read_limit) == raw, "Immutable publication conflicts with existing bytes")
        fsync_directory(path.parent)


class FileAdapter:
    """Bounded operations on trusted mounted directories; no shell execution."""

    context_limit_bytes = MAX_CONTEXT_BYTES
    job_limit_bytes = 1_048_576

    def __init__(self, config: dict):
        self.config = dict(config)
        keys = ("requests", "receipts", "artifacts", "approvals", "fences")
        self.roots = {}
        for key in keys:
            value = config[key]
            require(isinstance(value, str) and Path(value).is_absolute(), key + " must be absolute")
            root = Path(value)
            require(not root.is_symlink(), key + " root cannot be a symlink")
            self.roots[key] = root.resolve()
        for a, first in self.roots.items():
            for b, second in self.roots.items():
                if a != b:
                    require(not first.is_relative_to(second), "Adapter roots must be disjoint")
        # Explicit acknowledgment helps avoid accidentally sharing these volumes with Codex.
        require(
            config.get("trusted_receipts") is True,
            "Receipt/approval volumes must be trusted and inaccessible to coding agents",
        )

    def path(self, key, relative):
        return safe_file(self.roots[key], relative)

    def read_job(self, path):
        return json.loads(read_raw(path, self.job_limit_bytes))

    async def submit(self, context):
        require(
            len(canonical(context)) <= self.context_limit_bytes,
            "Stage context exceeds its byte limit; put long content in artifacts and split the task",
        )
        task_id = identifier(context["task_id"])
        job_id = identifier(context["job_id"])
        fence = self.path("fences", task_id + ".json")
        require(not fence.exists(), "Task is fenced; no additional stage may be submitted")
        envelope = {"schema_version": 1, "job_id": job_id, "job_sha256": sha(context), "context": context}
        require(len(canonical(envelope)) + 1 <= self.job_limit_bytes, "Complete job envelope exceeds its byte limit")
        publish(self.path("requests", task_id + "/" + job_id + ".json"), envelope, read_limit=self.job_limit_bytes)
        # A fence racing this write is safe only because the executor checks the fence.
        require(not fence.exists(), "Task fenced during stage publication; executor must suppress it")
        return {"task_id": task_id, "job_id": job_id, "job_sha256": envelope["job_sha256"], "context": context}

    def verify_receipt(self, job, receipt):
        require(
            isinstance(receipt, dict) and type(receipt.get("schema_version")) is int and receipt["schema_version"] == 1,
            "Receipt schema mismatch",
        )
        require(
            len(canonical(receipt)) <= MAX_RECEIPT_BYTES,
            "Receipt metadata exceeds 32 KiB; store long logs in artifacts",
        )
        require(
            set(receipt)
            <= {
                "schema_version",
                "job_id",
                "job_sha256",
                "state",
                "actor",
                "candidate_sha",
                "artifacts",
                "checks",
                "detail",
            },
            "Unexpected receipt fields; store evidence in artifacts",
        )
        require(
            receipt.get("job_id") == job["job_id"] and receipt.get("job_sha256") == job["job_sha256"],
            "Receipt is bound to another job/context",
        )
        require(receipt.get("state") in {"SUCCEEDED", "FAILED", "CANCELLED"}, "Only terminal receipts may be published")
        require("detail" not in receipt or isinstance(receipt["detail"], str), "Receipt detail must be a string")
        actor = receipt.get("actor", {})
        require(isinstance(actor, dict), "Actor must be an object")
        for field in ("id", "session_id", "role", "kind"):
            require(
                isinstance(actor.get(field), str) and bool(actor[field].strip()),
                "Trusted actor identity missing: " + field,
            )
        require(actor["kind"] in {"agent", "ci", "human"}, "Invalid actor kind")
        require(
            isinstance(receipt.get("candidate_sha"), str)
            and re.fullmatch(r"(?:[a-f0-9]{40}|[a-f0-9]{64})", receipt["candidate_sha"]),
            "Candidate full commit required",
        )
        artifacts = receipt["artifacts"]
        require(isinstance(artifacts, list) and len(artifacts) <= 100, "Artifact list missing or oversized")
        names = set()
        for artifact in artifacts:
            require(isinstance(artifact, dict), "Invalid artifact")
            name = artifact.get("name")
            require(isinstance(name, str) and name and name not in names, "Duplicate/empty artifact name")
            names.add(name)
            require(
                isinstance(artifact.get("sha256"), str) and re.fullmatch(r"[a-f0-9]{64}", artifact["sha256"]),
                "Invalid artifact digest",
            )
            raw = read_raw(self.path("artifacts", artifact.get("path")), 16_777_216)
            require(hashlib.sha256(raw).hexdigest() == artifact["sha256"], "Artifact bytes do not match receipt digest")
        checks = receipt.get("checks", [])
        require(isinstance(checks, list) and len(checks) <= 100, "checks must be a list of at most 100 entries")
        seen = set()
        for check in checks:
            require(
                isinstance(check, dict)
                and isinstance(check.get("id"), str)
                and bool(check["id"].strip())
                and check["id"] not in seen,
                "Duplicate/invalid check ID",
            )
            seen.add(check["id"])
            require(check.get("status") in {"pass", "fail"}, "Checks cannot be skipped or unknown")
            require(check.get("artifact") in names, "Each check must point to an existing hashed artifact")
        return receipt

    async def poll(self, job):
        path = self.path("receipts", job["task_id"] + "/" + job["job_id"] + ".json")
        if not path.exists():
            return None
        return self.verify_receipt(job, read_json(path))
