"""The erasure never breaks a ledger it rewrites (PRD-081 GE-R3 step 5, T4c/T4g; verify fix 2026-11-16).

C1: a JSON string written with ``ensure_ascii=False`` (``gtm_core.ledgers.Ledgers._append_jsonl``)
holds U+2028, U+2029 and U+0085 raw, and ``str.splitlines`` splits a line on each of them. An inbound
reply ``snippet`` is untrusted text, so any of the three can sit inside a chained row. The erasure must
split and join on ``"\\n"`` only, as the verifier does, or erasing ANY person of that company cuts the
row in two on disk and breaks the chain for good (and a broken ``dispatch-intents.jsonl`` refuses every
later enrolment). The same holds for every other JSONL file the erasure reads or rewrites.

A-F7: outside a ``content/`` folder the ledger key fell back to the bare file name, so two companies'
``history.jsonl`` shared one key: the first company's record contradicted the second's line and the
erasure escalated for ever. Fixtures are fictional (``gtm_core.fictionalize``).
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent.dnc_dispatch import open_candidates
from gtm_core import keyed_hash
from gtm_core.erasure import Subject, erase_files
from gtm_core.ledger_redaction import ledger_key
from gtm_core.ledger_verify import verify_chain
from gtm_core.ledgers import Ledgers

EMAIL = "alex.halvorsen@quarry.example"
OTHER = "quinn.okafor@summitline.example"
EID = "er-00000000000000c1"
SEPARATORS = pytest.mark.parametrize("sep", [" ", " ", "\x85"], ids=["U+2028", "U+2029", "U+0085"])


@pytest.fixture(autouse=True)
def _key(monkeypatch):
    monkeypatch.setenv(keyed_hash.MASTER_ENV, "k" * 48)
    monkeypatch.delenv(keyed_hash.RUN_SCOPE_ENV, raising=False)
    monkeypatch.delenv("GTM_WORKSPACE_ID", raising=False)


def _log(tmp_path: Path) -> Path:
    return tmp_path / "data" / "erasure" / "local" / "erasure-log.jsonl"


def _erase(root: Path, tmp_path: Path, subject: Subject | None = None):
    return erase_files(
        root,
        subject or Subject(email=EMAIL),
        workspace_id="local",
        erasure_log=_log(tmp_path),
        erasure_id=EID,
    )


def _physical_lines(path: Path) -> list[bytes]:
    return [line for line in path.read_bytes().split(b"\n") if line]


@SEPARATORS
def test_c1_a_line_separator_inside_a_chained_row_survives_the_erasure(tmp_path, sep):
    root = tmp_path / "content"
    led = Ledgers(SimpleNamespace(content_root=root), "acme")
    led.append_history({"event": "enrolled", "email": EMAIL, "subject": "Intro"})
    led.append_history({"event": "reply", "email": OTHER, "snippet": f"line one{sep}line two"})
    led.append_history({"event": "note", "email": OTHER, "subject": "Follow-up"})
    led.append_dispatch({"kind": "claim", "batch_id": "b1", "recipients": [EMAIL, OTHER]})
    led.append_dispatch({"kind": "outcome", "batch_id": "b1", "note": f"held{sep}released"})
    led.append_dispatch({"kind": "outcome", "batch_id": "b2", "state": "dispatched"})
    ledgers = [root / "acme" / "history.jsonl", root / "acme" / "dispatch-intents.jsonl"]
    for path in ledgers:
        assert verify_chain(path, erasure_log=_log(tmp_path)).breaks == []
    before = {path: len(_physical_lines(path)) for path in ledgers}

    _erase(root, tmp_path)

    for path in ledgers:
        result = verify_chain(path, erasure_log=_log(tmp_path))
        assert result.breaks == [], (path.name, result.breaks)
        assert result.redacted, path.name
        assert len(_physical_lines(path)) == before[path], "a row was cut in two on disk"
    rows = [json.loads(line) for line in _physical_lines(ledgers[0])]
    assert rows[1]["snippet"] == f"line one{sep}line two", "another person's row is untouched"
    assert rows[0]["email"] == "[REDACTED]"


@SEPARATORS
def test_c1_an_open_optout_whose_snippet_holds_a_separator_stays_readable(tmp_path, sep):
    """The open opt-out read (``open_optouts``) splits the history the same way: a row it could
    not parse was not seen as open, so the Do Not Contact mirror's only source was redacted."""
    root = tmp_path / "content"
    led = Ledgers(SimpleNamespace(content_root=root), "acme")
    led.append_history({"event": "enrolled", "email": EMAIL, "subject": "Intro"})
    led.append_history(
        {"event": "optout_detected", "email": EMAIL, "subject": "Re", "snippet": f"stop{sep}now"}
    )
    receipt = _erase(root, tmp_path)
    assert receipt.optouts_left_readable == 1
    assert EMAIL in open_candidates(led)
    assert verify_chain(root / "acme" / "history.jsonl", erasure_log=_log(tmp_path)).ok


