"""Byte-compatibility guards for non-chained writers migrated onto the append path (PRD-091 LW-T7a)."""

from __future__ import annotations

import json

import pytest

from gtm_core import enrolments, send_cards
from gtm_core import outcomes as oc
from gtm_core import wave_gate as wg
from gtm_core.lanes import decisions as lanes_decisions


def _check_wave_gate(tmp_path, _monkeypatch):
    report = wg.WaveReport(
        wave="w1",
        date="2026-08-20",
        sends=40,
        replies=4,
        positive_replies=2,
        opt_outs=1,
        source="unit",
        opt_out_emails=("pat@fixture.example",),
    )
    written, path = wg.append_report(report, "acme", content_root=tmp_path)
    assert written is True
    expected = (json.dumps(report.to_record()) + "\n").encode("utf-8")
    assert path.read_bytes() == expected


def _check_outcomes(tmp_path, _monkeypatch):
    rec = {
        "channel": "email",
        "outcome": "reply",
        "account": "acme",
        "note": "non-ascii \u00e9 and sep \u2028",
    }
    now = "2026-08-20T12:00:00Z"
    oc.append_outcome(tmp_path, "acme", rec, now=now)
    path = oc.outcomes_path(tmp_path, "acme")
    expected = (json.dumps({**rec, "ts": now}, ensure_ascii=False) + "\n").encode("utf-8")
    assert path.read_bytes() == expected


def _check_enrolments(tmp_path, _monkeypatch):
    draft = {
        "sequence_id": "seq-1",
        "card_ids": ["cell-a"],
        "provider": "SalesHandy",
        "prospect_list": [
            {"Email": "Pat@Fixture.Example"},
            {"email": "lee@fixture.example"},
        ],
        "attribution": [
            {
                "email": "pat@fixture.example",
                "signal_class": "source_list",
                "premise_via": "source",
                "source_id": "reg-1",
            }
        ],
    }
    now = "2026-08-20T12:00:00Z"
    enrolments.record(tmp_path, "acme", draft, now=now)
    path = enrolments.path_for(tmp_path, "acme")
    expected_lines = [
        json.dumps(
            {
                "email": "pat@fixture.example",
                "sequence_id": "seq-1",
                "cell_id": "cell-a",
                "provider": "saleshandy",
                "signal_class": "source_list",
                "premise_via": "source",
                "source_id": "reg-1",
                "dispatched_at": now,
            },
            ensure_ascii=False,
        ),
        json.dumps(
            {
                "email": "lee@fixture.example",
                "sequence_id": "seq-1",
                "cell_id": "cell-a",
                "provider": "saleshandy",
                "signal_class": "",
                "premise_via": "",
                "source_id": "",
                "dispatched_at": now,
            },
            ensure_ascii=False,
        ),
    ]
    assert path.read_bytes() == ("\n".join(expected_lines) + "\n").encode("utf-8")


def _check_lanes_decisions(tmp_path, _monkeypatch):
    rows = [
        {"stamp": "2026-08-20", "email": "pat@fixture.example", "note": "caf\u00e9"},
        {"stamp": "2026-08-20", "email": "lee@fixture.example", "decision": "generic"},
    ]
    path = tmp_path / "hold-decisions.jsonl"
    lanes_decisions._append_jsonl(path, rows)
    expected = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows).encode("utf-8")
    assert path.read_bytes() == expected


def _check_send_cards(tmp_path, _monkeypatch):
    from gtm_core.prospect_paths import pool_dir

    member = {"email": "pat@fixture.example", "name": "Pat Fixture"}
    cards = [
        {
            "cell_id": "cell-1",
            "cohort": "enterprise",
            "seat": "technical",
            "message_variant": "v1",
            "members": [member],
        }
    ]
    export_data = send_cards.create_card_export(
        cards,
        decisions={"cell-1": "rewrite"},
        notes={"cell-1": "note \u00e9"},
        run_id="run-1",
    )
    export_path = tmp_path / "export.json"
    export_path.write_text(json.dumps(export_data), encoding="utf-8")
    send_cards.send_cards_apply(export_path, profile="acme", content_root=tmp_path, run_id="run-1")
    qpath = pool_dir("acme", tmp_path) / "repair-queue.jsonl"
    expected_row = dict(
        export_data["cards"][0]["members"][0],
        cell_id="cell-1",
        decision="rewrite",
        note="note \u00e9",
    )
    assert qpath.read_bytes() == (json.dumps(expected_row) + "\n").encode("utf-8")


