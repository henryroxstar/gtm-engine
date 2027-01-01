"""Tests for PRD-094 OF-R4: cockpit delivery ignores would_deny observations."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from cockpit.delivery import DeliveryPipeline
from gtm_core.ledgers import Ledgers


def test_empty_output_diagnostic_ignores_would_deny_row(tmp_path: Path) -> None:
    """OF-T19: a fresh would_deny row does not trigger 'a tool I needed is not allowed here'."""
    content_root = tmp_path / "content"
    (content_root / "tidewater").mkdir(parents=True)
    cfg = SimpleNamespace(content_root=content_root)
    Ledgers(cfg, "tidewater").append_denial(
        {"tool": "Bash", "decision": "would_deny", "outcome": "would_deny", "detail": "x"}
    )
    store = SimpleNamespace(active_profile=lambda _chat_id: "tidewater")
    delivery = DeliveryPipeline(SimpleNamespace(cfg=cfg, store=store))
    assert delivery._empty_output_diagnostic(123) == DeliveryPipeline._EMPTY_OUTPUT_FALLBACK
