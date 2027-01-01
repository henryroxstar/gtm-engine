# ruff: noqa: F403, F405
"""The lemlist adapter's gated writes: enrol (one request per lead, never retried) and the do-not-contact
add and read-back (/v2 routes only, add only, complete reads only).
"""

from __future__ import annotations

from tests.unit.sequencer.lemlist_support import *

# ── enrol: one gated request per lead, never retried ────────────────────────────────────────────────────


def posts(rec):
    return [r for r in rec.requests if r.method == "POST" and r.url.path.endswith("/leads")]


def payload(out):
    return json.loads(out)["payload"]


def test_enroll_sends_one_pinned_request_per_lead_with_the_email_in_the_body(monkeypatch):
    rec, _ = mock(monkeypatch)
    out = payload(run(adapter().enroll("cam_1", ROWS)))
    sent = posts(rec)
    assert len(sent) == 3 and {r.url.path for r in sent} == {"/api/campaigns/cam_1/leads"}
    for req in sent:
        assert dict(req.url.params) == {
            "deduplicate": "true",
            "findEmail": "false",
            "verifyEmail": "false",
            "findPhone": "false",
            "linkedinEnrichment": "false",
        }
        assert "@" not in req.url.path
    lead = {"email": "lead1@example.com", "firstName": "Lead1", "companyName": "Acme Example"}
    pinned = {"deduplicate": True, "findEmail": False, "verifyEmail": False, "findPhone": False}
    pinned["linkedinEnrichment"] = False
    assert body_of(sent[0]) == {**lead, "Why Now": "hiring", **pinned}  # flags in the body too
    for req in sent:
        assert all(body_of(req)[k] is v for k, v in LemlistAdapter.PINNED_ENROLL_FLAGS.items())
    assert (
        out["counts"] == {"dispatched": 3, "skipped": 0, "failed": 0, "unknown": 0}
        and out["complete"] is True
    )
    assert [r["outcome"] for r in out["results"]] == ["dispatched"] * 3 and out["results"][0][
        "leadId"
    ] == "lea_1"


def test_a_timeout_marks_that_lead_unknown_and_stops_the_loop_with_no_retry(monkeypatch):
    seen = []

    def lead(req):
        seen.append(body_of(req)["email"])
        if len(seen) == 2:
            raise httpx.ReadTimeout(f"timed out {KEY}")
        return httpx.Response(200, json={"_id": f"lea_{len(seen)}"})

    rec, _ = mock(monkeypatch, {("POST", "/campaigns/cam_1/leads"): lead})
    raw = run(adapter().enroll("cam_1", ROWS))
    out = payload(raw)
    assert len(posts(rec)) == 2 and seen == ["lead1@example.com", "lead2@example.com"]
    assert [r["outcome"] for r in out["results"]] == ["dispatched", "unknown"]
    assert (
        out["not_attempted"] == ["lead3@example.com"]
        and out["complete"] is False
        and out["stopped"]
    )
    assert KEY not in raw and B64 not in raw


@pytest.mark.parametrize("status", [500, 502, 408, 301])
def test_a_5xx_or_unreadable_answer_is_unknown_and_never_retried(monkeypatch, status):
    rec, _ = mock(monkeypatch, {("POST", "/campaigns/cam_1/leads"): (status, {})})
    out = payload(run(adapter().enroll("cam_1", ROWS)))
    assert (
        len(posts(rec)) == 1
        and out["results"][0]["outcome"] == "unknown"
        and len(out["not_attempted"]) == 2
    )


def test_an_unreadable_200_is_unknown(monkeypatch):
    rec, _ = mock(monkeypatch, {("POST", "/campaigns/cam_1/leads"): {"ok": True}})
    out = payload(run(adapter().enroll("cam_1", ROWS)))
    assert len(posts(rec)) == 1 and out["results"][0]["outcome"] == "unknown"


def test_a_429_on_a_gated_request_is_not_retried_even_with_retry_after(monkeypatch):
    hit = lambda _r: httpx.Response(429, headers={"Retry-After": "0"}, json={})  # noqa: E731
    rec, _ = mock(monkeypatch, {("POST", "/campaigns/cam_1/leads"): hit})
    out = payload(run(adapter().enroll("cam_1", ROWS)))
    assert (
        len(posts(rec)) == 1
        and out["results"][0]["outcome"] == "failed"
        and out["stopped"] == "http_429"
    )


