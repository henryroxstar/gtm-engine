"""SS-T10 (PRD-107 SS-R3, laptop half): a headless run with no Docker, no Postgres and no network.

**This file did not exist when PRD-107's test plan cited it.** The plan names
``tests/agent/test_cowork_offline_ledgers.py`` as the oracle for SS-R3's local-first promise and for
decision SS-D4 ("``FileRuntimeState`` untouched in ``ENV=development``"), but nothing on disk carried
that name, so the promise was asserted nowhere: a change that quietly routed a laptop run's ledgers
through Postgres would have passed the whole suite. It is created here, and it is reported as created
rather than found.

What "headless cassette run" means in this repo: there is no recorded-HTTP cassette harness, and a
real model turn would need a credential and a socket — both of which are exactly what this test
forbids. The cassette is therefore a recorded list of stage outcomes that a stub executor replays,
which drives the REAL ``agent.pipeline.PipelineRunner`` and the REAL ``gtm_core.ledgers.Ledgers``
end to end: frontier scheduling, manifest persistence, ledger appends and the hash chain, with the
model being the only thing replaced. Everything a Cowork user's laptop does except the inference.

The world is pinned to the laptop posture the PRD names — ``ENV=development``, ``GTM_WORKSPACE_ID``
unset, ``DATABASE_URL`` empty — and the assertions are that the run completes, that its state lands
in ``content/<profile>/*.jsonl`` and ``runs/<id>.json``, that ``gtm_core.ledger_verify`` accepts the
resulting chain, and that no socket was reachable to write it through. The negative control is the
hardened posture: the same call with the single store on and no workspace id refuses with the
teaching error instead of silently writing local files nobody monitors.
"""

from __future__ import annotations

import asyncio
import json
import socket
from pathlib import Path

import pytest

from agent.config import Config
from agent.graph import Graph, Node
from agent.ledgers import Ledgers
from agent.pipeline import PENDING, PipelineRunner, StageOutcome
from gtm_core.ledger_verify import verify_chain
from gtm_core.runtime_state import (
    HOSTED_SINGLE_STORE_ENV,
    HostedSingleStoreMisconfigured,
    resolve_runtime_state,
)

PROFILE = "example"
#: The cassette: recorded stage outcomes, replayed in graph order. A model turn is the only thing
#: this run does not do, and it is the only thing that would need a network or a credential.
CASSETTE: tuple[tuple[str, str], ...] = (
    ("radar", "two fictional hooks recorded"),
    ("plan", "a fictional plan for a fictional company"),
    ("studio", "a fictional draft"),
)
GRAPH = Graph(
    nodes=(
        Node(id="radar"),
        Node(id="plan", depends_on=("radar",)),
        Node(id="studio", depends_on=("plan",)),
    )
)


@pytest.fixture
def laptop_env(tmp_path: Path, monkeypatch):
    """The Cowork posture: development, no workspace, no DSN — and no way to open a socket."""
    monkeypatch.setenv("ENV", "development")
    monkeypatch.delenv("GTM_WORKSPACE_ID", raising=False)
    monkeypatch.delenv(HOSTED_SINGLE_STORE_ENV, raising=False)
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("GTM_CONTENT_ROOT", str(tmp_path / "content"))

    # No outbound connection is possible: every TCP client resolves a hostname first, and this
    # refuses. ``socket.socket`` itself is NOT patched — asyncio's own self-pipe needs it.
    def _no_dns(*args, **kwargs):
        raise AssertionError("a laptop run resolved a hostname; the ledgers must be local files")

    monkeypatch.setattr(socket, "getaddrinfo", _no_dns)
    monkeypatch.setattr(socket, "create_connection", _no_dns)
    cfg = Config(
        repo_root=tmp_path,
        plugin_path=tmp_path / "plugin",
        profiles_root=tmp_path / "profiles",
        content_root=tmp_path / "content",
        default_profile=PROFILE,
    )
    return cfg


def _cassette_executor(cfg, calls: list[str]):
    """``StageExecutor`` stand-in: replays :data:`CASSETTE`, records what it was asked for, and
    writes the audit + cost rows a real stage's skill would write — through the same ``Ledgers`` a
    Cowork run uses, so the local files this test asserts on are the run's own, not fixtures."""
    recorded = dict(CASSETTE)
    led = Ledgers(cfg, PROFILE)

    async def _stage(stage_name: str, manifest: dict) -> StageOutcome:
        calls.append(stage_name)
        led.append_history(
            {
                "event": f"{stage_name}_finished",
                "skill": stage_name,
                "run_id": manifest.get("run_id"),
            }
        )
        led.append_cost({"stage": stage_name, "cost_usd": 0.01, "model": "fictional-model"})
        return StageOutcome(status="ok", outputs=(stage_name,), text=recorded[stage_name])

    return _stage


