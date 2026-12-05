"""Read original Temporal jobs and their registered filesystem receipts."""

import asyncio
import hashlib
import json
import os
import sys
from datetime import timedelta
from pathlib import Path

from ergora.evidence.handoff import outcome_reference_state
from ergora.execution import verification
from ergora.storage.assets import canonical_sha256 as sha
from ergora.storage.assets import decode_record, read_raw
from ergora.storage.candidate_exports import CandidateRecords
from ergora.storage.file_exchange import FileAdapter, identifier


def _method_approval(contexts, jobs, outcome, document, adapter, run_id):
    downstream = [ctx for ctx in contexts.values() if ctx["stage"].split(":", 1)[0] in ("work", "integrate", "verify", "review")]
    outcome_approval = outcome.get("plan_approval")
    approvals = [outcome_approval, *((ctx.get("approved_plan") or {}).get("approval") for ctx in downstream)]
    if not (any(isinstance(item, dict) and item.keys() & {"method_addendum", "approval_plan_sha256"} for item in approvals)
            or any("approval_plan_sha256" in (ctx.get(key) or {}) for ctx in downstream for key in ("unit", "review_ports"))):
        return {}
    if not downstream:
        raise ValueError("Method-approved outcome has no original downstream job")
    approved = downstream[0]["approved_plan"]
    if any(sha(ctx["approved_plan"]) != sha(approved) for ctx in downstream):
        raise ValueError("Original jobs disagree on their method approval")
    plan, = (item for item in jobs if item["stage"] == "plan")
    plan_sha = approved["plan_sha256"]
    proof = approved["approval"]
    if (plan["receipt_state"] != "SUCCEEDED" or plan["receipt_sha256"] != plan_sha or sha(approved["receipt"]) != plan_sha
            or ((outcome.get("status") == "REVIEW_READY" or outcome_approval is not None)
                and (outcome.get("plan_sha256") != plan_sha or sha(outcome_approval) != sha(proof)))):
        raise ValueError("Method approval has no matching original Plan and outcome")
    spec = document["legacy_spec"]
    method = proof["method_addendum"]
    methods = method["methods"]
    if (not isinstance(methods, dict) or not 1 <= len(methods) <= 24
            or not methods.keys() <= {unit["id"] for unit in spec["request"]["input"]["work_units"]}
            or any(not isinstance(value, str) or not value.strip() or "\0" in value or len(value.encode()) > 2048
                   for value in methods.values())
            or len(json.dumps(methods, ensure_ascii=False, separators=(",", ":")).encode()) > 8192
            or sha(method) != sha({"schema_version": 1, "kind": "plan-method-addendum", "task_id": spec["request"]["task_id"],
                                   "run_id": run_id, "request_sha256": spec["request_sha256"], "admission_sha256": document["sha256"],
                                   "original_plan_sha256": plan_sha, "methods": methods})):
        raise ValueError("Method addendum differs from the original run or plan")
    composite = sha({"kind": "plan-approval-with-method-addendum", "original_plan_sha256": plan_sha, "method_addendum_sha256": sha(method)})
    owner = decode_record(read_raw(adapter.path("approvals", identifier(proof["receipt_id"]) + ".json")))
    fields = {"schema_version": 1, "kind": "plan-approval", "task_id": method["task_id"],
              "request_sha256": spec["request_sha256"], "profile_sha256": spec["profile_sha256"], "plan_sha256": composite,
              "decision": "approve", "principal_type": "human", "role": "owner", "revoked": False,
              "actor_id": proof["actor_id"], "method_addendum": method}
    if (proof["approval_plan_sha256"] != composite or sha(owner) != proof["approval_sha256"]
            or any(sha(owner.get(key)) != sha(value) for key, value in fields.items())
            or any(ctx["stage"].startswith(prefix) and ctx[key].get("approval_plan_sha256") != composite
                   for ctx in downstream for prefix, key in (("work:", "unit"), ("review:", "review_ports")))):
        raise ValueError("Owner receipt differs from the original method-approved plan")
    return {"method_approval": {"state": "verified", "original_plan_sha256": plan_sha, "approval_plan_sha256": composite,
                                "method_addendum_sha256": sha(method), "owner_receipt_sha256": sha(owner)}}


