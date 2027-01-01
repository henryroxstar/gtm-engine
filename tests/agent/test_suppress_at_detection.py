"""T11 (PRD-081 GE-R9, GE-R20): suppress at detection and re-check at enrollment dispatch."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

import agent.dnc_dispatch as dnc_dispatch
import agent.email_dispatch as email_dispatch
import agent.enroll_suppression as enroll_suppression
from agent.ledger_guard import LEDGER_FILE_NAMES, is_ledger_path
from agent.optout_auto_add import handle_optout
from gtm_core.ledgers import Ledgers
from gtm_core.optout_watch import OptOutMatch
from gtm_core.paths import workspace_content_root
from gtm_core.prospect_paths import suppression_ledger, workspace_suppression_ledger
from gtm_core.suppression import (
    Suppression,
    load_suppression_index,
    record_optouts,
)
from tests.support_dnc import saleshandy_list


@dataclass
class _StubCfg:
    content_root: Path
    profile: str = "acme"
    agent_slug: str = "outreach"
    workspace_id: str | None = "ws-acme"
    saleshandy_api_key: str | None = "sh-test-key"


class _StubLedgers:
    def __init__(self, root: Path, profile: str = "acme") -> None:
        self.root = root
        self.profile = profile
        self.history: list[dict[str, Any]] = []

    def append_history(self, entry: dict[str, Any]) -> None:
        self.history.append(entry)

    def iter_history(self) -> list[dict[str, Any]]:
        return list(self.history)


def _make_match(email: str = "dana@prospect.example") -> OptOutMatch:
    return OptOutMatch(
        thread_id="t-101",
        email=email,
        subject="Re: Intro",
        message_ts="2026-11-12T10:00:00Z",
        snippet="Please unsubscribe me from future emails",
        direction_known=True,
        clear=True,
    )


async def _noop_escalate(*_a: Any, **_kw: Any) -> bool:
    return True


def test_optout_detected_writes_company_and_workspace_suppression_when_dnc_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """(a) Detected opt-out writes to both company and workspace suppression ledgers even when GTM_DNC_ADD_ENABLED is off."""
    monkeypatch.setenv("GTM_DNC_ADD_ENABLED", "false")
    monkeypatch.setenv("GTM_WORKSPACES_ROOT", str(tmp_path / "workspaces"))
    root = workspace_content_root("ws-0001")
    cfg = _StubCfg(content_root=root)
    ledgers = _StubLedgers(root)
    match = _make_match("dana@prospect.example")

    handled = asyncio.run(
        handle_optout(
            cfg,
            "acme",
            ledgers,
            match,
            _noop_escalate,
        )
    )

    assert handled is False
    co_path = suppression_ledger("acme", root)
    ws_path = workspace_suppression_ledger(root)
    assert ws_path.is_file()
    assert co_path.is_file()
    assert "dana@prospect.example" in ws_path.read_text(encoding="utf-8")
    assert "dana@prospect.example" in co_path.read_text(encoding="utf-8")

    idx = load_suppression_index("acme", root)
    assert idx.match({"email": "dana@prospect.example"}) is not None


def test_optout_detected_writes_suppression_when_provider_add_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """(a) Detected opt-out still lands in company and workspace suppression ledgers when provider add errors."""
    monkeypatch.setenv("GTM_DNC_ADD_ENABLED", "true")
    cfg = _StubCfg(content_root=tmp_path)
    ledgers = _StubLedgers(tmp_path)
    match = _make_match("error-case@prospect.example")

    async def _failing_dispatch(*_a: Any, **_kw: Any) -> dnc_dispatch.DncDispatchOutcome:
        return dnc_dispatch.DncDispatchOutcome(
            ok=False, status="add_failed", detail="saleshandy 503"
        )

    monkeypatch.setattr(dnc_dispatch, "dispatch_approved_dnc_add", _failing_dispatch)

    handled = asyncio.run(
        handle_optout(
            cfg,
            "acme",
            ledgers,
            match,
            _noop_escalate,
        )
    )

    assert handled is False
    idx = load_suppression_index("acme", tmp_path)
    assert idx.match({"email": "error-case@prospect.example"}) is not None


def _make_enrollment_draft(email: str = "dana@prospect.example") -> dict[str, Any]:
    return {
        "tool": "import_prospects_to_sequence",
        "sequence_id": "seqAAAA1111",
        "step_id": "st-1",
        "steps": [
            {
                "step_id": "st-1",
                "variants": [{"subject": "Quick question", "content": "<p>Hello</p>"}],
            }
        ],
        "prospect_list": [
            {"Email": email, "First Name": "Dana"},
        ],
    }


def _patch_enrollment_transport(monkeypatch: pytest.MonkeyPatch, calls: list[str]) -> None:
    async def _imp(*_a: Any, **_kw: Any) -> str:
        calls.append("import")
        return '{"ok": true}'

    async def _live_copy(*_a: Any, **_kw: Any) -> None:
        return None

    async def _rows(
        _key: str, prospects: list[dict[str, Any]]
    ) -> tuple[list[dict[str, Any]], None]:
        return [{"fields": [{"id": "f", "value": p["Email"]}]} for p in prospects], None

    monkeypatch.setattr("agent.mcp.saleshandy.server._import_prospects_to_sequence_request", _imp)
    monkeypatch.setattr(email_dispatch, "_lane_refusal", lambda *_a, **_k: None)
    monkeypatch.setattr(email_dispatch, "_load_refusal", lambda *_a, **_k: None)
    monkeypatch.setattr(email_dispatch, "_live_copy_refusal", _live_copy)
    monkeypatch.setattr(email_dispatch, "_import_rows", _rows)
    saleshandy_list(monkeypatch)


def test_dispatch_approved_enrollment_refuses_recipient_suppressed_after_draft_creation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """(b) Enrollment dispatch re-checks the suppression index and refuses a recipient suppressed while Gate 2 waited."""
    monkeypatch.setenv("GTM_EMAIL_ENROLL_ENABLED", "true")
    calls: list[str] = []
    _patch_enrollment_transport(monkeypatch, calls)
    draft = _make_enrollment_draft("dana@prospect.example")
    cfg = _StubCfg(content_root=tmp_path, profile="acme")
    ledgers = Ledgers(cfg, "acme")

    # Simulate an opt-out arriving after the Gate 2 draft was staged.
    record_optouts(
        "acme",
        tmp_path,
        [Suppression(email="dana@prospect.example", reason="dnc-optout", note="mid-gate optout")],
    )

    outcome = asyncio.run(
        email_dispatch.dispatch_approved_enrollment(
            cfg,
            ledgers,
            draft=draft,
        )
    )

    assert not calls
    assert outcome.ok is False
    assert outcome.status == "enroll_failed"
    assert "1 of 1" in outcome.detail and "dnc-optout" in outcome.detail
    assert "dana@prospect.example" not in outcome.detail  # C-F4: a count, never the address
    assert "suppress" in outcome.detail.lower()


def test_dispatch_approved_enrollment_refuses_recipient_with_open_optout_in_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """(b) Enrollment dispatch also checks open opt-out candidates in outcomes history and refuses."""
    monkeypatch.setenv("GTM_EMAIL_ENROLL_ENABLED", "true")
    calls: list[str] = []
    _patch_enrollment_transport(monkeypatch, calls)
    draft = _make_enrollment_draft("open-optout@prospect.example")
    cfg = _StubCfg(content_root=tmp_path, profile="acme")
    ledgers = Ledgers(cfg, "acme")
    ledgers.append_history(
        {
            "event": "optout_detected",
            "email": "open-optout@prospect.example",
            "thread_id": "t-202",
            "timestamp": "2026-11-12T10:05:00Z",
        }
    )

    outcome = asyncio.run(
        email_dispatch.dispatch_approved_enrollment(
            cfg,
            ledgers,
            draft=draft,
        )
    )

    assert not calls
    assert outcome.ok is False
    assert outcome.status == "enroll_failed"
    assert "open opt-out" in outcome.detail
    assert "open-optout@prospect.example" not in outcome.detail  # C-F4


def test_an_opt_out_already_mirrored_to_a_provider_still_stops_the_enrolment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A mirrored opt-out is closed as WORK, not as an opt-out. With no suppression row on this machine
    (a server that never held the file, a vendor switched since), the history row alone holds the person."""
    monkeypatch.setenv("GTM_EMAIL_ENROLL_ENABLED", "true")
    calls: list[str] = []
    _patch_enrollment_transport(monkeypatch, calls)
    gone = "mirrored-optout@prospect.example"
    cfg = _StubCfg(content_root=tmp_path, profile="acme")
    ledgers = Ledgers(cfg, "acme")
    ledgers.append_history({"event": "optout_detected", "email": gone})
    ledgers.append_history({"event": "dnc_added", "email": gone})

    outcome = asyncio.run(
        email_dispatch.dispatch_approved_enrollment(
            cfg, ledgers, draft=_make_enrollment_draft(gone)
        )
    )

    assert not calls
    assert outcome.ok is False and outcome.status == "enroll_failed"
    assert "dnc-optout" in outcome.detail and gone not in outcome.detail


