"""PRD-104 OP-R3 / OP-T4: the host command line refuses a moved profile's weekly writes, and only those.

With a ``MOVED_TO_BACKEND`` marker naming the ``weekly`` source, ``python -m agent`` exits non-zero,
writes nothing and names the marker for the weekly ``--pipeline``, ``--pack``, ``--gate-decision`` and
prompt modes. ``--pipeline --source journey`` is the ONE carve-out and it still runs and still writes
its journey files: the positive control that decides whether the freeze widened past its contract.

The four run functions are replaced by recorders for the per-mode matrix; the carve-out also gets one
end-to-end run through the real pipeline runner (stage executor faked, as in ``test_main_pipeline``).
"""

from __future__ import annotations

import contextlib
import hashlib
import types
from pathlib import Path

import pytest

pytest.importorskip("agent.pipeline", reason="agent.pipeline not built yet")

from agent.main_cli import cli  # noqa: E402
from agent.pipeline import AWAITING_APPROVAL, OK, StageOutcome  # noqa: E402
from gtm_core.freeze_marker import (  # noqa: E402
    JOURNEY,
    MARKER_NAME,
    WEEKLY,
    Anchor,
    FreezeMarker,
    write_marker,
)

PROFILE = "eastvale"
OTHER = "northgate"
REFUSAL_WORDS = "moved to the backend"


def _marker(*sources: str) -> FreezeMarker:
    return FreezeMarker(
        workspace_id="6f1c2e84-3b7a-4d19-9a52-0c8e1f7d4b36",
        frozen_at="2026-11-30T09:00:00Z",
        manifest_sha256="a" * 64,
        sources=sources or (WEEKLY,),
        anchors={"history.jsonl": Anchor(0, "GENESIS"), "costs.jsonl": Anchor(0, "GENESIS")},
    )


def _digest(root: Path) -> dict[str, str]:
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


class Calls(list):
    """The recorded run-function calls; ``cfg`` is the isolated config the CLI was handed."""

    cfg: object


@pytest.fixture
def calls(cfg_isolated, monkeypatch) -> Calls:
    """``cfg_isolated`` with two real profiles, no tenant env, and the four run functions recorded."""
    cfg = cfg_isolated
    for name in (PROFILE, OTHER):
        (cfg.profiles_root / name).mkdir(parents=True)
        (cfg.profiles_root / name / "PROFILE.md").write_text(f"# {name}\n", encoding="utf-8")
        (cfg.content_root / name).mkdir(parents=True)
    monkeypatch.delenv("GTM_WORKSPACE_ID", raising=False)
    monkeypatch.delenv("WORKSPACE_ID", raising=False)
    monkeypatch.setattr(cli, "Config", types.SimpleNamespace(from_env=lambda **_: cfg))
    monkeypatch.setattr("agent.protected_state.verify_person_gate_token", lambda *a, **k: True)
    seen = Calls()

    def _recorder(name: str):
        async def _run(*args, **kwargs):
            seen.append((name, args, kwargs))
            return 0

        return _run

    for name in ("_run_pipeline", "_run_pack", "_run_once", "_pack_gate_decision"):
        monkeypatch.setattr(cli, name, _recorder(name))
    seen.cfg = cfg
    return seen


def _freeze(calls, profile: str = PROFILE, *sources: str) -> Path:
    return write_marker(calls.cfg.content_root, profile, _marker(*sources))


PIPELINE = ["--pipeline"]
PIPELINE_WEEKLY = ["--pipeline", "--source", "news"]
PIPELINE_BACKFILL = ["--pipeline", "--backfill"]
PIPELINE_RERUN = ["--pipeline", "--rerun"]
PACK = ["--pack", "prospecting", "--variant", "prospect-outreach"]
PACK_RESUME = [*PACK, "--run-id", "r-20261106-1200-x", "--from-node", "plan"]
GATE = [*PACK, "--run-id", "r-20261106-1200-x", "--gate-decision", "approve"]
PROMPT = ["draft the weekly note"]
JOURNEY_PIPELINE = ["--pipeline", "--source", "journey"]

WEEKLY_MODES = {
    "pipeline": (PIPELINE, "_run_pipeline"),
    "pipeline-news": (PIPELINE_WEEKLY, "_run_pipeline"),
    "pipeline-backfill": (PIPELINE_BACKFILL, "_run_pipeline"),
    "pipeline-rerun": (PIPELINE_RERUN, "_run_pipeline"),
    "pack": (PACK, "_run_pack"),
    "pack-resume": (PACK_RESUME, "_run_pack"),
    "gate-decision": (GATE, "_pack_gate_decision"),
    "prompt": (PROMPT, "_run_once"),
}


def _run(argv: list[str], profile: str = PROFILE) -> int:
    return cli.main(["--profile", profile, *argv])