def _read_jsonl(path: Path) -> list[dict]:
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def test_a_headless_cassette_run_completes_on_local_ledgers_alone(laptop_env):
    """SS-T10 positive: the run finishes, every stage is ``ok``, and the state is on disk."""
    cfg = laptop_env
    calls: list[str] = []
    runner = PipelineRunner(cfg, PROFILE, graph=GRAPH)
    manifest = asyncio.run(runner.run("r-cowork-0001", "clock", _cassette_executor(cfg, calls)))

    assert [s["status"] for s in manifest["stages"]] == ["ok", "ok", "ok"], manifest["stages"]
    assert calls == ["radar", "plan", "studio"], calls  # the frontier ran in dependency order

    base = cfg.content_root / PROFILE
    assert (base / "history.jsonl").is_file(), "no local audit ledger was written"
    assert (base / "runs" / "r-cowork-0001.json").is_file(), "no local run manifest was written"
    on_disk = json.loads((base / "runs" / "r-cowork-0001.json").read_text(encoding="utf-8"))
    assert on_disk["run_id"] == "r-cowork-0001"
    assert PENDING not in {s["status"] for s in on_disk["stages"]}


def test_the_local_audit_chain_verifies(laptop_env):
    """``gtm_core.ledger_verify`` accepts what a laptop run wrote — the audit chain is intact without
    a database anywhere near it."""
    cfg = laptop_env
    runner = PipelineRunner(cfg, PROFILE, graph=GRAPH)
    asyncio.run(runner.run("r-cowork-0002", "clock", _cassette_executor(cfg, [])))

    history = cfg.content_root / PROFILE / "history.jsonl"
    result = verify_chain(history)
    assert result.breaks == [], result.breaks
    assert result.total_lines > 0, "the run wrote an empty audit ledger"
    assert result.chained_from == 1, "the first row is not the chain's genesis"


def test_a_tampered_history_line_is_caught(laptop_env):
    """Negative control on the assertion above: ``verify_chain`` passing means something only if
    editing a row it already wrote makes it fail."""
    cfg = laptop_env
    runner = PipelineRunner(cfg, PROFILE, graph=GRAPH)
    asyncio.run(runner.run("r-cowork-0003", "clock", _cassette_executor(cfg, [])))

    history = cfg.content_root / PROFILE / "history.jsonl"
    rows = history.read_text(encoding="utf-8").splitlines()
    assert len(rows) >= 2, "the tamper needs a chained row after the one it edits"
    edited = json.loads(rows[0])
    edited["event"] = "tampered"
    rows[0] = json.dumps(edited)
    history.write_text("\n".join(rows) + "\n", encoding="utf-8")

    assert verify_chain(history).breaks, "editing a chained row did not break the chain"


def test_a_metered_turn_lands_in_the_local_cost_ledger(laptop_env):
    """The cost half of the same promise: a laptop run's spend is a local ``costs.jsonl`` row the
    cap check can read, with no ``cost_records`` table and no relay."""
    cfg = laptop_env
    led = Ledgers(cfg, PROFILE)
    written = led.append_cost({"stage": "studio", "cost_usd": 0.012345, "model": "fictional-model"})

    costs = cfg.content_root / PROFILE / "costs.jsonl"
    assert costs.is_file()
    rows = _read_jsonl(costs)
    assert len(rows) == 1 and rows[0]["ts"] == written["ts"]
    assert led.month_cost_total(written["ts"][:7]) == pytest.approx(0.012345)
    assert verify_chain(costs).breaks == []


def test_the_runtime_state_port_resolves_to_files_with_no_workspace(laptop_env):
    """SS-R3 / UX-13, both halves: the laptop posture gets the file adapter and opens nothing, and
    the hardened posture with the single store on but no workspace id REFUSES with a teaching error
    rather than falling back to local files no monitor reads."""
    cfg = laptop_env
    port = resolve_runtime_state(profile=PROFILE, content_root=cfg.content_root)
    assert type(port).__name__ == "JsonlSqliteRuntimeStateAdapter", type(port).__name__

    hardened = {
        "ENV": "production",
        HOSTED_SINGLE_STORE_ENV: "1",
        "DATABASE_URL": "postgres://unused:unused@127.0.0.1:1/unused",
    }
    with pytest.raises(HostedSingleStoreMisconfigured) as excinfo:
        resolve_runtime_state(profile=PROFILE, content_root=cfg.content_root, environ=hardened)
    assert "GTM_WORKSPACE_ID" in str(excinfo.value.message) or "--workspace-id" in str(
        excinfo.value.message
    )
