"""Pack runs, gate-successor dispatch and the pack gate decision.

Split from agent/__main__.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from gtm_core.packs.loader import PackGraph

from ..config import Config
from .pipeline import _scope_pack_graph
from .runner import logger

__all__ = [
    "_run_pack",
    "_dispatch_gate_successors",
    "_pack_gate_decision",
]


def _load_variant_graph(cfg: Config, pack: str, variant: str, *, tag: str):
    """Load and validate one pack variant graph; print to stderr and return None on failure."""
    from gtm_core.packs.loader import PackValidationError

    from ..packs import load_engine_graph

    graph_path = cfg.repo_root / "packs" / pack / "graphs" / f"{variant}.toml"
    if not graph_path.is_file():
        print(f"{tag} no such variant: {graph_path}", file=sys.stderr)
        return None
    try:
        pack_graph, engine_graph = load_engine_graph(graph_path)
    except PackValidationError as exc:
        print(f"{tag} {graph_path.name} failed validation: {exc}", file=sys.stderr)
        return None
    return pack_graph, engine_graph


def _load_active_pack_graph(cfg: Config, profile: str, pack: str, variant: str):
    """Enforce tenant activation, then load the variant graph; None (printed) on any refusal."""
    from gtm_core.packs.loader import PackValidationError
    from gtm_core.packs.tenant import load_pack_activation

    packs_toml = cfg.profiles_root / profile / "packs.toml"
    if not packs_toml.is_file():
        print(
            f"[pack] profile {profile!r} has no packs.toml, so no pack is active for it — "
            f"fail-closed, exactly as backend pack-mode runs behave",
            file=sys.stderr,
        )
        return None
    try:
        activation = load_pack_activation(packs_toml)
    except PackValidationError as exc:
        print(f"[pack] cannot read {packs_toml}: {exc}", file=sys.stderr)
        return None
    if pack not in activation.active:
        active = ", ".join(sorted(activation.active)) or "(none)"
        print(
            f"[pack] pack {pack!r} is not active for profile {profile!r} (active: {active}) — "
            f"add it to profiles/{profile}/packs.toml",
            file=sys.stderr,
        )
        return None
    return _load_variant_graph(cfg, pack, variant, tag="[pack]")


def _load_gated_manifest(cfg: Config, profile: str, run_id: str):
    """Load a run manifest and its paused gate stage; None (printed) when absent or not paused."""
    from ..pipeline import AWAITING_APPROVAL

    manifest_path = cfg.content_root / profile / "runs" / f"{run_id}.json"
    if not manifest_path.is_file():
        print(f"[pack-gate] no manifest at {manifest_path} — nothing to decide", file=sys.stderr)
        return None
    with manifest_path.open() as f:
        manifest = json.load(f)

    gated = next((s for s in manifest["stages"] if s.get("status") == AWAITING_APPROVAL), None)
    if gated is None:
        print(f"[pack-gate] run {run_id!r} is not currently paused at a gate", file=sys.stderr)
        return None
    return manifest, gated


async def _report_gate_terminal(
    cfg: Config, profile: str, run_id: str, pack: str, variant: str, manifest, status
) -> int:
    """Report a resumed pack-gate run's terminal status, re-notifying if it paused again."""
    from ..pipeline import AWAITING_APPROVAL, FAILED

    if status == AWAITING_APPROVAL:
        gated_again = [
            s["name"] for s in manifest["stages"] if s.get("status") == AWAITING_APPROVAL
        ]
        print(
            f"[pack-gate] run {run_id!r} paused again at gate: {', '.join(gated_again)}", flush=True
        )
        try:
            from ..gate_notify import push_pack_gate

            await push_pack_gate(
                cfg, cfg.profiles_root, profile, run_id, gated_again, pack=pack, variant=variant
            )
        except Exception:  # noqa: BLE001
            logger.warning("Pack gate Telegram push failed", exc_info=True)
        return 0
    if status == FAILED:
        print(f"[pack-gate] run {run_id!r} FAILED — check logs", file=sys.stderr)
        return 1
    print(f"[pack-gate] run {run_id!r} complete: {status}", flush=True)
    return 0


