"""Behavioural tests for systemd/notify.sh's failure-alert rate limit.

Runs the real script with a stub ``curl`` on PATH that records each would-be Telegram
send, so these assert what an operator's phone actually receives — not what the source
looks like. The bug being fenced off (2026-09-01): ``gtm-optout-watch`` failed on all
six of its daily runs for as long as its connector key was unwired, and six identical
pings a day is precisely how a person learns to swipe this channel away — taking the
next real outage with it.

The rate limit caps the NOTIFICATION, never the record: journalctl and each job's own
ledger rows still carry every run.
"""

from __future__ import annotations

import os
import secrets
import subprocess
import time
from pathlib import Path

import pytest

NOTIFY = Path(__file__).resolve().parent.parent / "systemd" / "notify.sh"
if not NOTIFY.exists():
    # systemd/ is excluded from the OSS carve by design (VPS deploy surface).
    pytest.skip("systemd/ not present (private deploy surface)", allow_module_level=True)


@pytest.fixture
def notify(tmp_path):
    """Return ``run(job, result, **env)`` plus the list of captured pings."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "curl.log"
    stub = bin_dir / "curl"
    stub.write_text(f'#!/usr/bin/env bash\necho "$@" >> {log}\n', encoding="utf-8")
    stub.chmod(0o755)

    state = tmp_path / "state"

    def run(job: str, result: str, *extra: str, **env: str) -> subprocess.CompletedProcess:
        merged = {
            **os.environ,
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "TELEGRAM_BOT_TOKEN": "test-token",
            "TELEGRAM_ALLOWED_CHAT_ID": "42",
            "GTM_NOTIFY_STATE_DIR": str(state),
            **env,
        }
        return subprocess.run(
            ["bash", str(NOTIFY), job, result, *extra], env=merged, capture_output=True, text=True
        )

    def pings() -> list[str]:
        return log.read_text(encoding="utf-8").splitlines() if log.exists() else []

    return run, pings


def test_first_failure_always_alerts(notify):
    run, pings = notify
    assert run("gtm-optout-watch", "exit-code").returncode == 0
    assert len(pings()) == 1
    assert "still failing" not in pings()[0]


def test_a_repeat_failure_within_the_window_is_not_re_sent(notify):
    """The exact storm from the incident: same job, same result, every four hours."""
    run, pings = notify
    for _ in range(6):
        assert run("gtm-optout-watch", "exit-code").returncode == 0
    assert len(pings()) == 1, f"expected one ping for six identical failures, got {pings()}"


def test_the_window_elapsing_re_alerts_and_says_it_is_still_failing(notify, tmp_path):
    """Suppression must not become amnesia — a still-broken job has to resurface, and
    say so, rather than being quietly dropped forever after the first ping.

    Backdates the stamp instead of sleeping: the elapsed-window branch is what is under
    test, not the wall clock.
    """
    run, pings = notify
    run("gtm-optout-watch", "exit-code")
    assert len(pings()) == 1

    stamp = next((tmp_path / "state").glob("*.last"))
    _, result = stamp.read_text(encoding="utf-8").split()
    stamp.write_text(f"{int(time.time()) - 999_999} {result}\n", encoding="utf-8")

    assert run("gtm-optout-watch", "exit-code").returncode == 0
    assert len(pings()) == 2
    assert "still failing" in pings()[-1]


def test_a_changed_result_alerts_immediately(notify):
    """A job that starts failing a NEW way is new information, cooldown or not."""
    run, pings = notify
    run("gtm-optout-watch", "exit-code")
    run("gtm-optout-watch", "timeout")
    assert len(pings()) == 2


def test_a_clean_run_clears_the_stamp_so_the_next_failure_alerts(notify):
    run, pings = notify
    run("gtm-optout-watch", "exit-code")
    run("gtm-optout-watch", "success")
    run("gtm-optout-watch", "exit-code")
    assert len(pings()) == 2, "a failure after a recovery must never be suppressed"


def test_a_clean_run_never_pings(notify):
    run, pings = notify
    for result in ("success", "0"):
        assert run("gtm-backup", result).returncode == 0
    assert pings() == []


def test_two_jobs_failing_do_not_suppress_each_other(notify):
    run, pings = notify
    run("gtm-optout-watch", "exit-code")
    run("gtm-prospect", "exit-code")
    assert len(pings()) == 2


def test_an_unwritable_state_dir_alerts_rather_than_going_silent(notify):
    """Fail OPEN: if the cooldown can't keep state, the alert still goes out. A rate
    limit that silences alerts when its own storage breaks is worse than no limit."""
    run, pings = notify
    assert run("gtm-optout-watch", "exit-code", GTM_NOTIFY_STATE_DIR="/proc/nope").returncode == 0
    assert len(pings()) == 1


def test_a_corrupt_stamp_alerts_rather_than_suppressing(notify, tmp_path):
    run, pings = notify
    run("gtm-optout-watch", "exit-code")
    stamp = next((tmp_path / "state").glob("*.last"))
    stamp.write_text("garbage", encoding="utf-8")
    assert run("gtm-optout-watch", "exit-code").returncode == 0
    assert len(pings()) == 2


def test_the_ping_still_carries_job_result_and_the_journalctl_hint(notify):
    run, pings = notify
    run("gtm-optout-watch", "exit-code")
    body = pings()[0]
    assert "gtm-optout-watch" in body
    assert "exit-code" in body
    assert "journalctl" in body


# ── PRD-087 BR-T33: a ping says why, and a passing drill says so ─────────────
#
# BR-R13. Every failure used to reach the phone as the same words ("Result: exit-code"). With a
# third argument, a detail file, the ping carries its first line as the reason, sanitised so
# Telegram's Markdown cannot reject it. Without one, the message is byte-identical to before. A
# success is silent unless the unit sets GTM_NOTIFY_SUCCESS=1 and the detail file says something.

#: What the client was handed for a two-argument failure before BR-R13 (captured 2026-11-17).
_TWO_ARGUMENT_PING = (
    "-s -o /dev/null https://api.telegram.org/bottest-token/sendMessage -d chat_id=42 "
    "-d text=⚠️ *GTM VPS — job failed*%0A*Job:* `gtm-optout-watch`%0A*Result:* exit-code"
    "%0ACheck: `journalctl -u gtm-optout-watch -n 50` -d parse_mode=Markdown"
)


def _why(body: str) -> str:
    return body.split("*Why:* `", 1)[1].split("`", 1)[0]


def test_br_t33_ping_carries_the_reason_and_a_passing_drill_says_so(notify, tmp_path):
    run, pings = notify

    # Two arguments: today's message, byte for byte.
    run("gtm-optout-watch", "exit-code")
    assert pings() == [_TWO_ARGUMENT_PING]

    # A failure with a detail file: its first line, inside a code span.
    detail = tmp_path / "last-summary"
    reason = (
        "restore-check stale: newest gtm-db snapshot is 30.0 h old (limit 26 h). "
        "Next: systemctl status gtm-backup-nightly.timer"
    )
    detail.write_text(reason + "\nsecond line\n")
    token = secrets.token_hex(16)
    r = run("gtm-restore-check", "exit-code", str(detail), TELEGRAM_BOT_TOKEN=token)
    assert f"*Why:* `{reason}`" in pings()[-1], pings()[-1]
    assert "second line" not in pings()[-1]
    assert pings()[-1].startswith(f"-s -o /dev/null https://api.telegram.org/bot{token}/")
    assert token not in r.stdout + r.stderr, "the bot token must never be printed"

    # Sanitising: a backtick, `*`, `&` and a carriage return become `?`; 400 characters cut at 300.
    detail.write_text("a`b*c&d\re" + "x" * 400 + "\n")
    run("gtm-backup-freshness", "exit-code", str(detail))
    why = _why(pings()[-1])
    assert why.startswith("a?b?c?d?e") and len(why) == 300, why

    # A missing or empty detail file says so.
    run("gtm-prune-dumps", "exit-code", str(tmp_path / "absent"))
    assert "*Why:* (no detail file)" in pings()[-1]
    empty = tmp_path / "empty"
    empty.write_text("")
    run("gtm-backup-nightly", "exit-code", str(empty))
    assert "*Why:* (no detail file)" in pings()[-1]

    # Success: one ✅ line only with GTM_NOTIFY_SUCCESS=1 and a detail that says something.
    sent = len(pings())
    passed = tmp_path / "passed"
    passed.write_text("restore-check ok: snapshot 3.1 h old, 41 tables, restore 212 s\n")
    run("gtm-restore-check", "success", str(passed), GTM_NOTIFY_SUCCESS="")
    assert len(pings()) == sent, "success without GTM_NOTIFY_SUCCESS=1 stays silent"
    run("gtm-restore-check", "success", str(passed), GTM_NOTIFY_SUCCESS="1")
    assert len(pings()) == sent + 1
    assert "job ok" in pings()[-1] and "restore 212 s" in pings()[-1], pings()[-1]
    run("gtm-restore-check", "success", str(empty), GTM_NOTIFY_SUCCESS="1")
    assert len(pings()) == sent + 1, "an empty detail file sends nothing on success"

    # The stamp is cleared on success as before: the next failure of that job alerts.
    run("gtm-restore-check", "exit-code", str(detail))
    assert len(pings()) == sent + 2


def test_a_new_reason_within_the_window_alerts_and_the_same_one_does_not(notify, tmp_path):
    """Red team M-4: a drill `stale` and then, re-run by hand within 6 h, `cannot-decrypt` are both
    `exit-code`, so the second ping was dropped. The reason is part of the cooldown key now;
    digits are not, so the same failure with a new number stays one ping."""
    run, pings = notify
    detail = tmp_path / "restore-check.last"
    detail.write_text(
        "restore-check stale: newest gtm-db snapshot is 73.2 h old (limit 26 h). "
        "Next: systemctl status gtm-backup-nightly.timer\n"
    )
    run("gtm-restore-check", "exit-code", str(detail))
    assert len(pings()) == 1
    detail.write_text(
        "restore-check stale: newest gtm-db snapshot is 74.1 h old (limit 26 h). "
        "Next: systemctl status gtm-backup-nightly.timer\n"
    )
    run("gtm-restore-check", "exit-code", str(detail))
    assert len(pings()) == 1, "the same reason with a new number is the same failure"
    detail.write_text(
        "restore-check cannot-decrypt: the restored credential did not decrypt with the "
        "separately held vault key. Next: compare key fingerprints\n"
    )
    run("gtm-restore-check", "exit-code", str(detail))
    assert len(pings()) == 2, pings()
    assert "cannot-decrypt" in pings()[-1] and "still failing" not in pings()[-1]
    # And that new reason is now the one in cooldown.
    run("gtm-restore-check", "exit-code", str(detail))
    assert len(pings()) == 2, pings()
