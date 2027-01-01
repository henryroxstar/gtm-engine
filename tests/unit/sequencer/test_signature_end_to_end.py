"""From staging to the enrolment gate on a fake vendor, with no live key: stage through the sequencer server's
own tools, save what ``get_sequence_settings`` returns, run the real preflight command on it, then the real
enrolment dispatcher.

The fakes here remember what was staged, so nothing is scripted to the answer: the copy the preflight and the
dispatcher read is the copy the adapter sent. The overall answer stays DO NOT LOAD for both vendors, because
neither has a dated capability row; these tests assert on the postal address row alone.
"""

from __future__ import annotations

import asyncio
import json
import re
from types import SimpleNamespace

import httpx
import pytest

from agent import email_dispatch
from agent.mcp.sequencer import server
from gtm_core.email_compliance import cli
from tests.support_intents import attach
from tests.support_sequencer import install_fake
from tests.unit.sequencer import instantly_support as ins
from tests.unit.sequencer import lemlist_support as lem

BOXES = ("sam@example.com", "kim@example.com")
GOOD = "<p>Sam Example<br>Acme Example<br>12 Example Street, London N1 1AA</p>"
VARIANTS = [
    {"subject": "Hello", "content": "Body one {{unsubscribe}}"},
    {"subject": "Hello B", "content": "Body two {{unsubscribe}}"},
]
APPROVED = [
    {"step_id": "s1", "variants": VARIANTS},
    {"step_id": "s2", "variants": [{"subject": "Again", "content": "Body three {{unsubscribe}}"}]},
]


def _ok(data):
    return httpx.Response(200, json=data)


class FakeInstantly:
    """One campaign and its accounts, holding whatever the adapter writes."""

    provider, tag, campaign = "instantly", "{{accountSignature}}", ins.CID

    def __init__(self, signatures):
        self.signatures, self.down, self.enrolled = signatures, False, []
        self.camp = ins.camp(0, [])

    def emails(self):
        return [v for s in self.camp["sequences"][0]["steps"] for v in s["variants"]]

    def drop(self, text):
        self.emails()[-1]["body"] = self.emails()[-1]["body"].replace(text, "")

    def __call__(self, req):
        path = req.url.path.removeprefix(ins.API)
        if path == "/accounts":
            rows = [ins.account(m, s) for m, s in self.signatures.items()]
            return httpx.Response(500, json={}) if self.down else ins.accounts(*rows)(req)
        if path == "/leads/add":
            sent = ins.body(req)["leads"]
            self.enrolled += sent
            return _ok({"status": "success", "leads_uploaded": len(sent), "created_leads": sent})
        if path in ("/campaigns", f"/campaigns/{ins.CID}"):
            if req.method in ("POST", "PATCH"):
                self.camp.update(ins.body(req))
            return _ok(self.camp)
        if path == "/block-lists-entries":
            return _ok({"items": []})
        return httpx.Response(599, json={})


class FakeLemlist:
    """One campaign, two senders with one mailbox each, holding whatever the adapter writes."""

    provider, tag, campaign = "lemlist", "{{signature}}", "cam_1"

    def __init__(self, signatures):
        self.signatures, self.down, self.enrolled = signatures, False, []
        self.steps: list[dict] = []

    def emails(self):
        return [v for s in self.steps for v in (s, s.get("b")) if v]

    def drop(self, text):
        self.emails()[-1]["message"] = self.emails()[-1]["message"].replace(text, "")

    def _senders(self):
        # A mailbox the vendor omits is one it does not list in the pool at all.
        return [
            {
                "userId": f"usr_{n}",
                "email": m,
                "channels": [{"type": "email", "id": f"mbx_{n}", "label": m, "inPool": True}],
            }
            for n, m in enumerate(self.signatures, start=1)
        ]

    def _ab_test(self, n, method, req):
        step = self.steps[n - 1]
        if method == "POST":
            step.update(abTest=True, b={})
        elif method == "PATCH":
            step["b"] = json.loads(req.content)
        return step["b"]

    def _add_step(self, req):
        n = len(self.steps)
        self.steps.append({"_id": f"stp_{n + 1}", "index": n, **json.loads(req.content)})
        return {"_id": f"stp_{n + 1}"}

    def _enroll(self, req):
        self.enrolled.append(json.loads(req.content))
        return {"_id": f"lea_{len(self.enrolled)}"}

    def __call__(self, req):
        path, method = req.url.path.removeprefix("/api"), req.method
        shown = [{k: v for k, v in s.items() if k != "b"} for s in self.steps]
        if hit := re.fullmatch(r"/users/usr_(\d)/signature", path):
            html = list(self.signatures.values())[int(hit[1]) - 1]
            body = lem.signature(html, f"usr_{hit[1]}")
            return httpx.Response(500, json={}) if self.down else _ok(body)
        if hit := re.fullmatch(r"/sequences/seq_1/steps/stp_(\d)/ab-test", path):
            return _ok(self._ab_test(int(hit[1]), method, req))
        answers = {
            "/senders": lambda: {"data": {"senders": self._senders()}},
            "/campaigns/cam_1/settings": lem.camp_settings,
            "/campaigns/cam_1/leads": lambda: self._enroll(req),
            "/campaigns/cam_1/sequences": lambda: {"seq_1": {"_id": "seq_1", "steps": shown}},
            "/sequences/seq_1/steps": lambda: self._add_step(req),
            "/campaigns": lambda: lem.camp("draft"),
            "/campaigns/cam_1": lambda: lem.camp("draft"),
            "/v2/unsubscribes/variables": list,
        }
        return _ok(answers[path]()) if path in answers else httpx.Response(599, json={})


