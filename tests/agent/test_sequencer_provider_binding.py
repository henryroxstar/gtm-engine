"""B12 / U21 / U23 — a vendor's approval can only be dispatched for that vendor, and a result string
proves a send only when it is a recognised success shape. Oracles are typed literals."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from agent import email_dispatch
from agent.enroll_intents import classify_provider_result
from agent.gate_actions import EnrollDraftError, parse_enroll_draft
from gtm_core.dispatch_intents import qualified_scope
from tests.support_intents import attach

# ── U21: fail-closed classifier ───────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ('{"payload": {"imported": 2}}', "dispatched"),
        ("[]", "dispatched"),
        ("[sequencer-error] HTTP 400", "failed"),
        ("[sequencer-error] HTTP 422 unprocessable", "failed"),
        ("[saleshandy-error] HTTP 404", "failed"),
        ("[sequencer-error] HTTP 408", "unknown"),
        ("[sequencer-error] HTTP 429", "failed"),  # an explicit 4xx proves nothing was accepted
        ("[sequencer-error] HTTP 500", "unknown"),
        ("[sequencer-error] HTTP 503", "unknown"),
        ("[sequencer-error] request failed: ReadTimeout", "unknown"),
        ("[sequencer-error] non-JSON response", "unknown"),
        ("[sequencer-error] no API key for the active sequencer", "failed"),
        ("[sequencer-error] HTTP", "unknown"),  # truncated: cannot prove either way
        # Not a recognised success shape: never "dispatched".
        ("", "unknown"),
        ("ok", "unknown"),
        ("imported 2", "unknown"),
        ("null", "unknown"),
        ("42", "unknown"),
        ('"done"', "unknown"),
        ("[unknown-vendor-error] HTTP 500", "unknown"),
        ("Error: something broke", "unknown"),
        ("<html>502 Bad Gateway</html>", "unknown"),
    ],
)
def test_classifier_is_fail_closed(raw, expected):
    assert classify_provider_result(raw) == expected


def test_a_non_string_result_is_unknown():
    assert classify_provider_result(None) == "unknown"  # type: ignore[arg-type]
    assert classify_provider_result(b"{}") == "unknown"  # type: ignore[arg-type]


# ── B12: provider binding at the dispatcher ───────────────────────────────────────────────────────

DRAFT = {
    "tool": "import_prospects_to_sequence",
    "sequence_id": "seq-example-1",
    "step_id": "step-example-1",
    "prospect_list": [{"Email": "mia@acme.example"}],
    "steps": [],
}


class _Ledgers(SimpleNamespace):
    def __init__(self, **kw):
        super().__init__(**kw)
        attach(self)

    def append_history(self, rec):
        self.history.append(rec)


def _run(tmp_path, monkeypatch, draft, *, email_tool, env=None):
    for k in ("GTM_SEQUENCER_PROVIDERS_ENABLED", "GTM_EMAIL_ENROLL_ENABLED"):
        monkeypatch.delenv(k, raising=False)
    for k, v in (env or {}).items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(
        "gtm_core.capability_preflight.read_email_tool",
        lambda *_a, **_k: (
            email_tool if email_tool else (_ for _ in ()).throw(FileNotFoundError("none"))
        ),
    )
    cfg = SimpleNamespace(saleshandy_api_key="k", instantly_api_key="i", content_root=tmp_path)
    ledgers = _Ledgers(history=[], profile="realshape", content_root=tmp_path)
    return asyncio.run(email_dispatch.dispatch_approved_enrollment(cfg, ledgers, draft=draft))


def test_a_draft_for_one_vendor_is_refused_when_the_profile_now_names_another(
    tmp_path, monkeypatch
):
    out = _run(
        tmp_path,
        monkeypatch,
        {**DRAFT, "provider": "instantly"},
        email_tool="saleshandy",
        env={"GTM_SEQUENCER_PROVIDERS_ENABLED": "saleshandy,instantly"},
    )
    assert out.status == "enroll_failed"
    assert "Instantly" in out.detail and "Saleshandy" in out.detail


def test_a_legacy_draft_with_no_provider_is_refused_once_the_profile_moved_to_instantly(
    tmp_path, monkeypatch
):
    out = _run(
        tmp_path,
        monkeypatch,
        dict(DRAFT),
        email_tool="instantly",
        env={"GTM_SEQUENCER_PROVIDERS_ENABLED": "saleshandy,instantly"},
    )
    assert out.status == "enroll_failed"
    assert "Run the pack again" in out.detail


def test_a_vendor_the_deployment_does_not_admit_is_refused_even_when_everything_agrees(
    tmp_path, monkeypatch
):
    out = _run(tmp_path, monkeypatch, {**DRAFT, "provider": "instantly"}, email_tool="instantly")
    assert out.status == "enroll_failed" and "isn't available on this deployment" in out.detail


def test_an_admitted_vendor_with_no_adapter_installed_refuses_rather_than_using_saleshandys_path(
    tmp_path, monkeypatch
):
    monkeypatch.setattr("agent.enroll_provider.ADAPTER_ENROLL_DISPATCHERS", {})
    monkeypatch.setattr("agent.mcp.sequencer.adapters.get_adapter_class", lambda _p: None)
    out = _run(
        tmp_path,
        monkeypatch,
        {**DRAFT, "provider": "instantly"},
        email_tool="instantly",
        env={"GTM_SEQUENCER_PROVIDERS_ENABLED": "saleshandy,instantly"},
    )
    assert out.status == "enroll_failed" and "not available on this deployment yet" in out.detail


def test_a_non_saleshandy_draft_is_refused_when_the_profile_cannot_be_read(tmp_path, monkeypatch):
    out = _run(
        tmp_path,
        monkeypatch,
        {**DRAFT, "provider": "instantly"},
        email_tool=None,
        env={"GTM_SEQUENCER_PROVIDERS_ENABLED": "saleshandy,instantly"},
    )
    assert out.status == "enroll_failed" and "could not confirm" in out.detail


def test_an_unrecognised_vendor_name_is_refused(tmp_path, monkeypatch):
    out = _run(tmp_path, monkeypatch, {**DRAFT, "provider": "gmass"}, email_tool="saleshandy")
    assert out.status == "enroll_failed" and "unrecognised" in out.detail


def test_the_emergency_switch_stops_every_vendor_including_saleshandy(tmp_path, monkeypatch):
    out = _run(
        tmp_path,
        monkeypatch,
        dict(DRAFT),
        email_tool="saleshandy",
        env={"GTM_EMAIL_ENROLL_ENABLED": "0"},
    )
    assert out.status == "enroll_failed" and "switched off" in out.detail


# ── the draft shape ───────────────────────────────────────────────────────────────────────────────


def test_step_id_is_required_for_saleshandy_and_optional_for_a_campaign_vendor():
    steps = [{"step_id": "s1", "variants": [{"subject": "Hello", "content": "Body text"}]}]
    base = {k: v for k, v in DRAFT.items() if k != "step_id"} | {"steps": steps}
    with pytest.raises(EnrollDraftError, match="step_id"):
        parse_enroll_draft(json.dumps(base), "d.json")
    with pytest.raises(EnrollDraftError, match="step_id"):
        parse_enroll_draft(json.dumps({**base, "provider": "saleshandy"}), "d.json")
    assert (
        parse_enroll_draft(json.dumps({**base, "provider": "instantly"}), "d.json")["provider"]
        == "instantly"
    )


# ── ledger scope: vendors never collide ───────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("provider", "scope", "expected"),
    [
        ("saleshandy", "abc", "abc"),
        (None, "abc", "abc"),
        ("Saleshandy ", "abc", "abc"),
        ("instantly", "abc", "instantly:abc"),
        ("lemlist", "abc", "lemlist:abc"),
    ],
)
def test_qualified_scope(provider, scope, expected):
    assert qualified_scope(provider, scope) == expected


# ── aggregate enrol results (one lead per request, e.g. lemlist) ──────────────────────────────────


def _agg(dispatched=0, skipped=0, failed=0, unknown=0, complete=True):
    counts = {"dispatched": dispatched, "skipped": skipped, "failed": failed, "unknown": unknown}
    return json.dumps({"payload": {"counts": counts, "complete": complete}})


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (_agg(dispatched=3), "dispatched"),
        (_agg(dispatched=2, skipped=1), "dispatched"),  # skipped is not enrolled, but the rest was
        (_agg(dispatched=2, unknown=1, complete=False), "unknown"),  # a timeout mid-batch
        (_agg(dispatched=2, complete=False), "unknown"),  # stopped part-way: some people are in
        (_agg(skipped=3), "failed"),  # nobody enrolled
        (_agg(failed=3), "failed"),
        (_agg(failed=1, complete=False), "failed"),  # stopped on the first lead, nothing sent
        (json.dumps({"payload": {"counts": {"dispatched": "2", "unknown": 0}}}), "unknown"),
        (json.dumps({"payload": {"counts": {"dispatched": True, "unknown": 0}}}), "unknown"),
        (json.dumps({"payload": {"counts": {"dispatched": 1}}}), "unknown"),  # key missing
        (json.dumps({"payload": {"counts": []}}), "dispatched"),  # not a vendor aggregate shape
    ],
)
def test_aggregate_enrol_results_are_classified_fail_closed(raw, expected):
    assert classify_provider_result(raw) == expected


def test_a_batch_with_some_definite_failures_is_not_fully_dispatched():
    # the independent review's input: three leads answered 200, 422 and 404
    assert classify_provider_result(_agg(dispatched=1, failed=2)) == "unknown"
    assert classify_provider_result(_agg(failed=3)) == "failed"


def _import_reply(*codes):
    rows = [{"email": f"p{i}@example.com", "status": code} for i, code in enumerate(codes)]
    return json.dumps({"message": "Prospects have been imported", "payload": rows})


@pytest.mark.parametrize(
    "codes, expected",
    [
        ((10000, 10000), "dispatched"),
        ((10000, 10200), "dispatched"),  # one was already there: skipped, the rest are in
        ((10000, 12000), "dispatched"),
        ((10800, 10800), "failed"),  # everyone had unsubscribed: nobody was enrolled
        ((10200,), "failed"),
        ((10100, 10700, 11000), "failed"),
        ((10000, 10800), "dispatched"),  # one refused must not freeze a batch that went in
        ((10000, 10400), "dispatched"),
        ((10400,), "unknown"),  # "nothing to update" does not say whether they are in the step
        ((10200, 10500), "unknown"),
        ((99999,), "unknown"),  # a code the vendor has not documented
        ((10000, None), "unknown"),
        (("10000",), "unknown"),
        ((True,), "unknown"),
    ],
)
def test_saleshandy_import_is_judged_by_each_persons_status_code(codes, expected):
    assert classify_provider_result(_import_reply(*codes)) == expected


@pytest.mark.parametrize("raw", ["{}", "[]", '{"ok": true}'])
def test_an_adapter_reply_without_the_shared_aggregate_is_not_understood(raw):
    assert classify_provider_result(raw, aggregate=True) == "unknown"
    assert (
        classify_provider_result(raw) == "dispatched"
    )  # Saleshandy's own replies carry no aggregate
