"""C23 (PRD-080 BL-R16, finding N-08, test row T23): a node has a wall-clock limit, and a cancel
reaches the node in flight.

Why wall-clock: a node is one SDK turn, and a tool call inside it (an MCP server that never
answers) can hang that turn forever. The runner dispatches a frontier batch with
``asyncio.gather`` and waits for every node, so one hung node held its concurrency slot — and
the whole run — until the process was restarted. The limit ends the node's session at the
deadline and the slot is freed exactly as a crash frees it (``FAILED`` entry, ``ended`` set).

Driven with fake executors and ``asyncio.run`` (no SDK, no network), in the style of
tests/agent/test_graph_runner.py.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from agent.graph import Graph, Node
from agent.node_time_limit import (
    DEFAULT_S,
    MAX_S,
    MIN_S,
    resolve_node_time_limit_s,
)
from agent.pipeline import FAILED, OK, PipelineRunner, StageOutcome

PROFILE = "example"


def _by_name(manifest: dict) -> dict[str, dict]:
    return {s["name"]: s for s in manifest["stages"]}


# ── the wall-clock limit ──────────────────────────────────────────────────────────────


def test_a_node_that_never_returns_fails_at_the_limit_and_its_sibling_completes(cfg):
    """T23 first half: ``hang`` and ``quick`` share one frontier batch; ``hang`` awaits forever."""
    graph = Graph(nodes=(Node("hang"), Node("quick"), Node("after", depends_on=("quick",))))
    runner = PipelineRunner(cfg, PROFILE, graph=graph, node_time_limit_s=0.05)
    interrupted: list[str] = []

    async def _executor(stage: str, manifest: dict) -> StageOutcome:
        if stage == "hang":
            try:
                await asyncio.Event().wait()  # a tool call that never answers
            except asyncio.CancelledError:
                interrupted.append(stage)
                raise
        return StageOutcome(status=OK)

    manifest = asyncio.run(asyncio.wait_for(runner.run("r-limit", "cron", _executor), 5))
    nodes = _by_name(manifest)

    assert nodes["hang"]["status"] == FAILED
    assert nodes["hang"]["error"] == "node_time_limit: 0.05s"
    assert nodes["hang"]["ended"]  # closed like a crash, not left ``running``
    assert nodes["quick"]["status"] == OK  # the sibling in the same batch still completed
    assert nodes["after"]["status"] == "pending"  # the run stopped on the failure (surface it)
    assert interrupted == ["hang"]  # the hung session was actually ended, not just abandoned
    persisted = json.loads((cfg.content_root / PROFILE / "runs" / "r-limit.json").read_text())
    assert _by_name(persisted)["hang"]["status"] == FAILED


def test_a_node_within_the_limit_is_untouched(cfg):
    runner = PipelineRunner(cfg, PROFILE, graph=Graph(nodes=(Node("a"),)), node_time_limit_s=5)

    async def _executor(stage: str, manifest: dict) -> StageOutcome:
        await asyncio.sleep(0.01)
        return StageOutcome(status=OK, text="done")

    manifest = asyncio.run(runner.run("r-ok", "cron", _executor))
    assert _by_name(manifest)["a"]["status"] == OK


def test_a_node_whose_cancellation_is_ignored_still_frees_its_slot(cfg, monkeypatch):
    """A transport that swallows the cancel must not defeat the limit: the runner waits a
    bounded grace for the node to stop, then marks it failed and moves on regardless."""
    import agent.pipeline as pipeline

    monkeypatch.setattr(pipeline, "_CANCEL_GRACE_S", 0.05)
    runner = PipelineRunner(
        cfg, PROFILE, graph=Graph(nodes=(Node("stubborn"),)), node_time_limit_s=0.05
    )
    release = asyncio.Event()

    async def _executor(stage: str, manifest: dict) -> StageOutcome:
        while True:
            try:
                await release.wait()
                return StageOutcome(status=OK)
            except asyncio.CancelledError:
                continue  # ignores the cancel

    async def body():
        manifest = await asyncio.wait_for(runner.run("r-stubborn", "cron", _executor), 5)
        release.set()  # let the orphaned task finish so the loop closes cleanly
        await asyncio.sleep(0)
        return manifest

    manifest = asyncio.run(body())
    assert _by_name(manifest)["stubborn"]["status"] == FAILED
    assert _by_name(manifest)["stubborn"]["error"] == "node_time_limit: 0.05s"


def test_the_runner_resolves_the_limit_from_settings_when_not_given(cfg):
    settings = cfg.content_root / PROFILE / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({"node_time_limit_s": 900}))
    assert PipelineRunner(cfg, PROFILE).node_time_limit_s == 900
    assert PipelineRunner(cfg, PROFILE, node_time_limit_s=0.5).node_time_limit_s == 0.5


# ── the setting: one home, clamped, never unlimited ───────────────────────────────────


def test_the_limit_defaults_when_there_is_no_settings_file(cfg):
    assert resolve_node_time_limit_s(cfg, PROFILE) == DEFAULT_S == 1800


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (900, 900),
        (600.0, 600.0),
        (MAX_S, MAX_S),
        (MAX_S * 10, MAX_S),  # clamped, never unlimited
        (1, MIN_S),  # a limit that would fail every node is raised to the floor
        (0, DEFAULT_S),  # 0 is the default, not "no limit"
        (-5, DEFAULT_S),
        (True, DEFAULT_S),  # a bool is not a number of seconds
        ("900", DEFAULT_S),
        (None, DEFAULT_S),
        (float("nan"), DEFAULT_S),  # json accepts NaN; it would pass the clamp unclamped
        (float("inf"), DEFAULT_S),  # non-finite is non-numeric for a limit
    ],
)
def test_the_limit_is_read_from_settings_json_and_clamped(cfg, raw, expected):
    settings = cfg.content_root / PROFILE / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({"node_time_limit_s": raw, "max_subagents": 8}))
    assert resolve_node_time_limit_s(cfg, PROFILE) == expected


def test_a_corrupt_settings_file_is_the_default_not_unlimited(cfg):
    settings = cfg.content_root / PROFILE / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text("{not json")
    assert resolve_node_time_limit_s(cfg, PROFILE) == DEFAULT_S


# ── a cancel reaches the node in flight ───────────────────────────────────────────────


def test_a_cancel_event_interrupts_the_node_in_flight(cfg):
    """T23 second half, runner side: the event the backend's cancel tick sets ends the node
    NOW — not after it would have finished on its own."""
    graph = Graph(nodes=(Node("a"), Node("b", depends_on=("a",))))
    cancel_event = asyncio.Event()
    runner = PipelineRunner(cfg, PROFILE, graph=graph, cancel_event=cancel_event)
    interrupted: list[str] = []

    async def _executor(stage: str, manifest: dict) -> StageOutcome:
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            interrupted.append(stage)
            raise
        return StageOutcome(status=OK)

    async def body():
        task = asyncio.create_task(runner.run("r-cancel", "cron", _executor))
        await asyncio.sleep(0.05)
        assert not task.done()  # the node is in flight
        cancel_event.set()
        return await asyncio.wait_for(task, 5)

    manifest = asyncio.run(body())
    nodes = _by_name(manifest)
    assert nodes["a"]["status"] == FAILED
    assert nodes["a"]["error"] == "canceled"  # the same word decisions.cancel writes to run_nodes
    assert nodes["a"]["ended"]
    assert nodes["b"]["status"] == "pending"  # nothing downstream started
    assert interrupted == ["a"]


def test_an_already_set_cancel_event_stops_the_batch_before_the_node_finishes(cfg):
    cancel_event = asyncio.Event()
    cancel_event.set()
    runner = PipelineRunner(
        cfg, PROFILE, graph=Graph(nodes=(Node("a"),)), cancel_event=cancel_event
    )
    ran: list[str] = []

    async def _executor(stage: str, manifest: dict) -> StageOutcome:
        ran.append(stage)
        await asyncio.sleep(1)
        return StageOutcome(status=OK)

    manifest = asyncio.run(asyncio.wait_for(runner.run("r-preset", "cron", _executor), 5))
    assert _by_name(manifest)["a"]["status"] == FAILED
    assert _by_name(manifest)["a"]["error"] == "canceled"
