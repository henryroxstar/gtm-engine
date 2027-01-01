"""A node that declares ``outputs`` fails when its OK turn left one missing or empty (client issue #415).

The run that "completed" with zero files: every node returned OK because the brain stopped
talking, not because anything was saved. A pack node's declared ``outputs`` make the files the
contract; these pin that an OK turn is only OK when they exist and are non-empty.
"""

from __future__ import annotations

import asyncio
import os
import time

import pytest

pytest.importorskip("claude_agent_sdk")

from claude_agent_sdk import ResultMessage  # noqa: E402

import agent.pipeline_executor as pe  # noqa: E402
from agent.pipeline import AWAITING_APPROVAL, FAILED, OK  # noqa: E402

_LATEST = "prospects/latest.json"


class _Cfg:
    content_root = None


def _ok_turn(writes=None):
    async def _stream(options, prompt):
        for path, text in (writes or {}).items():  # the brain saving its files during the turn
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        yield ResultMessage(
            subtype="success",
            duration_ms=1,
            duration_api_ms=1,
            is_error=False,
            num_turns=1,
            session_id="s",
        )

    return _stream


def _run(monkeypatch, tmp_path, *, required_outputs, gates=None, writes=None):
    monkeypatch.setattr(pe, "build_agent_options", lambda *a, **k: object())
    monkeypatch.setattr(
        pe,
        "stream_brain_messages",
        _ok_turn({tmp_path / "acme" / rel: text for rel, text in (writes or {}).items()}),
    )
    cfg = _Cfg()
    cfg.content_root = tmp_path
    return asyncio.run(
        pe.execute_stage(
            cfg,
            "acme",
            "prospect",
            {"run_id": "r1"},
            prompts={"prospect": "go"},
            gates=gates,
            required_outputs=required_outputs,
        )
    )


def _write(tmp_path, rel, text):
    p = tmp_path / "acme" / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


def test_an_ok_turn_with_a_missing_declared_output_fails_the_node(monkeypatch, tmp_path):
    out = _run(monkeypatch, tmp_path, required_outputs={"prospect": (_LATEST,)})
    assert out.status == FAILED
    assert out.error_code == "outputs_missing"
    assert _LATEST in out.error


def test_an_ok_turn_whose_outputs_it_wrote_and_are_non_empty_is_ok(monkeypatch, tmp_path):
    out = _run(
        monkeypatch, tmp_path, required_outputs={"prospect": (_LATEST,)}, writes={_LATEST: "{}"}
    )
    assert out.status == OK


def test_a_copy_left_by_an_earlier_run_does_not_satisfy_the_contract(monkeypatch, tmp_path):
    _write(tmp_path, _LATEST, "{}")
    old = time.time() - 3600
    os.utime(tmp_path / "acme" / _LATEST, (old, old))
    out = _run(monkeypatch, tmp_path, required_outputs={"prospect": (_LATEST,)})
    assert out.status == FAILED
    assert out.error_code == "outputs_missing"


def test_an_empty_file_counts_as_missing(monkeypatch, tmp_path):
    out = _run(
        monkeypatch, tmp_path, required_outputs={"prospect": (_LATEST,)}, writes={_LATEST: ""}
    )
    assert out.status == FAILED
    assert out.error_code == "outputs_missing"


def test_a_node_that_declares_nothing_is_unchanged(monkeypatch, tmp_path):
    assert _run(monkeypatch, tmp_path, required_outputs=None).status == OK
    assert _run(monkeypatch, tmp_path, required_outputs={"other": (_LATEST,)}).status == OK


def test_a_gate_node_that_saved_nothing_fails_rather_than_pausing(monkeypatch, tmp_path):
    """A paused gate with no draft behind it is a dead end the operator cannot approve."""
    out = _run(
        monkeypatch,
        tmp_path,
        required_outputs={"prospect": (_LATEST,)},
        gates={"prospect": True},
    )
    assert out.status == FAILED
    gated = _run(
        monkeypatch,
        tmp_path,
        required_outputs={"prospect": (_LATEST,)},
        gates={"prospect": True},
        writes={_LATEST: "{}"},
    )
    assert gated.status == AWAITING_APPROVAL


def test_a_pack_node_that_declares_outputs_reaches_the_executor_with_them(monkeypatch, tmp_path):
    """packs.make_executor_from_pack must hand each node's declared outputs to execute_stage, and tell a node
    that declares outputs its run id (the summary file is keyed by it). Dropping either left every suite green."""
    import agent.packs as packs
    from gtm_core.packs.loader import PackGraph, PackNode

    seen: dict = {}

    async def _capture(*args, **kwargs):
        seen.update(kwargs)
        return None

    monkeypatch.setattr(packs, "execute_stage", _capture)
    graph = PackGraph(
        pack="prospecting",
        variant="probe",
        nodes=(
            PackNode(id="a", skill="prospect", prompt="p", outputs=("prospects/latest.json",)),
            PackNode(id="b", skill="prospect", prompt="p", depends_on=("a",)),
        ),
    )
    cfg = _Cfg()
    cfg.content_root = tmp_path
    executor = packs.make_executor_from_pack(cfg, "acme", graph)
    asyncio.run(executor("a", {"run_id": "r1"}))

    assert seen["required_outputs"] == {"a": ("prospects/latest.json",)}
    assert "a" in seen["run_id_stages"] and "b" not in seen["run_id_stages"]


def test_the_error_carries_what_the_step_said_when_it_stopped_on_purpose(monkeypatch, tmp_path):
    """A step that stops legitimately (preflight, a missing product) writes nothing. The run fails, and the
    client sees the step's own reason after the file list."""
    from claude_agent_sdk import AssistantMessage, TextBlock

    async def _says_stop(options, prompt):
        yield AssistantMessage(
            content=[TextBlock(text="Preflight\nexit 2: connect RocketReach\nbefore any spend.")],
            model="m",
        )
        yield ResultMessage(
            subtype="success",
            duration_ms=1,
            duration_api_ms=1,
            is_error=False,
            num_turns=1,
            session_id="s",
        )

    monkeypatch.setattr(pe, "build_agent_options", lambda *a, **k: object())
    monkeypatch.setattr(pe, "stream_brain_messages", _says_stop)
    cfg = _Cfg()
    cfg.content_root = tmp_path
    out = asyncio.run(
        pe.execute_stage(
            cfg,
            "acme",
            "prospect",
            {"run_id": "r1"},
            prompts={"prospect": "go"},
            required_outputs={"prospect": (_LATEST,)},
        )
    )
    assert out.error_code == "outputs_missing"
    assert out.error.startswith(f"node finished without writing: {_LATEST} | it said: ")
    assert "exit 2: connect RocketReach before any spend." in out.error
    assert "\n" not in out.error