@SEPARATORS
def test_c1_another_jsonl_file_keeps_a_row_whose_text_holds_a_separator(tmp_path, sep):
    """A prospect JSONL the erasure rewrites keeps every other row whole: one physical line each."""
    root = tmp_path / "content"
    replies = root / "acme" / "prospects" / "replies.jsonl"
    replies.parent.mkdir(parents=True)
    rows = [
        {"email": OTHER, "text": f"first{sep}second"},
        {"email": EMAIL, "text": "erase me"},
        {"email": EMAIL.upper(), "text": f"also{sep}me"},
    ]
    replies.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8"
    )
    receipt = _erase(root, tmp_path)
    assert receipt.counts["prospect_rows"] == 2
    kept = _physical_lines(replies)
    assert len(kept) == 1 and json.loads(kept[0]) == rows[0]


def test_c1_an_alias_on_a_jsonl_row_holding_a_separator_is_found(tmp_path):
    """Discovery reads JSONL rows the same way: a row of the person's with a separator in it still
    gives up their other address, which is then erased and kept as its own hashed row."""
    root = tmp_path / "content"
    rows = root / "acme" / "prospects" / "people.jsonl"
    rows.parent.mkdir(parents=True)
    row = {
        "email": "alex@quarry.example",
        "name": "Alex Halvorsen",
        "company_domain": "quarry.example",
        "bio": "one two",
    }
    rows.write_text(json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")
    subject = Subject(email=EMAIL, name="Alex Halvorsen", domain="quarry.example")
    receipt = _erase(root, tmp_path, subject)
    assert receipt.kept_record["rows"] == 2, "the alias on that row was found"
    assert not _physical_lines(rows)


def test_af7_two_companies_outside_a_content_folder_each_finish(tmp_path):
    root = tmp_path / "gtmdata"
    for company in ("acme", "beta"):
        led = Ledgers(SimpleNamespace(content_root=root), company)
        led.append_history({"event": "enrolled", "email": EMAIL, "subject": f"Intro {company}"})
    assert ledger_key(root / "acme" / "history.jsonl") != ledger_key(
        root / "beta" / "history.jsonl"
    )
    _erase(root, tmp_path)
    _erase(root, tmp_path)  # a re-run finishes nothing twice and escalates nothing
    for company in ("acme", "beta"):
        path = root / company / "history.jsonl"
        assert json.loads(_physical_lines(path)[0])["email"] == "[REDACTED]", company
        assert verify_chain(path, erasure_log=_log(tmp_path)).ok, company
    records = _log(tmp_path).read_text(encoding="utf-8").splitlines()
    assert len(records) == 2, "one record per line, one line per company"


def test_af7_a_standard_tree_keeps_its_content_relative_key(tmp_path):
    """The key a ``content/`` tree already writes is unchanged: no recorded erasure loses its witness."""
    path = tmp_path / "content" / "acme" / "history.jsonl"
    path.parent.mkdir(parents=True)
    path.touch()
    assert ledger_key(path) == "acme/history.jsonl"


@SEPARATORS
def test_c1_the_strict_dispatch_read_takes_a_row_holding_a_separator(tmp_path, sep):
    """The C1 blast radius: the enrolment ledger's strict read (``read_dispatch_rows``, which every
    claim runs) split on the same characters, so one such row refused every later enrolment."""
    led = Ledgers(SimpleNamespace(content_root=tmp_path / "content"), "acme")
    led.append_dispatch({"kind": "claim", "batch_id": "b1", "recipients": [OTHER]})
    led.append_dispatch({"kind": "outcome", "batch_id": "b1", "note": f"held{sep}released"})
    rows = led.read_dispatch_rows()
    assert [r["kind"] for r in rows] == ["claim", "outcome"]
    assert rows[1]["note"] == f"held{sep}released"


def test_af7_a_record_keyed_by_the_bare_file_name_still_verifies_and_is_never_erased_twice(
    tmp_path, monkeypatch
):
    """Review of 9a7987ad, finding 5: a tree outside ``content/`` erased before the A-F7 fix holds
    records and side-file entries keyed by the bare file name. They are read in either form: the
    verifier reports no false break, a resume of that erasure records nothing twice, and the company
    the old code escalated on is finished under its own key."""
    from gtm_core import erasure_ledgers

    root = tmp_path / "gtmdata"
    for company in ("acme", "beta"):
        led = Ledgers(SimpleNamespace(content_root=root), company)
        led.append_history({"event": "enrolled", "email": EMAIL, "subject": f"Intro {company}"})
        led.append_history({"event": "note", "subject": f"later {company}"})
    old_key = erasure_ledgers.ledger_key
    monkeypatch.setattr(erasure_ledgers, "ledger_key", lambda p: p.resolve().name)  # the old key
    from gtm_core.erasure import ErasureEscalation

    with pytest.raises(ErasureEscalation):
        _erase(root, tmp_path)  # acme recorded under "history.jsonl"; beta escalated, as before
    monkeypatch.setattr(erasure_ledgers, "ledger_key", old_key)
    acme = root / "acme" / "history.jsonl"
    assert verify_chain(acme, erasure_log=_log(tmp_path)).ok, "no false break on an old record"
    _erase(root, tmp_path)  # the same erasure id, resumed after the fix
    _erase(root, tmp_path)
    for company in ("acme", "beta"):
        path = root / company / "history.jsonl"
        assert json.loads(_physical_lines(path)[0])["email"] == "[REDACTED]", company
        result = verify_chain(path, erasure_log=_log(tmp_path))
        assert result.ok and len(result.redacted) == 1, (company, result.breaks)
    records = [json.loads(x) for x in _log(tmp_path).read_text(encoding="utf-8").splitlines()]
    assert sorted(r["ledger"] for r in records) == ["beta/history.jsonl", "history.jsonl"]


@SEPARATORS
def test_c1_the_wave_gate_sees_an_optout_whose_snippet_holds_a_separator(tmp_path, sep):
    from gtm_core.wave_gate import identifiable_optouts

    root = tmp_path / "content"
    led = Ledgers(SimpleNamespace(content_root=root), "acme")
    led.append_history({"event": "optout_detected", "email": EMAIL, "snippet": f"stop{sep}please"})
    assert EMAIL in identifiable_optouts("acme", root, own_only=True)


@SEPARATORS
def test_c1_the_lane_router_reads_an_optout_whose_snippet_holds_a_separator(tmp_path, sep):
    import datetime

    from gtm_core.lanes.context import RouterContext, _load_history

    root = tmp_path / "content"
    led = Ledgers(SimpleNamespace(content_root=root), "acme")
    led.append_history({"event": "optout_detected", "email": EMAIL, "snippet": f"stop{sep}please"})
    ctx = RouterContext(profile="acme", as_of=datetime.date(2026, 11, 16))
    _load_history(ctx, root / "acme" / "history.jsonl")
    assert EMAIL in ctx.optouts


def test_apply_ledger_dry_run_succeeds_on_readonly_chained_ledger(tmp_path):
    """dry_run=True opens chained ledger read-only (create=False) so 0o444 succeeds cleanly."""
    import os

    from gtm_core.erasure_ledgers import apply_ledger
    from gtm_core.erasure_subject import Receipt

    root = tmp_path / "content"
    led = Ledgers(SimpleNamespace(content_root=root), "acme")
    led.append_history({"event": "enrolled", "email": EMAIL, "subject": "Intro"})
    led.append_history({"event": "note", "email": OTHER, "subject": "Follow-up"})
    history = root / "acme" / "history.jsonl"
    before = history.read_bytes()
    os.chmod(history, 0o444)
    try:
        receipt = Receipt(erasure_id=EID, workspace_id="local", dry_run=True)
        wrote = apply_ledger(
            history,
            Subject(email=EMAIL),
            EID,
            "local",
            _log(tmp_path),
            set(),
            receipt,
        )
    finally:
        os.chmod(history, 0o644)

    assert wrote is False
    assert receipt.counts["ledger_lines"] == 1
    assert history.read_bytes() == before
    assert not _log(tmp_path).exists()