def test_ledger_guard_protects_lanes_state_jsonl() -> None:
    """(c) lanes-state.jsonl is in LEDGER_FILE_NAMES and blocked by ledger_guard."""
    assert "lanes-state.jsonl" in LEDGER_FILE_NAMES
    assert is_ledger_path(Path("/workspace/content/acme/evals/lanes-state.jsonl"))


# ── GE-R9(b) made whole (PRD-081 verify C4) and the refusal that names no one (C-F4) ──────────────
#
# Every check below runs on the real dispatcher with the provider calls stubbed: the opt-out is on
# disk, written by the one writer, and nothing is enrolled.

_PERSON_FIRST, _PERSON_LAST = "Dana", "Renner"
_PERSON_DOMAIN = "wideloop.example"
_HELD = f"dana.renner@{_PERSON_DOMAIN}"  # the address the opt-out was recorded under
_RESOURCED = f"dana@{_PERSON_DOMAIN}"  # the same person, re-sourced at another address
_FREE = "casey@wavelet.example"  # on no list


def _hold_by_name(root: Path) -> None:
    record_optouts(
        "acme",
        root,
        [
            Suppression(
                email=_HELD,
                name=f"{_PERSON_FIRST} {_PERSON_LAST}",
                company_domain=_PERSON_DOMAIN,
                reason="dnc-optout",
            )
        ],
    )