def _call(tool, *args, **kw):
    out = asyncio.run(getattr(server, tool)(*args, **kw))
    assert not out.startswith("[sequencer-error]"), out
    return json.loads(out)


@pytest.fixture(params=[FakeInstantly, FakeLemlist], ids=["instantly", "lemlist"])
def staged(request, monkeypatch):
    """``staged(signatures)`` -> the fake vendor with a two-step campaign built through the server's tools."""

    def build(signatures):
        vendor = request.param(signatures)
        monkeypatch.setenv("GTM_SEQUENCER_PROVIDER", vendor.provider)
        monkeypatch.setenv("GTM_SEQUENCER_API_KEY", ins.KEY)
        monkeypatch.setenv("GTM_SEQUENCER_PROVIDERS_ENABLED", vendor.provider)
        install_fake(monkeypatch, vendor)
        if vendor.provider == "instantly":
            schedule = _call("create_schedule", "Weekdays", "America/Detroit", ins.slots())
            _call("create_sequence", "Q1", list(BOXES), schedule["payload"]["id"])
        else:
            _call("create_sequence", "Q1")
        _call("add_sequence_step", vendor.campaign, "Email", 1, VARIANTS)
        _call("add_sequence_step", vendor.campaign, "Email", 4, APPROVED[1]["variants"])
        return vendor

    return build


@pytest.fixture
def address_row(tmp_path, capsys):
    """Run the real preflight on the saved tool result; ``(verdict, detail)`` of the postal address row."""

    def check(vendor):
        saved = tmp_path / "settings.json"
        result = asyncio.run(server.get_sequence_settings(vendor.campaign))
        saved.write_text(result, encoding="utf-8")
        argv = ["preflight", "--normalised-json", str(saved), "--provider", vendor.provider]
        code = cli.main(argv)
        shown = capsys.readouterr().out
        # No dated capability row, so the vendor is still off whatever the address says.
        assert code == 1 and "DO NOT LOAD" in shown
        row = re.search(r"^\[(\w+)\] postal address\n((?:    .*\n?)*)", shown, re.MULTILINE)
        assert row is not None, shown
        return row[1], row[2]

    return check


# ── the postal address row ───────────────────────────────────────────────────────────────────────────────


def test_a_good_signature_in_every_email_passes(staged, address_row):
    vendor = staged(dict.fromkeys(BOXES, GOOD))
    bodies = [e.get("body") or e.get("message") for e in vendor.emails()]
    assert len(bodies) == 3 and all(b.count(vendor.tag) == 1 for b in bodies)
    verdict, detail = address_row(vendor)
    assert verdict == "PASS" and detail.count("12 Example Street") == 2


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("", "signature is empty"),
        ("<p><br></p>", "signature is empty"),
        ("Best regards, John Doe", "no digits"),
    ],
)
def test_a_signature_with_no_address_fails(staged, address_row, text, why):
    verdict, detail = address_row(staged(dict.fromkeys(BOXES, text)))
    assert verdict == "FAIL" and why in detail


def test_one_bad_mailbox_of_two_fails_and_is_named(staged, address_row):
    vendor = staged({BOXES[0]: GOOD, BOXES[1]: ""})
    verdict, detail = address_row(vendor)
    named = BOXES[1] if vendor.provider == "instantly" else "usr_2|mbx_2"
    assert verdict == "FAIL" and f"FAIL {named}: signature is empty" in detail
    assert detail.count("pass ") == 1


def test_a_tag_missing_from_one_variant_fails_and_names_the_step(staged, address_row):
    vendor = staged(dict.fromkeys(BOXES, GOOD))
    vendor.drop(vendor.tag)
    verdict, detail = address_row(vendor)
    assert verdict == "FAIL" and "step 2 does not include" in detail and vendor.tag in detail


