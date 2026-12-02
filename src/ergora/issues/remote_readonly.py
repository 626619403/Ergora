"""Strictly read-only remote GitHub inspection tool built on GitHubBackend.

Exposes bounded repository, issue, pull-request, and branch-ref reads with zero
write or mutation operations. Supports both anonymous public reads (when no
token environment variable is populated) and authenticated reads via an explicit
token environment variable, while blocking SSRF and credential leakage over
non-HTTPS or untrusted endpoints.
"""

from __future__ import annotations

import os
import re
from typing import Any
from urllib.parse import urlsplit

from ergora.issues.backends import GitHubBackend, _HTTPStatusError

_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_BRANCH_RE = re.compile(r"^[A-Za-z0-9._/-]{1,200}$")
_TOKEN_ENV_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

DEFAULT_GITHUB_API_URL = "https://api.github.com"
DEFAULT_GITHUB_TOKEN_ENV = "GITHUB_TOKEN"  # noqa: S105  # Environment variable name, not a secret


def _validate_repo(repo: str) -> str:
    if not isinstance(repo, str) or not _REPO_RE.fullmatch(repo) or ".." in repo:
        raise ValueError(f"Invalid GitHub repository slug (expected 'owner/repo'): {repo!r}")
    return repo


def _validate_branch(branch: str) -> str:
    if (
        not isinstance(branch, str)
        or not _BRANCH_RE.fullmatch(branch)
        or branch.startswith(("/", "-"))
        or branch.endswith("/")
        or ".." in branch
    ):
        raise ValueError(f"Invalid Git branch name: {branch!r}")
    return branch


def _validate_token_env(token_env: str | None) -> str | None:
    if token_env is None:
        return None
    if not isinstance(token_env, str) or not _TOKEN_ENV_RE.fullmatch(token_env):
        raise ValueError(f"Invalid token environment variable name: {token_env!r}")
    return token_env


def _validate_api_url(api_url: str, *, allow_custom_api_url: bool) -> tuple[str, bool]:
    if not isinstance(api_url, str) or not api_url.strip():
        raise ValueError("api_url must be a non-empty URL string")
    raw_url = api_url.strip()
    if any(ord(ch) < 32 or ch.isspace() for ch in raw_url):
        raise ValueError(f"api_url contains forbidden whitespace or control characters: {api_url!r}")
    parsed = urlsplit(raw_url)
    if parsed.username is not None or parsed.password is not None or parsed.query or parsed.fragment:
        raise ValueError("api_url must not contain embedded credentials, query strings, or fragments")
    try:
        port = parsed.port
    except ValueError:
        raise ValueError(f"Invalid port in api_url: {api_url!r}") from None
    host = (parsed.hostname or "").lower()
    if not host:
        raise ValueError(f"Invalid api_url host: {api_url!r}")
    is_https = parsed.scheme == "https"
    is_loopback_http = parsed.scheme == "http" and host in _LOOPBACK_HOSTS

    if not allow_custom_api_url:
        if not is_https or host != "api.github.com" or port not in (None, 443) or parsed.path not in ("", "/"):
            raise ValueError(
                f"Untrusted GitHub API URL {api_url!r}; default allows only https://api.github.com "
                "(pass allow_custom_api_url=True / --allow-custom-api-url for GitHub Enterprise HTTPS or loopback)"
            )
    elif not is_https and not is_loopback_http:
        raise ValueError("Custom GitHub API URL must use https:// (or http:// strictly on loopback)")

    return raw_url.rstrip("/"), is_https


def build_readonly_binding(
    repo: str,
    *,
    api_url: str = DEFAULT_GITHUB_API_URL,
    token_env: str | None = DEFAULT_GITHUB_TOKEN_ENV,
    api_version: str = "2022-11-28",
    allow_custom_api_url: bool = False,
) -> dict[str, Any]:
    """Construct a validated GitHubBackend binding for strictly read-only use.

    When ``token_env`` is unset or empty in the process environment, ``token_env``
    is omitted from the returned binding so ``GitHubBackend`` performs genuine
    anonymous public reads instead of failing credential lookup.
    """
    valid_repo = _validate_repo(repo)
    valid_url, is_https = _validate_api_url(api_url, allow_custom_api_url=allow_custom_api_url)
    valid_token_env = _validate_token_env(token_env)
    binding: dict[str, Any] = {
        "tool": "github",
        "project": valid_repo,
        "api_url": valid_url,
        "api_version": api_version,
    }
    if valid_token_env is not None and os.environ.get(valid_token_env, "").strip():
        if not is_https:
            raise ValueError("Refusing to send GitHub credentials over plaintext http:// API URL")
        binding["token_env"] = valid_token_env
    return binding