def _person_row(email: str, *, domain_label: bool = True) -> dict[str, str]:
    row = {"Email": email, "First Name": _PERSON_FIRST, "Last Name": _PERSON_LAST}
    if domain_label:
        row["Company Domain"] = _PERSON_DOMAIN
    return row


def _dispatch(tmp_path: Path, draft: dict[str, Any]) -> tuple[Any, Ledgers]:
    cfg = _StubCfg(content_root=tmp_path, profile="acme")
    ledgers = Ledgers(cfg, "acme")
    return asyncio.run(
        email_dispatch.dispatch_approved_enrollment(cfg, ledgers, draft=draft)
    ), ledgers


def _history_text(ledgers: Ledgers) -> str:
    return "\n".join(json.dumps(r) for r in ledgers.iter_history())


@pytest.mark.parametrize("domain_label", [True, False], ids=["domain-field", "domain-from-address"])
def test_c4a_recheck_matches_the_person_at_a_resourced_address(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, domain_label: bool
) -> None:
    """C4(a): the opt-out holds the person by name plus domain; the approved row names the same
    person at an address the ledger never held. The person key must match at dispatch, as it does at
    every file gate (the name fields were dropped by the projection)."""
    calls: list[str] = []
    _patch_enrollment_transport(monkeypatch, calls)
    _hold_by_name(tmp_path)
    draft = _make_enrollment_draft(_RESOURCED)
    draft["prospect_list"] = [_person_row(_RESOURCED, domain_label=domain_label)]

    outcome, _ledgers = _dispatch(tmp_path, draft)

    assert not calls
    assert outcome.ok is False and outcome.status == "enroll_failed"
    assert "dnc-optout" in outcome.detail


