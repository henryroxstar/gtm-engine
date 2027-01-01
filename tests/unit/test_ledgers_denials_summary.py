"""Both denial stores answer ``ledger_cli denials`` the same way, with source and reason codes."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from gtm_core.ledgers import Ledgers
from gtm_core.runtime_state_sql import summarize_denials

PROFILE = "acme-demo"

#: Records as a writer hands them to ``append_denial``.
RECORDS = [
    {"tool": "Bash", "decision": "deny", "outcome": "denied", "source": "operator-verdict-drift"},
    {
        "tool": "Bash",
        "decision": "deny",
        "outcome": "denied",
        "source": "shell-egress",
        "reason": "secret_path",
    },
    {
        "tool": "Bash",
        "decision": "deny",
        "outcome": "denied",
        "source": "shell-egress",
        "reason": "network_client",
    },
    # A reason that only repeats the outcome is a placeholder, not a code.
    {"tool": "Write", "decision": "deny", "outcome": "denied", "reason": "denied"},
    {
        "tool": "Bash",
        "decision": "would_deny",
        "outcome": "would_deny",
        "source": "shell-egress",
        "reason": "secret_path",
    },
]


class _Cfg:
    def __init__(self, content_root: Path):
        self.content_root = content_root

    def profile_content_root(self, profile: str) -> Path:
        return self.content_root / profile


def _sql_row(record: dict) -> dict:
    """The row ``aappend_denial`` writes: tool and reason are columns, the rest is detail JSON."""
    detail = {k: v for k, v in record.items() if k not in {"tool", "tool_name", "reason", "run_id"}}
    return {
        "tool_name": record["tool"],
        "reason": str(record.get("reason") or record.get("outcome") or "denied"),
        "detail": json.dumps(detail),
        "recorded_at": record.get("ts"),
    }


def _summaries(tmp_path: Path) -> tuple[dict, dict]:
    stamped = [{**r, "ts": datetime.now(UTC).isoformat()} for r in RECORDS]
    ledgers = Ledgers(_Cfg(tmp_path / "content"), PROFILE)
    for record in stamped:
        ledgers.append_denial(dict(record))
    from_file = ledgers.denials_summary(days=7)
    from_sql = summarize_denials(PROFILE, 7, 10, [_sql_row(r) for r in stamped])
    return from_file, from_sql


def test_both_stores_count_source_and_reason_codes(tmp_path: Path) -> None:
    for summary in _summaries(tmp_path):
        assert summary["total"] == 4
        assert summary["by_source"] == {
            "operator-verdict-drift": 1,
            "shell-egress": 2,
            "unknown": 1,
        }
        assert summary["by_reason"] == {"secret_path": 1, "network_client": 1}
        assert summary["would_deny_total"] == 1
        assert summary["would_deny_by_reason"] == {"secret_path": 1}


def test_recent_keeps_source_and_reason_on_both_stores(tmp_path: Path) -> None:
    for summary in _summaries(tmp_path):
        assert [(r["source"], r["reason"]) for r in summary["recent"]] == [
            ("operator-verdict-drift", None),
            ("shell-egress", "secret_path"),
            ("shell-egress", "network_client"),
            (None, None),
        ]


def test_a_single_store_row_whose_reason_is_its_outcome_is_not_counted() -> None:
    row = {
        "tool_name": "Bash",
        "reason": "approved",
        "detail": json.dumps({"decision": "escalate", "outcome": "approved"}),
        "recorded_at": None,
    }
    assert summarize_denials(PROFILE, 7, 10, [row])["by_reason"] == {}


def test_an_empty_ledger_carries_every_key(tmp_path: Path) -> None:
    from_file = Ledgers(_Cfg(tmp_path / "content"), PROFILE).denials_summary()
    assert from_file == summarize_denials(PROFILE, 7, 10, [])
    assert from_file["by_source"] == from_file["by_reason"] == {}
