"""Freeze and verify a preset's selected specialist branches."""

from __future__ import annotations

import base64
from collections.abc import Callable
from hashlib import sha256
from pathlib import Path

from ergora.definitions import agents, workflows
from ergora.definitions.bundles import DefinitionLibrary
from ergora.storage.assets import (
    canonical_json_bytes,
    canonical_sha256,
    manifest_digest,
    parse_json,
    read_regular_bytes,
)
from ergora.storage.state import State

_SELECTION_FILE = "specialist-selection.json"


def _reference(document: dict) -> dict:
    definition = document["definition"]
    return {"kind": "workflow", "id": definition["id"], "version": definition["version"], "digest": document["digest"]}


def _fanout_node(definition: dict) -> dict:
    node = next((item for item in definition["nodes"] if item["id"] == "specialists"), None)
    if node is None or node.get("ref", {}).get("kind") != "workflow":
        raise ValueError("Specialist preset requires its declared specialist fanout workflow")
    return node


def _selection(source: dict, coverage: dict | None, groups: list[str]) -> dict:
    if coverage is None or coverage["kind"] != "specialist-fanout":
        raise ValueError("Specialist selection requires authoritative preset coverage")
    available = coverage["optional_domain_groups"]
    if (not isinstance(groups, list) or any(not isinstance(group, str) or group not in available for group in groups)
            or not coverage["min_specialists"] <= len(groups) < len(available) or len(set(groups)) != len(groups)):
        raise ValueError("specialist_groups must select a valid nonempty subset of the original preset groups")
    return {"source_root": source, "coverage_sha256": canonical_sha256(coverage), "selected_groups": sorted(groups)}


def _selected_id(definition: dict, selection: dict) -> str:
    suffix = "-selected-" + canonical_sha256(selection)[:16]
    return definition["id"][:64 - len(suffix)].rstrip("-") + suffix


def _selected_fanout(definition: dict, coverage: dict, selection: dict) -> dict:
    prefix = "root/specialists/"
    declared = {name: item["leaf_path"].removeprefix(prefix)
                for name, item in coverage["optional_domain_groups"].items()}
    expected = set(declared.values())
    nodes = {node["id"]: node for node in definition["nodes"]}
    gather = nodes.get("gather", {})
    if (set(nodes) != expected | {"gather"} or gather.get("join") != "all"
            or set(gather["depends_on"]) != expected
            or any(nodes[name].get("ref", {}).get("kind") != "agent" for name in expected)
            or any("/" in path for path in expected)):
        raise ValueError("Specialist preset does not match its declared domain fanout and join")
    kept = {declared[group] for group in selection["selected_groups"]}
    retained = [node for node in definition["nodes"] if node["id"] in kept]
    retained.append({**gather, "depends_on": [name for name in gather["depends_on"] if name in kept]})
    return {**definition, "id": _selected_id(definition, selection),
            "description": "Read-only fanout for the selected specialist groups.", "nodes": retained}


def _selected_root(definition: dict, fanout: dict, selection: dict) -> dict:
    _fanout_node(definition)
    return {**definition, "id": _selected_id(definition, selection),
            "description": "Read-only proposal for the selected specialist groups.",
            "nodes": [{**node, "ref": fanout} if node["id"] == "specialists" else node
                      for node in definition["nodes"]]}


def _copy_packages(source: Path, stage: Path, composition: dict) -> None:
    for ref in workflows.bundle_references(composition):
        library = agents.library if ref["kind"] == "agent" else workflows.library
        document = library(source).get(ref["id"], ref["version"])
        if document["digest"] != ref["digest"]:
            raise ValueError("Specialist preset dependency changed before selection")
        library(stage).import_bundle(Path(document["path"]), expected_digest=ref["digest"])


def _source_definition(state: State, ref: dict) -> str:
    stored = workflows.library(state.root).read_file(ref["id"], ref["version"], ref["digest"], "workflow.json")
    if not stored["complete"]:
        raise ValueError("Specialist source definition exceeds the selection proof limit")
    return stored["content_base64"]


