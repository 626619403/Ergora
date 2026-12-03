"""Validate project layer bindings using their component and domain contracts."""

import ipaddress
import re
from pathlib import Path
from urllib.parse import SplitResult, urlsplit

from ergora.configuration import catalog as components
from ergora.configuration import validation as contracts
from ergora.configuration.catalog import CATALOG

_TRACKER_APIS = {
    "github": "https://api.github.com",
    "gitlab": "https://gitlab.com/api/v4",
}
_URL_CONTROL_OR_SPACE_RE = re.compile(r"[\s\x00-\x1f\x7f-\x9f]")
_DNS_LABEL_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def _valid_ipv6_netloc(url: SplitResult, host: str) -> bool:
    _, closed, tail = url.netloc[1:].partition("]")
    if not closed or (tail and not tail.startswith(":")) or "%" in host:
        return False
    try:
        ipaddress.IPv6Address(host)
    except ValueError:
        return False
    return True


def _valid_http_host(url: SplitResult) -> bool:
    host = url.hostname
    if not host or len(host) > 253 or not url.netloc.isascii() or url.netloc.endswith(":"):
        return False
    if url.netloc.startswith("["):
        return _valid_ipv6_netloc(url, host)
    try:
        ipaddress.IPv4Address(host)
    except ValueError:
        labels = host.split(".")
        return all(_DNS_LABEL_RE.fullmatch(label) is not None for label in labels) and not labels[-1].isdigit()
    return True


def _check_http_url(url_text: str, *, error_message: str, loopback_http_only: bool = False) -> None:
    if (
        not isinstance(url_text, str)
        or not url_text
        or _URL_CONTROL_OR_SPACE_RE.search(url_text)
        or "?" in url_text
        or "#" in url_text
    ):
        raise ValueError(error_message)
    try:
        url = urlsplit(url_text)
        port = url.port
    except ValueError as error:
        raise ValueError(error_message) from error
    bad_scheme = url.scheme not in ("http", "https")
    if loopback_http_only and url.scheme == "http" and url.hostname not in ("127.0.0.1", "::1", "localhost"):
        bad_scheme = True
    if (
        bad_scheme
        or url.username is not None
        or url.password is not None
        or port == 0
        or not _valid_http_host(url)
        or url.query
        or url.fragment
    ):
        raise ValueError(error_message)


def validate_agent_binding(role: str, binding: dict, *, formal: bool = False) -> None:
    """Validate an agent role binding without importing backend runtime adapters."""
    tool = binding.get("tool")
    if role not in components.CHOICES or tool not in components.CHOICES[role]:
        raise ValueError(f"Agent {tool!r} does not support role {role}; choices: {components.CHOICES.get(role, ())}")
    contracts.validate(binding, components.COMPONENTS[tool]["configuration"], f"{role} binding")
    if tool == "antigravity-cli":
        components.validate_antigravity_model_effort(binding.get("model"), binding.get("effort"))
    elif tool == "deepseek-harness":
        _check_http_url(
            binding["base_url"],
            error_message="DeepSeek base_url requires HTTP(S), without credentials, query or fragment",
        )
    elif tool == "command":
        if "protocol" in binding and not set(components.ROLE_CAPABILITIES[role]) <= set(binding.get("capabilities", [])):
            raise ValueError(f"Command lacks capabilities for {role}: {components.ROLE_CAPABILITIES[role]}")
        if formal and binding.get("protocol") != "stage-json":
            raise ValueError("Formal stages require command protocol stage-json and capabilities")


def validate_kernel_binding(binding: dict) -> None:
    """Validate a kernel layer binding without importing kernel runtime helpers."""
    tool = binding.get("tool")
    if tool not in CATALOG["kernel"]:
        raise ValueError("Kernel tool must be manual or forgekernel")
    contracts.validate(binding, components.COMPONENTS[tool]["configuration"], "kernel binding")
    if tool == "manual":
        return
    for name in ("checkout", "python", "task"):
        if not Path(binding[name]).expanduser().is_absolute():
            raise ValueError(f"ForgeKernel {name} must be an absolute path")


def validate_tracker_binding(binding: dict) -> None:
    """Validate a GitHub or GitLab issue-tracker binding without constructing an HTTP client."""
    tool = binding.get("tool")
    if tool not in _TRACKER_APIS:
        raise ValueError("Select a GitHub or GitLab tracker binding to read issues")
    contracts.validate(binding, components.COMPONENTS[tool]["configuration"], "tracker binding")
    allowed = {"tool", "project", "api_url", "token_env"} | ({"api_version"} if tool == "github" else set())
    project = binding.get("project")
    if (
        set(binding) - allowed
        or not isinstance(project, str)
        or len(project) > 300
        or not re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+", project)
        or (tool == "github" and len(project.split("/")) != 2)
        or any(part in (".", "..") for part in project.split("/"))
    ):
        raise ValueError("Tracker project must name an ordinary repository namespace")
    for name, pattern in (("token_env", r"[A-Za-z_][A-Za-z0-9_]*"), ("api_version", r"[0-9]{4}-[0-9]{2}-[0-9]{2}")):
        if name in binding and (not isinstance(binding[name], str) or not re.fullmatch(pattern, binding[name])):
            raise ValueError("Invalid tracker configuration field: " + name)
    api = binding.get("api_url", _TRACKER_APIS[tool])
    if not isinstance(api, str) or not api or re.search(r"\s", api):
        raise ValueError("Tracker API requires a nonempty URL without whitespace")
    _check_http_url(
        api.rstrip("/"),
        error_message="Tracker API requires HTTPS (HTTP only on loopback), without credentials, query or fragment",
        loopback_http_only=True,
    )


def development_snapshot(project: dict, configuration: dict) -> dict:
    """Freeze the four selectable development roles under one effective configuration."""
    roles = ("inspector", "planner", "implementer", "reviewer")
    selection = {
        "schema_version": 1,
        "reference_project": project["id"],
        "project_revision": project["revision"],
        "bindings": {role: configuration["layers"][role]["binding"] for role in roles},
        "configuration": configuration,
    }
    for role, binding in selection["bindings"].items():
        validate_agent_binding(role, binding, formal=True)
    return selection


def validate_binding(layer: str, binding: dict) -> None:
    if layer not in CATALOG or not isinstance(binding, dict) or binding.get("tool") not in CATALOG[layer]:
        raise ValueError(f"Unsupported layer/tool: {layer}; choices: {CATALOG.get(layer, [])}")
    tool = binding["tool"]
    if layer in components.ROLE_CAPABILITIES:
        validate_agent_binding(layer, binding)
        return
    if layer == "kernel":
        validate_kernel_binding(binding)
        return
    if components.COMPONENTS[tool]["kind"] == "issue-tracker":
        validate_tracker_binding(binding)
        return
    contracts.validate(binding, components.COMPONENTS[tool]["configuration"], f"{layer} binding")
    if tool == "reme":
        _check_http_url(
            binding.get("endpoint", ""),
            error_message="ReMe endpoint requires HTTPS (HTTP only on loopback), without credentials, query or fragment",
            loopback_http_only=True,
        )
        if "token_env" in binding and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", binding["token_env"]):
            raise ValueError("token_env must name an environment variable")
