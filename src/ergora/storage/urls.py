"""Lexical validation of absolute HTTP(S) URLs."""

import ipaddress
import re
from dataclasses import dataclass
from urllib.parse import SplitResult, urlsplit

_CONTROL_OR_SPACE = re.compile(r"[\s\x00-\x1f\x7f-\x9f]")
_DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})


@dataclass(frozen=True)
class ParsedHttpUrl:
    scheme: str
    hostname: str
    port: int | None
    path: str

    @property
    def is_loopback(self) -> bool:
        return self.hostname in _LOOPBACK_HOSTS


def _valid_dns_or_ipv4(hostname: str, *, allow_trailing_dot: bool) -> bool:
    try:
        ipaddress.IPv4Address(hostname)
    except ValueError:
        name = hostname.removesuffix(".") if allow_trailing_dot else hostname
        labels = name.split(".")
        return len(name) <= 253 and not labels[-1].isdigit() and all(_DNS_LABEL.fullmatch(label) for label in labels)
    return True


def _validate_ipv6(hostname: str, authority: str) -> None:
    tail = authority.partition("]")[2]
    if "%" in hostname or (tail and not tail.startswith(":")):
        raise ValueError("HTTP(S) URL has an invalid hostname")
    try:
        ipaddress.IPv6Address(hostname)
    except ValueError:
        raise ValueError("HTTP(S) URL has an invalid hostname") from None


def _parse_port(parts: SplitResult) -> int | None:
    try:
        port = parts.port
    except ValueError:
        raise ValueError("Invalid port in HTTP(S) URL") from None
    if port == 0 or parts.netloc.endswith(":"):
        raise ValueError("Invalid port in HTTP(S) URL")
    return port


def parse_http_url(url: str, *, allow_trailing_dot: bool = False) -> ParsedHttpUrl:
    """Validate URL syntax without rewriting its spelling or applying caller transport policy."""
    if not isinstance(url, str) or not url:
        raise ValueError("Expected a non-empty URL string without whitespace or control characters")
    if _CONTROL_OR_SPACE.search(url):
        raise ValueError("HTTP(S) URL contains forbidden whitespace or control characters")
    if "?" in url or "#" in url:
        raise ValueError("HTTP(S) URL must be without a query or fragment")
    try:
        parts = urlsplit(url)
    except ValueError:
        raise ValueError("HTTP(S) URL has an invalid authority") from None
    if parts.scheme not in ("http", "https"):
        raise ValueError("Expected an absolute HTTP(S) URL")
    if parts.username is not None or parts.password is not None:
        raise ValueError("HTTP(S) URL must be without embedded credentials")
    hostname = parts.hostname
    if not hostname or not parts.netloc.isascii():
        raise ValueError("HTTP(S) URL has an invalid hostname")
    if parts.netloc.startswith("["):
        _validate_ipv6(hostname, parts.netloc)
    elif not _valid_dns_or_ipv4(hostname, allow_trailing_dot=allow_trailing_dot):
        raise ValueError("HTTP(S) URL has an invalid hostname")
    return ParsedHttpUrl(parts.scheme, hostname, _parse_port(parts), parts.path)
