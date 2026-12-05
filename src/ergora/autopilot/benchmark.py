"""Frozen benchmark inputs, paired measurements and receipt-backed round decisions.

The operator selects an ordinary job request in loop.benchmark and enumerates
the allowed candidate digests. Local jobs copy the driver argument (argv[0] by
default) into a private working directory and check driver_sha256. Set
driver_arg to 1 for an interpreter followed by a script. Kubernetes jobs pin
the container image digest. Each invocation receives one final JSON argument.

The driver echoes that argument as parameters. A measured trial reports
quality_passed, window_sha256 and [baseline, candidate] scoring pairs. The
metric is the arithmetic mean of the candidate column in the granted unit.
baseline_relative_tolerance bounds drift of the paired baseline mean from
the seed round and defaults to zero. A diagnostic occupies an ordinary slot.
Its source digest pins both physical operands and their applicability.
"""

from __future__ import annotations

import hashlib
import re
import statistics
import sys
from pathlib import Path

from ergora.autopilot.experiment_cards import validate_ceiling
from ergora.storage.assets import canonical_json_bytes, canonical_sha256, decode_record, read_raw

JOB = "root/benchmark"
DESIGN = "root/design/synthesize"
REVIEW = "root/measurement/review"
_LIMIT = 16_384
_DIGEST = re.compile(r"[a-f0-9]{64}")
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/%-]{0,63}")

# The existing local provider owns the process tree. Copy the selected driver
# into a private working directory before executing the frozen argument vector.
_LOCAL_DRIVER = """import hashlib, pathlib, shutil, subprocess, sys, tempfile
position, digest, *command = sys.argv[1:]
index = int(position)
source = pathlib.Path(command[index])
with tempfile.TemporaryDirectory() as scratch:
    driver = pathlib.Path(scratch, source.name)
    shutil.copyfile(source, driver)
    with driver.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            raise SystemExit("Benchmark driver changed")
    shutil.copymode(source, driver)
    command[index] = str(driver)
    code = subprocess.call(command, cwd=scratch)
raise SystemExit(code)
"""


def _digest(value):
    return isinstance(value, str) and _DIGEST.fullmatch(value) is not None


def _name(value):
    return isinstance(value, str) and _NAME.fullmatch(value) is not None


def _positive(value):
    return type(value) in (float, int) and 0 < value <= 2**53 - 1


def validate_grant(rule):
    grant = rule["benchmark"]
    fields = {"capability", "request", "seed", "candidates", "baseline", "workload", "oracle", "unit", "constraints"}
    if (not isinstance(grant, dict) or not fields <= grant.keys() <= fields | {"diagnostic", "driver_sha256", "driver_arg", "baseline_relative_tolerance"}
            or len(canonical_json_bytes(grant)) > _LIMIT or rule["feedback_node"] != REVIEW
            or not _positive(rule["target"]) or not _name(rule["metric"]) or not _name(grant["unit"])):
        raise ValueError("Invalid specialist benchmark grant or metric")
    tolerance = grant.get("baseline_relative_tolerance", 0)
    if type(tolerance) not in (int, float) or not 0 <= tolerance < 1:
        raise ValueError("Benchmark baseline relative tolerance must be in [0, 1)")
    candidates = grant["candidates"]
    constraints = grant["constraints"]
    if (not isinstance(candidates, list) or not 1 <= len(candidates) <= 64
            or not all(_digest(c) for c in candidates) or len(set(candidates)) != len(candidates)
            or grant["seed"] not in candidates or not all(_digest(grant[k]) for k in ("baseline", "workload", "oracle"))
            or not isinstance(constraints, dict) or not constraints
            or not all(_name(k) and isinstance(v, str) and 0 < len(v) <= 256 for k, v in constraints.items())):
        raise ValueError("Benchmark requires pinned candidates, workload, baseline, oracle and constraints")
    req = grant["request"]
    if not isinstance(req, dict) or not isinstance(req.get("command"), list):
        raise ValueError("Benchmark requires an operator-selected literal job request")
    if grant["capability"] == "job.local":
        cmd = req["command"]
        index = grant.get("driver_arg", 0)
        if (not _digest(grant.get("driver_sha256")) or type(index) is not int or not 0 <= index < len(cmd)
                or not all(isinstance(arg, str) and Path(arg).is_absolute() for arg in (cmd[0], cmd[index]))):
            raise ValueError("Local benchmark requires absolute executable and digest-pinned driver paths")
    elif (grant["capability"] != "job.k8s" or not isinstance(req.get("image"), str)
          or not re.search(r"@sha256:[a-f0-9]{64}$", req["image"]) or req.get("backoff_limit", 0) != 0):
        raise ValueError("Benchmark requires job.local or a digest-pinned Kubernetes image with zero retries")
    if "diagnostic" in grant:
        diag = grant["diagnostic"]
        model = "serial_floor" if rule["comparison"] == "at_most" else "throughput_cap"
        if (not isinstance(diag, dict) or diag.keys() != {"model", "source", "constraint", "timeout_seconds"}
                or diag["model"] not in (model, "live_capacity") or not _digest(diag["source"])
                or not _name(diag["constraint"]) or diag["constraint"] not in constraints
                or type(diag["timeout_seconds"]) is not int or not 180 <= diag["timeout_seconds"] <= 300):
            raise ValueError("Invalid bounded benchmark diagnostic")