# -- positive control: no marker, every mode proceeds ------------------------------------------------


@pytest.mark.parametrize("mode", WEEKLY_MODES)
def test_without_the_marker_every_weekly_mode_proceeds(calls, mode) -> None:
    argv, expected = WEEKLY_MODES[mode]
    assert _run(argv) == 0
    assert [c[0] for c in calls] == [expected]


def test_without_the_marker_the_journey_pipeline_proceeds(calls) -> None:
    assert _run(JOURNEY_PIPELINE) == 0
    assert [(c[0], c[2]["source"]) for c in calls] == [("_run_pipeline", "journey")]


# -- the freeze --------------------------------------------------------------------------------------


@pytest.mark.parametrize("mode", WEEKLY_MODES)
def test_a_frozen_profile_refuses_every_weekly_mode_names_the_marker_and_writes_nothing(
    calls, capsys, mode
) -> None:
    argv, _ = WEEKLY_MODES[mode]
    marker = _freeze(calls)
    tree = calls.cfg.content_root.parent
    before = _digest(tree)
    capsys.readouterr()
    assert _run(argv) == 1
    err = capsys.readouterr().err
    assert calls == []  # no run function was reached
    assert str(marker) in err and REFUSAL_WORDS in err
    assert _digest(tree) == before  # nothing under the content or profile roots changed


def test_the_journey_pipeline_is_not_refused_for_a_frozen_profile(calls) -> None:
    """The load-bearing positive control: the one host path that must keep running."""
    _freeze(calls)
    assert _run(JOURNEY_PIPELINE) == 0
    assert [(c[0], c[2]["source"]) for c in calls] == [("_run_pipeline", "journey")]


@pytest.mark.parametrize("extra", [["--backfill"], ["--rerun"], ["--backfill", "--rerun"]])
def test_the_journey_carve_out_covers_its_own_flags(calls, extra) -> None:
    _freeze(calls)
    assert _run([*JOURNEY_PIPELINE, *extra]) == 0
    kwargs = calls[0][2]
    assert calls[0][0] == "_run_pipeline" and kwargs["source"] == "journey"
    assert kwargs["backfill"] is ("--backfill" in extra)
    assert kwargs["rerun"] is ("--rerun" in extra)


@pytest.mark.parametrize(
    "argv",
    [
        [*JOURNEY_PIPELINE, *PACK],  # the pack branch runs first, whatever --source says
        [*JOURNEY_PIPELINE, "--pack", "prospecting"],  # half a pack request is still not a pipeline
        [*JOURNEY_PIPELINE, "--variant", "prospect-outreach"],
        [*JOURNEY_PIPELINE, *GATE],
        ["--source", "journey", *PROMPT],  # --source is only read by --pipeline
        ["--source", "journey", *PACK],
    ],
    ids=["pack", "pack-only", "variant-only", "gate-decision", "prompt", "source-with-pack"],
)
def test_the_carve_out_is_only_the_journey_pipeline(calls, capsys, argv) -> None:
    """``--source journey`` alongside any other mode must not slip that mode past the freeze."""
    _freeze(calls)
    capsys.readouterr()
    assert _run(argv) == 1
    assert calls == []
    assert REFUSAL_WORDS in capsys.readouterr().err


def test_a_marker_that_does_not_name_weekly_freezes_nothing(calls) -> None:
    _freeze(calls, PROFILE, JOURNEY)
    for argv, expected in WEEKLY_MODES.values():
        calls.clear()
        assert _run(argv) == 0
        assert [c[0] for c in calls] == [expected]


def test_another_profiles_marker_does_not_freeze_this_one(calls) -> None:
    _freeze(calls, OTHER)
    assert _run(PIPELINE) == 0
    assert _run(PIPELINE, profile=OTHER) == 1
    assert [c[0] for c in calls] == ["_run_pipeline"]


@pytest.mark.parametrize("body", [b"", b"not json", b'{"schema": 1}'])
def test_an_unreadable_marker_freezes_weekly_but_not_journey(calls, body) -> None:
    (calls.cfg.content_root / PROFILE / MARKER_NAME).write_bytes(body)
    assert _run(PIPELINE) == 1
    assert _run(PROMPT) == 1
    assert calls == []
    assert _run(JOURNEY_PIPELINE) == 0
    assert [c[0] for c in calls] == ["_run_pipeline"]


def test_a_bad_profile_name_is_still_refused_before_the_marker_is_read(calls, capsys) -> None:
    capsys.readouterr()
    assert _run(PIPELINE, profile="../etc") == 1
    assert "unsafe profile" in capsys.readouterr().err
    assert calls == []


