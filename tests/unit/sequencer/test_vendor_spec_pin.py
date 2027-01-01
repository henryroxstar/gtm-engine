"""U4 & U4a — Vendor OpenAPI / route spec pin and deny-vocabulary stem scan.

U4: For Instantly, Smartlead, and lemlist, loads the pinned vendor route/spec JSON fixture and asserts
    every operation is classified as allowed or denied — none unclassified.
U4a: Stem scan over the specs: any operation whose path matches activate|start|resume|review|reply|forward|warmup|launch
    or whose method is DELETE must be classified 'denied', unless it appears in a hand-signed exception set
    (e.g. gated Python-only enrol/DNC-add dispatchers, or safe staging attachments).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent.mcp.sequencer.adapters.instantly_routes import (
    ALLOWED_TEMPLATES as INSTANTLY_ALLOWED,
)
from agent.mcp.sequencer.adapters.instantly_routes import (
    DENIED_TEMPLATES as INSTANTLY_DENIED,
)
from agent.mcp.sequencer.adapters.lemlist_common import (
    ALLOWED_ROUTES as LEMLIST_ALLOWED,
)
from agent.mcp.sequencer.adapters.lemlist_common import (
    DENIED_ROUTES as LEMLIST_DENIED,
)
from agent.mcp.sequencer.adapters.smartlead_routes import (
    ALLOWED_SPECS as SMARTLEAD_ALLOWED,
)
from agent.mcp.sequencer.adapters.smartlead_routes import (
    DENIED_SPECS as SMARTLEAD_DENIED,
)

FIXTURES_DIR = Path(__file__).resolve().parents[2] / "fixtures" / "vendor_specs"


def _load_fixture(filename: str) -> dict:
    path = FIXTURES_DIR / filename
    assert path.is_file(), f"Missing pinned vendor spec fixture at {path}"
    return json.loads(path.read_text(encoding="utf-8"))


def test_u4_instantly_spec_pin_and_classification():
    data = _load_fixture("instantly_v2.json")
    assert data["vendor"] == "instantly"
    assert data["api_version"] == "2.0.0"
    allowed_set = frozenset(INSTANTLY_ALLOWED)
    denied_set = frozenset(INSTANTLY_DENIED)

    assert data["operations_count"] == len(data["operations"])
    assert data["operations_count"] >= 200

    for op in data["operations"]:
        method, path = op["method"], op["path"]
        classification = op["classification"]
        assert classification in ("allowed", "denied")
        if classification == "allowed":
            assert (method, path) in allowed_set
            assert (method, path) not in denied_set
        else:
            assert (method, path) in denied_set
            assert (method, path) not in allowed_set


def test_u4_smartlead_spec_pin_and_classification():
    data = _load_fixture("smartlead_v1.json")
    assert data["vendor"] == "smartlead"
    allowed_set = frozenset(SMARTLEAD_ALLOWED)
    denied_set = frozenset(SMARTLEAD_DENIED)

    assert data["operations_count"] == len(data["operations"])
    assert data["operations_count"] >= 200

    for op in data["operations"]:
        method, path = op["method"], op["path"]
        classification = op["classification"]
        assert classification in ("allowed", "denied")
        if classification == "allowed":
            assert (method, path) in allowed_set
            assert (method, path) not in denied_set
        else:
            assert (method, path) in denied_set
            assert (method, path) not in allowed_set


def test_u4_lemlist_spec_pin_and_classification():
    data = _load_fixture("lemlist_v2.json")
    assert data["vendor"] == "lemlist"
    assert data["operations_count"] == len(data["operations"])
    assert data["operations_count"] >= 50

    for op in data["operations"]:
        method, path = op["method"], op["path"]
        classification = op["classification"]
        assert classification in ("allowed", "denied")
        sample_path = path.replace("{id2}", "id2").replace("{id}", "id1")
        in_allowed = any(
            r.method == method and r.pattern.fullmatch(sample_path) for r in LEMLIST_ALLOWED
        )
        in_denied = any(
            r.method == method and r.pattern.fullmatch(sample_path) for r in LEMLIST_DENIED
        )
        if classification == "allowed":
            assert in_allowed, f"Expected allowed in LEMLIST_ALLOWED: {(method, path)}"
            assert not in_denied, f"Unexpectedly in LEMLIST_DENIED: {(method, path)}"
        else:
            assert in_denied, f"Expected denied in LEMLIST_DENIED: {(method, path)}"
            assert not in_allowed, f"Unexpectedly in LEMLIST_ALLOWED: {(method, path)}"


#: Hand-signed exception set for U4a stem scan: operations matching dangerous stems
#: that are legitimately allowed because they are gated dispatchers or non-sending staging tools.
HAND_SIGNED_STEM_EXCEPTIONS: frozenset[tuple[str, str, str]] = frozenset(
    {
        # Instantly:
        ("instantly", "POST", "/leads/add"),  # Gated Python-only enrol dispatch
        # Smartlead:
        ("smartlead", "POST", "/campaigns/{id}/leads"),  # Gated Python-only enrol dispatch
        ("smartlead", "POST", "/campaigns/{id}/email-accounts"),  # Attach mailboxes to campaign
        ("smartlead", "GET", "/campaigns/{id}/email-accounts"),  # Read mailboxes on campaign
        ("smartlead", "GET", "/email-accounts"),  # Read available sending accounts
        ("smartlead", "POST", "/master-inbox/inbox-replies"),  # Inbound read, not send
        # lemlist:
        ("lemlist", "POST", "/campaigns/{id}/leads"),  # Gated Python-only enrol dispatch
        ("lemlist", "POST", "/campaigns/{id}/senders"),  # Attach senders to campaign
        ("lemlist", "GET", "/senders"),  # Read senders
        ("lemlist", "POST", "/campaigns/{id}/pause"),  # Non-sending state
    }
)

DANGEROUS_STEMS = (
    "activate",
    "start",
    "resume",
    "review",
    "reply",
    "forward",
    "send",
    "warmup",
    "launch",
)


@pytest.mark.parametrize(
    "fixture_name",
    ["instantly_v2.json", "smartlead_v1.json", "lemlist_v2.json"],
)
def test_u4a_stem_scan_flagged_operations_must_be_denied_unless_hand_signed(fixture_name):
    data = _load_fixture(fixture_name)
    vendor = data["vendor"]

    for op in data["operations"]:
        method, path = op["method"], op["path"]
        classification = op["classification"]

        is_flagged = (method == "DELETE") or any(stem in path.lower() for stem in DANGEROUS_STEMS)

        if is_flagged and classification == "allowed":
            triple = (vendor, method, path)
            assert triple in HAND_SIGNED_STEM_EXCEPTIONS, (
                f"Unsigned dangerous allowed operation: {triple}. Add to DENIED or justify in HAND_SIGNED_STEM_EXCEPTIONS."
            )