def test_c4a_an_erased_persons_kept_row_holds_them_at_a_new_address(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """C4(a) + C-F4: an erased person's kept row carries a person hash. The same person approved at a
    new address is refused, and neither the refusal nor the history row names them."""
    from gtm_core import keyed_hash, suppression

    monkeypatch.setenv(keyed_hash.MASTER_ENV, "k" * 40)
    calls: list[str] = []
    _patch_enrollment_transport(monkeypatch, calls)
    ledger = suppression_ledger("acme", tmp_path)
    ledger.parent.mkdir(parents=True, exist_ok=True)
    kept = suppression.erased_row(
        _HELD,
        f"{_PERSON_FIRST} {_PERSON_LAST}",
        _PERSON_DOMAIN,
        scope=keyed_hash.SINGLE_TENANT_SCOPE,
        date="2026-11-16",
    )
    suppression.erase_from_ledger(
        ledger, emails=[], name="", domain="", kept=[kept], columns=suppression.COLUMNS
    )
    draft = _make_enrollment_draft(_RESOURCED)
    draft["prospect_list"] = [_person_row(_RESOURCED)]

    outcome, ledgers = _dispatch(tmp_path, draft)

    assert not calls
    assert outcome.ok is False and "gdpr-erased" in outcome.detail
    written = _history_text(ledgers)
    for identity in (_RESOURCED, _HELD, _PERSON_FIRST, _PERSON_LAST):
        assert identity not in outcome.detail and identity not in written, identity


def _lead_draft(*leads: dict[str, Any], lead_ids: list[Any] | None = None) -> dict[str, Any]:
    draft = _make_enrollment_draft()
    del draft["prospect_list"]
    draft["tool"] = "add_leads_to_sequence"
    draft["lead_ids"] = lead_ids if lead_ids is not None else [lead["Lead ID"] for lead in leads]
    if leads:
        draft["leads"] = list(leads)
    return draft


def _patch_add_leads(monkeypatch: pytest.MonkeyPatch, calls: list[str]) -> None:
    async def _add(*_a: Any, **_kw: Any) -> str:
        calls.append("add")
        return '{"ok": true}'

    _patch_enrollment_transport(monkeypatch, calls)
    monkeypatch.setattr("agent.mcp.saleshandy.server._add_leads_to_sequence_request", _add)


def test_c4b_a_lead_id_draft_with_no_rows_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """C4(b): lead ids alone carry nobody to check, so nobody is enrolled: fail closed."""
    calls: list[str] = []
    _patch_add_leads(monkeypatch, calls)

    outcome, _ledgers = _dispatch(tmp_path, _lead_draft(lead_ids=[101, 102]))

    assert not calls
    assert outcome.ok is False and outcome.status == "enroll_failed"
    assert "lead id" in outcome.detail.lower()


def test_c4b_a_lead_id_is_checked_through_its_own_approved_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """C4(b): a lead id resolves to its approved row (address, name, domain), which is checked like a
    prospect row; an opted-out person behind a lead id is refused."""
    calls: list[str] = []
    _patch_add_leads(monkeypatch, calls)
    _hold_by_name(tmp_path)
    draft = _lead_draft(
        {"Lead ID": "101", "Email": _FREE},
        {"Lead ID": "102", **_person_row(_RESOURCED)},
    )

    outcome, _ledgers = _dispatch(tmp_path, draft)

    assert not calls
    assert outcome.ok is False and "dnc-optout" in outcome.detail


def test_c4b_one_unresolved_lead_id_refuses_the_whole_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """C4(b): every lead id must resolve to exactly one row; one that does not refuses them all."""
    calls: list[str] = []
    _patch_add_leads(monkeypatch, calls)
    draft = _lead_draft({"Lead ID": "101", "Email": _FREE}, lead_ids=[101, 103])

    outcome, _ledgers = _dispatch(tmp_path, draft)

    assert not calls
    assert outcome.ok is False and "lead id" in outcome.detail.lower()


def test_c4b_lead_ids_that_resolve_to_people_on_no_list_enroll(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Positive control for C4(b): resolvable lead ids of people on no list go through, as lead ids."""
    calls: list[str] = []
    _patch_add_leads(monkeypatch, calls)
    _hold_by_name(tmp_path)
    draft = _lead_draft({"Lead ID": "101", "Email": _FREE}, lead_ids=[101])

    outcome, _ledgers = _dispatch(tmp_path, draft)

    assert calls == ["add"]
    assert outcome.ok is True and outcome.status == "enrolled"


def test_cf4_a_suppressed_refusal_never_writes_the_address_to_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """C-F4: history.jsonl's ``detail`` is not redactable, so a suppressed recipient's refusal says how
    many and why, never who. Covers both the suppression index and an open opt-out row."""
    calls: list[str] = []
    _patch_enrollment_transport(monkeypatch, calls)
    _hold_by_name(tmp_path)
    cfg = _StubCfg(content_root=tmp_path, profile="acme")
    ledgers = Ledgers(cfg, "acme")
    ledgers.append_history({"event": "optout_detected", "email": _FREE, "thread_id": "t-303"})
    draft = _make_enrollment_draft(_HELD)
    draft["prospect_list"] = [
        _person_row(_HELD),
        {"Email": _FREE},
        {"Email": "riley@eastvale.example"},
    ]

    outcome = asyncio.run(email_dispatch.dispatch_approved_enrollment(cfg, ledgers, draft=draft))

    assert not calls and outcome.ok is False
    assert "2 of 3" in outcome.detail
    refusal = [r for r in ledgers.iter_history() if r.get("event") == "enroll_failed"]
    assert len(refusal) == 1 and "2 of 3" in refusal[0]["detail"]
    for identity in (_HELD, _FREE, _PERSON_FIRST, _PERSON_LAST):
        assert identity not in outcome.detail and identity not in json.dumps(refusal[0])


def test_recheck_without_a_profile_refuses(tmp_path: Path) -> None:
    """An unresolvable profile cannot be checked, so it refuses rather than passes."""
    draft = _make_enrollment_draft(_FREE)
    refusal = enroll_suppression.suppression_refusal(
        draft, _StubLedgers(tmp_path, profile=""), _StubCfg(content_root=tmp_path)
    )
    assert refusal is not None and "profile" in refusal


def test_recheck_without_readable_history_refuses(tmp_path: Path) -> None:
    """Open opt-outs live in history; a ledger that cannot be read refuses rather than passes."""

    class _NoHistory:
        profile = "acme"

    refusal = enroll_suppression.suppression_refusal(
        _make_enrollment_draft(_FREE), _NoHistory(), _StubCfg(content_root=tmp_path)
    )
    assert refusal is not None and "opt-out" in refusal


# ── Invariant review of b87ff57e (PRD-081 GE-R9(b), C-F4) ──────────────────────────────────────────


def _write_company_ledger(root: Path, *rows: str) -> None:
    ledger = suppression_ledger("acme", root)
    ledger.parent.mkdir(parents=True, exist_ok=True)
    ledger.write_text(
        "email,name,company_domain,reason,date,note\n" + "".join(r + "\n" for r in rows),
        encoding="utf-8",
    )


def test_review1_a_draft_with_both_leads_and_prospect_rows_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review 1: a draft carrying both ``leads`` and ``prospect_list`` names two lists of people; which
    one a vendor enrols is not the re-check's to guess, so it is refused."""
    calls: list[str] = []
    _patch_add_leads(monkeypatch, calls)
    draft = _lead_draft({"Lead ID": "101", "Email": _FREE})
    draft["prospect_list"] = [{"Email": _HELD}]

    outcome, _ledgers = _dispatch(tmp_path, draft)

    assert not calls and outcome.ok is False
    assert "leads" in outcome.detail and "prospect_list" in outcome.detail


def test_review1_the_adapter_check_reads_exactly_the_list_it_enrols(tmp_path: Path) -> None:
    """Review 1: told which list a vendor enrols, the re-check reads that list whatever ``tool`` says."""
    _hold_by_name(tmp_path)
    draft = {
        "tool": "add_leads_to_sequence",
        "lead_ids": [101],
        "prospect_list": [_person_row(_RESOURCED)],
    }
    refusal = enroll_suppression.suppression_refusal(
        draft,
        Ledgers(_StubCfg(content_root=tmp_path), "acme"),
        _StubCfg(content_root=tmp_path),
        enrolled="prospect_list",
    )
    assert refusal is not None and "dnc-optout" in refusal


@pytest.mark.parametrize("held_label", ["Email", "Work Email"])
def test_review2_a_row_whose_address_fields_disagree_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, held_label: str
) -> None:
    """Review 2: ``Email`` and ``Work Email`` naming two addresses would let the projection pick the
    unheld one while a vendor enrols, or sends to, the other. Refused, whichever one is held."""
    calls: list[str] = []
    _patch_enrollment_transport(monkeypatch, calls)
    _hold_by_name(tmp_path)
    other = "Work Email" if held_label == "Email" else "Email"
    draft = _make_enrollment_draft(_FREE)
    draft["prospect_list"] = [{held_label: _HELD, other: _FREE}]

    outcome, _ledgers = _dispatch(tmp_path, draft)

    assert not calls and outcome.ok is False and "disagree" in outcome.detail


def test_review2_a_stated_domain_cannot_hide_the_addresss_domain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review 2: a company excluded by domain, and a person held by name plus the domain of their
    address, are both still held when the approved row states some other company domain."""
    calls: list[str] = []
    _patch_enrollment_transport(monkeypatch, calls)
    _write_company_ledger(tmp_path, ",,wavelet.example,competitor,2026-11-01,")
    draft = _make_enrollment_draft(_FREE)
    draft["prospect_list"] = [{"Email": _FREE, "Company Domain": "eastvale.example"}]

    outcome, _ledgers = _dispatch(tmp_path, draft)
    assert not calls and outcome.ok is False and "competitor" in outcome.detail

    _write_company_ledger(
        tmp_path, f"{_HELD},{_PERSON_FIRST} {_PERSON_LAST},{_PERSON_DOMAIN},dnc-optout,2026-11-01,"
    )
    draft["prospect_list"] = [{**_person_row(_RESOURCED), "Company Domain": "eastvale.example"}]
    outcome, _ledgers = _dispatch(tmp_path, draft)
    assert not calls and outcome.ok is False and "dnc-optout" in outcome.detail


def test_review3_an_already_dispatched_refusal_counts_and_names_no_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review 3 (C-F4): the duplicate-send refusal used to list up to five recipients; it is written to
    history.jsonl ``detail``, which cannot be redacted, so it now counts them."""
    calls: list[str] = []
    _patch_enrollment_transport(monkeypatch, calls)
    draft = _make_enrollment_draft(_FREE)
    draft["prospect_list"] = [{"Email": _FREE}, {"Email": "riley@eastvale.example"}]
    cfg = _StubCfg(content_root=tmp_path, profile="acme")
    ledgers = Ledgers(cfg, "acme")
    first = asyncio.run(email_dispatch.dispatch_approved_enrollment(cfg, ledgers, draft=draft))
    again = asyncio.run(email_dispatch.dispatch_approved_enrollment(cfg, ledgers, draft=draft))

    assert first.ok and calls == ["import"]
    assert again.ok is False and again.code == "already_dispatched" and "2" in again.detail
    written = _history_text(ledgers)
    for identity in (_FREE, "riley@eastvale.example"):
        assert identity not in again.detail and identity not in written


def test_review3_a_vendor_error_never_writes_an_address(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review 3 (C-F4): a vendor reply that echoes an address is written to history with the address
    masked."""
    calls: list[str] = []
    _patch_enrollment_transport(monkeypatch, calls)

    async def _imp(*_a: Any, **_kw: Any) -> str:
        calls.append("import")
        return f"[saleshandy-error] HTTP 400: {_FREE} is not a valid prospect"

    monkeypatch.setattr("agent.mcp.saleshandy.server._import_prospects_to_sequence_request", _imp)
    outcome, ledgers = _dispatch(tmp_path, _make_enrollment_draft(_FREE))

    assert calls == ["import"] and outcome.ok is False
    assert _FREE not in outcome.detail and _FREE not in _history_text(ledgers)
    assert "HTTP 400" in outcome.detail


def test_review3_a_free_text_reason_is_shown_as_a_fixed_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review 3 (C-F4): a free-text reason keeps its wording through the ledger reader and can name a
    person; the refusal maps every reason to a fixed set of codes."""
    calls: list[str] = []
    _patch_enrollment_transport(monkeypatch, calls)
    _write_company_ledger(tmp_path, f"{_FREE},,,asked Riley Okafor to stop,2026-11-01,")

    outcome, ledgers = _dispatch(tmp_path, _make_enrollment_draft(_FREE))

    assert not calls and outcome.ok is False and "(other)" in outcome.detail
    assert "Okafor" not in outcome.detail and "Okafor" not in _history_text(ledgers)


def test_review6_a_damaged_history_line_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review 6: ``iter_history`` skips a line it cannot parse, and that line could be the open opt-out;
    the re-check refuses rather than read past it."""
    calls: list[str] = []
    _patch_enrollment_transport(monkeypatch, calls)
    history = tmp_path / "acme" / "history.jsonl"
    history.parent.mkdir(parents=True, exist_ok=True)
    history.write_text('{"event": "optout_detected", "email": "casey@wav\n', encoding="utf-8")

    outcome, _ledgers = _dispatch(tmp_path, _make_enrollment_draft(_FREE))

    assert not calls and outcome.ok is False and "history" in outcome.detail


# ── Confirming re-review of 09ac51c9 ────────────────────────────────────────────────────────────


def test_rereview1_a_blank_reason_row_is_held_on_the_file_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Re-review 1: a row with no reason still holds the person; the refusal names it ``suppressed``."""
    calls: list[str] = []
    _patch_enrollment_transport(monkeypatch, calls)
    _write_company_ledger(tmp_path, f"{_FREE},,,,2026-11-01,")

    outcome, _ledgers = _dispatch(tmp_path, _make_enrollment_draft(_FREE))

    assert not calls and outcome.ok is False and "(suppressed)" in outcome.detail


@pytest.mark.parametrize(
    "row",
    [
        {"Name": "Robin Vasquez", "First Name": _PERSON_FIRST, "Last Name": _PERSON_LAST},
        {"Full Name": "Robin Vasquez", "First Name": _PERSON_FIRST},
    ],
    ids=["name-vs-first-last", "full-name-vs-first"],
)
def test_rereview2_a_name_that_disagrees_with_first_and_last_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, row: dict[str, str]
) -> None:
    """Re-review 2: the matcher reads ``Name`` before ``First``/``Last``, but a vendor enrols first and
    last; a ``Name`` that is not ``First Name`` + ``Last Name`` would hide a person held by name plus
    domain, so the row is refused."""
    calls: list[str] = []
    _patch_enrollment_transport(monkeypatch, calls)
    _hold_by_name(tmp_path)
    draft = _make_enrollment_draft(_RESOURCED)
    draft["prospect_list"] = [{"Email": _RESOURCED, "Company Domain": _PERSON_DOMAIN, **row}]

    outcome, _ledgers = _dispatch(tmp_path, draft)

    assert not calls and outcome.ok is False and "disagree" in outcome.detail


def test_rereview2_a_name_that_agrees_with_first_and_last_is_checked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same row with a ``Name`` that is ``First`` + ``Last`` (case and spacing aside) is not a
    disagreement; it is checked, and the held person is refused as suppressed."""
    calls: list[str] = []
    _patch_enrollment_transport(monkeypatch, calls)
    _hold_by_name(tmp_path)
    draft = _make_enrollment_draft(_RESOURCED)
    draft["prospect_list"] = [
        {**_person_row(_RESOURCED), "Name": f"  {_PERSON_FIRST.upper()}   {_PERSON_LAST} "}
    ]

    outcome, _ledgers = _dispatch(tmp_path, draft)

    assert not calls and outcome.ok is False and "dnc-optout" in outcome.detail


def test_rereview3_fields_compare_as_the_matcher_folds_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Re-review 3: ``ß`` casefolds to ``ss`` but the matcher lower-cases, so two last names that differ
    only that way are two different names to the matcher, and two to the disagreement check."""
    calls: list[str] = []
    _patch_enrollment_transport(monkeypatch, calls)
    draft = _make_enrollment_draft(_FREE)
    draft["prospect_list"] = [
        {"Email": _FREE, "Name": "Robin Straße", "Full Name": "Robin Strasse"}
    ]

    outcome, _ledgers = _dispatch(tmp_path, draft)

    assert not calls and outcome.ok is False and "disagree" in outcome.detail


@pytest.mark.parametrize(
    "reason", ["unsubscribed", "Unsubscribed via reply", "asked to be removed", "OPT-OUT"]
)
def test_rereview4_opt_out_wording_shows_as_dnc_optout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reason: str
) -> None:
    """Re-review 4: a reason that names an opt-out in words the suppression module recognises shows as
    ``dnc-optout``, not ``other``."""
    calls: list[str] = []
    _patch_enrollment_transport(monkeypatch, calls)
    _write_company_ledger(tmp_path, f"{_FREE},,,{reason},2026-11-01,")

    outcome, _ledgers = _dispatch(tmp_path, _make_enrollment_draft(_FREE))

    assert not calls and outcome.ok is False and "(dnc-optout)" in outcome.detail


