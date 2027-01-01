"""A stage that ends waiting for an answer FAILS as ``needs_input`` (client issue #337 rerun).

A pack run has nobody to ask. The ``prospect`` step stopped to ask whether it could run on free
web search, ended its turn cleanly, and was recorded ``completed`` — so ``dossier``, ``outreach``
and ``quality`` ran on an empty list and spent $7.91 before the enrollment gate found no draft.
The skill's own unattended default is to stop and report ``web-floor-offered``; the engine must
treat that, and a refused ``AskUserQuestion``, as a failed step with the reason on it.
"""

from __future__ import annotations

import asyncio

import pytest

pytest.importorskip("claude_agent_sdk")

from claude_agent_sdk import (  # noqa: E402
    AssistantMessage,
    ResultMessage,
    TextBlock,
    ToolUseBlock,
)

import agent.pipeline_executor as pe  # noqa: E402
from agent.pipeline import FAILED, OK  # noqa: E402


class _Cfg:
    content_root = None


def _ok_result() -> ResultMessage:
    return ResultMessage(
        subtype="success",
        duration_ms=1,
        duration_api_ms=1,
        is_error=False,
        num_turns=1,
        session_id="s",
    )


def _assistant(*blocks) -> AssistantMessage:
    return AssistantMessage(content=list(blocks), model="m")


def _run(monkeypatch, tmp_path, *messages):
    async def _stream(options, prompt):
        for m in messages:
            yield m

    monkeypatch.setattr(pe, "build_agent_options", lambda *a, **k: object())
    monkeypatch.setattr(pe, "stream_brain_messages", _stream)
    cfg = _Cfg()
    cfg.content_root = tmp_path
    return asyncio.run(pe.execute_stage(cfg, "example", "prospect", {}, prompts={"prospect": "go"}))


def test_an_ask_user_question_call_fails_the_stage_and_quotes_the_question(monkeypatch, tmp_path):
    ask = ToolUseBlock(
        id="t1",
        name="AskUserQuestion",
        input={"questions": [{"question": "Run it on free web search?"}]},
    )
    outcome = _run(monkeypatch, tmp_path, _assistant(ask), _ok_result())
    assert outcome.status == FAILED
    assert outcome.needs_input is True
    assert "Run it on free web search?" in outcome.error


def test_an_ask_user_question_aborts_the_stream_immediately_before_later_turns(
    monkeypatch, tmp_path
):
    """Issue #337 (run 2f30897a): once a headless stage emits ``AskUserQuestion``, it must abort
    the stream immediately rather than consuming subsequent turns and spending $5.63 before failing."""
    consumed: list[str] = []

    async def _stream(options, prompt):
        consumed.append("turn_1_ask")
        yield _assistant(
            ToolUseBlock(
                id="t1",
                name="AskUserQuestion",
                input={"questions": [{"question": "No contact tool is connected. Run on web?"}]},
            )
        )
        consumed.append("turn_2_runaway_spend")
        yield _assistant(TextBlock(text="No response received — proceeding on web floor."))
        yield _ok_result()

    monkeypatch.setattr(pe, "build_agent_options", lambda *a, **k: object())
    monkeypatch.setattr(pe, "stream_brain_messages", _stream)
    cfg = _Cfg()
    cfg.content_root = tmp_path
    outcome = asyncio.run(
        pe.execute_stage(cfg, "example", "prospect", {}, prompts={"prospect": "go"})
    )
    assert outcome.status == FAILED
    assert outcome.needs_input is True
    assert consumed == ["turn_1_ask"]


def test_the_skills_unattended_stop_marker_fails_the_stage(monkeypatch, tmp_path):
    said = _assistant(TextBlock(text="Stopping: web-floor-offered. Connect a contacts source."))
    outcome = _run(monkeypatch, tmp_path, said, _ok_result())
    assert outcome.status == FAILED
    assert outcome.needs_input is True
    assert "web-floor-offered" in outcome.error


def test_a_normal_stage_is_untouched(monkeypatch, tmp_path):
    said = _assistant(TextBlock(text="Wrote 12 prospects."))
    outcome = _run(monkeypatch, tmp_path, said, _ok_result())
    assert outcome.status == OK
    assert outcome.needs_input is False


def test_execute_stage_disallows_ask_user_question_and_injects_unattended_context(
    monkeypatch, tmp_path
):
    class _Opts:
        def __init__(self) -> None:
            self.disallowed_tools: list[str] = ["ExistingTool"]

    captured: dict[str, object] = {}

    async def _stream(options, prompt, **kw):
        captured["disallowed_tools"] = list(options.disallowed_tools)
        captured["prompt"] = prompt
        captured["require_mcp"] = kw.get("require_mcp")
        yield _assistant(TextBlock(text="Wrote 10 prospects."))
        yield _ok_result()

    monkeypatch.setattr(pe, "build_agent_options", lambda *a, **k: _Opts())
    monkeypatch.setattr(pe, "stream_brain_messages", _stream)
    cfg = _Cfg()
    cfg.content_root = tmp_path
    cfg.rocketreach_api_key = "rr-test"
    outcome = asyncio.run(
        pe.execute_stage(
            cfg,
            "example",
            "prospect",
            {},
            prompts={"prospect": "Run prospect."},
            contact_stages=frozenset({"prospect"}),
        )
    )
    assert outcome.status == OK
    assert captured["disallowed_tools"] == ["ExistingTool", "AskUserQuestion"]
    assert captured["require_mcp"] == ("rocketreach",)
    prompt_text = str(captured["prompt"])
    assert "[RUNTIME CONTEXT — UNATTENDED PACK RUN]" in prompt_text
    assert "Never call AskUserQuestion" in prompt_text
    assert "rocketreach=connected" in prompt_text


def test_unattended_context_injection_is_idempotent():
    class _ListOpts:
        def __init__(self) -> None:
            self.disallowed_tools = ["ExistingTool"]

    opts = _ListOpts()
    prompt = pe._prepare_unattended_stage(opts, "Prompt body.", ("rocketreach",))
    assert opts.disallowed_tools == ["ExistingTool", "AskUserQuestion"]
    assert "[RUNTIME CONTEXT — UNATTENDED PACK RUN]" in prompt
    assert prompt.count("[RUNTIME CONTEXT — UNATTENDED PACK RUN]") == 1

    # Idempotent re-run
    prompt2 = pe._prepare_unattended_stage(opts, prompt, ("rocketreach",))
    assert prompt2 == prompt

    # Test stub without disallowed_tools keeps prompt byte-identical (INV2 backward compatibility)
    stub_prompt = pe._prepare_unattended_stage(object(), "Stub prompt.", ())
    assert stub_prompt == "Stub prompt."
