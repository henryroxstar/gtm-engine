"""Tests for gtm_core.signal_freshness (re-validating signal_observed freshness on existing rows)."""

from __future__ import annotations

import contextlib
import json
import subprocess
import sys
import textwrap
import time
from datetime import date, timedelta
from pathlib import Path

import pytest

from gtm_core.locks import profile_lock
from gtm_core.signal_freshness import audit_signal_freshness, revalidate_profile_signals


def test_fresh_signal_passes() -> None:
    today = date(2026, 9, 18)
    items = [
        {
            "company": "Acme Robotics",
            "signal_observed": (today - timedelta(days=30)).isoformat(),
            "verdict": "send",
            "why_now": "Launched autonomous forklift fleet",
        }
    ]

    res = audit_signal_freshness(items, as_of=today, max_age_days=210)
    assert len(res.fresh) == 1
    assert len(res.stale) == 0
    assert len(res.missing) == 0
    assert items[0]["verdict"] == "send"


def test_stale_signal_demoted() -> None:
    today = date(2026, 9, 18)
    items = [
        {
            "company": "Legacy Automation",
            "signal_observed": (today - timedelta(days=220)).isoformat(),
            "verdict": "send",
            "why_now": "Series B funding closed",
        }
    ]

    res = audit_signal_freshness(items, as_of=today, max_age_days=210, mutate=True)
    assert len(res.fresh) == 0
    assert len(res.stale) == 1
    assert res.stale[0]["company"] == "Legacy Automation"
    # Verdict must be downgraded to re-angle with staleness reason
    assert items[0]["verdict"] == "re-angle"
    assert "signal_stale_220d" in items[0]["verdict_reason"]


def test_boundary_conditions() -> None:
    today = date(2026, 9, 18)
    items = [
        # Exactly 210 days -> fresh (inclusive boundary)
        {"company": "Day 210 Co", "signal_observed": (today - timedelta(days=210)).isoformat()},
        # 211 days -> stale
        {"company": "Day 211 Co", "signal_observed": (today - timedelta(days=211)).isoformat()},
    ]

    res = audit_signal_freshness(items, as_of=today, max_age_days=210)
    assert len(res.fresh) == 1
    assert res.fresh[0]["company"] == "Day 210 Co"
    assert len(res.stale) == 1
    assert res.stale[0]["company"] == "Day 211 Co"


def test_missing_or_invalid_observed_date() -> None:
    today = date(2026, 9, 18)
    items = [
        {"company": "No Signal Co"},
        {"company": "Bad Date Co", "signal_observed": "not-a-date"},
    ]

    res = audit_signal_freshness(items, as_of=today, max_age_days=210)
    assert len(res.missing) == 2


def test_revalidate_profile_signals_file_mutation(tmp_path: Path) -> None:
    profile = "test-tenant"
    prospects_dir = tmp_path / profile / "prospects"
    prospects_dir.mkdir(parents=True, exist_ok=True)
    latest_file = prospects_dir / "latest.json"

    today = date(2026, 9, 18)
    stale_date = (today - timedelta(days=250)).isoformat()
    fresh_date = (today - timedelta(days=10)).isoformat()

    initial_items = [
        {"company": "Stale Co", "signal_observed": stale_date, "verdict": "send"},
        {"company": "Fresh Co", "signal_observed": fresh_date, "verdict": "send"},
    ]
    latest_file.write_text(json.dumps(initial_items), encoding="utf-8")

    # 1. Dry run: flags stale but does not mutate file
    res_dry = revalidate_profile_signals(
        profile,
        as_of=today,
        dry_run=True,
        content_root=tmp_path,
    )
    assert len(res_dry.stale) == 1
    data_after_dry = json.loads(latest_file.read_text(encoding="utf-8"))
    assert data_after_dry[0]["verdict"] == "send"

    # 2. Live run: mutates file
    res_live = revalidate_profile_signals(
        profile,
        as_of=today,
        dry_run=False,
        content_root=tmp_path,
    )
    assert len(res_live.stale) == 1
    data_after_live = json.loads(latest_file.read_text(encoding="utf-8"))
    assert data_after_live[0]["verdict"] == "re-angle"
    assert "signal_stale" in data_after_live[0]["verdict_reason"]
    assert data_after_live[1]["verdict"] == "send"


