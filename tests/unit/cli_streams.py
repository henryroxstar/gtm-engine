"""Loader for the recorded CLI streams in ``tests/fixtures/cli_streams/`` (see the recorder script)."""

from __future__ import annotations

import json
from pathlib import Path

from claude_agent_sdk._internal.message_parser import parse_message

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "cli_streams"


def load(name: str) -> list:
    """The fixture's messages, parsed by the SDK's own parser."""
    rows = [
        json.loads(ln) for ln in (FIXTURES / f"{name}.jsonl").read_text().splitlines() if ln.strip()
    ]
    assert "_fixture" in rows[0] and rows[0]["_fixture"]["cli_version"], "fixture header missing"
    return [parse_message(r) for r in rows[1:]]