async def _read(project: dict, home: Path, source: dict, index: dict | None) -> dict:
    from temporalio.client import Client

    records = CandidateRecords(project, home, source["task_id"])
    submission, started = records.submission()
    if source["run_id"] != started["run_id"]:
        raise ValueError("Select the original recorded submission run")
    client = await Client.connect("127.0.0.1:7233", namespace="default")
    handle = client.get_workflow_handle(records.workflow_id, run_id=started["run_id"], result_type=dict)
    timeout = timedelta(seconds=20)
    description = await handle.describe(rpc_timeout=timeout)
    if description.run_id != started["run_id"] or (await description.memo()).get("ergora.submission_sha256") != sha(submission):
        raise ValueError("Run does not match its original submission receipt")
    document = records.files["task.spec.json"]
    composed = "legacy_spec" in document
    config = decode_record(read_raw(Path(records.execution["config_directory"]) / "adapter.json"))
    if any(Path(config[key]) != records.root / key for key in ("artifacts", "receipts", "requests", "approvals", "fences")):
        raise ValueError("Evidence adapter differs from the registered directories")
    if composed:
        config["requests"] += "-composition"
    adapter = FileAdapter(config)
    job_events, contexts, receipts = {}, {}, {}
    usage: dict = dict(events=0, scheduled_activities=0, recorded_activity_starts=0, signal_events=0)
    first = None
    event_id = 0
    last = None
    async for event in handle.fetch_history_events(page_size=100, rpc_timeout=timeout):
        event_id += 1
        if event.event_id != event_id:
            raise ValueError("Original run history is incomplete")
        if index is not None:
            usage["events"] += 1
            usage["scheduled_activities"] += int(event.HasField("activity_task_scheduled_event_attributes"))
            usage["recorded_activity_starts"] += int(event.HasField("activity_task_started_event_attributes"))
            usage["signal_events"] += int(event.HasField("workflow_execution_signaled_event_attributes"))
        if event_id == 1:
            first = event
            attr = event.workflow_execution_started_event_attributes
            if not event.HasField("workflow_execution_started_event_attributes") or sha(await client.data_converter.decode(attr.input.payloads, [dict])) != sha([document]):
                raise ValueError("Original run input differs from its recorded creation")
        last = event
        if not event.HasField("activity_task_scheduled_event_attributes"):
            continue
        scheduled = event.activity_task_scheduled_event_attributes
        if scheduled.activity_type.name != ("ergora_work_delivery_submit" if composed else "dev_submit"):
            continue
        context, = await client.data_converter.decode(scheduled.input.payloads, [dict])
        if (context["task_id"] != records.task_id or context["request_sha256"] != records.spec["request_sha256"]
                or context["profile_sha256"] != records.spec["profile_sha256"] or sha(context["spec"]) != sha(records.spec)
                or (composed and sha(context.get("admission")) != sha(document))):
            raise ValueError("Scheduled job differs from its original input")
        job_id = identifier(context["job_id"])
        envelope = {"schema_version": 1, "job_id": job_id, "job_sha256": sha(context), "context": context}
        if index is None and event_id != source["event_id"]:
            continue
        relative = f"{records.task_id}/{job_id}.json"
        if sha(decode_record(read_raw(adapter.path("requests", relative), 4 * 1_048_576))) != sha(envelope):
            raise ValueError("Original request differs from the scheduled job")
        receipt = await adapter.poll({**envelope, "task_id": records.task_id})
        if receipt is None:
            raise ValueError("Original job receipt is unavailable")

        if index is None:
            return _verified_result(source, records, context, receipt, adapter)
        if job_id in contexts and sha(contexts[job_id]) != sha(context):
            raise ValueError("Conflicting contexts for the same original Job")
        contexts[job_id], receipts[job_id] = context, receipt
        job_events.setdefault(job_id, []).append(event_id)
    if index is None:
        raise ValueError("Selected verification event is absent from the original history")
    latest = await client.get_workflow_handle(records.workflow_id).describe(rpc_timeout=timeout)
    if (first is None or last is None or not last.HasField("workflow_execution_completed_event_attributes")
            or description.status is None or description.status.name != "COMPLETED" or latest.run_id != started["run_id"]
            or any({path.stem for path in adapter.path(name, records.task_id).glob("*.json")} != job_events.keys()
                   for name in ("requests", "receipts"))):
        raise ValueError("Preparation materials differ from the complete original closed run")
    outcome = await handle.result(follow_runs=False, rpc_timeout=timeout)
    if not isinstance(outcome, dict) or outcome["task_id"] != records.task_id or outcome["request_sha256"] != records.spec["request_sha256"]:
        raise ValueError("Original closed outcome differs from the recorded request")
    jobs = []
    for job_id, ctx in sorted(contexts.items()):
        receipt = receipts[job_id]
        job = {"job_id": job_id, "stage": ctx["stage"], "job_sha256": sha(ctx), "request_state": "matches",
               "receipt_state": receipt["state"], "receipt_sha256": sha(receipt), "receipt": receipt,
               "history_event_ids": job_events[job_id]}
        job["outcome_reference_state"] = outcome_reference_state(outcome, job)
        jobs.append(job)
    fence_path = adapter.path("fences", records.task_id + ".json")
    try:
        fence = decode_record(read_raw(fence_path))
    except FileNotFoundError:
        fence = None
    if fence is not None and sha(fence) != sha({"schema_version": 1, "task_id": records.task_id, "request_sha256": records.spec["request_sha256"]}):
        raise ValueError("External fence conflicts with the original request")
    timed = first.HasField("event_time") and last.HasField("event_time")
    seconds = (last.event_time.ToNanoseconds() - first.event_time.ToNanoseconds()) / 1e9 if timed else None
    usage.update(source="original_run_history", dev_submit_events=sum(map(len, job_events.values())), unique_jobs=len(jobs),
                 configured_work_units=len(records.spec["request"]["input"]["work_units"]),
                 workflow_span={"state": "not_recorded" if seconds is None else "invalid_timestamps" if seconds < 0 else "recorded",
                                "source": "original_run_history", "start_event_id": first.event_id, "close_event_id": last.event_id,
                                "started_at": first.event_time.ToJsonString() if first.HasField("event_time") else None,
                                "closed_at": last.event_time.ToJsonString() if last.HasField("event_time") else None,
                                "value": seconds if seconds is not None and seconds >= 0 else None, "unit": "seconds"})
    usage.update({key: {"state": "not_recorded", "value": None, "unit": unit, "source": None}
                  for key, unit in (("model_calls", "calls"), ("tokens", "tokens"), ("cost", "currency"))})
    usage["cost"]["currency"] = None
    selection = records.files["agent-bindings.json"]
    spec, profile = records.spec, records.spec["profile"]
    expected_index = {"schema_version": 1, "project": project["id"], "project_revision": project["revision"],
                      "task_id": records.task_id, "workflow_id": records.workflow_id, "run_id": started["run_id"],
                      "runtime_status": "queried", "terminal": True, "temporal_status": "COMPLETED", "original_outcome": outcome,
                      "history_jobs_sha256": sha([{"job_id": job["job_id"], "job_sha256": job["job_sha256"]} for job in jobs]),
                      "jobs": jobs, "unexpected_jobs": [], "unresolved_jobs": [], "external_confirmed": fence is not None,
                      "fence": {"state": "matches" if fence is not None else "not_recorded", "sha256": sha(fence) if fence is not None else None},
                      **_method_approval(contexts, jobs, outcome, document, adapter, started["run_id"]),
                      "lease_released_by_operation": False, "execution_success": None, "read_only": True,
                      "index_type": "original-task-evidence", "request_sha256": spec["request_sha256"], "profile_sha256": spec["profile_sha256"],
                      "contract": {"spec": spec, "spec_sha256": sha(spec), "creation_sha256": sha(records.record),
                                   "submission_sha256": sha(submission), "agent_bindings": selection, "agent_bindings_sha256": sha(selection),
                                   **({"original_input": document, "original_input_sha256": sha(document)} if composed else {})},
                      "original_outcome_sha256": sha(outcome), "budget": {"source": "frozen_task_spec.profile",
                          "profile_sha256": spec["profile_sha256"], "scope": "workflow_admission_and_waiting", "limits": profile["limits"],
                          **{k: profile[k] for k in ("stage_timeout_seconds", "approval_timeout_seconds", "poll_seconds")}},
                      "usage": usage, "published_evidence": "verified", "context_snapshots": {k: {"state": "not_recorded"} for k in
                          ("evaluations", "skills", "memories", "source_adoptions")}, "artifact_limit_bytes": 16_777_216,
                      "response_limit_bytes": (4 if composed else 1) * 1_048_576}
    if sha(expected_index) != sha(index):
        raise ValueError("Preparation handoff differs from the complete original task evidence")
    return {"status": "verified"}