def test_a_failed_signature_read_is_a_fail_not_a_gap(staged, address_row):
    vendor = staged(dict.fromkeys(BOXES, GOOD))
    vendor.down = True
    verdict, _detail = address_row(vendor)
    assert verdict == "FAIL"


def test_a_mailbox_the_vendor_leaves_out_fails(staged, address_row):
    vendor = staged({BOXES[0]: GOOD})
    if vendor.provider == "lemlist":
        # lemlist's own sender list is the source of the mailboxes, so there is nothing to be missing from it;
        # an empty pool is the case that must fail.
        vendor.signatures = {}
        assert address_row(vendor)[0] == "FAIL"
        return
    verdict, detail = address_row(vendor)
    assert verdict == "FAIL" and "did not return 1" in detail


# ── the enrolment gate ───────────────────────────────────────────────────────────────────────────────────


def _enroll(monkeypatch, tmp_path, vendor, steps=APPROVED):
    monkeypatch.delenv("GTM_EMAIL_ENROLL_ENABLED", raising=False)
    monkeypatch.setattr(
        "gtm_core.capability_preflight.read_email_tool", lambda *_a, **_k: vendor.provider
    )
    # The lane and load records are other gates with their own tests; this one is about the live copy.
    monkeypatch.setattr(email_dispatch, "_lane_refusal", lambda *_a, **_k: None)
    monkeypatch.setattr(email_dispatch, "_load_refusal", lambda *_a, **_k: None)
    cfg = SimpleNamespace(content_root=tmp_path, **{f"{vendor.provider}_api_key": ins.KEY})
    ledgers = SimpleNamespace(history=[], profile="realshape", content_root=tmp_path)
    attach(ledgers)
    ledgers.append_history = ledgers.history.append
    draft = {
        "tool": "import_prospects_to_sequence",
        "provider": vendor.provider,
        "sequence_id": vendor.campaign,
        "prospect_list": [{"Email": "mia@acme.example"}],
        "steps": steps,
    }
    return asyncio.run(
        email_dispatch.dispatch_approved_enrollment(cfg, ledgers, draft=draft, dry_run=False)
    )


def test_the_staged_copy_enrolls_as_approved(staged, monkeypatch, tmp_path):
    vendor = staged(dict.fromkeys(BOXES, GOOD))
    out = _enroll(monkeypatch, tmp_path, vendor)
    assert out.ok, out.detail
    assert len(vendor.enrolled) == 1


def test_approved_copy_that_already_carries_the_tags_enrolls_too(staged, monkeypatch, tmp_path):
    vendor = staged(dict.fromkeys(BOXES, GOOD))
    ending = {"instantly": "<div>{{accountSignature}}</div>", "lemlist": lem.SIG + lem.UNSUB}
    steps = [
        {
            **s,
            "variants": [
                {**v, "content": v["content"] + ending[vendor.provider]} for v in s["variants"]
            ],
        }
        for s in APPROVED
    ]
    out = _enroll(monkeypatch, tmp_path, vendor, steps)
    assert out.ok, out.detail


def test_a_tag_deleted_after_approval_enrolls_nobody(staged, monkeypatch, tmp_path):
    vendor = staged(dict.fromkeys(BOXES, GOOD))
    block = {"instantly": "<div>{{accountSignature}}</div>", "lemlist": lem.SIG}[vendor.provider]
    vendor.drop(block)
    out = _enroll(monkeypatch, tmp_path, vendor)
    assert not out.ok and vendor.enrolled == []
    assert "step 2 does not include" in out.detail and vendor.tag in out.detail


def test_an_unsubscribe_line_deleted_after_approval_enrolls_nobody_on_lemlist(
    monkeypatch, tmp_path, request
):
    vendor = FakeLemlist(dict.fromkeys(BOXES, GOOD))
    monkeypatch.setenv("GTM_SEQUENCER_PROVIDER", "lemlist")
    monkeypatch.setenv("GTM_SEQUENCER_API_KEY", ins.KEY)
    monkeypatch.setenv("GTM_SEQUENCER_PROVIDERS_ENABLED", "lemlist")
    install_fake(monkeypatch, vendor)
    _call("add_sequence_step", "cam_1", "Email", 1, VARIANTS)
    _call("add_sequence_step", "cam_1", "Email", 4, APPROVED[1]["variants"])
    vendor.drop(lem.UNSUB)
    out = _enroll(monkeypatch, tmp_path, vendor)
    assert not out.ok and vendor.enrolled == []
    assert "{{unsubscribeUrl}}" in out.detail
