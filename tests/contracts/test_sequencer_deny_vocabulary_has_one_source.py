"""U11a — the sequencer deny vocabulary lives in `gtm_core.sequencer_vocab` and every host reads it.

Three hosts enforce "the brain never activates, enrolls into, un-suppresses or replies through a
sequencer": `agent/permissions.py` (headless, Claude Agent SDK), the generated Claude hook files
(`send-leaves.txt` / `send-prefixes.txt`) and the IDE guard (`.agents/hooks/security-guard.py`). A
list typed in one of them and not another is how a categorised connector admitted `remove_dnc_items`.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from agent import permissions
from gtm_core import sequencer_vocab as vocab

REPO = Path(__file__).resolve().parents[2]
HOOKS = REPO / "oss" / "overlays" / ".claude" / "hooks"

pytestmark = pytest.mark.skipif(not HOOKS.is_dir(), reason="OSS overlay not present in this tree")


def _load_generator():
    spec = importlib.util.spec_from_file_location(
        "generate_send_leaves", REPO / "scripts" / "generate_send_leaves.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["generate_send_leaves"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_committed_hook_files_equal_a_fresh_regeneration():
    gen = _load_generator()
    assert (HOOKS / "send-leaves.txt").read_text().splitlines() == gen.leaf_lines()
    assert (HOOKS / "send-prefixes.txt").read_text().splitlines() == gen.prefix_lines()


def test_every_vocabulary_prefix_reaches_the_generated_prefix_file():
    lines = (HOOKS / "send-prefixes.txt").read_text().splitlines()
    for prefix in (
        vocab.SEND_STATE_PREFIXES
        + vocab.DNC_REMOVE_PREFIXES
        + vocab.REPLY_SEND_PREFIXES
        + vocab.PASSTHROUGH_PREFIXES
    ):
        assert f"deny {prefix}" in lines, prefix
    for prefix in vocab.ENROLL_PREFIXES:
        assert f"ask {prefix}" in lines, prefix


def test_permissions_prefix_tuples_are_the_vocabulary_not_a_copy():
    assert permissions._SEND_STATE_PREFIXES is vocab.SEND_STATE_PREFIXES
    assert permissions._ENROLL_PREFIXES is vocab.ENROLL_PREFIXES


def test_the_ide_guard_catches_an_unreadable_payload_naming_a_sequencer():
    text = (REPO / ".agents" / "hooks" / "security-guard.py").read_text()
    assert '"sequencer"' in text and '"saleshandy"' in text


def test_the_vocabulary_is_hardcoded_not_derived():
    """A pinned literal, so deleting a prefix from the vocabulary fails here, not silently."""
    assert set(vocab.DNC_REMOVE_PREFIXES) >= {"delete_dnc", "remove_dnc", "resubscribe"}
    assert "call_api" in vocab.PASSTHROUGH_PREFIXES
    assert set(vocab.SEND_STATE_PREFIXES) >= {
        "activate_",
        "resume_",
        "update_sequence_status",
        "update_campaign_status",
        "start_campaign",
        "launch_campaign",
    }
    assert set(vocab.ENROLL_PREFIXES) >= {
        "add_leads_",
        "import_prospects_",
        "add_lead_",
        "create_lead",
    }
    assert vocab.PROVIDERS == ("saleshandy", "instantly", "smartlead", "lemlist")