def stage_selected_workflow(
    home: Path, stage: Path, source_preview: dict, coverage: dict, groups: list[str],
) -> tuple[dict, str]:
    """Stage exact ordinary v1 packages for a validated selection."""
    state = State(stage)
    _copy_packages(home, state.root, source_preview)
    source = source_preview["root"]
    selection = _selection(source, coverage, groups)
    parent = workflows.get(state, source["id"], source["version"])["definition"]
    old_fanout = _fanout_node(parent)["ref"]
    fanout = workflows.get(state, old_fanout["id"], old_fanout["version"])["definition"]
    selected_fanout = _reference(workflows.revise(
        state, old_fanout["id"], old_fanout["version"], old_fanout["digest"],
        _selected_fanout(fanout, coverage, selection), publish=True,
    ))
    provenance = {"schema_version": 1, **selection,
                  "source_root_definition": _source_definition(state, source),
                  "source_fanout_definition": _source_definition(state, old_fanout)}
    encoded = canonical_json_bytes(provenance)
    changes = {"schema_version": 1, "operations": [{
        "op": "write", "path": _SELECTION_FILE, "content_base64": base64.b64encode(encoded).decode("ascii"),
    }]}
    args = (state, source["id"], source["version"], source["digest"],
            _selected_root(parent, selected_fanout, selection))
    candidate = workflows.revise(*args, resource_changes=changes, preview_resources=True)
    root = _reference(workflows.revise(
        *args, resource_changes=changes, accepted_candidate=candidate["candidate"], publish=True,
    ))
    preview = workflows.preview(state.root, root["id"], root["version"], source_preview["grant"])
    return preview, sha256(encoded).hexdigest()


def _verified_source(
    selected: dict, source: dict, encoded: str, *, selection_file: bool = False,
) -> dict:
    # A revision keeps all original resources and executable bits. Restoring
    # the original workflow.json identity lets us authenticate the source
    # bundle from the frozen selected package alone.
    raw = base64.b64decode(encoded, validate=True)
    files = dict(selected["files"])
    if selection_file:
        del files[_SELECTION_FILE]
    files["workflow.json"] = {**files["workflow.json"], "sha256": sha256(raw).hexdigest()}
    if manifest_digest(files) != source["digest"]:
        raise ValueError("Specialist selection source definition differs from its exact original bundle")
    definition = parse_json(raw.decode("utf-8-sig"), "Specialist source workflow", finite=True, bounded=True)
    if definition.get("id") != source["id"] or definition.get("version") != source["version"]:
        raise ValueError("Specialist selection source definition identity changed")
    return definition


def _selection_proof(path: Path, details: dict, expected_sha: str) -> dict:
    if details["sha256"] != expected_sha or details["executable_bits"] != 0:
        raise ValueError("Frozen specialist selection provenance differs from the admitted digest")
    raw = read_regular_bytes(path, max_bytes=65_536, reject_symlink_ancestors=True)
    if sha256(raw).hexdigest() != expected_sha:
        raise ValueError("Frozen specialist selection provenance differs from the admitted digest")
    try:
        proof = parse_json(raw.decode("utf-8"), "Specialist selection provenance", finite=True, bounded=True)
    except RecursionError as error:
        raise ValueError("Invalid frozen specialist selection provenance") from error
    if (not isinstance(proof, dict) or type(proof.get("schema_version")) is not int or proof["schema_version"] != 1
            or set(proof) != {"schema_version", "source_root", "coverage_sha256", "selected_groups",
                              "source_root_definition", "source_fanout_definition"}
            or not isinstance(proof["source_root_definition"], str)
            or not isinstance(proof["source_fanout_definition"], str)
            or canonical_json_bytes(proof) != raw):
        raise ValueError("Invalid frozen specialist selection provenance")
    return proof


def _admission_fields(run: dict) -> tuple[dict, dict, str | None]:
    config, workflow, admission = run.get("config"), run.get("workflow"), run.get("admission")
    if not isinstance(config, dict) or not isinstance(workflow, dict):
        raise ValueError("Autopilot configuration and workflow metadata must be objects")
    if admission is not None and not isinstance(admission, dict):
        raise ValueError("Autopilot admission must be an object")
    coverage = admission.get("coverage") if admission is not None else None
    if coverage is not None and not isinstance(coverage, dict):
        raise ValueError("Autopilot admission coverage must be an object")
    preset = workflow.get("preset")
    if preset is not None and not isinstance(preset, str):
        raise ValueError("Invalid Autopilot workflow preset")
    return config, coverage or {}, preset


def _verified_selection(proof: dict, config: dict, preset: str | None) -> tuple[dict, dict]:
    source = proof["source_root"]
    if (not isinstance(source, dict) or set(source) != {"kind", "id", "version", "digest"}
            or source["kind"] != "workflow"):
        raise ValueError("Invalid frozen specialist selection source reference")
    coverage = workflows.preset_coverage_for_root(source, preset_id=preset, include_historical=True)
    if coverage is None:
        raise ValueError("Frozen specialist selection has no authoritative source coverage")
    selection = _selection(source, coverage, config.get("specialist_groups", []))
    if any(proof[key] != value for key, value in selection.items()):
        raise ValueError("Frozen specialist selection does not match the original preset coverage or specialist_groups")
    if (config.get("workflow") != (preset or source["id"])
            or config.get("workflow_version") not in (None, source["version"])):
        raise ValueError("Frozen specialist selection does not match the original workflow request")
    return selection, coverage