def test_revalidate_profile_signals_canonical_dict_format(tmp_path: Path) -> None:
    profile = "test-tenant-dict"
    prospects_dir = tmp_path / profile / "prospects"
    prospects_dir.mkdir(parents=True, exist_ok=True)
    latest_file = prospects_dir / "latest.json"

    today = date(2026, 9, 18)
    stale_date = (today - timedelta(days=300)).isoformat()

    dict_data = {
        "meta": {"version": "1.0"},
        "items": [
            {"company": "Dict Stale Co", "signal_observed": stale_date, "verdict": "send"},
        ],
    }
    latest_file.write_text(json.dumps(dict_data), encoding="utf-8")

    res = revalidate_profile_signals(profile, as_of=today, dry_run=False, content_root=tmp_path)
    assert len(res.stale) == 1

    saved = json.loads(latest_file.read_text(encoding="utf-8"))
    assert "items" in saved
    assert saved["meta"] == {"version": "1.0"}
    assert saved["items"][0]["verdict"] == "re-angle"


def test_revalidate_profile_signals_routes_through_the_real_vocabulary_check(
    tmp_path: Path, monkeypatch
) -> None:
    """T1c: this module's direct writer (its own json.dumps + os.replace, no lock, no
    vocabulary import) must be routed through the same check_vocabulary gate merge/mutate
    use — not a parallel ad-hoc check. Proven by shrinking the allowed verdict set so the
    hardcoded "re-angle" literal itself becomes unrecognised, and confirming the real entry
    point refuses rather than silently writing it anyway."""
    import gtm_core.prospects_item as pi

    monkeypatch.setitem(pi._VOCABULARIES, "verdict", frozenset({"send", "drop"}))

    profile = "test-tenant-vocab"
    prospects_dir = tmp_path / profile / "prospects"
    prospects_dir.mkdir(parents=True, exist_ok=True)
    latest_file = prospects_dir / "latest.json"
    today = date(2026, 9, 18)
    stale_date = (today - timedelta(days=300)).isoformat()
    latest_file.write_text(
        json.dumps(
            {
                "items": [
                    {"company": "Acme Robotics", "signal_observed": stale_date, "verdict": "send"}
                ]
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="not in the allowed set for verdict"):
        revalidate_profile_signals(profile, as_of=today, dry_run=False, content_root=tmp_path)

    # Refused before the write — the file on disk is unchanged.
    unchanged = json.loads(latest_file.read_text(encoding="utf-8"))
    assert unchanged["items"][0]["verdict"] == "send"


_TODAY = date(2026, 9, 18)


def _seed_two_accounts(root: Path, profile: str) -> Path:
    """A stale account the freshness pass rewrites and a second account a status write targets."""
    folder = root / profile / "prospects"
    folder.mkdir(parents=True)
    latest = folder / "latest.json"
    stale = (_TODAY - timedelta(days=300)).isoformat()
    latest.write_text(
        json.dumps(
            {
                "kind": "prospects",
                "profile": profile,
                "items": [
                    {
                        "company": "Acme Robotics",
                        "domain": "acme.example",
                        "signal_observed": stale,
                        "verdict": "send",
                        "status": "new",
                    },
                    {"company": "Widget Works", "domain": "widget.example", "status": "new"},
                ],
            }
        ),
        encoding="utf-8",
    )
    return latest


# A child that runs the freshness pass with a pause between its read and its write, so a second
# writer can land inside that window. ``marker`` appears once the read is done.
_SLOW_MUTATE = textwrap.dedent(
    """
    import sys, time
    from datetime import date
    from pathlib import Path
    import gtm_core.signal_freshness as sf

    root, profile, marker = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
    real_audit = sf.audit_signal_freshness

    def audit_after_read(*a, **kw):
        marker.write_text("read")
        time.sleep(1.5)
        return real_audit(*a, **kw)

    sf.audit_signal_freshness = audit_after_read
    sf.revalidate_profile_signals(profile, as_of=date(2026, 9, 18), content_root=root)
    """
)

_SET_STATUS = textwrap.dedent(
    """
    import sys
    from pathlib import Path
    from gtm_core.prospects_state import set_status

    set_status(sys.argv[2], {"d:widget.example": "do-not-contact"}, content_root=Path(sys.argv[1]))
    """
)

_MUTATE = textwrap.dedent(
    """
    import sys
    from datetime import date
    from pathlib import Path
    from gtm_core.signal_freshness import revalidate_profile_signals

    revalidate_profile_signals(sys.argv[2], as_of=date(2026, 9, 18), content_root=Path(sys.argv[1]))
    """
)


def test_two_writers_do_not_lose_an_update(tmp_path: Path) -> None:
    """S4: an operator's do-not-contact landing between the freshness pass's read and its write
    must survive. Two real processes: the pass is held between its read and its write, and the
    status write starts inside that window."""
    profile = "acme-tenant"
    latest = _seed_two_accounts(tmp_path, profile)
    marker = tmp_path / "read-done"

    argv = [sys.executable, "-c", _SLOW_MUTATE, str(tmp_path), profile, str(marker)]
    mutator = subprocess.Popen(argv)
    try:
        deadline = time.monotonic() + 30
        while not marker.exists():
            assert time.monotonic() < deadline, "the freshness pass never reached its read"
            assert mutator.poll() is None, "the freshness pass exited before reading"
            time.sleep(0.05)
        status = subprocess.run(
            [sys.executable, "-c", _SET_STATUS, str(tmp_path), profile], timeout=60, check=False
        )
        assert mutator.wait(timeout=60) == 0
    finally:
        mutator.kill()
    assert status.returncode == 0

    items = {i["company"]: i for i in json.loads(latest.read_text(encoding="utf-8"))["items"]}
    assert items["Widget Works"]["status"] == "do-not-contact"
    assert items["Acme Robotics"]["verdict"] == "re-angle"


def test_runs_inside_a_profile_lock_holder_without_deadlock(tmp_path: Path) -> None:
    """S4: the graph runner holds ``profile_lock`` for a whole run and the prospect CLIs run as its
    children. A pass that asked for that lock would wait forever; it must finish."""
    profile = "acme-tenant"
    latest = _seed_two_accounts(tmp_path, profile)

    with profile_lock(tmp_path, profile):
        done = subprocess.run(
            [sys.executable, "-c", _MUTATE, str(tmp_path), profile], timeout=20, check=False
        )

    assert done.returncode == 0
    items = json.loads(latest.read_text(encoding="utf-8"))["items"]
    assert items[0]["verdict"] == "re-angle"


def test_mutation_takes_ledger_lock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """S4: the rewrite of latest.json runs inside ``ledger_lock`` for that file, and the write is
    done before the lock is released."""
    import gtm_core.signal_freshness as sf
    from gtm_core.prospects_lock import ledger_lock as real_lock

    profile = "acme-tenant"
    latest = _seed_two_accounts(tmp_path, profile)
    events: list[str] = []

    def spy(ledger: Path, **kw: bool):
        assert ledger == latest
        with real_lock(ledger, **kw):
            events.append("locked")
            yield
            events.append("unlocking")

    monkeypatch.setattr(sf, "ledger_lock", contextlib.contextmanager(spy), raising=False)
    revalidate_profile_signals(profile, as_of=_TODAY, content_root=tmp_path)

    assert events == ["locked", "unlocking"]
    assert json.loads(latest.read_text(encoding="utf-8"))["items"][0]["verdict"] == "re-angle"