def _verified_result(source, records, context, receipt, adapter):
    fixed = context["admission"]["verification"]
    candidate = source["candidate_sha"]
    actor = receipt["actor"]
    profile = records.spec["profile"]
    required_artifacts = set(profile["artifacts_by_stage"]["verify"])
    if (context["stage"] != "verify" or context["expected_candidate_sha"] != candidate or receipt["candidate_sha"] != candidate
            or sha(receipt) != source["receipt_sha256"] or receipt["state"] != "SUCCEEDED" or actor["kind"] != "ci"
            or actor["role"] != profile.get("roles", {}).get("verify", "verifier") or actor["id"] in context["author_ids"] or actor["session_id"] in context["author_sessions"]
            or not required_artifacts <= {item["name"] for item in receipt["artifacts"]}
            or not set(profile["required_checks"]) <= {c["id"] for c in receipt["checks"]}
            or any(c["status"] != "pass" for c in receipt["checks"])):
        raise ValueError("Original verification receipt differs from its candidate, verifier or checks")
    artifact, = (item for item in receipt["artifacts"] if item["name"] == "check-results")
    raw = read_raw(adapter.path("artifacts", artifact["path"]), verification.ARTIFACT_BYTES)
    subject = verification.job_subject(context["admission"], {"job_id": receipt["job_id"], "job_sha256": sha(context),
                                                              "context": context}, records.root)
    if hashlib.sha256(raw).hexdigest() != artifact["sha256"]:
        raise ValueError("Original verification artifact changed")
    verification.read_report(raw, fixed, subject, process_root=records.root / "processes")
    return {**source, "project": fixed["project"], "project_revision": fixed["project_revision"],
            "check_results_sha256": artifact["sha256"], "fixed_check_ids": sorted(fixed["checks"]), "status": "validated"}