async def _run_pack(
    cfg: Config,
    profile: str,
    pack: str,
    variant: str,
    *,
    from_node: str | None = None,
    run_id: str | None = None,
    product: str | None = None,
) -> int:
    """Run a pack graph from the CLI.

    Executes a pack graph locally on the CLI. Three deliberate differences from
    :func:`_run_pipeline`:

    * **No cron-day guard.** That guard is keyed on ``pipeline_cron_day``/``journey_cron_day``,
      which describe the news and journey sources. A pack run is operator-initiated and has
      no weekly cadence to gate on.
    * **The run id carries pack/variant.** ``_run_pipeline``'s id is minute-granular, so two
      runs started in the same minute resume each other's manifest. Including pack/variant
      keeps concurrent runs of different graphs apart.
    * **Tenant activation is enforced.** A pack absent from ``profiles/<p>/packs.toml`` is
      refused here.
    """
    from ..packs import make_executor_from_pack
    from ..pipeline import AWAITING_APPROVAL as GATE
    from ..pipeline import FAILED, PipelineRunner, reset_from_node, terminal_status

    resolved = _load_active_pack_graph(cfg, profile, pack, variant)
    if resolved is None:
        return 1
    pack_graph, engine_graph = resolved

    pack_graph, refused, run_product = _scope_pack_graph(
        cfg, profile, pack, pack_graph, product, tag="pack"
    )
    if refused is not None:
        return refused
    pack_graph = cast("PackGraph", pack_graph)  # a refusal is the only None-graph outcome

    run_id = run_id or f"r-{datetime.now():%Y%m%d-%H%M}-{pack}-{variant}"
    runner = PipelineRunner(cfg, profile, graph=engine_graph)
    executor = make_executor_from_pack(cfg, profile, pack_graph, product=run_product)

    manifest: dict | None = None
    if from_node is not None:
        manifest_path = cfg.content_root / profile / "runs" / f"{run_id}.json"
        if not manifest_path.is_file():
            print(
                f"[pack] --from-node needs an existing run to re-enter, and there is no "
                f"manifest at {manifest_path}. Pass the --run-id of a previous run.",
                file=sys.stderr,
            )
            return 1
        with manifest_path.open() as f:
            loaded_manifest: dict = json.load(f)
        manifest = loaded_manifest
        try:
            reset = reset_from_node(engine_graph, loaded_manifest, from_node)
        except KeyError:
            ids = ", ".join(engine_graph.ids)
            print(f"[pack] no node {from_node!r} in {variant} (nodes: {ids})", file=sys.stderr)
            return 1
        print(f"[pack] re-entering {run_id} at {from_node!r}: resetting {', '.join(reset)}")

    print(f"[pack] starting run_id={run_id} profile={profile} graph={pack}/{variant}", flush=True)
    manifest = await runner.run(run_id, trigger="cli", executor=executor, manifest=manifest)
    status = terminal_status(manifest)

    if status == GATE:
        gated = [s["name"] for s in manifest["stages"] if s.get("status") == GATE]
        print(f"[pack] run_id={run_id} paused at gate: {', '.join(gated)}", flush=True)
        # A11: unlike the news pipeline (_run_pipeline's push_gate1, tied to the
        # cockpit's conversational plan-approval flow), a --pack run is a one-shot
        # subprocess with no session for an operator to approve inside — and Phase A
        # now makes every pack-declared gate=true node pause, not only plan-shaped
        # ones. Without this notification (and --gate-decision to resolve it), an
        # unattended cron run (systemd/gtm-*.timer) would pause silently forever.
        try:
            from agent.gate_notify import push_pack_gate

            await push_pack_gate(
                cfg, cfg.profiles_root, profile, run_id, gated, pack=pack, variant=variant
            )
        except Exception:  # noqa: BLE001
            logger.warning("Pack gate Telegram push failed", exc_info=True)
        return 0
    if status == FAILED:
        print(f"[pack] run_id={run_id} FAILED — check logs", file=sys.stderr)
        return 1
    print(f"[pack] run_id={run_id} complete: {status}", flush=True)
    return 0


