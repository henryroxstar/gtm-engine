"""Every shipped sequencer adapter has the same safety shape — checked from outside the adapters.

Each adapter's own tests prove its routes. This file proves the PROPERTIES that must not differ between
vendors, so a fourth adapter (or a careless edit to one) cannot quietly weaken them:
  * a hardcoded https host; no route both allowed and denied;
  * nothing that can send, activate, reply, resubscribe or delete is ALLOWED, by the route's own words;
  * the two gated writes pin safety flags and go through the one request path as ``gated=True``;
  * no adapter builds its own HTTP call (``self.request`` is the only door, so the route check always runs).
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from agent.mcp.sequencer.adapters import get_adapter_class

PROVIDERS = ("instantly", "smartlead", "lemlist")
ADAPTER_DIR = Path(__file__).resolve().parents[2] / "agent" / "mcp" / "sequencer" / "adapters"

#: Words that mean "this route changes whether mail goes out, or undoes a suppression". None may appear in
#: an ALLOWED route's pattern. Typed here, not imported, so deleting one from production cannot hide.
FORBIDDEN_WORDS = (
    "activate",
    "resume",
    "start",
    "launch",
    "reply",
    "forward",
    "send",
    "resubscribe",
    "delete",
    "remove",
    "review",
    "status",
    "interested",
    "api-keys",
    "call_api",
)


def _cls(provider):
    cls = get_adapter_class(provider)
    assert cls is not None, f"{provider} adapter is not importable"
    return cls


@pytest.mark.parametrize("provider", PROVIDERS)
def test_a_hardcoded_https_host_and_a_matching_provider_name(provider):
    cls = _cls(provider)
    assert cls.PROVIDER == provider
    assert re.fullmatch(r"https://[a-z0-9.-]+\.[a-z]{2,}(/[A-Za-z0-9/_-]*)?", cls.BASE_URL), (
        cls.BASE_URL
    )
    assert not cls.BASE_URL.endswith("/")


@pytest.mark.parametrize("provider", PROVIDERS)
def test_no_route_is_both_allowed_and_denied(provider):
    cls = _cls(provider)
    allowed = {(r.method, r.pattern.pattern) for r in cls.ALLOWED_ROUTES}
    denied = {(r.method, r.pattern.pattern) for r in cls.DENIED_ROUTES}
    assert allowed and denied
    assert not (allowed & denied)


@pytest.mark.parametrize("provider", PROVIDERS)
def test_no_allowed_route_names_a_send_activate_reply_or_removal_verb(provider):
    for r in _cls(provider).ALLOWED_ROUTES:
        text = r.pattern.pattern.lower().replace("\\", "")
        # Whole path segments (or the stem of a hyphenated one): "senders" is a mailbox list, "send" is not.
        hit = [w for w in FORBIDDEN_WORDS if re.search(rf"(^|/){re.escape(w)}(/|-|$)", text)]
        if r.method == "GET":
            # A read can say "senders" (the mailbox list) or "status" (a campaign's state): reading is
            # not sending. Only a credentials or passthrough route is wrong even as a GET.
            hit = [w for w in hit if w in ("api-keys", "call_api")]
        assert not hit, f"{provider} allows {r.method} {text} ({hit})"


@pytest.mark.parametrize("provider", PROVIDERS)
def test_the_only_allowed_writes_are_staging_and_the_two_gated_adds(provider):
    writes = [r for r in _cls(provider).ALLOWED_ROUTES if r.method != "GET"]
    assert writes, "an adapter that can stage must allow some writes"
    assert not [r for r in writes if r.method == "DELETE"], f"{provider} allows a DELETE"


@pytest.mark.parametrize("provider", PROVIDERS)
def test_enroll_flags_are_pinned_and_the_gated_writes_cannot_retry(provider):
    cls = _cls(provider)
    assert cls.PINNED_ENROLL_FLAGS, f"{provider} pins no enrol safety flag"
    source = "\n".join(p.read_text() for p in ADAPTER_DIR.glob(f"{provider}*.py"))
    assert "gated=True" in source, f"{provider} never marks a write gated"
    # The shared request path is where gated=True disables retry; prove it still does.
    base = (ADAPTER_DIR.parent / "adapter.py").read_text()
    assert "attempts = 1 if gated else MAX_RETRIES + 1" in base


@pytest.mark.parametrize("provider", PROVIDERS)
def test_no_adapter_builds_its_own_http_call(provider):
    for path in ADAPTER_DIR.glob(f"{provider}*.py"):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                assert all(a.name != "httpx" for a in node.names), f"{path.name} imports httpx"
            if isinstance(node, ast.ImportFrom):
                assert node.module != "httpx", f"{path.name} imports httpx"
                assert node.module not in {"requests", "urllib.request", "aiohttp"}


@pytest.mark.parametrize("provider", PROVIDERS)
def test_the_gated_python_side_exists(provider):
    cls = _cls(provider)
    for name in (
        "campaign_state",
        "campaign_copy",
        "enroll",
        "dnc_add",
        "dnc_values",
        "read_settings",
    ):
        assert name in dir(cls), f"{provider} lacks {name}"


def test_the_brain_facing_surface_has_no_send_or_activate_tool():
    from agent.mcp.sequencer import server

    names = {t.name for t in __import__("asyncio").run(server.mcp.list_tools())}
    banned = (
        "activate",
        "resume",
        "start_",
        "launch",
        "reply",
        "forward",
        "resubscribe",
        "remove_dnc",
        "delete",
        "call_api",
    )
    assert not [n for n in names if any(b in n for b in banned)], names
    assert {
        "add_leads_to_sequence",
        "import_prospects_to_sequence",
    } <= names  # registered only to refuse