def authenticate_index(project, home, index):
    source = {"task_id": index["task_id"], "run_id": index["run_id"]}
    import subprocess

    from ergora.configuration.installation import validate_installation
    from ergora.runtime.commands import registered_command

    execution = project["registration"]["definition"]["execution"]
    installation = validate_installation(Path(execution["installation"]))
    command = registered_command(installation, module="evidence.original_jobs", application_dependencies=True)
    request = {"project": project, "control_home": str(home), "source": source, "index": index, "timeout": 20}
    result = subprocess.run(command, input=json.dumps(request, allow_nan=False), capture_output=True, text=True,
                            encoding="utf-8", env={**os.environ, "ERGORA_EXECUTION_INSTALLATION": str(installation),
                            "AGENTFLOW_CONFIG_DIR": execution["config_directory"], "AGENTFLOW_STATE_DIR": execution["state_directory"]},
                            timeout=25)
    if result.returncode or json.loads(result.stdout) != {"status": "verified"}:
        details = result.stderr.strip().splitlines()
        raise ValueError(details[-1] if details else "Original run evidence unavailable")


def main() -> None:
    request = json.load(sys.stdin)
    result = asyncio.run(asyncio.wait_for(_read(request["project"], Path(request["control_home"]), request["source"], request.get("index")),
                                          timeout=request["timeout"]))
    print(json.dumps(result, allow_nan=False))


if __name__ == "__main__":
    main()