def read_round(directory, run, number):
    path = directory / "benchmark" / f"round-{number}.json"
    doc = decode_record(read_raw(path, 65_536))
    snapshot = run if number == run["round"] else run["round_history"][number - 1]
    if (doc.get("run_id") != run["run_id"] or doc.get("round") != number
            or canonical_sha256(doc) != snapshot.get("benchmark_sha256")):
        raise ValueError("Benchmark verdict differs from the committed round")
    return doc


def data_argument(rule, previous):
    grant = rule["benchmark"]
    if previous and not previous["next_candidate"]:
        raise ValueError("The original benchmark grant has no confirmed successor")
    candidate = previous["next_candidate"] if previous else grant["seed"]
    diagnostic = bool(previous and previous["next_diagnostic"])
    if diagnostic:
        candidate = previous["current_best"]["candidate"]
    if candidate not in grant["candidates"]:
        raise ValueError("Candidate differs from the benchmark grant")
    argument = {k: grant[k] for k in ("baseline", "workload", "oracle", "constraints", "unit")}
    return {**argument, "candidate": candidate, "metric": rule["metric"], "target": rule["target"],
            "mode": "diagnostic" if diagnostic else "trial",
            **({"diagnostic": grant["diagnostic"]} if diagnostic else {})}


def effective_binding(binding, rule, argument):
    grant = rule["benchmark"]
    req = binding["request"]
    if req != grant["request"] or binding["capability"] != grant["capability"]:
        raise ValueError("Benchmark request differs from the frozen operator selection")
    cmd = req["command"]
    if binding["capability"] == "job.local":
        cmd = [sys.executable, "-I", "-c", _LOCAL_DRIVER, str(grant.get("driver_arg", 0)), grant["driver_sha256"], *cmd]
    changes = {"command": [*cmd, canonical_json_bytes(argument).decode()]}
    if argument["mode"] == "diagnostic":
        changes["timeout_seconds"] = grant["diagnostic"]["timeout_seconds"]
    request = {**req, **changes}
    return {**binding, "request": request, "input_sha256": canonical_sha256(request),
            "intent": {**binding["intent"], **changes}}


def measurement(record, result):
    """Read exactly one original output stream, including its provider identity."""
    intent = record["binding"]["intent"]
    handle, artifacts = result["handle"], result["artifacts"]
    observation = result["observation"]
    if (handle.get("run_id") != record["operation_id"] or handle.get("job_id") != "job" or not handle.get("uid")
            or handle.get("runner") != intent["provider"] or observation.get("state") != "succeeded"):
        raise ValueError("Benchmark lacks its original successful job observation")
    if intent["provider"] == "local":
        if observation.get("returncode") != 0:
            raise ValueError("Local benchmark driver did not exit successfully")
        name = "stdout.txt"
    else:
        logs = [name for name in artifacts if name.startswith("logs/")]
        if (handle.get("namespace") != intent["namespace"] or handle.get("context") != intent["context"]
                or len(logs) != 1 or not {"pods.json", "job.json"} <= artifacts.keys()):
            raise ValueError("Benchmark requires one log from the original Kubernetes Job")
        name, = logs
    stream = artifacts.get(name, {})
    text = stream.get("text")
    if not isinstance(text, str) or len(text) > _LIMIT:
        raise ValueError("Benchmark output must be bounded UTF-8 JSON")
    raw = text.encode()
    digest = hashlib.sha256(raw).hexdigest()
    if len(raw) > _LIMIT or len(raw) != stream.get("bytes") or digest != stream.get("sha256"):
        raise ValueError("Benchmark raw stream differs from its immutable receipt")
    payload = decode_record(raw)
    if canonical_sha256(payload.get("parameters")) != canonical_sha256(record["parameters"]):
        raise ValueError("Effective parameters differ from the frozen benchmark selection")
    return {"trial": payload, "receipt": digest, "job": handle["uid"], "stream": name,
            "operation_id": record["operation_id"], "job_output_sha256": canonical_sha256(result)}


