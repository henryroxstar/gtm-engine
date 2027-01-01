"""``python -m agent.onboard_cli delete-company``: the operator's adapter over the one writer
(PRD-075 A1-R9, A1-R21; test plan T42c, T45, T48).

The CLI wraps ``gtm_core.profile_delete`` in the operator-box steps. On the laptop it removes the
company's profile folder and its content; on the VPS (``--box vps``) only the content, because
``profiles/`` there is a git checkout and the next ``git pull`` removes the rest. It never runs
``systemctl``: it names the timers an operator must remove. Fictional companies throughout.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent import onboard_cli
from gtm_core import suppression as sup
from gtm_core.dispatch_intents import FileIntentStore
from gtm_core.ledgers import Ledgers
from gtm_core.locks import profile_lock
from gtm_core.prospect_paths import suppression_ledger

REPO_ROOT = Path(__file__).resolve().parents[2]
PERSON = "person@example.test"


def _write(path: Path, text: str = "x") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def box(tmp_path, monkeypatch):
    profiles, content = tmp_path / "profiles", tmp_path / "content"
    for name, display in (("acme", "Acme Corp"), ("beta", "Beta Co")):
        _write(profiles / name / "PROFILE.md", f"company: {display}\n")
        _write(profiles / name / "knowledge" / "company.md")
        _write(content / name / "history.jsonl", "")
        _write(content / name / "prospects" / "latest.json", "[]")
        _write(content / name / ".lock", "")
    _write(profiles / ".staging" / "acme" / "PROFILE.md")
    monkeypatch.setenv("GTM_PROFILES_ROOT", str(profiles))
    monkeypatch.setenv("GTM_CONTENT_ROOT", str(content))
    return SimpleNamespace(profiles=profiles, content=content, tmp=tmp_path)


def _digest(*roots: Path) -> str:
    h = hashlib.sha256()
    for root in roots:
        for p in sorted(root.rglob("*")):
            h.update(str(p.relative_to(root)).encode())
            if p.is_file():
                h.update(p.read_bytes())
    return h.hexdigest()


def _tree(box) -> str:
    return _digest(box.profiles, box.content)


def _run(capsys, *argv: str) -> tuple[int, dict]:
    code = 0
    try:
        onboard_cli.main(["delete-company", *argv])
    except SystemExit as exc:
        code = int(exc.code or 0)
    out = capsys.readouterr().out.strip().splitlines()
    return code, json.loads(out[-1])


def _optouts(content: Path, profile="acme", *rows: tuple[str, str]) -> None:
    sup.record(
        suppression_ledger(profile, content),
        [sup.Suppression(email=e, reason=r, date="2026-01-02") for e, r in rows],
    )


# ── dry run, confirmation ─────────────────────────────────────────────────────────────────────


def test_dry_run_reports_and_changes_nothing(box, capsys):
    before = _tree(box)
    code, out = _run(capsys, "--profile", "acme", "--confirm", "Acme Corp", "--dry-run")
    assert code == 0 and out["status"] == "preview"
    assert out["blocks"] == []
    assert out["removes"]["company_files"] == 2 and out["removes"]["prospect_files"] == 1
    assert any("opted out" in k["what"] for k in out["keeps"])
    assert any("machines" in k["what"] for k in out["keeps"])
    assert _tree(box) == before


def test_a_wrong_name_is_refused_and_nothing_is_removed(box, capsys):
    before = _tree(box)
    code, out = _run(capsys, "--profile", "acme", "--confirm", "Beta Co")
    assert code == 2 and out["status"] == "refused" and out["code"] == "company_name_mismatch"
    assert out["expected_company_name"] == "Acme Corp"
    assert _tree(box) == before


def test_the_name_is_trimmed_and_compared_without_case(box, capsys):
    code, out = _run(capsys, "--profile", "acme", "--confirm", "  ACME corp ")
    assert code == 0 and out["status"] == "complete"


def test_a_company_with_no_profile_file_confirms_by_its_slug(box, capsys):
    (box.profiles / "acme" / "PROFILE.md").unlink()
    code, out = _run(capsys, "--profile", "acme", "--confirm", "Acme Corp")
    assert code == 2 and out["expected_company_name"] == "acme"
    code, out = _run(capsys, "--profile", "acme", "--confirm", "acme")
    assert code == 0 and out["status"] == "complete"


@pytest.mark.parametrize("name", ["_system", "_workspace", "_template", "../beta", ".staging"])
def test_a_reserved_or_traversal_name_is_refused(box, capsys, name):
    before = _tree(box)
    code, out = _run(capsys, "--profile", name, "--confirm", name)
    assert code == 2 and out["status"] == "refused"
    assert _tree(box) == before


# ── the delete ────────────────────────────────────────────────────────────────────────────────


def test_laptop_removes_profile_and_content_and_leaves_the_neighbour(box, capsys):
    beta = (_digest(box.profiles / "beta"), _digest(box.content / "beta"))
    code, out = _run(capsys, "--profile", "acme", "--confirm", "Acme Corp")
    assert code == 0 and out["status"] == "complete"
    assert out["removed"]["company_files"] == 2 and out["removed"]["staged_files"] == 1
    assert not (box.profiles / "acme").exists()
    assert not (box.profiles / ".staging" / "acme").exists()
    assert not (box.content / "acme").exists(), "the lock and the folder go last"
    assert (_digest(box.profiles / "beta"), _digest(box.content / "beta")) == beta
    assert any("machines" in k["what"] for k in out["kept"])
    assert out["next_steps"], "the operator is told what is still theirs to do"
    assert any("Commit" in s and "--box vps" in s for s in out["next_steps"])


def test_vps_removes_only_content_and_says_git_pull_does_the_rest(box, capsys):
    profiles_before = _digest(box.profiles)
    code, out = _run(capsys, "--profile", "acme", "--confirm", "Acme Corp", "--box", "vps")
    assert code == 0 and out["status"] == "complete"
    assert _digest(box.profiles) == profiles_before
    assert not (box.content / "acme").exists()
    assert out["removed"]["company_files"] == 0
    assert any("git pull" in s for s in out["next_steps"])


def test_the_default_box_is_the_laptop(box, capsys):
    _run(capsys, "--profile", "acme", "--confirm", "Acme Corp")
    assert not (box.profiles / "acme").exists()


def test_a_bad_box_is_refused_by_the_parser(box):
    with pytest.raises(SystemExit) as exc:
        onboard_cli.main(
            ["delete-company", "--profile", "acme", "--confirm", "x", "--box", "cloud"]
        )
    assert exc.value.code == 2


# ── the opt-outs ──────────────────────────────────────────────────────────────────────────────


def test_opt_outs_need_a_file_to_live_in_because_a_box_has_no_workspace_ledger(box, capsys):
    _optouts(box.content, "acme", (PERSON, "dnc-optout"))
    before = _tree(box)
    code, out = _run(capsys, "--profile", "acme", "--confirm", "Acme Corp")
    assert code == 2 and out["code"] == "suppression_retention_failed"
    assert _tree(box) == before, "nothing is removed when the opt-outs cannot be kept"


def test_opt_outs_are_kept_in_the_named_file_and_verified(box, capsys):
    _optouts(
        box.content, "acme", (PERSON, "dnc-optout"), ("rival@rival.example.test", "competitor")
    )
    keep = box.tmp / "kept" / "acme-optouts.csv"
    code, out = _run(
        capsys, "--profile", "acme", "--confirm", "Acme Corp", "--keep-optouts-in", str(keep)
    )
    assert code == 0 and out["status"] == "complete"
    assert out["optouts_kept_in"] == str(keep) and out["optouts_kept"] == 1
    with keep.open(newline="", encoding="utf-8") as fh:
        assert [r["email"] for r in csv.DictReader(fh)] == [PERSON]
    assert not suppression_ledger("acme", box.content).exists()


def test_a_pending_detection_is_kept_too(box, capsys):
    led = Ledgers(SimpleNamespace(content_root=box.content), "acme")
    led.append_history({"event": "optout_detected", "email": "pending@example.test"})
    keep = box.tmp / "kept.csv"
    code, out = _run(
        capsys, "--profile", "acme", "--confirm", "Acme Corp", "--keep-optouts-in", str(keep)
    )
    assert code == 0 and out["optouts_kept"] == 1
    assert "pending@example.test" in keep.read_text()


# ── the blocks ────────────────────────────────────────────────────────────────────────────────


def test_a_recent_enrolment_blocks_with_the_date(box, capsys):
    stamp = (datetime.now(UTC) - timedelta(days=5)).isoformat()
    (box.content / "acme" / "history.jsonl").write_text(
        json.dumps({"event": "enrolled", "ts": stamp}) + "\n"
    )
    before = _tree(box)
    code, out = _run(capsys, "--profile", "acme", "--confirm", "Acme Corp")
    assert code == 2 and out["code"] == "profile_has_live_sequences"
    assert out["deletable_after"] > out["last_enrolled"]
    assert _tree(box) == before
    code, preview = _run(capsys, "--profile", "acme", "--confirm", "Acme Corp", "--dry-run")
    assert code == 0 and [b["code"] for b in preview["blocks"]] == ["profile_has_live_sequences"]


def test_an_unsettled_send_blocks(box, capsys):
    import asyncio

    store = FileIntentStore(Ledgers(SimpleNamespace(content_root=box.content), "acme"))
    claim = asyncio.run(store.claim("seq1", [PERSON], tool="import"))
    asyncio.run(store.record_outcome(claim.batch_id, "unknown"))
    before = _tree(box)
    code, out = _run(capsys, "--profile", "acme", "--confirm", "Acme Corp")
    assert code == 2 and out["code"] == "profile_has_unresolved_sends"
    assert claim.batch_id in out["batch_ids"]
    assert _tree(box) == before


def test_a_held_company_lock_blocks(box, capsys):
    before = _tree(box)
    with profile_lock(box.content, "acme", blocking=False):
        code, out = _run(capsys, "--profile", "acme", "--confirm", "Acme Corp")
    assert code == 2 and out["code"] == "profile_busy"
    assert _tree(box) == before


# ── timers: named, never run ──────────────────────────────────────────────────────────────────


def test_the_timers_that_run_the_company_are_named_and_not_touched(box, capsys):
    units = box.tmp / "systemd"
    _write(units / "gtm-dnc-sync.service", "ExecStart=python -m agent.dnc_sync --profile acme\n")
    _write(units / "gtm-dnc-sync.timer", "[Timer]\n")
    _write(units / "gtm-pipeline-beta.service", "ExecStart=python -m agent --profile beta\n")
    unit_digest = _digest(units)
    code, out = _run(
        capsys, "--profile", "acme", "--confirm", "Acme Corp", "--systemd-dir", str(units)
    )
    assert code == 0
    assert out["timers_to_remove"] == ["gtm-dnc-sync.service", "gtm-dnc-sync.timer"]
    assert any("systemctl disable --now gtm-dnc-sync.timer" in s for s in out["next_steps"])
    assert _digest(units) == unit_digest


# ── a partial failure is reported and a repeat finishes it ────────────────────────────────────


def test_a_failure_is_reported_incomplete_and_a_repeat_call_finishes(box, capsys, monkeypatch):
    from gtm_core import profile_delete as pd

    real, fault = pd._rmtree, {"on": True}

    def flaky(path):
        if fault["on"] and "prospects" in path.parts:
            raise PermissionError(13, "injected", str(path))
        real(path)

    monkeypatch.setattr(pd, "_rmtree", flaky)
    code, out = _run(capsys, "--profile", "acme", "--confirm", "Acme Corp")
    assert code == 3 and out["status"] == "incomplete" and out["failed"]
    assert (box.content / "acme" / "prospects" / "latest.json").exists()
    fault["on"] = False
    code, out = _run(
        capsys, "--profile", "acme", "--confirm", "acme"
    )  # the name went with the file
    assert code == 0 and out["status"] == "complete"
    assert not (box.content / "acme").exists()


# ── the real entry point ──────────────────────────────────────────────────────────────────────


def test_the_module_runs_as_a_command(box):
    env = {
        **os.environ,
        "GTM_PROFILES_ROOT": str(box.profiles),
        "GTM_CONTENT_ROOT": str(box.content),
    }
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "agent.onboard_cli",
            "delete-company",
            "--profile",
            "acme",
            "--confirm",
            "Acme Corp",
            "--dry-run",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        env=env,
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout.strip().splitlines()[-1])["status"] == "preview"


# ── the spend (§R2) ───────────────────────────────────────────────────────────────────────────


def _month(content: Path) -> float:
    from gtm_core.ledger_reads import sum_month_costs

    return sum(sum_month_costs(p) for p in content.glob("*/costs.jsonl"))


def test_the_spend_of_a_deleted_company_stays_in_the_content_root_total(box, capsys):
    now = datetime.now(UTC).isoformat()
    Ledgers(SimpleNamespace(content_root=box.content), "acme").append_cost(
        {"ts": now, "tool": "tts", "cost_usd": 3.5}
    )
    before = _month(box.content)
    code, out = _run(capsys, "--profile", "acme", "--confirm", "Acme Corp")
    assert code == 0 and out["status"] == "complete"
    assert not (box.content / "acme").exists()
    assert _month(box.content) == pytest.approx(before) == pytest.approx(3.5)
    rows = (box.content / "_system" / "costs.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(rows) == 1 and json.loads(rows[0])["retained_from"] == "acme"


def test_a_spend_that_cannot_be_kept_refuses_and_nothing_is_removed(box, capsys):
    _write(
        box.content / "acme" / "costs.jsonl", '{"ts": "2026-01-01T00:00:00+00:00", "cost_usd": 1}\n'
    )
    (box.tmp / "elsewhere").mkdir()
    (box.content / "_system").symlink_to(box.tmp / "elsewhere", target_is_directory=True)
    before = _tree(box)
    code, out = _run(capsys, "--profile", "acme", "--confirm", "Acme Corp")
    assert code == 2 and out["code"] == "spend_retention_failed"
    assert _tree(box) == before
    assert list((box.tmp / "elsewhere").iterdir()) == []


def test_a_lock_conflict_at_the_end_is_reported_incomplete_and_not_retried(
    box, capsys, monkeypatch
):
    """Another caller re-created `.lock` while the folder was being removed: the CLI reports
    incomplete (exit 3) and calls `finish` once, never retrying under that caller's lock."""
    from gtm_core import profile_delete as pd

    calls = []

    def conflict(*a, **k):
        calls.append(a)
        raise pd.LockConflict("content/acme/.lock was re-created by another caller")

    monkeypatch.setattr(pd, "finish", conflict)
    code, out = _run(capsys, "--profile", "acme", "--confirm", "Acme Corp")
    assert code == 3 and out["status"] == "incomplete"
    assert len(calls) == 1
    assert (box.content / "acme" / ".lock").exists()
    assert (box.content / "beta" / "history.jsonl").exists()