def _check_erasure_journal(tmp_path, _monkeypatch):
    from gtm_core.erasure_subject import Receipt

    journal = tmp_path / "er-1.deleted.jsonl"
    rec = Receipt(erasure_id="er-1", workspace_id="local", dry_run=False, journal=journal)
    rec._deleted("document", {"company": "acme", "path_hash": "h1"})
    expected = (
        json.dumps({"kind": "document", "company": "acme", "path_hash": "h1"}, sort_keys=True)
        + "\n"
    ).encode("utf-8")
    assert journal.read_bytes() == expected


def _check_blocked_log(tmp_path, monkeypatch):
    from datetime import UTC, datetime

    from gtm_core.prospects_consolidate import io as consolidate_io
    from gtm_core.prospects_consolidate.paths import _pool_dir

    fixed_now = datetime(2026, 8, 20, 12, 0, 0, tzinfo=UTC)

    class _FakeDT:
        @staticmethod
        def now(_tz=None):
            return fixed_now

    monkeypatch.setattr(consolidate_io, "datetime", _FakeDT)
    rows = [
        {
            "email": "pat@fixture.example",
            "company": "Acme",
            "src": "apollo",
            "email_status": "invalid",
            "conf": "0",
        }
    ]
    consolidate_io._append_blocked_log("acme", tmp_path, rows)
    bpath = _pool_dir("acme", tmp_path) / ".blocked-log.jsonl"
    expected = (
        json.dumps(
            {
                "logged_at": fixed_now.isoformat(),
                "email": "pat@fixture.example",
                "company": "Acme",
                "src": "apollo",
                "reason": "invalid",
            }
        )
        + "\n"
    ).encode("utf-8")
    assert bpath.read_bytes() == expected