def test_400_and_409_are_never_reported_as_enrolled_and_the_loop_goes_on(monkeypatch):
    codes = iter([400, 409, 200])

    def answer(_r):
        code = next(codes)
        return httpx.Response(code, json={"_id": "lea_9"} if code == 200 else {})

    rec, _ = mock(monkeypatch, {("POST", "/campaigns/cam_1/leads"): answer})
    out = payload(run(adapter().enroll("cam_1", ROWS)))
    assert [r["outcome"] for r in out["results"]] == ["skipped", "skipped", "dispatched"]
    assert (
        "in_another_campaign" in out["results"][1]["reason"] and "leadId" not in out["results"][1]
    )
    assert out["counts"]["dispatched"] == 1 and len(posts(rec)) == 3 and out["complete"] is True


@pytest.mark.parametrize(
    ("status", "stops"), [(422, False), (404, False), (401, True), (402, True), (403, True)]
)
def test_other_refusals_are_failed_and_auth_style_ones_stop(monkeypatch, status, stops):
    rec, _ = mock(monkeypatch, {("POST", "/campaigns/cam_1/leads"): (status, {})})
    out = payload(run(adapter().enroll("cam_1", ROWS)))
    assert all(r["outcome"] == "failed" for r in out["results"]) and len(posts(rec)) == (
        1 if stops else 3
    )


def test_a_prospect_column_cannot_override_a_pinned_flag(monkeypatch):
    rec, _ = mock(monkeypatch)
    run(
        adapter().enroll(
            "cam_1", [{"Email": "a@example.com", "deduplicate": "no", "findEmail": "yes"}]
        )
    )
    sent = body_of(posts(rec)[0])
    assert sent["deduplicate"] is True and sent["findEmail"] is False


def test_bad_rows_make_no_request_and_duplicates_are_sent_once(monkeypatch):
    rec, _ = mock(monkeypatch)
    rows = [
        {"Email": "A@Example.com"},
        {"email": "a@example.com"},
        {"Email": "not-an-email"},
        {"Name": "x"},
        "junk",
        {"Email": "b@example.com"},
    ]
    out = payload(run(adapter().enroll("cam_1", rows)))
    assert [body_of(r)["email"] for r in posts(rec)] == ["a@example.com", "b@example.com"]
    assert [r["reason"] for r in out["results"] if r["outcome"] != "dispatched"] == [
        "duplicate_in_batch"
    ] + ["no_valid_email_column"] * 3
    for empty in ([], None, "x"):
        assert run(adapter().enroll("cam_1", empty)).startswith("[sequencer-error]")


@pytest.mark.parametrize(
    "state",
    [("running", False), ("draft", True), ("draft", MISSING), ("draft", 0), ("paused", "false")],
)
def test_enroll_makes_no_request_when_the_campaign_is_not_safe(monkeypatch, state):
    routes, _ = world(*state)
    rec = fake(monkeypatch, routes)
    assert run(adapter().enroll("cam_1", ROWS)).startswith("[sequencer-error]") and posts(rec) == []
    assert run(adapter().enroll("../x", ROWS)).startswith("[sequencer-error]")


def test_enroll_without_a_key_makes_no_request(monkeypatch):
    rec, _ = mock(monkeypatch)
    assert run(LemlistAdapter(api_key="").enroll("cam_1", ROWS)).startswith("[sequencer-error]")
    assert rec.requests == []


# ── do-not-contact: /v2 only, add only, complete reads only ─────────────────────────────────────────────


def test_dnc_add_is_one_bulk_request_that_is_never_retried(monkeypatch):
    rec, _ = mock(monkeypatch)
    out = run(adapter().dnc_add([" Stop@Example.com ", "stop@example.com", "@Rival.example"]))
    assert json.loads(out) == {"ok": True}
    [req] = rec.requests
    assert (req.method, req.url.path) == ("POST", "/api/v2/unsubscribes/variables")
    assert body_of(req) == {"values": ["stop@example.com", "@rival.example"]}
    for failing in ((500, {}), (429, {})):
        rec2, _ = mock(monkeypatch, {("POST", "/v2/unsubscribes/variables"): failing})
        assert (
            run(adapter().dnc_add(["a@example.com"])).startswith("[sequencer-error]")
            and len(rec2.requests) == 1
        )
    rec3, _ = mock(
        monkeypatch,
        {
            ("POST", "/v2/unsubscribes/variables"): lambda _r: (_ for _ in ()).throw(
                httpx.ConnectTimeout("t")
            )
        },
    )
    assert "request failed" in run(adapter().dnc_add(["a@example.com"])) and len(rec3.requests) == 1


