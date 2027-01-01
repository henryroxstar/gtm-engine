"""Unit tests for hardened SSRF and redirect guard (PRD-073)."""

from __future__ import annotations

import socket

import httpx
import pytest

from gtm_core import ssrf_guard
from gtm_core.ssrf_guard import (
    SSRFProhibitedError,
    SSRFRedirectLimitError,
    SSRFResponseTooLargeError,
    fetch_with_redirect_guard,
    is_private_or_prohibited_ip,
    validate_and_resolve_url,
)


def test_prohibited_ip_detection():
    # Loopback
    assert is_private_or_prohibited_ip("127.0.0.1") is True
    assert is_private_or_prohibited_ip("127.1.2.3") is True
    assert is_private_or_prohibited_ip("::1") is True

    # RFC 1918 Private
    assert is_private_or_prohibited_ip("10.0.0.1") is True
    assert is_private_or_prohibited_ip("172.16.0.5") is True
    assert is_private_or_prohibited_ip("192.168.1.100") is True

    # Link-local / Cloud Metadata
    assert is_private_or_prohibited_ip("169.254.169.254") is True
    assert is_private_or_prohibited_ip("169.254.1.1") is True

    # IPv4-mapped IPv6
    assert is_private_or_prohibited_ip("::ffff:127.0.0.1") is True
    assert is_private_or_prohibited_ip("::ffff:169.254.169.254") is True
    assert is_private_or_prohibited_ip("::ffff:10.0.0.1") is True

    # Public valid IPs
    assert is_private_or_prohibited_ip("8.8.8.8") is False
    assert is_private_or_prohibited_ip("1.1.1.1") is False
    assert is_private_or_prohibited_ip("104.244.42.1") is False


def test_validate_and_resolve_url_blocks_schemes_and_metadata():
    with pytest.raises(SSRFProhibitedError, match="Unsupported scheme"):
        validate_and_resolve_url("ftp://example.com")

    with pytest.raises(SSRFProhibitedError, match="Unsupported scheme"):
        validate_and_resolve_url("file:///etc/passwd")

    with pytest.raises(SSRFProhibitedError, match="Prohibited IP"):
        validate_and_resolve_url("http://127.0.0.1:8080/metrics")

    with pytest.raises(SSRFProhibitedError, match="Prohibited IP"):
        validate_and_resolve_url("http://169.254.169.254/latest/meta-data")


def test_validate_and_resolve_url_passes_public_domain(monkeypatch):
    def fake_getaddrinfo(host, port, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port or 80))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)

    clean_url, ip = validate_and_resolve_url("https://example.com/blog/article")
    assert clean_url == "https://example.com/blog/article"
    assert ip == "93.184.216.34"


def _resolver(monkeypatch, *answers):
    """Patch DNS to return ``answers`` in turn (the last one repeats); returns the call log."""
    calls: list[str] = []

    def fake_getaddrinfo(host, port, *args, **kwargs):
        ip = answers[min(len(calls), len(answers) - 1)]
        calls.append(host)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port or 80))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    return calls


def _client(handler) -> httpx.Client:
    """A real httpx.Client over a MockTransport: no socket is ever opened."""
    return httpx.Client(transport=httpx.MockTransport(handler), trust_env=False)


def test_connects_to_the_validated_ip_not_a_second_dns_answer(monkeypatch):
    """DNS rebinding: public at validation, private afterwards. The connection must use the first."""
    calls = _resolver(monkeypatch, "93.184.216.34", "169.254.169.254")
    seen: list[httpx.Request] = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, content=b"<html>ok</html>")

    status, body, _ = fetch_with_redirect_guard(
        "https://rebind.example.test:8443/page?q=1", client=_client(handler)
    )

    assert (status, body) == (200, b"<html>ok</html>")
    assert calls == ["rebind.example.test"]  # resolved once, never again before connecting
    (req,) = seen
    assert req.url.host == "93.184.216.34"
    assert req.url.port == 8443
    assert req.url.raw_path == b"/page?q=1"
    assert req.headers["Host"] == "rebind.example.test:8443"
    # TLS SNI (and therefore certificate hostname verification) stays on the hostname.
    assert req.extensions["sni_hostname"] == "rebind.example.test"


