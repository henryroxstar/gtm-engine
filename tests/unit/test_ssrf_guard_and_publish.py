"""Tests for PRD-079 OA-R7 / F-30 (T9): publish egress guard and compose forwarding.

Verifies:
- T9: Publish dispatch with an https URL whose host resolves to a private address (or is a private IP literal)
  is refused (`ok is False`, `status == "invalid"`, `sent_state == "not_sent"`) and the HTTP transport is
  never called.
- Compose contract: `PUBLISH_URL_ALLOWLIST` is forwarded in `deploy/docker-compose.yml` (`api` and `worker`).
- Regression guard: the web reader's scheme and port rules in `gtm_core.ssrf_guard.validate_and_resolve_url`
  remain unchanged (plain `http://` public URLs still pass `validate_and_resolve_url`).
"""

from __future__ import annotations

import asyncio
import socket
from pathlib import Path

import pytest
import yaml

from agent.publish import LinkedInPublisher, PublishSettings
from gtm_core.ssrf_guard import validate_and_resolve_url

REPO = Path(__file__).resolve().parents[2]


class _RecordingTransport:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def __call__(self, url: str, *, headers: dict, json: dict, timeout: float):
        self.calls.append({"url": url, "headers": headers, "json": json, "timeout": timeout})
        return 200, {"id": "urn:li:share:999"}


@pytest.mark.parametrize(
    ("url", "resolved_ip"),
    [
        ("https://internal.webhook.example/publish", "127.0.0.1"),
        ("https://internal.webhook.example/publish", "10.0.0.42"),
        ("https://internal.webhook.example/publish", "169.254.169.254"),
        ("https://internal.webhook.example/publish", "192.168.1.50"),
        ("https://192.0.2.10/webhook/publish", "192.0.2.10"),
    ],
)
def test_t9_publish_dispatch_refuses_https_url_resolving_to_private_address_without_calling_transport(
    monkeypatch: pytest.MonkeyPatch,
    url: str,
    resolved_ip: str,
) -> None:
    """T9: Publish dispatch with an https URL resolving to a private IP refuses and never calls transport."""
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, proto=0: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (resolved_ip, 443))
        ],
    )
    transport = _RecordingTransport()
    publisher = LinkedInPublisher(
        settings=PublishSettings(
            url=url,
            secret="pub-token-123456",
            enabled=True,
        ),
        transport=transport,
    )

    result = asyncio.run(publisher.publish("Hello from GTM engine"))

    assert result.ok is False
    assert result.status == "invalid"
    assert result.effective_sent_state() == "not_sent"
    assert transport.calls == []


def test_t9_publish_dispatch_allows_public_https_url(monkeypatch: pytest.MonkeyPatch) -> None:
    """Public routable https URL passes SSRF guard and calls transport."""
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, proto=0: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    transport = _RecordingTransport()
    publisher = LinkedInPublisher(
        settings=PublishSettings(
            url="https://n8n.example.com/webhook/hermes-linkedin-publish",
            secret="pub-token-123456",
            enabled=True,
        ),
        transport=transport,
    )

    result = asyncio.run(publisher.publish("Hello from GTM engine"))

    assert result.ok is True
    assert result.status == "published"
    assert len(transport.calls) == 1


def test_t9_compose_forwards_publish_url_allowlist() -> None:
    """T9 compose contract: PUBLISH_URL_ALLOWLIST is forwarded in deploy/docker-compose.yml."""
    compose_path = REPO / "deploy" / "docker-compose.yml"
    if not compose_path.exists():
        pytest.skip("deploy/docker-compose.yml not present")
    services = yaml.safe_load(compose_path.read_text(encoding="utf-8"))["services"]
    for svc in ("api", "worker"):
        env = services[svc]["environment"]
        assert "PUBLISH_URL_ALLOWLIST" in env, f"{svc} missing PUBLISH_URL_ALLOWLIST"
        assert env["PUBLISH_URL_ALLOWLIST"] == "${PUBLISH_URL_ALLOWLIST:-}"


def test_t9_reader_scheme_and_port_rules_stay_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    """OA-R7: The web reader's scheme and port rules stay as they are (http and https both allowed)."""
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, proto=0: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))
        ],
    )
    url, ip = validate_and_resolve_url("http://example.com:8080/page")
    assert url == "http://example.com:8080/page"
    assert ip == "93.184.216.34"
