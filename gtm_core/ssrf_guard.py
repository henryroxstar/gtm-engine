"""Hardened SSRF and multi-hop redirect guard (PRD-073).

Blocks private/loopback/metadata ranges, then connects to the exact IP it validated: the request
goes to an IP-literal URL with the original ``Host`` header and the hostname as TLS SNI, so the
certificate is still verified against the hostname and a second DNS answer (rebinding) is never
consulted. Every redirect hop is re-validated and re-pinned, proxies from the environment are
ignored (``trust_env=False``), and the body is streamed under a hard byte cap.
"""

from __future__ import annotations

import ipaddress
import socket
import urllib.parse
from typing import Any

import httpx

#: Hard cap on a decoded response body. Streaming stops and the fetch is refused beyond it.
MAX_RESPONSE_BYTES = 5_000_000
_PROHIBITED_HOST_SUFFIXES = (".internal", ".local", ".localhost")

_REDIRECT_STATUSES = (301, 302, 303, 307, 308)


class SSRFProhibitedError(Exception):
    """Raised when an outbound URL resolves to a prohibited or private IP."""


class SSRFRedirectLimitError(Exception):
    """Raised when manual redirect traversal exceeds the maximum hop limit."""


class SSRFResponseTooLargeError(Exception):
    """Raised when a response body exceeds the byte cap."""


def is_private_or_prohibited_ip(ip_str: str) -> bool:
    """Check if an IP string is within a private, loopback, or metadata range."""
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return True

    # Handle IPv4-mapped IPv6 (e.g. ::ffff:127.0.0.1)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        return is_private_or_prohibited_ip(str(ip.ipv4_mapped))
    # NAT64 (64:ff9b::/96) embeds an IPv4 address in the low 32 bits; judge that address.
    if isinstance(ip, ipaddress.IPv6Address) and ip in ipaddress.ip_network("64:ff9b::/96"):
        return is_private_or_prohibited_ip(str(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)))

    # Anything not globally routable is refused (covers ranges the flags below miss,
    # e.g. 100.64.0.0/10 shared address space used by CGNAT and tailnets).
    return bool(
        not ip.is_global
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_unspecified
        or ip.is_multicast
    )


def validate_and_resolve_url(url: str) -> tuple[str, str]:
    """Validate scheme, resolve hostname DNS, and verify no prohibited IPs match.

    Returns (url, resolved_ip).
    """
    parsed = urllib.parse.urlsplit(url)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        raise SSRFProhibitedError(f"Unsupported scheme: {scheme!r}. Only http and https allowed.")

    hostname = parsed.hostname
    if not hostname:
        raise SSRFProhibitedError("Missing hostname in URL")

    host_norm = hostname.rstrip(".").lower()
    from .settings import get_settings

    raw_allowlist = get_settings().gtm_outbound_allowlist.strip()
    if raw_allowlist:
        allowed = [
            item.strip().lstrip(".").rstrip(".").lower()
            for item in raw_allowlist.split(",")
            if item.strip().lstrip(".").rstrip(".")
        ]
        if allowed and not any(
            host_norm == dom or host_norm.endswith(f".{dom}") for dom in allowed
        ):
            raise SSRFProhibitedError(f"Host {hostname!r} is not in outbound allowlist")

    # If hostname is a literal IP, validate directly
    try:
        ipaddress.ip_address(hostname)
        if is_private_or_prohibited_ip(hostname):
            raise SSRFProhibitedError(f"Prohibited IP literal in URL: {hostname}")
        return url, hostname
    except ValueError:
        pass

    if (
        "." not in host_norm
        or host_norm == "localhost"
        or host_norm.endswith(_PROHIBITED_HOST_SUFFIXES)
    ):
        raise SSRFProhibitedError(f"Prohibited internal hostname in URL: {hostname}")

    # Resolve via DNS
    port = parsed.port or (443 if scheme == "https" else 80)
    try:
        addrinfo = socket.getaddrinfo(hostname, port, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise SSRFProhibitedError(f"Failed to resolve DNS for {hostname}: {exc}") from exc

    resolved_ip = None
    for entry in addrinfo:
        sockaddr = entry[4]
        ip_cand = sockaddr[0]
        assert isinstance(ip_cand, str)  # a TCP sockaddr's first field is the address string
        if is_private_or_prohibited_ip(ip_cand):
            raise SSRFProhibitedError(f"Prohibited IP {ip_cand} resolved for {hostname}")
        if resolved_ip is None:
            resolved_ip = ip_cand

    if resolved_ip is None:
        raise SSRFProhibitedError(f"No IP addresses resolved for {hostname}")

    return url, resolved_ip


def get_http_client() -> httpx.Client:
    """Create default HTTP client for web extraction: no env proxies, no auto-redirects."""
    return httpx.Client(timeout=15.0, trust_env=False, follow_redirects=False)


def _pinned_request_args(url: str, resolved_ip: str) -> tuple[httpx.URL, dict, dict]:
    """The IP-literal URL to connect to, plus the Host header and SNI that keep the hostname."""
    original = httpx.URL(url)
    headers = {"User-Agent": "gtm-engine-extract/1.0", "Host": original.netloc.decode("ascii")}
    return original.copy_with(host=resolved_ip), headers, {"sni_hostname": original.host}


def _read_capped(resp: httpx.Response, max_bytes: int, url: str) -> bytes:
    declared = resp.headers.get("Content-Length", "")
    if declared.isdigit() and int(declared) > max_bytes:
        raise SSRFResponseTooLargeError(f"{url} declares {declared} bytes (cap {max_bytes})")
    chunks: list[bytes] = []
    total = 0
    for chunk in resp.iter_bytes():
        total += len(chunk)
        if total > max_bytes:
            raise SSRFResponseTooLargeError(f"{url} body exceeds the {max_bytes}-byte cap")
        chunks.append(chunk)
    return b"".join(chunks)


def fetch_with_redirect_guard(
    url: str,
    timeout_s: float = 15.0,
    max_hops: int = 3,
    client: Any | None = None,
    max_bytes: int = MAX_RESPONSE_BYTES,
) -> tuple[int, bytes, dict[str, str]]:
    """Fetch URL with manual multi-hop redirect verification, IP pinning and a body cap.

    Returns (status_code, content_bytes, headers_dict).
    """
    if client is not None:
        return _fetch(client, url, timeout_s, max_hops, max_bytes)
    with get_http_client() as cli:
        return _fetch(cli, url, timeout_s, max_hops, max_bytes)


def _fetch(
    cli: Any, url: str, timeout_s: float, max_hops: int, max_bytes: int
) -> tuple[int, bytes, dict[str, str]]:
    curr_url = url
    for hop in range(max_hops + 1):
        # Validate every hop, then connect to the IP that was validated (never re-resolve).
        _, resolved_ip = validate_and_resolve_url(curr_url)
        target, headers, extensions = _pinned_request_args(curr_url, resolved_ip)

        with cli.stream(
            "GET",
            target,
            headers=headers,
            extensions=extensions,
            follow_redirects=False,
            timeout=timeout_s,
        ) as resp:
            loc = resp.headers.get("Location")
            if resp.status_code not in _REDIRECT_STATUSES or not loc:
                return resp.status_code, _read_capped(resp, max_bytes, curr_url), dict(resp.headers)
        if hop >= max_hops:
            raise SSRFRedirectLimitError(
                f"Redirect hop limit exceeded ({max_hops}) targeting {curr_url}"
            )
        curr_url = urllib.parse.urljoin(curr_url, loc)

    raise SSRFRedirectLimitError(f"Redirect hop limit exceeded ({max_hops}) targeting {curr_url}")