def _verified_parent(
    library: DefinitionLibrary, selected: dict, proof: dict, coverage: dict, selection: dict,
) -> dict:
    parent = _verified_source(selected, selection["source_root"], proof["source_root_definition"], selection_file=True)
    original_child = _fanout_node(parent)["ref"]
    selected_child = _fanout_node(selected["definition"])["ref"]
    fanout = library.get(selected_child["id"], selected_child["version"])
    original = _verified_source(fanout, original_child, proof["source_fanout_definition"])
    if (fanout["digest"] != selected_child["digest"] or fanout["definition"] != _selected_fanout(original, coverage, selection)
            or selected["definition"] != _selected_root(parent, selected_child, selection)):
        raise ValueError("Frozen specialist selection differs from its exact source topology")
    return parent


def _matches_groups(reported: object, expected: set[str]) -> bool:
    return (isinstance(reported, list) and len(reported) == len(expected)
            and all(isinstance(group, str) for group in reported) and set(reported) == expected)


def _verify_coverage(
    coverage_doc: dict, coverage: dict, groups: list[str], frozen_leaves: list[dict], admitted_leaves: object,
) -> set[str]:
    available = coverage["optional_domain_groups"]
    active = set(groups)
    omitted = available.keys() - active
    leaves = [leaf["path"] for leaf in frozen_leaves]
    expected = {item["path"] for item in coverage["required_leaves"]} | {available[name]["leaf_path"] for name in active}
    counts = {"active_specialist_leaves": len(active), "total_available_specialists": len(available),
              "min_specialists": coverage["min_specialists"]}
    if (coverage_doc.get("kind") != "specialist-fanout" or coverage_doc.get("coverage_status") != "specialist-fanout"
            or not _matches_groups(coverage_doc.get("selected_groups"), active)
            or not _matches_groups(coverage_doc.get("skipped_groups"), omitted)
            or any(type(coverage_doc.get(key)) is not int or coverage_doc[key] != value for key, value in counts.items())
            or coverage_doc.get("declared_leaves") != leaves or set(leaves) != expected):
        raise ValueError("Autopilot admission coverage differs from its frozen selection")
    if (not isinstance(admitted_leaves, list) or any(not isinstance(item, dict) for item in admitted_leaves)
            or [item.get("path") for item in admitted_leaves] != leaves):
        raise ValueError("Autopilot admitted leaves differ from their frozen selection")
    if any(admitted.get("depends_on") != frozen["depends_on"]
           for admitted, frozen in zip(admitted_leaves, frozen_leaves, strict=True)):
        raise ValueError("Autopilot admitted leaf dependencies differ from their frozen selection")
    return {available[name]["leaf_path"] for name in omitted}


def verify_frozen_selection(
    checked: dict, run: dict, extract_leaves: Callable[[dict], list[dict]],
) -> set[str] | None:
    """Read omitted source paths after verifying the frozen selection."""
    config, coverage_doc, preset = _admission_fields(run)
    expected_sha = coverage_doc.get("selection_sha256")
    manifest = checked["manifest"]
    root = manifest["root"]
    manifest_dir = Path(checked["path"])
    library = workflows.library(manifest_dir / "assets")
    member = library.store / "objects" / root["digest"] / _SELECTION_FILE
    details = checked["inventory"].get(member.relative_to(manifest_dir).as_posix())
    if details is None:
        if expected_sha is not None:
            raise ValueError("Invalid frozen specialist selection admission")
        if preset is not None:
            coverage = workflows.preset_coverage(preset)
            if coverage is not None and coverage["kind"] == "specialist-fanout":
                workflows.preset_coverage_for_root(root, preset_id=preset, include_historical=True)
        return None
    if (not isinstance(expected_sha, str) or not isinstance(config.get("specialist_groups"), list)
            or coverage_doc.get("root_digest") != root["digest"]):
        raise ValueError("Invalid frozen specialist selection admission")
    if coverage_doc.get("skipped_leaf_paths") != []:
        raise ValueError("Frozen specialist selection declares an invalid skipped specialist leaf")
    proof = _selection_proof(member, details, expected_sha)
    selection, coverage = _verified_selection(proof, config, preset)
    selected = library.get(root["id"], root["version"])
    if selected["digest"] != root["digest"]:
        raise ValueError("Frozen specialist selection root differs from its manifest")
    parent = _verified_parent(library, selected, proof, coverage, selection)
    if manifest["grant"] != {"schema_version": 1, "permissions": parent["permissions"], "limits": parent["limits"]}:
        raise ValueError("Frozen specialist selection differs from its exact source grant")
    frozen_leaves = extract_leaves(checked["composition"])
    return _verify_coverage(coverage_doc, coverage, selection["selected_groups"], frozen_leaves, run.get("leaves"))