def _trial(observed):
    trial = observed["trial"]
    disposition = trial.get("disposition")
    if type(trial.get("quality_passed")) is not bool:
        raise ValueError("Benchmark lacks its quality oracle result")
    if trial["parameters"]["mode"] == "diagnostic":
        if disposition == "diagnostic" and trial["quality_passed"]:
            return None
        if disposition == "diagnostic":
            raise ValueError("Benchmark diagnostic failed its quality oracle")
    if disposition in ("oom", "rejected"):
        diagnostic = trial.get("child_diagnostic")
        if (not isinstance(diagnostic, str) or not diagnostic.strip() or len(diagnostic) > 1024
                or hashlib.sha256(diagnostic.encode()).hexdigest() != trial.get("diagnostic_sha256")
                or trial["quality_passed"] or type(trial.get("child_exit")) is not int
                or (disposition == "oom" and trial["child_exit"] == 0)
                or not _name(trial.get("wall"))):
            raise ValueError("Classified benchmark failure lacks child or diagnostic evidence")
        return None
    if disposition != "measured" or trial["quality_passed"] is not True:
        raise ValueError("Unclassified benchmark outcome or missing quality result")
    pairs = trial.get("paired_samples")
    if (not isinstance(pairs, list) or not 1 <= len(pairs) <= 128 or not _digest(trial.get("window_sha256"))
            or any(not isinstance(pair, list) or len(pair) != 2 or not all(_positive(v) for v in pair) for pair in pairs)):
        raise ValueError("Benchmark requires positive paired baseline and candidate scoring samples")
    return statistics.mean(pair[1] for pair in pairs)


def _ceiling(rule, best, observed, design, review):
    """Check a single unavoidable resource bound across the entire admitted candidate set."""
    card = design.get("ceiling_reached")
    if not card or review.get("verdict") != "ceiling-reached":
        return None
    card = validate_ceiling(card)
    grant = rule["benchmark"]
    diagnostic = grant["diagnostic"]
    proof = observed["trial"].get("bound")
    receipt = observed["receipt"]
    if (review.get("ceiling_sha256") != canonical_sha256(card) or review.get("evidence") != receipt
            or card["current_best"] != best or not card["relaxations"]
            or not all(r["constraint"] in grant["constraints"] and r["source"] in (receipt, diagnostic["source"])
                       for r in card["relaxations"])
            or not isinstance(proof, dict) or proof.get("source") != diagnostic["source"]
            or proof.get("model") != diagnostic["model"] or proof.get("scope") != "all_candidates"
            or proof.get("overlap") != "single_resource"):
        return None
    model = diagnostic["model"]
    provenance = proof.get("provenance")
    if (not isinstance(provenance, dict) or canonical_sha256(provenance) != diagnostic["source"]
            or provenance.get("constraint") != diagnostic["constraint"] or provenance.get("model") != model
            or provenance.get("candidates_sha256") != canonical_sha256(sorted(grant["candidates"]))
            or provenance.get("workload") != grant["workload"] or provenance.get("constraints") != grant["constraints"]
            or provenance.get("unit") != grant["unit"] or provenance.get("scope") != "all_candidates"
            or provenance.get("overlap") != "single_resource" or not isinstance(provenance.get("assumptions"), str)
            or not provenance["assumptions"].strip()):
        return None
    lower, upper = (("required_live_bytes_at_target", "available_bytes") if model == "live_capacity"
                    else ("unavoidable_work", "maximum_rate"))
    if any(not _positive(proof.get(k)) or proof[k] != provenance.get(k) for k in (lower, upper)):
        return None
    if model == "live_capacity":
        if provenance.get("target") != rule["target"]:
            return None
        minimum, maximum = proof[lower], proof[upper]
        if not all(type(v) is int and _positive(v) for v in (minimum, maximum)) or minimum <= maximum:
            return None
        value, unit = maximum, "bytes"
    else:
        work, rate = proof[lower], proof[upper]
        value = work / rate if model == "serial_floor" else rate / work
        unit = grant["unit"]
        reachable = value <= rule["target"] if model == "serial_floor" else value >= rule["target"]
        if reachable or (best["value"] < value if model == "serial_floor" else best["value"] > value):
            return None
    bottleneck = {"observed_bound": value, "unit": unit, "model": model, "evidence": receipt}
    return card if card["physical_bottleneck"] == bottleneck else None