async def _dispatch_gate_successors(
    cfg, runner, engine_graph, manifest, gated_node_id, enroll_draft, draft_path
):
    """Dispatch any dispatch-only DIRECT successor of the just-approved node.

    A node declaring ``external_effect`` short-circuits to ``SKIPPED`` the instant the
    runner reaches it, so it can never itself become ``AWAITING_APPROVAL`` — the
    approved node's own content is exactly what such a successor needs, so this is the
    only correct point to dispatch it. Mutates ``manifest`` in place (flips a dispatched
    successor to ``"ok"``, appending a stage entry if it has none yet).

    Returns an error string when the caller should fail/abort, else ``None``.
    """
    from .. import gate_actions
    from ..dnc_dispatch import dispatch_approved_dnc_add
    from ..email_dispatch import dispatch_approved_enrollment

    successors = [n for n in engine_graph.nodes if gated_node_id in n.depends_on]
    for succ in successors:
        if succ.external_effect == "dnc_add":
            # SC9, third effect. Same shape as the enrollment branch above it: the
            # approved draft names addresses, the dispatcher narrows them against the
            # ledger and writes inside `dnc_context()`. The brain never runs this node.
            if enroll_draft is None:
                return f"{succ.id!r} needs an approved DNC draft, found none"
            outcome = await dispatch_approved_dnc_add(cfg, runner.ledgers, draft=enroll_draft)
            print(f"[pack-gate] {succ.id!r}: {outcome.operator_line()}", flush=True)
            if not outcome.ok:
                return f"{succ.id!r} dispatch failed: {outcome.detail or outcome.status}"
            if gate_actions.dnc_draft_settled(outcome):  # D10: kept when the ledger write failed
                gate_actions.discard_dnc_draft(cfg, runner.ledgers.profile, path=draft_path)
        elif succ.external_effect == "email_enroll":
            if enroll_draft is None:
                return f"{succ.id!r} needs an approved enrollment draft, found none"
            outcome = await dispatch_approved_enrollment(cfg, runner.ledgers, draft=enroll_draft)
            print(f"[pack-gate] {succ.id!r}: {outcome.operator_line()}", flush=True)
            for address in outcome.owed:  # this terminal only; never the returned error or a log
                print(f"  {address}", flush=True)
            if not outcome.ok:
                return f"{succ.id!r} dispatch failed: {outcome.detail or outcome.status}"
            gate_actions.clear_enroll_draft(draft_path)
        elif succ.external_effect == "publish":
            # Out of scope for this CLI verb: the VPS's publish gate is resolved via the
            # Telegram cockpit's conversational flow (cockpit/gates.py), not the
            # pack-graph path. Flag rather than silently skip a real publish dispatch.
            return (
                f"{succ.id!r} declares external_effect=publish — dispatch it via the "
                "Telegram cockpit, not this CLI verb"
            )
        if succ.external_effect is not None:
            entry = next((s for s in manifest["stages"] if s.get("name") == succ.id), None)
            if entry is None:
                manifest["stages"].append({"name": succ.id, "status": "ok"})
            else:
                entry["status"] = "ok"
    return None


def _say_edit_not_stored(edited_content: str | None) -> None:
    """For a stop before the edit is kept: approving again without the file would use the old batch."""
    if edited_content is not None:
        print("[pack-gate] your edit was not stored; pass the file again", file=sys.stderr)


