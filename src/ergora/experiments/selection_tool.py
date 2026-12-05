"""Run a frozen finite selection using its original experiment authority and Temporal run."""

import asyncio
import hashlib
import importlib.util
import time

from ergora.experiments import consent, execution_records, round_index
from ergora.experiments.operation_owner import SelectionOperation
from ergora.graph.kernel import WorkflowTool
from ergora.storage.assets import canonical_sha256, check_input_path, decode_record, read_raw, write_immutable_record


def _load(state, project, selection):
    directory = consent.selection_directory(state.root, project, selection)
    plan, authority, ready = consent.read_authorization(state.root, project, selection, directory)
    return plan, execution_records.CycleAdmission(directory, authority), ready


def prepare(state, project, revision, request):
    if not isinstance(request, dict) or request.keys() != {"selection_id", "authorization_sha256"}:
        raise ValueError("Select the original experiment selection and authorization digest")
    if importlib.util.find_spec("temporalio") is None:
        raise ValueError("Executing an authorized experiment selection requires ergora[temporal]")
    plan, admission, ready = _load(state, project, request["selection_id"])
    authority = admission.authorization
    if (authority["sha256"] != request["authorization_sha256"] or authority["schema_version"] != 5
            or ready is None or authority["project_revision"] != revision or state.project(project)["revision"] != revision):
        raise ValueError("Experiment selection differs from its frozen controller authorization")
    return {**request, "input_sha256": authority["input_sha256"], "candidate_count": len(plan["definition"]["candidates"])}


def _folder(state, identity):
    from ergora.runtime.jobs.contract import validate_label

    operation_id = identity["operation_id"]
    validate_label(operation_id)
    return check_input_path(state.root / "selection-tools" / operation_id, state.root)


def _prefix(admission, intent, terminal):
    count = intent["candidate_count"]
    if terminal.get("run_id") != admission.submission()["run_id"] or terminal.get("selection_count") != count:
        raise ValueError("Experiment workflow result differs from its original selection or run")
    prefix = terminal["prefix"]
    if terminal.get("outcome") == "screen_search_completed" and terminal.get("sequence_trials") == count:
        path = admission.folder / "trials" / str(count - 1) / "trials.json"
        if prefix.get("path") != str(path) or prefix.get("trials") != count:
            raise ValueError("Selection trial prefix differs from its original ordinal")
        execution_records.validate_trial_prefix(prefix)
    elif terminal.get("outcome") == "selected_rounds_observed" and terminal.get("confirmed_rounds") == count:
        directory = admission.folder / "rounds" / str(count - 1)
        if prefix.get("directory") != str(directory) or prefix.get("rounds") != count:
            raise ValueError("Selection round prefix differs from its original ordinal")
        round_index.read(directory, sha256=prefix["sha256"])
        path = directory / "rounds.json"
    else:
        raise ValueError("Experiment selection lacks a complete measured prefix")
    raw = execution_records.read_raw(path, execution_records.ARTIFACT_LIMIT)
    if len(raw) != prefix["bytes"] or hashlib.sha256(raw).hexdigest() != prefix["sha256"]:
        raise ValueError("Experiment selection prefix differs from the original measured bytes")


def _confirmed_reaps(plan, admission, effects):
    from ergora.experiments.activity_grants import _cycle_target, durable_execution_observation

    pending = effects.get("unresolved", [])
    native_effects = {"consumed_submission_opportunity", "uncompleted_native_job", "uncompleted_native_fence"}
    if not pending or any(item["kind"] not in native_effects or type(item["ordinal"]) is not int for item in pending):
        raise ValueError("Original selection has unresolved non-executor effects")
    proofs = {}
    for ordinal in sorted({item["ordinal"] for item in pending}):
        operation, intent, owner = _cycle_target(plan, admission, ordinal)
        if intent is None or owner is None:
            raise ValueError("Original selection execution owner is unconfirmed")
        observed = durable_execution_observation(plan, admission.authorization["control_home"], operation, intent, owner)
        if observed["durable_stop_confirmed"] is not True or observed["executor_stop_confirmed"] is not True:
            raise ValueError("Original selection executor cleanup is unconfirmed")
        proofs[operation.ident] = canonical_sha256(observed["raw_sha256"])
    return proofs


