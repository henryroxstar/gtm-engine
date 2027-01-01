"""Pipeline execution and pack-graph scoping for the operator CLI.

Split from agent/__main__.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from gtm_core.packs.loader import PackGraph

from ..config import Config
from .runner import logger

__all__ = [
    "_run_pipeline",
    "_scope_pack_graph",
]


async def _run_pipeline(
    cfg: Config, profile: str, source: str = "news", backfill: bool = False, rerun: bool = False
) -> int:
    """Run the radar → plan pipeline in cron mode.

    1. Reads the **source-specific** cron day from ``content/<profile>/settings.json``:
       ``journey_cron_day`` (default ``"friday"``) for the journey source, else
       ``pipeline_cron_day`` (default ``"monday"``) for news. The two sources run on
       different weekly cadences (their systemd timers fire on different days), so a single
       shared key would make one of them silently skip every week.
    2. Exits 0 ("not today") if today's weekday doesn't match — unless ``backfill`` is set,
       which is an explicit operator override that always runs.
    3. Runs each stage via the executor (which acquires the per-profile lock) and stops at
       ``AWAITING_APPROVAL`` (Gate 1) — the operator handles the gate via Telegram.
    """
    from ..pipeline import AWAITING_APPROVAL as GATE
    from ..pipeline import FAILED, PipelineRunner, terminal_status
    from ..pipeline_executor import make_executor
    from ..run_ids import COMPLETE, RESUME, daily_run_id
    from ..run_ids import GATE as GATE_STATE

    # The two sources have independent weekly cadences (see systemd/gtm-*.timer), so each
    # reads its own cron-day key. A single shared key would make the off-day source skip
    # forever (e.g. journey timer fires Friday but a Monday default would always "not today").
    cron_day_key, default_day = (
        ("journey_cron_day", "friday") if source == "journey" else ("pipeline_cron_day", "monday")
    )
    settings_path = cfg.content_root / profile / "settings.json"
    cron_day = default_day
    if settings_path.exists():
        try:
            with settings_path.open() as f:
                settings = json.load(f)
            cron_day = settings.get(cron_day_key, default_day).lower()
        except Exception:  # noqa: BLE001
            pass  # nosec B110 — corrupt settings → keep default; never blocks the cron gate

    today = datetime.now().strftime("%A").lower()
    if today != cron_day and not backfill:
        print(
            f"[pipeline] not today (source={source}, today={today}, cron_day={cron_day}) — skipping",
            flush=True,
        )
        return 0

    # F5: a deterministic id per profile/source/UTC day, so a crashed run RESUMES when it is re-run.
    run_id, state = daily_run_id(
        cfg.content_root / profile / "runs",
        source,
        datetime.now(UTC),
        backfill=backfill,
        rerun=rerun,
    )
    if state == COMPLETE:
        print(f"[pipeline] run_id={run_id} already ran today — nothing to do", flush=True)
        return 0
    if state == GATE_STATE:
        print(f"[pipeline] run_id={run_id} awaiting gate — not running again", flush=True)
        return 0
    verb = "resuming" if state == RESUME else "starting"
    print(f"[pipeline] {verb} run_id={run_id} profile={profile}", flush=True)

    runner = PipelineRunner(cfg, profile)
    executor = make_executor(cfg, profile, source=source)
    trigger = "backfill" if (source == "journey" and backfill) else "cron"

    manifest = await runner.run(run_id, trigger=trigger, executor=executor)
    # runner.run returns the *manifest*; reduce it to a terminal status. Comparing the dict to a
    # status string directly never matches — it silently skipped the Gate 1 push and let a FAILED
    # run exit 0 (systemd saw success). See agent.pipeline.terminal_status.
    status = terminal_status(manifest)

    if status == GATE:
        print(f"[pipeline] run_id={run_id} paused at Gate 1 (plan awaiting approval)", flush=True)
        try:
            from agent.gate_notify import push_gate1

            await push_gate1(cfg, cfg.profiles_root, profile, run_id)
        except Exception:  # noqa: BLE001
            logger.warning("Gate 1 Telegram push failed", exc_info=True)
        return 0

    if status == FAILED:
        print(f"[pipeline] run_id={run_id} FAILED — check logs", file=sys.stderr)
        return 1

    print(f"[pipeline] run_id={run_id} complete: {status}", flush=True)
    return 0


def _scope_pack_graph(
    cfg: Config,
    profile: str,
    pack: str,
    pack_graph: PackGraph,
    product: str | None,
    *,
    tag: str,
    enforce: bool = True,
) -> tuple[PackGraph, None, str | None] | tuple[None, int, None]:
    """``(pack_graph, None, product_slug)``, or ``(None, exit_code, None)`` when the product is refused.

    A pack whose ``inputs.toml`` declares ``[scope]`` is for ONE product. It is resolved exactly as
    backend admission resolves it (``gtm_core.product_choice.resolve_product``) against THIS
    checkout's profiles root (the operator's own tree), and refused before any node runs: a company
    with several products and no ``--product`` never defaults. The sentence the backend puts in
    every stage prompt (``run_prompt_line``) is appended to every node prompt here too, so the
    skill passes the same ``--product``. A pack without ``[scope]`` ignores ``product``. With
    ``enforce=False`` (a gate rejection, which runs no node) nothing is resolved. The third item is
    the resolved product's slug (None when none was named or the pack takes none): the executor is
    built with it, because a stage-only pack pins its staging to the run's own product.
    """
    if not enforce:
        return pack_graph, None, None
    import dataclasses

    from gtm_core import product_choice
    from gtm_core.packs.loader import PackValidationError, load_pack_inputs
    from gtm_core.run_scope import ScopeError

    try:
        scope = load_pack_inputs(cfg.repo_root / "packs" / pack / "inputs.toml").scope
    except PackValidationError as exc:
        print(f"[{tag}] inputs.toml for {pack!r} failed validation: {exc}", file=sys.stderr)
        return None, 1, None
    if scope is None:
        return pack_graph, None, None
    try:
        choice = product_choice.resolve_product(
            profile, product, requires=scope.requires, profiles_root=cfg.profiles_root
        )
    except product_choice.ProductRefusal as exc:
        print(f"[{tag}] refused ({exc.code}): {exc.message} {exc.next_step}", file=sys.stderr)
        for option in exc.options:
            default = " (default)" if option.is_default else ""
            print(f"  --product {option.slug}   {option.name}{default}", file=sys.stderr)
        return None, 1, None
    except ValueError as exc:  # ScopeError (PROFILE.md unreadable) or an unsafe profile name
        code = exc.code if isinstance(exc, ScopeError) else "invalid-profile"
        print(f"[{tag}] refused ({code}): {exc}", file=sys.stderr)
        return None, 1, None
    line = product_choice.run_prompt_line(choice)
    if not line:
        return pack_graph, None, choice.slug
    suffix = "\n\n" + line
    return (
        dataclasses.replace(
            pack_graph,
            nodes=tuple(
                dataclasses.replace(n, prompt=n.prompt + suffix) if n.prompt else n
                for n in pack_graph.nodes
            ),
        ),
        None,
        choice.slug,
    )