@pytest.mark.parametrize(
    "values",
    [
        [],
        None,
        "a@example.com",
        ["nope"],
        ["a@example.com", ""],
        [5],
        ["a b@example.com"],
        ["@"],
        ["x" * 300 + "@example.com"],
    ],
)
def test_dnc_add_refuses_bad_values_with_no_request(monkeypatch, values):
    rec, _ = mock(monkeypatch)
    assert run(adapter().dnc_add(values)).startswith("[sequencer-error]") and rec.requests == []


def test_dnc_values_pages_to_the_end_and_casefolds(monkeypatch):
    def page(req):
        offset = int(req.url.params["offset"])
        rows = [
            {"_id": str(i), "value": f" User{i}@Example.COM "}
            for i in range(offset, min(offset + 100, 103))
        ]
        return httpx.Response(200, json=rows)

    rec, _ = mock(monkeypatch, {("GET", "/v2/unsubscribes/variables"): page})
    got = run(adapter().dnc_values())
    assert (
        len(got) == 103
        and "user0@example.com" in got
        and "user102@example.com" in got
        and all(v == v.strip().casefold() for v in got)
    )
    assert [r.url.params["offset"] for r in rec.requests] == ["0", "100"] and {
        r.method for r in rec.requests
    } == {"GET"}


def test_dnc_values_refuses_a_read_it_cannot_prove_complete(monkeypatch):
    full = [{"_id": str(i), "value": f"u{i}@example.com"} for i in range(100)]
    answers = iter([(200, full), (500, {})])
    mock(
        monkeypatch,
        {
            ("GET", "/v2/unsubscribes/variables"): lambda _r: (
                lambda s: httpx.Response(s[0], json=s[1])
            )(next(answers))
        },
    )
    assert run(adapter().dnc_values()).startswith("[sequencer-error]")
    for bad in ({"not": "a list"}, [{"_id": "1"}], [{"value": 5}], [{"value": "  "}], ["x"]):
        mock(monkeypatch, {("GET", "/v2/unsubscribes/variables"): bad})
        assert run(adapter().dnc_values()).startswith("[sequencer-error]"), bad
    mock(
        monkeypatch, {("GET", "/v2/unsubscribes/variables"): full}
    )  # never a short page: never ends
    assert "too long" in run(adapter().dnc_values())


def test_get_dnc_items_shape_and_page_meta(monkeypatch):
    rows = [
        {"_id": "1", "value": "A@Example.com", "source": "lead"},
        {"_id": "2", "value": "@rival.example", "source": "api"},
        {"_id": "3", "value": "+12025550123", "source": "user"},
    ]
    mock(monkeypatch, {("GET", "/v2/unsubscribes/variables"): rows})
    a = adapter()
    got = json.loads(run(a.get_dnc_items("global")))["payload"]
    assert [(d["value"], d["type"]) for d in got["dncListDetails"]] == [
        ("a@example.com", "email"),
        ("@rival.example", "domain"),
        ("+12025550123", "other"),
    ]
    assert (
        got["meta"]["currentPage"] >= got["meta"]["totalPages"] == 1
    )  # a short page is the last page
    only = json.loads(run(a.get_dnc_items("global", item_type="domain")))["payload"][
        "dncListDetails"
    ]
    assert [d["value"] for d in only] == ["@rival.example"]
    assert run(a.get_dnc_items("someone-else")).startswith("[sequencer-error]")
    mock(monkeypatch, {("GET", "/v2/unsubscribes/variables"): [{"value": "a@example.com"}] * 100})
    assert (
        json.loads(run(a.get_dnc_items("global")))["payload"]["meta"]["totalPages"] == 2
    )  # more may follow