def _closed_selection(state, plan, admission, ready, remote, terminal):
    authority = admission.authorization
    consent.stop_controller(state, authority["project"], authority["cycle_id"], authority["sha256"],
                            reason="Original selection ended without a complete measured result")
    stop = admission.observe(synchronize=True, drain=True)
    if stop["stop_durable"] is not True or stop["admission_drained"] is not True:
        raise ValueError("Original selection STOP or admission drain is unconfirmed")
    # A verified complete prefix covers earlier ordinals. Check all later native opportunities.
    completed = terminal.get("sequence_trials", terminal.get("confirmed_rounds", 0))
    effects = execution_records.remaining_trial_effects(plan, authority, admission.directory, completed, ready=ready is not None)
    confirmed = (terminal.get("stop_durable") is True and terminal.get("admission_drained") is True
                 and terminal.get("executor_stop_confirmed") is True)
    reaps = {}
    if not confirmed and effects["state"] != "quiescent":
        if plan["definition"]["execution_scope"] != execution_records.FULL_SCOPE:
            raise ValueError("Original selection executor cleanup is unconfirmed")
        reaps = _confirmed_reaps(plan, admission, effects)
    status = {"CANCELED": "cancelled", "NOT_SENT": "not_dispatched", "TIMED_OUT": "timed_out"}.get(remote, "failed")
    return {"status": status, "run_id": admission.submission().get("run_id"), "remote_status": remote,
            "stop_record_sha256": stop["record_sha256"], "executor_cleanup": "confirmed", "executor_receipts": reaps}


async def _observe_operation(op, deadline, stopped):
    task = asyncio.create_task(op.run())
    try:
        while not task.done():
            if stopped() or time.monotonic() >= deadline:
                raise TimeoutError("Selection operation reached its original graph fence")
            await asyncio.wait((task,), timeout=min(.1, max(0., deadline - time.monotonic())))
        return task.result()
    finally:
        if not task.done():
            op.request_stop()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


async def _run_original(state, identity, deadline, stopped, *, observe_only=False):
    intent = identity["intent"]
    project, selection, digest = identity["project"], intent["selection_id"], intent["authorization_sha256"]
    plan, admission, ready = _load(state, project, selection)
    if admission.authorization["sha256"] != digest or admission.authorization["input_sha256"] != intent["input_sha256"]:
        raise ValueError("Experiment selection changed after admission")
    context = execution_records._cycle_snapshot(admission.directory, plan, admission.authorization)
    original = admission.submission()
    if observe_only and not original["attempt_saved"] and admission.observe()["stop_visible"] is True:
        return _closed_selection(state, plan, admission, ready, "NOT_SENT", {})
    if original["intent"] is None:
        if observe_only:
            return None
        consent.prepare_controller(state, project, selection, digest, identity["project_revision"])
        original = admission.submission()
    mode = "reconcile-controller" if original["attempt_saved"] or observe_only else "submit-controller"
    while not stopped() and deadline - time.monotonic() >= 1:
        op = SelectionOperation(state.root, project, selection, digest, mode, snapshot=context, graph_deadline=deadline)
        result = await _observe_operation(op, deadline, stopped)
        remote = result.get("temporal_status")
        if remote in {"COMPLETED", "CANCELED", "FAILED", "TERMINATED", "TIMED_OUT"}:
            terminal = result.get("workflow_result") or {}
            if remote == "COMPLETED" and terminal.get("outcome") in {"selected_rounds_observed", "screen_search_completed"}:
                _prefix(admission, intent, terminal)
                return {"status": "succeeded", "result": terminal}
            return _closed_selection(state, plan, admission, ready, remote, terminal)
        if result["status"] != "submitted" or result.get("temporal_status") not in {None, "RUNNING"}:
            raise ValueError(f"Original selection requires reconciliation: {result}")
        if observe_only:
            return None
        mode = "reconcile-controller"
        await asyncio.sleep(min(1., max(0., deadline - time.monotonic())))
    raise TimeoutError("Graph operation stopped or reached its original deadline")


