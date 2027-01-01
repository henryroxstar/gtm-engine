"""The mailbox signature on Instantly and lemlist: read from the vendor, added to every staged email by its tag,
and reported as a postal address only when every email that can be sent carries that tag.

The fakes are validated against ``signature_shapes.json``, the vendors' published replies.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from agent.mcp.sequencer.adapter import SequencerAdapter, route_verdict
from agent.mcp.sequencer.adapters import instantly_common as ic
from agent.mcp.sequencer.adapters import lemlist_common as lc
from agent.mcp.sequencer.adapters.instantly import InstantlyAdapter
from agent.mcp.sequencer.adapters.lemlist import LemlistAdapter
from gtm_core.minischema import validate
from tests.unit.sequencer import instantly_support as ins
from tests.unit.sequencer import lemlist_support as lem

SHAPES = json.loads(
    (Path(__file__).parents[2] / "fixtures/vendor_specs/signature_shapes.json").read_text()
)
run = lem.run


# ── the fakes answer in the vendors' published shape ─────────────────────────────────────────────────────


def test_the_fake_replies_match_the_published_schemas():
    request = httpx.Request("GET", "https://vendor.example/accounts")
    reply = ins.accounts(ins.account(), ins.account("b@mail.example", None))(request).json()
    assert validate(reply, SHAPES["instantly"]["schema"]) == []
    for html in (lem.SIGNATURE, ""):
        assert validate(lem.signature(html), SHAPES["lemlist"]["schema"]) == []
    documented = SHAPES["lemlist"]["schema"]["properties"]["data"]["properties"]
    assert set(lem.signature()["data"]) == set(documented)


def test_the_tags_are_the_published_ones():
    assert SHAPES["instantly"]["tag"] == ic.SIGNATURE_TAG == ins.TAG
    assert SHAPES["lemlist"]["tag"] == lc.SIGNATURE_TAG


# ── adding the tag, and taking exactly that off again ────────────────────────────────────────────────────


def test_instantly_adds_the_tag_once_and_removes_only_its_own():
    staged = ic.with_signature("Hello")
    assert staged == "Hello" + ic.SIGNATURE_BLOCK and ic.with_signature(staged) == staged
    own = f"Hello {ins.TAG} bye"
    assert ic.with_signature(own) == own and ic.strip_signature(own) == own
    assert ic.strip_signature(staged) == "Hello"


def test_a_misspelled_tag_does_not_count_so_the_real_one_is_added():
    # The vendor documents one exact spelling; a near miss may be sent as plain text.
    for near in ("{{accountsignature}}", "{{ accountSignature }}"):
        assert ic.with_signature(near).endswith(ic.SIGNATURE_BLOCK)
    assert lc.with_footers("{{Signature}}").endswith(lc.SIGNATURE_BLOCK + lc.UNSUBSCRIBE_FOOTER)


def test_lemlist_order_is_body_signature_unsubscribe():
    staged = lc.with_footers("Hello")
    assert staged == "Hello" + lc.SIGNATURE_BLOCK + lc.UNSUBSCRIBE_FOOTER
    assert lc.with_footers(staged) == staged and lc.strip_footers(staged) == "Hello"
    own_link = f'x <a href="{lc.UNSUBSCRIBE_PLACEHOLDER}">stop</a>'
    assert lc.with_footers(own_link) == own_link + lc.SIGNATURE_BLOCK
    assert lc.strip_footers(own_link + lc.SIGNATURE_BLOCK) == own_link


# ── the routes ───────────────────────────────────────────────────────────────────────────────────────────


def test_lemlist_may_read_a_signature_and_never_change_one():
    def verdict(method, path):
        return route_verdict(method, path, lc.ALLOWED_ROUTES, lc.DENIED_ROUTES)

    assert verdict("GET", "/users/usr_1/signature") is None
    assert "never-send" in verdict("PATCH", "/users/usr_1/signature")
    assert verdict("GET", "/users/usr_1") is not None


# ── lemlist read ─────────────────────────────────────────────────────────────────────────────────────────


def _lemlist(monkeypatch, overrides=None):
    rec, _ = lem.mock(monkeypatch, overrides)
    return run(lem.adapter().read_settings("cam_1")), rec


def _sender(uid, *channels):
    return {"userId": uid, "name": "Sam Example", "email": "sam@example.com", "channels": channels}


def _box(mid, pool=True):
    return {"type": "email", "id": mid, "label": f"{mid}@example.com", "inPool": pool}


def test_lemlist_reports_the_signature_of_every_mailbox_in_the_pool(monkeypatch):
    got, _ = _lemlist(monkeypatch)
    assert got["mailbox_postal_address"] == {"usr_1|mbx_1": lem.SIGNATURE}
    assert got["mailbox_postal_address_note"] is None


def test_lemlist_reads_each_user_once_and_skips_mailboxes_outside_the_pool(monkeypatch):
    senders = {
        "data": {
            "senders": [
                _sender("usr_1", _box("m1"), _box("m2")),
                _sender("usr_2", _box("m3", pool=False)),
            ]
        }
    }
    got, rec = _lemlist(monkeypatch, {("GET", "/senders"): senders})
    assert set(got["mailbox_postal_address"]) == {"usr_1|m1", "usr_1|m2"}
    reads = [p for _m, p in rec.calls if p.endswith("/signature")]
    assert reads == ["/api/users/usr_1/signature"]


@pytest.mark.parametrize(
    "reply",
    [
        lem.signature(""),
        lem.signature(uid="usr_other"),  # somebody else's signature
        {"data": {"userId": "usr_1", "signature": None}},
        {"data": []},
        {"signature": lem.SIGNATURE},
        [],
    ],
)
def test_lemlist_empty_or_unreadable_signature_is_not_an_address(monkeypatch, reply):
    got, _ = _lemlist(monkeypatch, {("GET", "/users/usr_1/signature"): reply})
    assert got["mailbox_postal_address"] == {"usr_1|mbx_1": None}


@pytest.mark.parametrize("status", [401, 404, 500])
def test_lemlist_a_refused_signature_read_fails_the_whole_read(monkeypatch, status):
    got, _ = _lemlist(monkeypatch, {("GET", "/users/usr_1/signature"): (status, {})})
    assert isinstance(got, str) and f"HTTP {status}" in got


def test_lemlist_one_variant_without_the_tag_means_no_address(monkeypatch):
    b = {"subject": "B", "message": "B body" + lem.UNSUB}
    got, rec = _lemlist(monkeypatch, {("GET", "/sequences/seq_1/steps/stp_1/ab-test"): b})
    assert got["mailbox_postal_address"] == {"usr_1|mbx_1": None}
    assert "step 1" in got["mailbox_postal_address_note"]
    assert "{{signature}}" in got["mailbox_postal_address_note"]
    assert not [p for _m, p in rec.calls if p.endswith("/signature")]


def test_a_campaign_with_no_emails_has_no_address(monkeypatch):
    got, _ = _lemlist(
        monkeypatch, {("GET", "/campaigns/cam_1/sequences"): {"seq_1": {"steps": []}}}
    )
    assert got["mailbox_postal_address"] == {"usr_1|mbx_1": None}
    assert "no emails" in got["mailbox_postal_address_note"]


# ── Instantly read ───────────────────────────────────────────────────────────────────────────────────────


def _signed(text="Hi {{unsubscribe}} ", **kw):
    return {**ins.step(text=text + ins.TAG), **kw}


def _instantly(monkeypatch, reply, *, steps=None, mailboxes=(ins.MAIL,)):
    fake = ins.Fake().on(
        "GET",
        f"/campaigns/{ins.CID}",
        ins.camp(0, steps if steps is not None else [_signed()], email_list=list(mailboxes)),
    )
    a, _f, rec = ins.rig(monkeypatch, fake.on("GET", "/accounts", reply))
    return run(a.read_settings(ins.CID)), rec


def test_instantly_reports_each_mailbox_signature_and_asks_by_filter(monkeypatch):
    two = (ins.MAIL, "B@mail.example")
    rows = ins.accounts(
        ins.account(), ins.account("b@mail.example", None), ins.account("extra@mail.example")
    )
    got, rec = _instantly(monkeypatch, rows, mailboxes=two)
    assert got["mailbox_postal_address"] == {ins.MAIL: ins.SIGNATURE, "B@mail.example": None}
    assert got["mailbox_postal_address_note"] is None  # both were returned; one has no signature
    [read] = [r for r in rec.requests if r.url.path.endswith("/accounts")]
    assert read.url.params["emails"] == ",".join(two)


def test_instantly_matches_an_address_the_vendor_capitalises_differently(monkeypatch):
    got, _ = _instantly(monkeypatch, ins.accounts(ins.account(ins.MAIL.upper())))
    assert got["mailbox_postal_address"] == {ins.MAIL: ins.SIGNATURE}


def test_instantly_a_mailbox_the_vendor_did_not_return_is_not_an_address(monkeypatch):
    got, _ = _instantly(
        monkeypatch, ins.accounts(ins.account()), mailboxes=(ins.MAIL, "gone@mail.example")
    )
    assert got["mailbox_postal_address"] == {ins.MAIL: ins.SIGNATURE, "gone@mail.example": None}
    assert "did not return 1" in got["mailbox_postal_address_note"]


def test_instantly_reads_many_mailboxes_in_batches_that_never_fill_a_page(monkeypatch):
    many = [f"s{n}@mail.example" for n in range(120)]
    got, rec = _instantly(
        monkeypatch, ins.accounts(*(ins.account(m) for m in many)), mailboxes=many
    )
    assert set(got["mailbox_postal_address"].values()) == {ins.SIGNATURE}
    asked = [
        r.url.params["emails"].split(",") for r in rec.requests if r.url.path.endswith("/accounts")
    ]
    assert [m for batch in asked for m in batch] == many and max(map(len, asked)) < 100


@pytest.mark.parametrize(
    "reply", [ins.R({}, 500), {"items": None}, {"items": ["x"]}, {"items": [{"signature": "s"}]}]
)
def test_instantly_a_failed_or_odd_account_read_fails_the_whole_read(monkeypatch, reply):
    got, _ = _instantly(monkeypatch, reply)
    assert isinstance(got, str) and got.startswith("[sequencer-error]")


def test_instantly_a_missing_tag_means_no_address_but_a_switched_off_variant_is_ignored(
    monkeypatch,
):
    rows = ins.accounts(ins.account())
    got, rec = _instantly(monkeypatch, rows, steps=[_signed(), ins.step()])
    assert got["mailbox_postal_address"] == {ins.MAIL: None}
    assert "step 2" in got["mailbox_postal_address_note"]
    assert not [r for r in rec.requests if r.url.path.endswith("/accounts")]
    off = _signed()
    off["variants"] = [*off["variants"], {"subject": "B", "body": "no tag", "v_disabled": True}]
    got, _ = _instantly(monkeypatch, rows, steps=[off])
    assert got["mailbox_postal_address"] == {ins.MAIL: ins.SIGNATURE}


# ── the enrolment re-check ───────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("adapter", "body", "missing"),
    [
        (LemlistAdapter, "Hi" + lc.SIGNATURE_BLOCK + lc.UNSUBSCRIBE_FOOTER, None),
        (LemlistAdapter, "Hi" + lc.UNSUBSCRIBE_FOOTER, lc.SIGNATURE_TAG),
        (LemlistAdapter, "Hi" + lc.SIGNATURE_BLOCK, lc.UNSUBSCRIBE_PLACEHOLDER),
        (InstantlyAdapter, "Hi" + ic.SIGNATURE_BLOCK, None),
        (InstantlyAdapter, "Hi", ic.SIGNATURE_TAG),
    ],
)
def test_missing_tag_names_the_step_and_the_tag(adapter, body, missing):
    good = {"content": body if missing is None else body + (missing or "")}
    steps = [{"variants": [good]}, {"variants": [good, {"content": body}]}]
    said = adapter(api_key="k").missing_tag(steps)
    assert said is None if missing is None else ("step 2" in said and missing in said)


def test_a_vendor_with_no_required_tags_is_never_refused_for_one():
    assert SequencerAdapter(api_key="k").missing_tag([{"variants": [{"content": "Hi"}]}]) is None
