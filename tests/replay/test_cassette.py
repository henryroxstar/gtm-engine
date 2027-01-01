"""Unit tests for boundary trace cassettes (PRD-072)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent.cassette import (
    CassetteMismatchError,
    CassetteMissingTurnError,
    CassettePlayer,
    CassetteRecorder,
    CassetteTransport,
    normalize_variables,
)


def test_normalize_variables():
    # ISO-8601 timestamps
    raw = "Started at 2026-11-01T10:30:00Z and finished at 2026-11-01T10:35:12.345678+00:00"
    norm = normalize_variables(raw)
    assert norm == "Started at <TIMESTAMP> and finished at <TIMESTAMP>"

    # UUIDs
    raw_uuid = "Task id 12345678-abcd-1234-abcd-123456789abc created"
    assert normalize_variables(raw_uuid) == "Task id <UUID> created"

    # Run IDs
    raw_run = "Executing run-a1b2c3d4 in environment"
    assert normalize_variables(raw_run) == "Executing <RUN_ID> in environment"


def test_cassette_recorder_and_player_roundtrip(tmp_path: Path):
    cassette_path = tmp_path / "test.cassette.jsonl"
    recorder = CassetteRecorder(cassette_path)

    # Turn 1: Plan
    prompt_1 = "Generate plan for run-12345678 at 2026-11-01T12:00:00Z"
    response_1 = [
        {"type": "text", "text": "Here is the plan for target account."},
        {"type": "tool_call", "name": "mcp__saleshandy__list_campaigns", "input": {}},
    ]
    recorder.record_turn(
        session_id="session-1",
        role="brain_plan",
        turn=1,
        prompt=prompt_1,
        response_messages=response_1,
    )

    # Verify file was written
    assert cassette_path.is_file()
    lines = cassette_path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 2  # request + response
    req = json.loads(lines[0])
    assert req["type"] == "model_request"
    assert req["normalized_prompt"] == "Generate plan for <RUN_ID> at <TIMESTAMP>"

    # Now play back with different timestamp and run_id
    player = CassettePlayer(cassette_path)
    runtime_prompt = "Generate plan for run-87654321 at 2026-12-05T09:15:00Z"
    messages = player.get_response(
        session_id="session-1",
        role="brain_plan",
        turn=1,
        prompt=runtime_prompt,
    )
    assert len(messages) == 2
    assert messages[0]["text"] == "Here is the plan for target account."


def test_cassette_player_drift_raises_mismatch_error(tmp_path: Path):
    cassette_path = tmp_path / "test.cassette.jsonl"
    recorder = CassetteRecorder(cassette_path)
    recorder.record_turn(
        session_id="session-1",
        role="brain_plan",
        turn=1,
        prompt="Execute step A with param=1",
        response_messages=[{"type": "text", "text": "Step A done"}],
    )

    player = CassettePlayer(cassette_path)
    with pytest.raises(CassetteMismatchError) as exc_info:
        player.get_response(
            session_id="session-1",
            role="brain_plan",
            turn=1,
            prompt="Execute step A with param=2",
        )

    err = str(exc_info.value)
    assert "Prompt drift detected" in err
    assert "-Execute step A with param=1" in err
    assert "+Execute step A with param=2" in err
    assert "--record-cassette" in err


def test_cassette_player_missing_turn_raises_error(tmp_path: Path):
    cassette_path = tmp_path / "test.cassette.jsonl"
    recorder = CassetteRecorder(cassette_path)
    recorder.record_turn(
        session_id="session-1",
        role="brain_plan",
        turn=1,
        prompt="Initial prompt",
        response_messages=[{"type": "text", "text": "Turn 1"}],
    )

    player = CassettePlayer(cassette_path)
    with pytest.raises(CassetteMissingTurnError):
        player.get_response(
            session_id="session-1",
            role="brain_plan",
            turn=2,
            prompt="Second prompt",
        )


def test_cassette_transport_replay(tmp_path: Path):
    import asyncio

    async def _run():
        cassette_path = tmp_path / "test.cassette.jsonl"
        recorder = CassetteRecorder(cassette_path)
        recorder.record_turn(
            session_id="root",
            role="brain_plan",
            turn=1,
            prompt="Run audit for acme",
            response_messages=[
                {"type": "text", "text": "Audit complete for acme."},
            ],
        )

        transport = CassetteTransport(cassette_path, session_id="root", role="brain_plan")
        await transport.connect()

        await transport.query("Run audit for acme")
        messages = []
        async for msg in transport.receive_response():
            messages.append(msg)

        assert len(messages) >= 1
        # Check that assistant message text is accessible
        text = "".join(
            b.text
            for m in messages
            if hasattr(m, "content")
            for b in m.content
            if hasattr(b, "text")
        )
        assert "Audit complete for acme." in text

        await transport.disconnect()

    asyncio.run(_run())


def test_agent_session_with_cassette_replay(tmp_path: Path):
    import asyncio

    from agent.session import AgentSession

    async def _run():
        cassette_path = tmp_path / "session_replay.cassette.jsonl"
        recorder = CassetteRecorder(cassette_path)
        recorder.record_turn(
            session_id="root",
            role="brain_plan",
            turn=1,
            prompt="Plan prospecting motion for target",
            response_messages=[
                {"type": "text", "text": "Step 1: Identify key accounts.\nStep 2: Score ICP."},
            ],
        )

        session = AgentSession(
            cfg=None,
            profile="_template",
            cassette_path=cassette_path,
        )
        await session.connect()

        chunks = []
        async for text in session.run("Plan prospecting motion for target"):
            chunks.append(text)

        full_output = "".join(chunks)
        assert "Step 1: Identify key accounts." in full_output
        assert "Step 2: Score ICP." in full_output

    asyncio.run(_run())