def test_a_tenant_workspace_still_refuses_before_anything_else(calls, monkeypatch, capsys) -> None:
    monkeypatch.setenv("GTM_WORKSPACE_ID", "6f1c2e84-3b7a-4d19-9a52-0c8e1f7d4b36")
    capsys.readouterr()
    assert _run(JOURNEY_PIPELINE) == 1
    assert "refused in tenant workspace" in capsys.readouterr().err
    assert calls == []


# -- end to end through the real pipeline runner -----------------------------------------------------


@pytest.fixture
def real_pipeline(cfg_isolated, monkeypatch) -> dict:
    """The real ``_run_pipeline`` and runner, with the stage executor and the per-profile lock faked."""
    cfg = cfg_isolated
    (cfg.profiles_root / PROFILE).mkdir(parents=True)
    (cfg.profiles_root / PROFILE / "PROFILE.md").write_text("# eastvale\n", encoding="utf-8")
    (cfg.content_root / PROFILE).mkdir(parents=True)
    monkeypatch.delenv("GTM_WORKSPACE_ID", raising=False)
    monkeypatch.delenv("WORKSPACE_ID", raising=False)
    monkeypatch.setattr(cli, "Config", types.SimpleNamespace(from_env=lambda **_: cfg))
    ran: list[str] = []

    def _make(cfg_, profile, source="news"):
        async def _executor(stage: str, manifest: dict) -> StageOutcome:
            ran.append(f"{source}:{stage}")
            if stage == "plan":
                return StageOutcome(status=AWAITING_APPROVAL, outputs=(stage,))
            return StageOutcome(status=OK, outputs=(stage,))

        return _executor

    @contextlib.contextmanager
    def _noop_lock(content_root, profile, *, blocking=True):
        yield content_root

    async def _no_push(*args, **kwargs):
        return None

    monkeypatch.setattr("agent.pipeline_executor.make_executor", _make)
    monkeypatch.setattr("agent.pipeline.profile_lock", _noop_lock)
    monkeypatch.setattr("agent.main_cli.runner.profile_lock", _noop_lock)
    monkeypatch.setattr("agent.gate_notify.push_gate1", _no_push)
    return {"cfg": cfg, "ran": ran}


def _manifests(cfg, *, source: str) -> list[Path]:
    return sorted((cfg.content_root / PROFILE / "runs").glob(f"r-*-{source}-backfill.json"))


def test_a_frozen_profile_still_runs_and_writes_its_journey_pipeline(real_pipeline) -> None:
    cfg = real_pipeline["cfg"]
    write_marker(cfg.content_root, PROFILE, _marker())
    assert cli.main(["--profile", PROFILE, "--pipeline", "--source", "journey", "--backfill"]) == 0
    assert real_pipeline["ran"] == ["journey:radar", "journey:plan"]
    assert len(_manifests(cfg, source="journey")) == 1  # its run manifest is on disk


def test_a_frozen_profile_writes_no_weekly_run_and_an_unfrozen_one_does(real_pipeline) -> None:
    cfg = real_pipeline["cfg"]
    tree = cfg.content_root
    assert cli.main(["--profile", PROFILE, "--pipeline", "--backfill"]) == 0  # control: not frozen
    assert real_pipeline["ran"] == ["news:radar", "news:plan"]
    assert len(_manifests(cfg, source="news")) == 1

    for manifest in _manifests(cfg, source="news"):
        manifest.unlink()
    real_pipeline["ran"].clear()
    write_marker(cfg.content_root, PROFILE, _marker())
    before = _digest(tree)
    assert cli.main(["--profile", PROFILE, "--pipeline", "--backfill"]) == 1
    assert real_pipeline["ran"] == []
    assert _manifests(cfg, source="news") == []
    assert _digest(tree) == before


# -- the run-id test the cockpit uses to tell a journey press from a weekly one ----------------------


@pytest.mark.parametrize("backfill", [False, True])
@pytest.mark.parametrize("rerun", [False, True])
def test_every_id_the_journey_pipeline_mints_is_a_journey_id(tmp_path, backfill, rerun) -> None:
    from datetime import UTC, datetime

    from agent.run_ids import daily_run_id, is_journey_run_id

    run_id, _ = daily_run_id(
        tmp_path, "journey", datetime(2026, 11, 6, tzinfo=UTC), backfill=backfill, rerun=rerun
    )
    assert is_journey_run_id(run_id)


@pytest.mark.parametrize(
    "run_id",
    [
        "r-20261106-news",
        "r-20261106-news-backfill",
        "r-20261106-news-2",
        "r-20261106-0700-headless-content-weekly-radar",
        "r-20261106-journeyx",
        "r-20261106-journey-x",
        "r-20261106-journey-backfill-x",
        "x-r-20261106-journey",
        "r-20261106-journey\n",
        "r-2026110-journey",
        "",
    ],
)
def test_nothing_else_is_a_journey_id(run_id) -> None:
    from agent.run_ids import is_journey_run_id

    assert not is_journey_run_id(run_id)