async def _pack_gate_decision(
    cfg: Config,
    profile: str,
    pack: str,
    variant: str,
    run_id: str,
    decision: str,
    *,
    edited_content: str | None = None,
    product: str | None = None,
) -> int:
    """Resolve a paused ``--pack`` run's gate from the CLI.

    The VPS/CLI twin of the backend's ``POST /v1/runs/{id}/gate``: there is no HTTP API
    on this path, so this is the only way an operator can approve or reject a pack gate
    that paused via ``_run_pack`` (notified by :func:`agent.gate_notify.push_pack_gate`).

    Loads the manifest ``_run_pack`` already wrote, promotes/discards whichever draft
    kind the paused node produced (a plan draft, this run's enroll draft, or neither — see
    ``agent.gate_actions.gate_draft``), and — critically — dispatches any
    dispatch-only DIRECT successor of the approved node immediately (A10/A11's Gate 2):
    a node declaring ``external_effect`` short-circuits to ``SKIPPED`` the instant the
    runner reaches it (``agent/pipeline_executor.py``), so it can never itself become
    ``AWAITING_APPROVAL`` — the approved node's own content is exactly what that
    successor needs, so this is the only point where dispatch can correctly happen.
    """
    from .. import gate_actions
    from ..packs import make_executor_from_pack
    from ..pipeline import PipelineRunner, terminal_status

    resolved = _load_variant_graph(cfg, pack, variant, tag="[pack-gate]")
    if resolved is None:
        _say_edit_not_stored(edited_content)
        return 1
    pack_graph, engine_graph = resolved

    # An approval resumes the nodes below the gate, so they need the same product line; it is refused
    # before the draft is promoted or anything is dispatched. A rejection runs no node.
    pack_graph, refused, run_product = _scope_pack_graph(
        cfg, profile, pack, pack_graph, product, tag="pack-gate", enforce=decision == "approve"
    )
    if refused is not None:
        _say_edit_not_stored(edited_content)
        return refused
    pack_graph = cast("PackGraph", pack_graph)  # a refusal is the only None-graph outcome

    loaded = _load_gated_manifest(cfg, profile, run_id)
    if loaded is None:
        _say_edit_not_stored(edited_content)
        return 1
    manifest, gated = loaded
    gated_node_id = gated.get("name", "")

    successor_effects = {
        n.external_effect for n in engine_graph.nodes if gated_node_id in n.depends_on
    }
    enroll = "email_enroll" in successor_effects
    dnc = "dnc_add" in successor_effects
    found = gate_actions.gate_draft(cfg, profile, run_id=run_id, enroll=enroll, dnc=dnc)
    draft_path, draft_kind = found if found is not None else (None, None)

    if decision == "reject":
        if draft_kind == "plan":
            gate_actions.discard_plan_draft(cfg, profile, draft_path=draft_path, run_id=run_id)
        elif draft_kind == "enroll":
            # gate_draft returns (Path, kind) together: an enroll/dnc kind always carries a path.
            gate_actions.discard_enroll_draft(cfg, profile, path=cast("Path", draft_path))
        elif draft_kind == "dnc":
            gate_actions.discard_dnc_draft(cfg, profile, path=cast("Path", draft_path))
        print(
            f"[pack-gate] run {run_id!r} node {gated_node_id!r} REJECTED — draft "
            "discarded, run not resumed",
            flush=True,
        )
        return 0

    if draft_kind == "enroll" and edited_content is not None:
        # Kept before the promotion or the enrolment can refuse it: the next approval may carry no
        # edit, and it must not enrol the batch as it was. A successful enrolment removes the file.
        cast("Path", draft_path).write_text(edited_content, encoding="utf-8")
        print("[pack-gate] your edit replaced the stored batch", flush=True)

    enroll_draft, promote_error = gate_actions.promote_gate_draft(
        cfg, profile, draft_kind, edited_content, draft_path=draft_path, run_id=run_id
    )
    if promote_error is not None:
        print(f"[pack-gate] promotion failed: {promote_error}", file=sys.stderr)
        return 1

    runner = PipelineRunner(cfg, profile, graph=engine_graph)

    # Dispatch any dispatch-only DIRECT successor of the just-approved node NOW — see
    # the docstring above for why this is the only correct point to do it. Also flips
    # a dispatched successor to "ok" in `manifest` in place.
    gated["status"] = "ok"
    dispatch_error = await _dispatch_gate_successors(
        cfg, runner, engine_graph, manifest, gated_node_id, enroll_draft, draft_path
    )
    if dispatch_error is not None:
        print(f"[pack-gate] {dispatch_error}", file=sys.stderr)
        return 1
    runner.ledgers.write_run_manifest(manifest)

    executor = make_executor_from_pack(cfg, profile, pack_graph, product=run_product)
    manifest = await runner.run(run_id, trigger="cli", executor=executor, manifest=manifest)
    status = terminal_status(manifest)

    return await _report_gate_terminal(cfg, profile, run_id, pack, variant, manifest, status)
