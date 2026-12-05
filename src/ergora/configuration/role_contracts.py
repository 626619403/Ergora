"""Role requirements for project registrations and standalone agent runs."""

import json

from ergora._paths import DATA_ROOT

TEMPLATES = ("repository-governance", "large-change", "training-optimization")


def agent_contract(template: str) -> dict:
    if template not in TEMPLATES:
        raise ValueError(f"Unknown template: {template}")
    filename = "training" if template == "training-optimization" else template
    return json.loads((DATA_ROOT / f"{filename}-agents.json").read_text(encoding="utf-8"))
