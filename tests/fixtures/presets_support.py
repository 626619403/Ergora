"""Shared preset publication helpers for tests (ERG-TEST-01)."""

from __future__ import annotations

import json
import runpy
from pathlib import Path

import ergora.definitions.workflows as workflows

_EXAMPLES = Path(__file__).resolve().parents[2] / "examples"


def _selected_engineering_review(state):
    example = _EXAMPLES / "composition/pr-review-selected"
    installed = workflows.install_preset(state, "engineering-review")
    base = installed["root"]
    document = json.loads((example / "root.revision.example.json").read_bytes())
    published = workflows.revise(state, base["id"], base["version"], base["digest"], document, publish=True)
    return installed, published


def _publish_selected_moe(state):
    example = _EXAMPLES / "composition/optimization-selected-moe"
    return example, runpy.run_path(str(example / "publish.py"))["publish"](state, example)