def verdict(rule, number, previous, observed, design, review, approved):
    trial = observed["trial"]
    params = data_argument(rule, previous)
    if trial.get("parameters") != params:
        raise ValueError("Benchmark measurement differs from the committed candidate")
    score = _trial(observed)
    baseline = statistics.mean(pair[0] for pair in trial["paired_samples"]) if score is not None else None
    reference = previous["reference_baseline"] if previous else baseline
    tolerance = rule["benchmark"].get("baseline_relative_tolerance", 0)
    comparable = baseline is not None and reference is not None and abs(baseline - reference) <= tolerance * reference
    old = previous["current_best"] if previous else None
    diagnostic = params["mode"] == "diagnostic"
    scoped = (approved and design.keys() <= {"candidate", "ceiling_reached"}
                 and review.keys() <= {"candidate", "metrics", "ceiling_sha256", "verdict", "evidence"})
    selected = (_digest(design.get("candidate")) and design["candidate"] == review.get("candidate")
                 and design["candidate"] in rule["benchmark"]["candidates"])
    metrics = review.get("metrics")
    matched = (isinstance(metrics, dict) and (metrics == {} if score is None else
               _positive(metrics.get(rule["metric"])) and metrics[rule["metric"]] == score))
    card = None
    ceiling_only = "candidate" not in design and "candidate" not in review
    if diagnostic and scoped and matched and trial["quality_passed"] and (score is None or comparable) and (selected or ceiling_only):
        card = _ceiling(rule, old, observed, design, review)
    confirmed = scoped and (selected or card is not None)
    trusted = confirmed and matched
    direction = 1 if rule["comparison"] == "at_least" else -1
    gain = None
    best = old
    reason = trial["disposition"]
    if not trusted:
        reason = "review_rejected" if not confirmed else "metric_mismatch"
    elif score is not None and not comparable:
        reason = "baseline_drift"
    elif score is not None and not diagnostic:
        if old:
            gain = direction * (score - old["value"]) / old["value"]
        if not old or (gain is not None and gain > 0):
            best = {"candidate": params["candidate"], "value": score, "unit": params["unit"], "receipt": observed["receipt"]}
            reason = "improved" if old else "seed"
        else:
            reason = "tie" if gain == 0 else "regression"
    if previous and trial.get("window_sha256") and previous.get("window_sha256") not in (None, trial["window_sha256"]):
        raise ValueError("Benchmark scoring window changed")
    if diagnostic and trusted and design.get("ceiling_reached") and not card:
        reason = "unverified_ceiling"
    gap = direction * (rule["target"] - best["value"]) / rule["target"] if best else 0
    slow = bool(gain is not None and gain < .01 and gap > .1)
    wall = trial["wall"] if trusted and reason == "oom" and not diagnostic else None
    stall = bool(previous and ((slow and previous["slow"]) or (wall and wall == previous["wall"])))
    rows = []
    cards = []
    if reason == "metric_mismatch" or (trusted and reason in {"tie", "regression", "oom", "rejected"}):
        condition = ("Reviewed metric disagrees with the original scoring samples" if reason == "metric_mismatch"
                     else "Trial fails quality or fails to improve the incumbent")
        observation = {rule["metric"]: score} if score is not None else {"scored_windows": 0}
        if "child_exit" in trial and score is None:
            observation = {"child_exit": trial["child_exit"]}
        card_id = f"trial-{number}"
        cards.append({"id": card_id, "baseline_ref": old["candidate"] if old else params["baseline"],
                      "candidate_delta": params["candidate"], "resource_budget": {"seconds": params.get("diagnostic", rule["benchmark"]["request"])["timeout_seconds"]},
                      "falsification_condition": condition, "status": reason})
        rows.append({"card_id": card_id, "observed_metric": observation, "window": observed["receipt"], "stop_reason": reason,
                     "hardware_bound": trial.get("wall", "unavailable")})
    return {"current_best": best, "reason": reason, "value": score, "receipt": observed["receipt"], "job": observed["job"],
            "operation_id": observed["operation_id"], "stream": observed["stream"], "job_output_sha256": observed["job_output_sha256"],
            "window_sha256": trial.get("window_sha256") or (previous or {}).get("window_sha256"),
            "reference_baseline": reference, "baseline": baseline, "slow": slow, "wall": wall, "stall": stall, "decision_card": card,
            "next_candidate": design["candidate"] if trusted and not card else None,
            "experiment_cards": cards, "falsified_constraints": rows}