class GitHubReadOnlyTool:
    """Bounded, read-only remote GitHub observer (no write or mutation methods)."""

    def __init__(
        self,
        binding: dict[str, Any],
        *,
        backend: GitHubBackend | None = None,
        token_env_hint: str | None = DEFAULT_GITHUB_TOKEN_ENV,
    ) -> None:
        if not isinstance(binding, dict) or binding.get("tool") != "github":
            raise ValueError("GitHubReadOnlyTool requires a validated 'github' tracker binding")
        raw_api_url = binding.get("api_url", DEFAULT_GITHUB_API_URL)
        _, is_https = _validate_api_url(raw_api_url, allow_custom_api_url=True)
        raw_token_env = binding.get("token_env")
        if raw_token_env is not None:
            _validate_token_env(raw_token_env)
            if not is_https:
                raise ValueError("Refusing to send GitHub credentials over plaintext http:// API URL")
        self._binding = dict(binding)
        self._token_env_hint = _validate_token_env(token_env_hint) if token_env_hint else DEFAULT_GITHUB_TOKEN_ENV
        self._backend = backend if backend is not None else GitHubBackend(self._binding)

    def _has_token(self) -> bool:
        token_env = self._binding.get("token_env")
        return bool(isinstance(token_env, str) and os.environ.get(token_env, "").strip())

    def _translate_error(self, error: Exception) -> ValueError:
        if isinstance(error, _HTTPStatusError) and error.status == 403 and not self._has_token():
            token_env = self._token_env_hint or DEFAULT_GITHUB_TOKEN_ENV
            return ValueError(
                f"GitHub read-only request failed with HTTP 403 (likely anonymous rate limit). "
                f"Export a read-only personal access token in {token_env} for authenticated read quota."
            )
        return ValueError(str(error))

    def diagnostics(self) -> dict[str, Any]:
        """Return safe read-only binding and token-presence diagnostics (never leaks secrets)."""
        info = dict(self._backend.diagnostics())
        has_token = self._has_token()
        info.update(
            {
                "mode": "read-only",
                "repository": self._binding["project"],
                "api_url": self._binding.get("api_url", DEFAULT_GITHUB_API_URL),
                "authenticated_token_present": has_token,
                "token_env_hint": self._token_env_hint,
                "read_access_mode": "authenticated" if has_token else "anonymous_public_read",
            }
        )
        return info

    def inspect_repository(self) -> dict[str, Any]:
        """Read native repository identity and SHA-256 receipt."""
        try:
            repo = self._backend.repository()
        except (_HTTPStatusError, ValueError) as error:
            raise self._translate_error(error) from None
        return {
            "schema_version": 1,
            "mode": "read-only",
            "authenticated_token_present": self._has_token(),
            "repository": repo,
        }

    def inspect_issue(self, issue_id: str) -> dict[str, Any]:
        """Read one GitHub issue by number as immutable read-only context."""
        try:
            observed = self._backend.read(str(issue_id), authenticated=self._has_token())
        except (_HTTPStatusError, ValueError) as error:
            raise self._translate_error(error) from None
        return {
            "schema_version": 1,
            "mode": "read-only",
            "authenticated_token_present": self._has_token(),
            "observation": observed,
        }

    def inspect_pull_request(self, number: str) -> dict[str, Any]:
        """Read one GitHub pull request and its verified base/head commits."""
        try:
            repo = self._backend.repository()
            observed = self._backend.read_review_request(repo, str(number))
        except (_HTTPStatusError, ValueError) as error:
            raise self._translate_error(error) from None
        return {
            "schema_version": 1,
            "mode": "read-only",
            "authenticated_token_present": self._has_token(),
            "observation": observed,
        }

    def inspect_branch_refs(self, head_branch: str, base_branch: str = "main") -> dict[str, Any]:
        """Read exact commit SHAs for two named GitHub branches."""
        valid_head = _validate_branch(head_branch)
        valid_base = _validate_branch(base_branch)
        try:
            refs = self._backend.repository_refs(valid_head, valid_base)
        except (_HTTPStatusError, ValueError) as error:
            raise self._translate_error(error) from None
        return {
            "schema_version": 1,
            "mode": "read-only",
            "authenticated_token_present": self._has_token(),
            "refs": refs,
        }