def _check_signal_obs(tmp_path, monkeypatch):
    from gtm_core.signal_obs import observations as obs

    monkeypatch.setenv("GTM_SIGNAL_SOURCES_ENABLED", "1")
    rec = obs.make_observation(
        kind="source_member",
        product="alpha",
        source_id="src-1",
        source_url="https://fixture.example/members",
        capture_sha256="a" * 64,
        account_key="acme.example",
        observed="2026-08-20",
        observed_basis="first_seen_in_capture",
        role="buyer",
        premise_at_write="listed",
        writer="pat.r1",
    )
    shard_path = obs.append(tmp_path, "pat.r1-2026-08.jsonl", [rec])
    expected = (json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
    assert shard_path.read_bytes() == expected


def _check_signal_sources(tmp_path, _monkeypatch):
    import hashlib

    from gtm_core import signal_sources

    url = "https://fixture.example/news/1"
    text = "Pat Example launched a pilot."
    ts = "2026-08-20T12:00:00Z"
    sha = signal_sources.store_capture(
        url, text, sources_dir=tmp_path, tool="firecrawl", fetched_at=ts
    )
    expected_sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
    assert sha == expected_sha
    expected = (
        json.dumps(
            {"url_norm": url, "fetched_at": ts, "sha256": expected_sha, "tool": "firecrawl"},
            ensure_ascii=False,
        )
        + "\n"
    ).encode("utf-8")
    assert (tmp_path / "index.jsonl").read_bytes() == expected
    assert (tmp_path / "sources.jsonl").read_bytes() == expected


def _check_signal_events_invalid(tmp_path, _monkeypatch):
    from gtm_core.signal_events import cli as signal_cli

    signals_dir = tmp_path / "signals"
    signals_dir.mkdir(parents=True)
    rec = {"error": "malformed_hit", "raw": "x"}
    signal_cli._log_invalid(signals_dir, rec)
    expected = (json.dumps(rec) + "\n").encode("utf-8")
    assert (signals_dir / "invalid_events.jsonl").read_bytes() == expected


def _check_signal_events_sweep(tmp_path, _monkeypatch):
    import datetime as _dt

    from gtm_core.signal_events import cli as signal_cli
    from gtm_core.signal_events.contracts import BusinessEvent

    content_dir = tmp_path / "content"
    (content_dir / "acme" / "accounts" / "riverbend-corp").mkdir(parents=True)
    hits = [
        {
            "title": "Staff AI Engineer at Riverbend Corp | Greenhouse",
            "url": "https://boards.greenhouse.io/riverbend/jobs/1",
            "snippet": "Experience with LangGraph and autonomous agents.",
        }
    ]
    assert signal_cli.execute_sweep(profile="acme", hits=hits, content_root=content_dir) == 0
    ym = _dt.date.today().strftime("%Y-%m")
    raw = (content_dir / "acme" / "signals" / f"events-{ym}.jsonl").read_bytes()
    lines = raw.decode("utf-8").splitlines()
    assert len(lines) == 1
    ev = BusinessEvent(**json.loads(lines[0]))
    assert ev.company_name == "Riverbend"
    assert raw == (json.dumps(ev.__dict__) + "\n").encode("utf-8")


def _check_signal_events_probe(tmp_path, _monkeypatch):
    from gtm_core.signal_events import cli as signal_cli

    content_dir = tmp_path / "content"
    hits = [
        {
            "title": "Staff AI Engineer at Acme Financial 1 | Greenhouse",
            "url": "https://boards.greenhouse.io/acme1/jobs/1",
            "snippet": "Experience with LangGraph and autonomous agents.",
        }
    ]
    code, _ = signal_cli.execute_probe(
        token="LangGraph",
        profile="acme",
        hits=hits,
        limit=10,
        content_root=content_dir,
        profiles_root=tmp_path / "profiles",
    )
    assert code == 0
    lines = (
        (content_dir / "acme" / "signals" / "probe_results.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    )
    assert len(lines) == 1
    row = json.loads(lines[0])
    assert row["token"] == "LangGraph"
    assert row["yield"] == 1


def _voc_evidence():
    try:
        from gtm_core.voc import evidence as voc_ev
    except ImportError:
        pytest.skip("withheld voc module absent in OSS carve")
    return voc_ev


def _elements_store():
    try:
        from gtm_core.elements import store
    except ImportError:
        pytest.skip("withheld elements module absent in OSS carve")
    return store


def _check_voc_evidence(tmp_path, _monkeypatch):
    from dataclasses import asdict

    voc_ev = _voc_evidence()

    path = tmp_path / "evidence.jsonl"
    rec = voc_ev.EvidenceRecord(
        claim_id="agent-identity-demand",
        verbatim="Agents need scoped identity — caf\u00e9 demo.",
        url="https://fixture.example/1",
        date="2026-08-20",
        entity="Tidewater Capital",
        speaker="customer-voice",
        source_id="enterprise_filings",
        verified=True,
    )
    assert voc_ev.append(path, [rec]) == 1
    expected = (json.dumps(asdict(rec), ensure_ascii=False) + "\n").encode("utf-8")
    assert path.read_bytes() == expected


def _check_elements_store(tmp_path, _monkeypatch):
    from datetime import date

    store = _elements_store()

    ledger = store.record_deletion(
        "acme", "brass-dial", "replaced — caf\u00e9", content_root=tmp_path, today=date(2026, 8, 20)
    )
    expected = (
        json.dumps(
            {
                "slug": "brass-dial",
                "reason": "replaced — caf\u00e9",
                "deleted_on": "2026-08-20",
            },
            sort_keys=True,
        )
        + "\n"
    ).encode("utf-8")
    assert ledger.read_bytes() == expected


_BYTE_COMPAT_CASES = {
    "wave_gate": _check_wave_gate,
    "outcomes": _check_outcomes,
    "enrolments": _check_enrolments,
    "lanes_decisions": _check_lanes_decisions,
    "send_cards": _check_send_cards,
    "erasure_journal": _check_erasure_journal,
    "blocked_log": _check_blocked_log,
    "signal_obs": _check_signal_obs,
    "signal_sources": _check_signal_sources,
    "signal_events_invalid": _check_signal_events_invalid,
    "signal_events_sweep": _check_signal_events_sweep,
    "signal_events_probe": _check_signal_events_probe,
    "voc_evidence": _check_voc_evidence,
    "elements_store": _check_elements_store,
}


@pytest.mark.parametrize("writer_kind", list(_BYTE_COMPAT_CASES))
def test_each_migrated_writer_writes_the_bytes_it_wrote_before(tmp_path, monkeypatch, writer_kind):
    _BYTE_COMPAT_CASES[writer_kind](tmp_path, monkeypatch)


def _parsed_after(path, initial: bytes) -> list[dict]:
    new_bytes = path.read_bytes()
    assert new_bytes.startswith(initial)
    after = new_bytes[len(initial) :]
    assert after.startswith(b"\n")
    return [json.loads(line) for line in after.decode("utf-8").splitlines() if line]


def _torn_blocked_log(tmp_path):
    from gtm_core.prospects_consolidate import io as consolidate_io
    from gtm_core.prospects_consolidate.paths import _pool_dir

    path = _pool_dir("acme", tmp_path) / ".blocked-log.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    initial = b'{"email": "old@fixture.example"}\n{"email": "half'
    path.write_bytes(initial)
    consolidate_io._append_blocked_log(
        "acme",
        tmp_path,
        [
            {
                "email": "pat@fixture.example",
                "company": "Acme",
                "src": "apollo",
                "email_status": "invalid",
                "conf": "0",
            }
        ],
    )
    return [r["email"] for r in _parsed_after(path, initial)], ["pat@fixture.example"]


def _torn_log_invalid(tmp_path):
    from gtm_core.signal_events import cli as signal_cli

    signals_dir = tmp_path / "signals"
    signals_dir.mkdir(parents=True)
    path = signals_dir / "invalid_events.jsonl"
    initial = b'{"error": "old"}\n{"error": "half'
    path.write_bytes(initial)
    signal_cli._log_invalid(signals_dir, {"error": "malformed_hit", "raw": "x"})
    return [r["error"] for r in _parsed_after(path, initial)], ["malformed_hit"]


def _torn_probe(tmp_path):
    from gtm_core.signal_events import cli as signal_cli

    signals_dir = tmp_path / "content" / "acme" / "signals"
    signals_dir.mkdir(parents=True)
    path = signals_dir / "probe_results.jsonl"
    initial = b'{"token": "Old"}\n{"token": "half'
    path.write_bytes(initial)
    signal_cli.execute_probe(
        token="LangGraph",
        profile="acme",
        hits=[],
        limit=5,
        content_root=tmp_path / "content",
        profiles_root=tmp_path / "profiles",
    )
    return [r["token"] for r in _parsed_after(path, initial)], ["LangGraph"]


def _torn_voc_evidence(tmp_path):
    voc_ev = _voc_evidence()

    path = tmp_path / "evidence.jsonl"
    initial = b'{"claim_id": "old"}\n{"claim_id": "half'
    path.write_bytes(initial)
    rec = voc_ev.EvidenceRecord(
        claim_id="agent-identity-demand",
        verbatim="Quote",
        url="https://fixture.example/1",
        date="2026-08-20",
        entity="Tidewater Capital",
        speaker="customer-voice",
        source_id="enterprise_filings",
        verified=True,
    )
    assert voc_ev.append(path, [rec]) == 1
    return [r["claim_id"] for r in _parsed_after(path, initial)], ["agent-identity-demand"]


def _torn_elements_store(tmp_path):
    from datetime import date

    store = _elements_store()

    ledger = store.brand_root("acme", content_root=tmp_path) / "deleted.jsonl"
    ledger.parent.mkdir(parents=True, exist_ok=True)
    initial = b'{"slug": "old"}\n{"slug": "half'
    ledger.write_bytes(initial)
    store.record_deletion(
        "acme", "brass-dial", "superseded", content_root=tmp_path, today=date(2026, 8, 20)
    )
    return [r["slug"] for r in _parsed_after(ledger, initial)], ["brass-dial"]


_TORN_LINE_CASES = {
    "blocked_log": _torn_blocked_log,
    "log_invalid": _torn_log_invalid,
    "probe": _torn_probe,
    "voc_evidence": _torn_voc_evidence,
    "elements_store": _torn_elements_store,
}


@pytest.mark.parametrize("writer_kind", list(_TORN_LINE_CASES))
def test_each_migrated_writer_starts_a_new_line_after_a_cut_off_line(tmp_path, writer_kind):
    """LW-T5f (PRD-091 LW-R5): old bytes stay a prefix; every line after the fragment parses."""
    got, expected = _TORN_LINE_CASES[writer_kind](tmp_path)
    assert got == expected