def test_rereview4_the_strongest_reason_is_shown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Re-review 4: a person held by a company exclusion under one domain and by an opt-out under the
    domain of their address shows the opt-out, the stronger reason."""
    calls: list[str] = []
    _patch_enrollment_transport(monkeypatch, calls)
    _write_company_ledger(
        tmp_path,
        ",,eastvale.example,competitor,2026-11-01,",
        f"{_HELD},{_PERSON_FIRST} {_PERSON_LAST},{_PERSON_DOMAIN},dnc-optout,2026-11-01,",
    )
    draft = _make_enrollment_draft(_RESOURCED)
    draft["prospect_list"] = [{**_person_row(_RESOURCED), "Company Domain": "eastvale.example"}]

    outcome, _ledgers = _dispatch(tmp_path, draft)

    assert not calls and outcome.ok is False and "(dnc-optout)" in outcome.detail


# ── Re-review of e9d0302e: every enrol path's label spellings ──────────────────────────────────


@pytest.mark.parametrize(
    "first_label, last_label",
    [("first_name", "last_name"), ("firstName", "lastName"), ("FIRSTNAME", "LastName")],
)
def test_rereview5_a_name_split_under_a_vendor_spelling_is_compared(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, first_label: str, last_label: str
) -> None:
    """The adapters read ``first_name`` / ``firstName`` (and the last-name pair) as the lead's name; the
    check read only ``First Name`` / ``Last Name``. A clean ``Name`` beside a held first and last under a
    vendor spelling is two names for one person, so the row is refused."""
    calls: list[str] = []
    _patch_enrollment_transport(monkeypatch, calls)
    _hold_by_name(tmp_path)
    draft = _make_enrollment_draft(_RESOURCED)
    draft["prospect_list"] = [
        {
            "Email": _RESOURCED,
            "Company Domain": _PERSON_DOMAIN,
            "Name": "Robin Vasquez",
            first_label: _PERSON_FIRST,
            last_label: _PERSON_LAST,
        }
    ]

    outcome, _ledgers = _dispatch(tmp_path, draft)

    assert not calls and outcome.ok is False and "disagree" in outcome.detail


@pytest.mark.parametrize(
    "row",
    [
        {"email_address": _RESOURCED, "first_name": _PERSON_FIRST, "last_name": _PERSON_LAST},
        {"Email": _RESOURCED, "firstName": _PERSON_FIRST, "lastName": _PERSON_LAST},
    ],
    ids=["instantly-spelling", "camel-case"],
)
def test_rereview5_a_held_person_under_vendor_spellings_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, row: dict[str, str]
) -> None:
    """A person held by name plus domain, approved only under labels a vendor reads (and the
    Saleshandy map does not), is still matched by name."""
    calls: list[str] = []
    _patch_enrollment_transport(monkeypatch, calls)
    _hold_by_name(tmp_path)
    draft = _make_enrollment_draft(_RESOURCED)
    draft["prospect_list"] = [row]

    outcome, _ledgers = _dispatch(tmp_path, draft)

    assert not calls and outcome.ok is False and "(dnc-optout)" in outcome.detail