def test_every_redirect_hop_is_revalidated_and_repinned(monkeypatch):
    calls = _resolver(monkeypatch, "93.184.216.34", "93.184.216.35")
    seen: list[httpx.Request] = []

    def handler(request):
        seen.append(request)
        if len(seen) == 1:
            return httpx.Response(302, headers={"Location": "https://next.example.test/b"})
        return httpx.Response(200, content=b"done")

    status, body, _ = fetch_with_redirect_guard(
        "https://first.example.test/a", client=_client(handler)
    )

    assert (status, body) == (200, b"done")
    assert calls == ["first.example.test", "next.example.test"]
    assert [r.url.host for r in seen] == ["93.184.216.34", "93.184.216.35"]
    assert [r.extensions["sni_hostname"] for r in seen] == [
        "first.example.test",
        "next.example.test",
    ]


def test_redirect_to_a_private_ip_is_refused_before_connecting(monkeypatch):
    _resolver(monkeypatch, "93.184.216.34", "10.0.0.7")
    seen: list[str] = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(302, headers={"Location": "https://internal.example.test/admin"})

    with pytest.raises(SSRFProhibitedError, match="Prohibited IP 10.0.0.7"):
        fetch_with_redirect_guard("https://public.example.test/go", client=_client(handler))
    assert len(seen) == 1  # the private hop was never requested


def test_redirect_to_metadata_ip_literal_is_refused(monkeypatch):
    _resolver(monkeypatch, "93.184.216.34")

    def handler(request):
        return httpx.Response(302, headers={"Location": "http://169.254.169.254/metadata"})

    with pytest.raises(SSRFProhibitedError, match="Prohibited IP"):
        fetch_with_redirect_guard(
            "https://public-service.example.test/redirect", client=_client(handler)
        )


def test_multi_hop_redirect_exceeds_max_hops(monkeypatch):
    _resolver(monkeypatch, "93.184.216.34")
    count = {"n": 0}

    def handler(request):
        count["n"] += 1
        return httpx.Response(302, headers={"Location": f"https://example.com/hop{count['n']}"})

    with pytest.raises(SSRFRedirectLimitError, match="Redirect hop limit exceeded"):
        fetch_with_redirect_guard("https://example.com/hop0", max_hops=3, client=_client(handler))
    assert count["n"] == 4


def test_streamed_body_over_the_cap_is_refused(monkeypatch):
    _resolver(monkeypatch, "93.184.216.34")

    def chunks():
        for _ in range(10):
            yield b"x" * 1000

    def handler(request):
        # A streamed body with no Content-Length: only the running count can stop it.
        return httpx.Response(200, content=chunks())

    with pytest.raises(SSRFResponseTooLargeError, match="cap"):
        fetch_with_redirect_guard(
            "https://big.example.test/", client=_client(handler), max_bytes=5000
        )


def test_declared_content_length_over_the_cap_is_refused(monkeypatch):
    _resolver(monkeypatch, "93.184.216.34")

    def handler(request):
        return httpx.Response(200, content=b"y" * 6000)

    with pytest.raises(SSRFResponseTooLargeError, match="declares 6000"):
        fetch_with_redirect_guard(
            "https://big.example.test/", client=_client(handler), max_bytes=5000
        )


def test_body_at_the_cap_is_returned(monkeypatch):
    _resolver(monkeypatch, "93.184.216.34")

    def handler(request):
        return httpx.Response(200, content=b"z" * 5000)

    _, body, _ = fetch_with_redirect_guard(
        "https://ok.example.test/", client=_client(handler), max_bytes=5000
    )
    assert len(body) == 5000


def test_default_client_ignores_env_proxies_and_does_not_follow_redirects():
    with ssrf_guard.get_http_client() as client:
        assert client.trust_env is False
        assert client.follow_redirects is False


