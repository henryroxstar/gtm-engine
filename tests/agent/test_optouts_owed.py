"""Who still has to go on the vendor's Do Not Contact list before an enrolment, and the add that puts them there.

One rule is held here: whoever the check demands, the add can add. The check used to demand people the add
refused (anyone already on ANOTHER vendor's list), and pointed at a draft nothing could approve, so an
enrolment after a change of email tool could never go ahead.

The vendor is a stateful stand-in, or a real adapter over a fake HTTP server that keeps what it is sent, so an
answer is what the list holds afterwards and never what the code says it did. Names are fictional.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from agent.dnc_read import DncRead, split_values
from agent.enroll_dnc import OWED_CODE, REVIEW_AGAIN_CODES, add_owed, owed_optouts
from agent.mcp.sequencer.adapters.instantly import InstantlyAdapter
from agent.mcp.sequencer.adapters.lemlist import LemlistAdapter
from agent.mcp.sequencer.adapters.smartlead import SmartleadAdapter
from gtm_core.sequencer_vocab import is_error
from gtm_core.suppression import Suppression, record_optouts
from tests.agent.test_enroll_adapter_dispatch import DRAFT, FakeAdapter, _env  # noqa: F401
from tests.agent.test_enroll_adapter_dispatch import _Ledgers as Ledgers
from tests.support_sequencer import install_fake, json_response

PROFILE = "acme"
GONE = "mia@wavelet.example"
ALSO = "raj@harbor.example"
ADAPTERS = [InstantlyAdapter, SmartleadAdapter, LemlistAdapter]


def _row(event: str, email: object, **over) -> dict:
    return {"event": event, "email": email, **over}


class StoreLedgers(Ledgers):
    """History kept in the database: nothing is written to a file, as on a hosted server."""

    history_in_store = True

    def iter_history(self):
        return iter(self.history)


class Vendor(FakeAdapter):
    """A list that keeps what it is sent."""

    held: set = set()
    adds: list = []
    #: "" keeps and confirms; "refuse" answers an error; "ignore" says yes and keeps nothing.
    fault = ""

    async def dnc_values(self):
        return set(Vendor.held)

    async def dnc_add(self, values):
        Vendor.adds.append(list(values))
        if Vendor.fault == "refuse":
            return "[sequencer-error] HTTP 403"
        if Vendor.fault != "ignore":
            Vendor.held |= set(values)
        return '{"ok": true}'


@pytest.fixture(autouse=True)
def vendor(_env, monkeypatch):  # noqa: F811
    monkeypatch.setattr("agent.enroll_adapter.get_adapter_class", lambda _p: Vendor)
    monkeypatch.setattr("agent.dnc_adapter.get_adapter_class", lambda _p: Vendor)
    monkeypatch.setenv("GTM_DNC_ADD_ENABLED", "1")
    Vendor.held, Vendor.adds, Vendor.fault = set(), [], ""
    return Vendor


def _world(tmp_path, *history: dict, ledgers=StoreLedgers):
    cfg = SimpleNamespace(instantly_api_key="k", content_root=tmp_path)
    return cfg, ledgers(history=list(history), profile=PROFILE, content_root=tmp_path)


def _enrol(cfg, ledgers, **over):
    from agent.email_dispatch import dispatch_approved_enrollment

    draft = {**DRAFT, "prospect_list": [{"Email": "new@example.org"}], **over}
    return asyncio.run(dispatch_approved_enrollment(cfg, ledgers, draft=draft))


def _add(cfg, ledgers, *addresses, **kw):
    return asyncio.run(add_owed(cfg, ledgers, "instantly", addresses, **kw))


# ── the check ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "history",
    [
        [_row("optout_detected", GONE)],
        [_row("optout_unreadable", GONE)],
        # The dead end: on Saleshandy's list already, so the old add refused the person the check demanded.
        [_row("optout_detected", GONE), _row("dnc_added", GONE, dnc_list_id="s-1")],
        [_row("dnc_added", GONE, provider="smartlead")],
        [_row("optout_detected", f"Mia <{GONE.upper()}>")],
    ],
    ids=["detected", "unreadable", "changed-tool", "only-added-elsewhere", "display-name"],
)
def test_an_opt_out_missing_from_this_vendors_list_stops_the_enrolment_until_it_is_added(
    tmp_path, history
):
    cfg, ledgers = _world(tmp_path, *history)

    out = _enrol(cfg, ledgers)
    assert not out.ok and out.code == OWED_CODE and out.owed == (GONE,)
    assert FakeAdapter.enroll_calls == [] and Vendor.adds == []

    assert _add(cfg, ledgers, *out.owed).ok
    assert Vendor.held == {GONE}
    assert _enrol(cfg, ledgers).ok and len(FakeAdapter.enroll_calls) == 1


def test_the_refusal_can_be_reviewed_again_and_says_what_to_do_without_naming_anyone(tmp_path):
    cfg, ledgers = _world(tmp_path, _row("optout_detected", GONE), _row("optout_detected", ALSO))
    before = len(ledgers.history)
    out = _enrol(cfg, ledgers)
    assert OWED_CODE in REVIEW_AGAIN_CODES
    assert out.operator_line() == (
        "Nobody was enrolled. 2 people who opted out aren't on the Do Not Contact list in Instantly, and "
        "we can't add them for you. Add them in Instantly → Settings → Blocklist, then approve again."
    )
    written = json.dumps(ledgers.history[before:])
    assert ledgers.history[-1]["reason_code"] == OWED_CODE
    for secret in (GONE, ALSO):
        assert secret not in out.detail + repr(out) + written
    assert not list(tmp_path.rglob("*.json")), "the old seed file is gone"


def test_an_opt_out_only_in_the_suppression_file_is_owed_and_can_be_added(tmp_path):
    cfg, ledgers = _world(tmp_path)
    record_optouts(PROFILE, tmp_path, [Suppression(email=GONE, reason="dnc-optout")])
    assert _enrol(cfg, ledgers).owed == (GONE,)
    assert _add(cfg, ledgers, GONE).ok and _enrol(cfg, ledgers).ok


@pytest.mark.parametrize("listed", ["wavelet.example", "@wavelet.example"])
def test_a_person_covered_by_a_whole_company_on_the_vendors_list_is_not_owed(tmp_path, listed):
    cfg, ledgers = _world(tmp_path, _row("optout_detected", GONE))
    Vendor.held = {listed}
    assert _enrol(cfg, ledgers).ok


def test_a_value_that_is_not_an_address_does_not_hold_up_everyone_else(tmp_path, caplog):
    cfg, ledgers = _world(
        tmp_path, _row("optout_detected", "call mia"), _row("optout_detected", "ü@straße.example")
    )
    assert _enrol(cfg, ledgers).ok
    assert "2 opt-out" in caplog.text and "mia" not in caplog.text


def test_history_that_cannot_be_read_stops_the_enrolment(tmp_path, monkeypatch):
    """A damaged file used to read as "nobody opted out". The earlier suppression check is switched off
    here, so what stops the enrolment is this check's own reading."""
    monkeypatch.setattr("agent.email_dispatch._suppression_refusal", lambda *_a, **_k: None)
    cfg, ledgers = _world(tmp_path, ledgers=Ledgers)
    path = tmp_path / PROFILE / "history.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(_row("optout_detected", GONE)) + "\n{broken\n", encoding="utf-8")
    out = _enrol(cfg, ledgers)
    assert not out.ok and FakeAdapter.enroll_calls == []


# ── the add ───────────────────────────────────────────────────────────────────


def test_the_add_is_recorded_once_per_person_after_the_list_is_read_back(tmp_path):
    cfg, ledgers = _world(tmp_path, _row("optout_detected", GONE))
    assert _add(cfg, ledgers, GONE).ok
    row = ledgers.history[-1]
    assert (row["event"], row["email"], row["provider"]) == ("dnc_added", GONE, "instantly")
    assert row["confirmed_by_read_back"] is True


@pytest.mark.parametrize("switch", ["", "0", "maybe"])
def test_the_switch_being_off_reaches_no_vendor(tmp_path, monkeypatch, switch):
    monkeypatch.setenv("GTM_DNC_ADD_ENABLED", switch)
    cfg, ledgers = _world(tmp_path, _row("optout_detected", GONE))
    out = _add(cfg, ledgers, GONE)
    assert not out.ok and out.status == "disabled" and Vendor.adds == []


def test_a_person_with_no_opt_out_on_record_is_never_added(tmp_path):
    cfg, ledgers = _world(tmp_path, _row("optout_detected", GONE))
    _add(cfg, ledgers, GONE, "rival@competitor.example")
    assert Vendor.held == {GONE}
    assert not _add(cfg, ledgers, "rival@competitor.example").ok and Vendor.held == {GONE}


@pytest.mark.parametrize("fault", ["refuse", "ignore"])
def test_an_add_the_list_does_not_show_is_not_recorded_and_the_enrolment_stays_stopped(
    tmp_path, fault
):
    cfg, ledgers = _world(tmp_path, _row("optout_detected", GONE))
    Vendor.fault = fault
    assert not _add(cfg, ledgers, GONE).ok
    assert [r["event"] for r in ledgers.history] == ["optout_detected"]
    assert _enrol(cfg, ledgers).code == OWED_CODE and FakeAdapter.enroll_calls == []


def test_a_failed_batch_stops_the_add_and_records_nobody(tmp_path, monkeypatch):
    people = [f"p{i}@wavelet.example" for i in range(5)]
    cfg, ledgers = _world(tmp_path, *[_row("optout_detected", p) for p in people])
    monkeypatch.setattr(Vendor, "MAX_DNC_ADD", 2)
    keep = Vendor.dnc_add

    async def second_fails(self, values):
        if Vendor.adds:
            Vendor.fault = "refuse"
        return await keep(self, values)

    monkeypatch.setattr(Vendor, "dnc_add", second_fails)
    assert not _add(cfg, ledgers, *people).ok
    assert [len(a) for a in Vendor.adds] == [2, 2], "it went on after a refusal"
    assert not [r for r in ledgers.history if r["event"] == "dnc_added"]
    Vendor.fault, Vendor.adds = "", []
    monkeypatch.setattr(Vendor, "dnc_add", keep)
    assert _add(cfg, ledgers, *people).ok and Vendor.held == set(people)
    assert sorted(sum(Vendor.adds, [])) == people[2:], "it sent someone the list already held"


# ── the rule, over any mix ────────────────────────────────────────────────────

_ADDRESS = st.sampled_from(
    [GONE, ALSO, "lee@wavelet.example", f" {GONE.upper()} ", f"Mia <{GONE}>"]
    + ["o'neil@harbor.example", "", "none", "a b@wavelet.example", "@wavelet.example"]
    + ["ß@wavelet.example", "x@y", None, 7]
)
_EVENT = st.sampled_from(["optout_detected", "optout_unreadable", "dnc_added", "enrolled"])
_HISTORY = st.lists(st.builds(_row, _EVENT, _ADDRESS), max_size=8)
_LISTED = st.sets(st.sampled_from([GONE, ALSO, "@harbor.example", "wavelet.example"]), max_size=3)


@settings(max_examples=150, deadline=None, suppress_health_check=list(HealthCheck))
@given(history=_HISTORY, held=_LISTED, adapter=st.sampled_from(ADAPTERS))
def test_whoever_is_owed_can_be_added_and_then_nobody_is_owed(
    tmp_path_factory, history, held, adapter
):
    cfg, ledgers = _world(tmp_path_factory.mktemp("w"), *history)
    Vendor.held, Vendor.fault = set(held), ""

    class Shaped(Vendor):
        is_dnc_address = staticmethod(adapter.is_dnc_address)

    def owed():
        return owed_optouts(DncRead("ok", *split_values(Vendor.held)), Shaped, cfg, ledgers)

    first = owed()
    evidence = {str(r["email"]).lower() for r in history if r["event"] != "enrolled"}
    assert all(any(a in e for e in evidence) for a in first), "someone who never opted out"
    if first:
        assert _add(cfg, ledgers, *first).ok
    assert owed() == ()


# ── the real adapters, over a list that keeps what it is sent ─────────────────


class FakeVendorServer:
    """The three documented block-list endpoints, with each vendor's own limit and paging."""

    def __init__(self) -> None:
        self.held: list[str] = []
        self.batches: list[int] = []

    def _keep(self, values: list[str], limit: int) -> httpx.Response:
        self.batches.append(len(values))
        if len(values) > limit:
            return json_response({"error": "too many"}, 400)
        self.held += values
        return json_response({"valid_count": len(values), "invalid_count": 0})

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path, query = request.url.path, request.url.params
        body = json.loads(request.content) if request.content else {}
        if path.endswith("/block-lists-entries/bulk-create"):
            return self._keep(body["bl_values"], 1000)
        if path.endswith("/block-lists-entries") and request.method == "POST":
            self._keep([body["bl_value"]], 1)
            return json_response({"id": "e", "bl_value": body["bl_value"]})
        if path.endswith("/block-lists-entries"):
            start = int(query.get("starting_after") or 0)
            page = self.held[start : start + int(query["limit"])]
            end = start + len(page)
            more = {"next_starting_after": str(end)} if end < len(self.held) else {}
            items = [{"id": str(start + i + 1), "bl_value": v} for i, v in enumerate(page)]
            return json_response({"items": items, **more})
        if path.endswith("/leads/add-domain-block-list"):
            return self._keep(body["domain_block_list"], 500)
        if path.endswith("/unsubscribes/variables") and request.method == "POST":
            return self._keep(body["values"], 10_000)
        start = int(query["offset"])
        page = self.held[start : start + int(query["limit"])]
        if path.endswith("/leads/get-domain-block-list"):
            rows = [{"id": start + i, "email_or_domain": v} for i, v in enumerate(page)]
            return json_response({"data": rows})
        assert path.endswith("/unsubscribes/variables"), path
        return json_response([{"_id": str(start + i), "value": v} for i, v in enumerate(page)])


async def _no_wait(self) -> bool:
    return True


@pytest.mark.parametrize(
    ("adapter", "count", "batches"),
    [
        pytest.param(InstantlyAdapter, 1, [1], id="instantly-1"),
        pytest.param(InstantlyAdapter, 1000, [1000], id="instantly-1000"),
        pytest.param(InstantlyAdapter, 1001, [1000, 1], id="instantly-1001"),
        pytest.param(SmartleadAdapter, 500, [500], id="smartlead-500"),
        pytest.param(SmartleadAdapter, 501, [500, 1], id="smartlead-501"),
        pytest.param(LemlistAdapter, 10_000, [10_000], id="lemlist-10000"),
        pytest.param(LemlistAdapter, 10_001, [10_000, 1], id="lemlist-10001"),
    ],
)
def test_each_vendor_gets_batches_it_accepts_and_ends_up_holding_everyone(
    tmp_path, monkeypatch, adapter, count, batches
):
    people = [f"p{i}@wavelet.example" for i in range(count)]
    provider = adapter.PROVIDER
    cfg, ledgers = _world(tmp_path, *[_row("optout_detected", p) for p in people])
    setattr(cfg, f"{provider}_api_key", "k")
    monkeypatch.setenv("GTM_SEQUENCER_PROVIDERS_ENABLED", "saleshandy,instantly,smartlead,lemlist")
    monkeypatch.setattr("agent.dnc_adapter.get_adapter_class", lambda _p: adapter)
    monkeypatch.setattr("gtm_core.capability_preflight.read_email_tool", lambda *_a, **_k: provider)
    monkeypatch.setattr(adapter, "_wait_for_budget", _no_wait)
    server = FakeVendorServer()
    install_fake(monkeypatch, server)

    out = asyncio.run(add_owed(cfg, ledgers, provider, people))

    assert out.ok, out.detail
    assert server.batches == batches and sorted(server.held) == sorted(people)
    listed = DncRead("ok", *split_values(asyncio.run(adapter(api_key="k").dnc_values())))
    assert owed_optouts(listed, adapter, cfg, ledgers) == ()


@settings(max_examples=200, deadline=None, suppress_health_check=list(HealthCheck))
@given(
    value=st.one_of(_ADDRESS, st.text(max_size=20), st.emails()),
    adapter=st.sampled_from(ADAPTERS),
)
def test_a_vendor_never_refuses_an_address_it_said_it_takes(value, adapter):
    """One refused value fails its whole batch, so the two answers have to agree."""
    if not adapter.is_dnc_address(value):
        return

    async def accepts(self, *_a, **_kw):
        return {"id": "e", "bl_value": "x", "valid_count": 1, "invalid_count": 0}, None

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(adapter, "request", accepts)
        raw = asyncio.run(adapter(api_key="k").dnc_add([value]))
    assert not is_error(raw), (value, raw)


def test_the_operators_command_names_who_to_add_in_their_own_terminal(monkeypatch, capsys):
    """There is no second approval on this path, so the person needs the addresses to add them by hand."""
    from agent import email_dispatch
    from agent.main_cli import pack as cli

    async def refused(*_a, **_kw):
        return email_dispatch.EnrollDispatchOutcome(
            ok=False,
            status="enroll_failed",
            detail="1 person who opted out isn't on the list",
            code=OWED_CODE,
            owed=("mia@harbor.example",),
        )

    monkeypatch.setattr(email_dispatch, "dispatch_approved_enrollment", refused)
    node = SimpleNamespace(id="enrol", depends_on=["sequence"], external_effect="email_enroll")
    runner = SimpleNamespace(ledgers=SimpleNamespace(profile="acme"))
    err = asyncio.run(
        cli._dispatch_gate_successors(
            None, runner, SimpleNamespace(nodes=[node]), {"stages": []}, "sequence", {"a": 1}, None
        )
    )
    assert "mia@harbor.example" in capsys.readouterr().out
    assert err and "mia@harbor.example" not in err, "the error goes to the run's manifest"