def run(state, identity, timeout, stop_requested, *, deadline):
    intent = identity["intent"]
    request = {k: intent[k] for k in ("selection_id", "authorization_sha256")}
    if prepare(state, identity["project"], identity["project_revision"], request) != intent:
        raise ValueError("Experiment selection changed before dispatch")
    folder = _folder(state, identity)
    folder.mkdir(parents=True, exist_ok=False, mode=0o700)
    write_immutable_record(folder / "intent.json", identity)
    try:
        value = asyncio.run(_run_original(state, identity, min(deadline, time.monotonic() + timeout), stop_requested))
    except (TimeoutError, KeyboardInterrupt):
        consent.stop_controller(state, identity["project"], intent["selection_id"], intent["authorization_sha256"],
                                reason="Owning graph stopped or reached its original deadline")
        raise
    return _publish(folder, identity, value)


def _publish(folder, identity, value):
    terminal = {"operation_id": identity["operation_id"], "status": value["status"]}
    if value["status"] == "succeeded":
        write_immutable_record(folder / "output.json", value["result"])
        terminal["output_sha256"] = canonical_sha256(value["result"])
    else:
        terminal["cleanup"] = value
    write_immutable_record(folder / "terminal.json", terminal)
    return terminal


def result(state, terminal):
    if terminal["status"] != "succeeded":
        raise ValueError(f"Original selection ended with {terminal['status']}")
    raw = read_raw(_folder(state, terminal) / "output.json", 1_048_576)
    output = decode_record(raw)
    if canonical_sha256(output) != terminal["output_sha256"]:
        raise ValueError("Experiment selection result no longer matches its original receipt")
    return output


def observe(state, identity, request):
    folder = _folder(state, identity)
    try:
        saved = decode_record(read_raw(folder / "intent.json", 65536))
    except FileNotFoundError:
        return {"native_status": "unconfirmed"}
    if saved != identity or request != {k: identity["intent"][k] for k in ("selection_id", "authorization_sha256")}:
        raise ValueError("Selection receipt differs from the original graph input")
    try:
        terminal = decode_record(read_raw(folder / "terminal.json", 4096))
    except FileNotFoundError:
        return {"native_status": "unknown"}
    if terminal["operation_id"] != identity["operation_id"] or terminal["status"] not in TOOL.terminal_statuses:
        raise ValueError("Selection result belongs to a different graph operation")
    if terminal["status"] != "succeeded":
        return {"native_status": terminal["status"], "cleanup": terminal["cleanup"]}
    value = result(state, terminal)
    _, admission, _ = _load(state, identity["project"], identity["intent"]["selection_id"])
    _prefix(admission, identity["intent"], value)
    return {"native_status": terminal["status"], "result": value}


def reconcile(state, identity, request, *, cancel=False):
    saved = observe(state, identity, request)
    if saved["native_status"] == "unconfirmed":
        return {"native_status": "not_dispatched"}
    if saved["native_status"] != "unknown":
        return saved
    intent = identity["intent"]
    if cancel:
        consent.stop_controller(state, identity["project"], intent["selection_id"], intent["authorization_sha256"],
                                reason="Owning graph requested STOP")
    terminal = asyncio.run(_run_original(state, identity, time.monotonic() + 10, lambda: False, observe_only=True))
    if terminal is not None:
        _publish(_folder(state, identity), identity, terminal)
        return observe(state, identity, request)
    return saved


TOOL = WorkflowTool("experiment", {"capability": "experiment.selection", "input": "request", "output": "result",
                    "label": "Run an authorized experiment selection", "label_zh": "运行已授权的实验选集",
                    "authorization": "original_selection", "stop": "original_budget_owner"},
                    prepare, run, result, observe, ("succeeded", "failed", "cancelled", "timed_out", "not_dispatched"), "succeeded", reconcile=reconcile)
