"""PRD-117 CH-R4..R6: the node id binding and the manifest a takeover rebuilds."""

from __future__ import annotations

import asyncio

import pytest

try:
    from backend.services.runs.pack_executor.reclaim import overlay_completed, with_node_id
except ImportError:  # the open-source carve has no backend
    pytest.skip("backend is not installed", allow_module_level=True)

from gtm_core.runtime_state import current_node_id


def _manifest(**statuses: str) -> dict:
    return {"stages": [{"name": n, "status": s} for n, s in statuses.items()]}


def _status(manifest: dict) -> dict[str, str]:
    return {s["name"]: s["status"] for s in manifest["stages"]}


def test_a_fresh_manifest_takes_the_marked_stages_as_done():
    manifest = _manifest(research="pending", draft="pending", send="pending")
    out = overlay_completed(manifest, [("research", "ok", ["a.md"])])
    assert _status(out) == {"research": "ok", "draft": "pending", "send": "pending"}
    assert out["stages"][0]["outputs"] == ["a.md"]


def test_a_paused_gate_stays_paused():
    out = overlay_completed(_manifest(draft="running"), [("draft", "awaiting_approval", [])])
    assert _status(out) == {"draft": "awaiting_approval"}


def test_a_gate_the_manifest_has_passed_is_not_paused_again():
    out = overlay_completed(_manifest(draft="ok"), [("draft", "awaiting_approval", [])])
    assert _status(out) == {"draft": "ok"}


def test_a_failed_stage_with_a_marker_is_not_run_again():
    manifest = _manifest(research="failed")
    manifest["stages"][0]["error"] = "canceled"
    out = overlay_completed(manifest, [("research", "ok", [])])
    assert out["stages"][0] == {"name": "research", "status": "ok"}


def test_a_marker_for_a_node_the_manifest_does_not_have_is_ignored():
    out = overlay_completed(_manifest(research="pending"), [("gone", "ok", [])])
    assert _status(out) == {"research": "pending"}


def test_each_stage_of_a_fan_out_sees_its_own_node_id():
    seen: dict[str, str | None] = {}

    async def _executor(name: str, manifest: dict) -> None:
        await asyncio.sleep(0)
        seen[name] = await asyncio.to_thread(current_node_id)

    async def _body() -> None:
        run = with_node_id(_executor)
        await asyncio.gather(run("left", {}), run("right", {}))

    asyncio.run(_body())
    assert seen == {"left": "left", "right": "right"}
    assert current_node_id() is None