def test_default_path_uses_the_default_client(monkeypatch):
    """Without ``client=``, the guard builds (and closes) the hardened default client."""
    _resolver(monkeypatch, "93.184.216.34")
    built: list[httpx.Client] = []

    def factory():
        client = _client(lambda request: httpx.Response(200, content=b"ok"))
        built.append(client)
        return client

    monkeypatch.setattr(ssrf_guard, "get_http_client", factory)
    assert fetch_with_redirect_guard("https://ok.example.test/")[0] == 200
    assert built and built[0].is_closed


def test_tls_verifies_the_hostname_on_a_socket_opened_to_the_pinned_ip():
    """One layer down: httpcore opens TCP to the IP and starts TLS (cert check) against the name."""
    import httpcore

    log: list[tuple] = []

    class Stream(httpcore.MockStream):
        def start_tls(self, ssl_context, server_hostname=None, timeout=None):
            log.append(("tls", server_hostname, ssl_context.check_hostname))
            return self

    class Backend(httpcore.MockBackend):
        def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
            log.append(("tcp", host, port))
            return Stream(list(self._buffer))

    target, headers, extensions = ssrf_guard._pinned_request_args(
        "https://pinned.example.test/x", "93.184.216.34"
    )
    backend = Backend([b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok"])
    with httpcore.ConnectionPool(
        ssl_context=httpx.create_ssl_context(), network_backend=backend
    ) as pool:
        resp = pool.request("GET", str(target), headers=headers, extensions=extensions)

    assert resp.status == 200
    assert log == [("tcp", "93.184.216.34", 443), ("tls", "pinned.example.test", True)]


@pytest.mark.parametrize(
    "addr",
    [
        "100.64.0.1",
        "100.127.255.254",
        "64:ff9b::7f00:1",
        "64:ff9b::a00:1",
        "192.0.0.8",
        "198.18.0.1",
    ],
)
def test_non_global_and_nat64_wrapped_addresses_are_refused(addr):
    from gtm_core.ssrf_guard import is_private_or_prohibited_ip

    assert is_private_or_prohibited_ip(addr)


@pytest.mark.parametrize(
    "addr", ["93.184.215.14", "1.1.1.1", "2606:4700:4700::1111", "64:ff9b::101:101"]
)
def test_public_addresses_still_pass(addr):
    from gtm_core.ssrf_guard import is_private_or_prohibited_ip

    assert not is_private_or_prohibited_ip(addr)


@pytest.mark.parametrize(
    "url",
    [
        "http://postgres:5432/",
        "http://redis:6379/",
        "http://api:8000/health",
        "http://mcp:8080/health",
        "http://worker:8000/",
        "http://localhost:8000/health",
        "http://db.internal:5432/",
        "http://service.local/",
        "http://169.254.169.254/latest/meta-data/",
    ],
)
def test_t16_internal_service_names_and_metadata_refused_before_dns(monkeypatch, url):
    """T16 (TI-R14 A15): internal single-label service names, .internal/.local, and metadata are refused."""
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, proto=0: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))
        ],
    )
    with pytest.raises(SSRFProhibitedError):
        validate_and_resolve_url(url)


def test_t16_outbound_host_allowlist_enforced_when_configured(monkeypatch):
    """T16 (TI-R14 A15): when GTM_OUTBOUND_ALLOWLIST is set, only listed domains/subdomains may be fetched."""
    monkeypatch.setenv("GTM_OUTBOUND_ALLOWLIST", "example.com, .trusted.test")
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, proto=0: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))
        ],
    )
    assert validate_and_resolve_url("https://example.com/path")[1] == "93.184.216.34"
    assert validate_and_resolve_url("https://sub.example.com/path")[1] == "93.184.216.34"
    assert validate_and_resolve_url("https://api.trusted.test/v1")[1] == "93.184.216.34"
    with pytest.raises(SSRFProhibitedError, match="allowlist"):
        validate_and_resolve_url("https://unlisted.example.org/exfil")
    with pytest.raises(SSRFProhibitedError, match="allowlist"):
        validate_and_resolve_url(
            "https://192.0.2.10/exfil"
        )  # TEST-NET-1: routable-shaped, never assigned
