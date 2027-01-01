"""Deterministic Gate-1 (plan) actions for headless runtimes.

The Telegram cockpit resolves Gate 1 by injecting a directive into its persistent
chat session — the brain itself promotes the pending draft (cockpit/gates.py
``_APPROVE_DIRECTIVE``). A headless pack run has no persistent chat to inject
into, so the backend resolves the gate in code instead. This module implements
the SAME promotion contract the content-plan skill documents (SKILL.md "Approve"
branch) deterministically:

  approve → each draft item becomes a ContentItem with ``status="planned"``;
            write ``plans/<YYYY-WW>-plan.json`` (the machine contract) and a
            generated ``plans/<YYYY-WW>-plan.md`` (human summary); append a
            history entry; remove the ``.pending`` draft.
  reject  → remove the ``.pending`` draft; write nothing final.

Doing this in code (not a brain turn) is deliberate: promotion is mechanical,
so a deterministic implementation costs no tokens, cannot drift from what the
operator approved, and is unit-testable. The cockpit's directive flow is
untouched — both paths land on the identical on-disk contract.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from gtm_core.paths import _safe_segment

from .ledgers import Ledgers


class PlanDraftError(ValueError):
    """Raised when the pending plan draft is missing or not a valid draft shape."""


def _pending_dir(cfg, profile: str) -> Path:
    return cfg.content_root / profile / "plans" / ".pending"


def plan_draft_path(cfg, profile: str, run_id: str, week: str | None = None) -> Path:
    """This run's plan draft: ``.pending/<YYYY-WW>.<run_id>.draft.json`` (N-28)."""
    r = _safe_segment(run_id, "run_id")
    w = _safe_segment(week or datetime.now(UTC).strftime("%G-%V"), "week")
    return _pending_dir(cfg, profile) / f"{w}.{r}.draft.json"


def latest_plan_draft(cfg, profile: str, *, run_id: str | None = None) -> Path | None:
    """Newest ``.pending/*.draft.json`` for the run (or legacy un-scoped draft), or ``None``.

    A run-scoped draft is named ``<YYYY-WW>.<run_id>.draft.json`` (:func:`plan_draft_path`);
    the content-plan skill writes the un-scoped ``<YYYY-WW>.draft.json``. The ISO-week stem
    sorts lexicographically, so the last name is the newest week. With ``run_id``, a draft
    named for this run wins; failing that, only the un-scoped draft is a candidate, and
    another run's run-scoped draft never is. The content-plan skill writes only the un-scoped
    name and nothing outside tests calls :func:`plan_draft_path`, so today every plan gate
    reads the profile's single un-scoped draft for the week; the ``expected_content`` check
    in :func:`promote_plan_draft` is what binds an approval to the bytes shown (PRD-080
    ``BL-R23``).
    """
    pending = _pending_dir(cfg, profile)
    if run_id is not None:
        r = _safe_segment(run_id, "run_id")
        run_drafts = sorted(pending.glob(f"*.{r}.draft.json"))
        if run_drafts:
            return run_drafts[-1]
    drafts = [
        p
        for p in sorted(pending.glob("*.draft.json"))
        if "." not in p.name.removesuffix(".draft.json")
    ]
    return drafts[-1] if drafts else None


def _parse_draft(raw: str, source: str) -> list[dict]:
    """Parse + shape-check draft bytes: a JSON array of item objects."""
    try:
        items = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise PlanDraftError(f"{source}: draft is not valid JSON: {exc}") from exc
    if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
        raise PlanDraftError(f"{source}: draft must be a JSON array of ContentItem objects")
    return items


def _plan_markdown(week: str, items: list[dict]) -> str:
    """Deterministic human summary — the .md companion of the machine contract."""
    lines = [f"# Content plan — {week}", ""]
    for item in items:
        title = item.get("id") or item.get("title") or "(untitled item)"
        platform = item.get("platform", "?")
        slot = item.get("slot", "?")
        lines.append(f"- **{title}** — {platform} / {slot} (status: {item.get('status', '?')})")
    lines.append("")
    return "\n".join(lines)


def promote_plan_draft(
    cfg,
    profile: str,
    *,
    edited_content: str | None = None,
    draft_path: Path | None = None,
    run_id: str | None = None,
    expected_content: str | None = None,
) -> Path:
    """Approve Gate 1: promote this run's pending draft to the final plan.

    With ``edited_content`` (approve-with-edits), the operator's bytes REPLACE the
    draft before promotion — the promoted plan is exactly what was approved, never
    the original draft. With ``expected_content`` (the bytes the gate showed), a stored
    draft rewritten since is refused, not promoted (PRD-080 ``BL-R23``). Returns the
    written ``<YYYY-WW>-plan.json`` path.

    Raises :class:`PlanDraftError` when no draft exists, the stored draft differs from
    ``expected_content``, or the draft (or the edited replacement) is not a valid item
    array — the caller surfaces that as a failed gate, never a silent success.
    """
    draft_path = draft_path or latest_plan_draft(cfg, profile, run_id=run_id)
    if draft_path is None or not draft_path.is_file():
        raise PlanDraftError(f"no pending plan draft found for profile {profile!r}")
    stored = draft_path.read_text(encoding="utf-8")
    if expected_content is not None and stored != expected_content:
        raise PlanDraftError(
            f"{draft_path.name}: stored plan draft differs from what the gate showed"
        )

    raw = edited_content if edited_content is not None else stored
    items = _parse_draft(raw, source=draft_path.name)
    for item in items:
        item["status"] = "planned"

    week = draft_path.name.removesuffix(".draft.json").split(".", 1)[0]
    plans_dir = draft_path.parent.parent  # content/<profile>/plans/
    plan_json = plans_dir / f"{week}-plan.json"
    plan_md = plans_dir / f"{week}-plan.md"

    plan_json.write_text(json.dumps(items, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    plan_md.write_text(_plan_markdown(week, items), encoding="utf-8")

    Ledgers(cfg, profile).append_history(
        {
            "event": "plan_approved",
            "week": week,
            "items": len(items),
            "via": "gate_actions",  # headless code path (vs the cockpit directive)
        }
    )

    draft_path.unlink(missing_ok=True)
    return plan_json


def discard_plan_draft(
    cfg, profile: str, *, draft_path: Path | None = None, run_id: str | None = None
) -> bool:
    """Reject Gate 1: remove the run's pending draft. Returns True if one existed."""
    draft_path = draft_path or latest_plan_draft(cfg, profile, run_id=run_id)
    if draft_path is None or not draft_path.exists():
        return False
    draft_path.unlink(missing_ok=True)
    Ledgers(cfg, profile).append_history({"event": "plan_rejected", "via": "gate_actions"})
    return True


# --------------------------------------------------------------------------- #
# Enroll-draft actions (email-sequence's `sequence` gate — A11)
# --------------------------------------------------------------------------- #
# The `sequence` node drafts a Saleshandy lead-enrollment plan and stops — it never calls
# add_leads_to_sequence/import_prospects_to_sequence itself (those tools are denied to the
# brain outright, agent/permissions.py). Approval promotes the draft; the ACTUAL enrollment
# call is a separate step (agent/email_dispatch.py, dispatched only from the sequence-enroll
# node, never the brain). This mirrors the plan-draft trio above in shape, but the draft is
# a single object (one enrollment request), not a JSON array of ContentItems.


class EnrollDraftError(ValueError):
    """Raised when the pending enroll draft is missing or not a valid draft shape."""


_ENROLL_DRAFT_TOOLS = frozenset({"add_leads_to_sequence", "import_prospects_to_sequence"})


def _enroll_pending_dir(cfg, profile: str) -> Path:
    return cfg.content_root / profile / "prospects" / "sequences" / ".pending"


def enroll_draft_path(cfg, profile: str, run_id: str) -> Path:
    """This run's enroll draft: ``.pending/<run_id>.enroll-draft.json``.

    Named by run, never found by sorting the folder: the profile lock is released while a run
    waits at its gate, so ``.pending`` can also hold another run's draft, or a leftover from a
    run whose gate timed out, was cancelled or failed to enroll (client issue #245). Raises
    ``ValueError`` for a run id that is not a bare name.
    """
    return (
        _enroll_pending_dir(cfg, profile) / f"{_safe_segment(run_id, 'run_id')}.enroll-draft.json"
    )


def _check_steps(draft: dict, source: str) -> None:
    """The copy the operator approves alongside the people (client issue #244): every step of
    the paused sequence, each with all of its variants, as staged in the sequencer."""
    steps = draft.get("steps")
    if not isinstance(steps, list) or not steps:
        raise EnrollDraftError(f"{source}: draft must carry 'steps' — the sequence copy approved")
    for i, step in enumerate(steps):
        variants = step.get("variants") if isinstance(step, dict) else None
        if (
            not isinstance(step, dict)
            or not isinstance(step.get("step_id"), str)
            or not step["step_id"]
            or not isinstance(variants, list)
            or not variants
        ):
            raise EnrollDraftError(
                f"{source}: steps[{i}] needs a 'step_id' and non-empty 'variants'"
            )
        for variant in variants:
            if not (
                isinstance(variant, dict)
                and isinstance(variant.get("subject"), str)
                and isinstance(variant.get("content"), str)
                and variant["content"].strip()
                and isinstance(variant.get("preheader", ""), str)
            ):
                raise EnrollDraftError(
                    f"{source}: steps[{i}] variants need a string 'subject' and non-empty 'content'"
                )
    step_ids = [step["step_id"] for step in steps]
    if len(set(step_ids)) != len(step_ids):
        raise EnrollDraftError(f"{source}: a step appears more than once in 'steps'")
    if draft.get("step_id") and draft["step_id"] not in step_ids:
        raise EnrollDraftError(f"{source}: entry 'step_id' is not one of the approved 'steps'")


def _check_prospects(prospects, source: str) -> None:
    """Rows keyed by Saleshandy field label (``Email``, ``First Name``, a custom ``Why Now``…)
    — exactly the fields the import sends, so the approval names every value a person gets."""
    if not isinstance(prospects, list):
        raise EnrollDraftError(f"{source}: 'prospect_list' must be a list of rows")
    for i, row in enumerate(prospects):
        if not isinstance(row, dict) or not str(row.get("Email", "")).strip():
            raise EnrollDraftError(
                f"{source}: prospect_list[{i}] needs a non-empty 'Email' (keys are field labels)"
            )
        if not all(isinstance(value, str) for value in row.values()):
            raise EnrollDraftError(f"{source}: prospect_list[{i}] values must all be strings")


def parse_enroll_draft(raw: str, source: str) -> dict:
    """Parse + shape-check enroll-draft bytes: a single enrollment-request object."""
    try:
        draft = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise EnrollDraftError(f"{source}: draft is not valid JSON: {exc}") from exc
    if not isinstance(draft, dict):
        raise EnrollDraftError(f"{source}: draft must be a JSON object")
    tool = draft.get("tool")
    if tool not in _ENROLL_DRAFT_TOOLS:
        raise EnrollDraftError(
            f"{source}: draft 'tool' must be one of {sorted(_ENROLL_DRAFT_TOOLS)}, got {tool!r}"
        )
    # `step_id` is a Saleshandy notion; Instantly, Smartlead and lemlist enroll into a campaign, not a
    # step. A draft with no provider (staged before the field existed) is a Saleshandy draft.
    needs_step = str(draft.get("provider") or "saleshandy").strip().casefold() == "saleshandy"
    if not draft.get("sequence_id") or (needs_step and not draft.get("step_id")):
        raise EnrollDraftError(
            f"{source}: draft must carry non-empty 'sequence_id'"
            + (" and 'step_id'" if needs_step else "")
        )
    if tool == "add_leads_to_sequence" and not draft.get("lead_ids"):
        raise EnrollDraftError(f"{source}: add_leads_to_sequence draft must carry 'lead_ids'")
    if tool == "import_prospects_to_sequence":
        if not draft.get("prospect_list"):
            raise EnrollDraftError(
                f"{source}: import_prospects_to_sequence draft must carry 'prospect_list'"
            )
        _check_prospects(draft["prospect_list"], source)
    _check_steps(draft, source)
    return draft


def _bind_draft_provider(
    draft: dict, profile: str, profiles_root: Path | None, *, source: str
) -> None:
    """Stamp the profile's sequencer into the draft being approved.

    The vendor is decided here, in Python, from the profile's ``email_tool`` — never from the brain's
    draft, which is untrusted. A brain-supplied ``provider`` that disagrees is refused, so an approval
    can only ever be for the vendor the profile names. A profile whose ``email_tool`` is not one of the
    engine's sequencers (or is unreadable) keeps today's behaviour: the draft stays a Saleshandy draft.
    ``profiles_root`` is the run's own; the default is a folder other workspaces' companies may share.
    """
    from gtm_core.capability_preflight import read_email_tool
    from gtm_core.sequencer_vocab import PROVIDERS

    try:
        bound = read_email_tool(profile, profiles_root)
    except (FileNotFoundError, ValueError, OSError):
        return
    if bound not in PROVIDERS:
        return
    claimed = draft.get("provider")
    if claimed is not None and str(claimed).strip().casefold() != bound:
        raise EnrollDraftError(
            f"{source}: draft names sequencer {claimed!r} but the profile uses {bound!r}"
        )
    draft["provider"] = bound


def promote_enroll_draft(
    draft_path: Path | None,
    *,
    edited_content: str | None = None,
    profile: str | None = None,
    content_root: Path | None = None,
    profiles_root: Path | None = None,
) -> dict:
    """Approve the `sequence` gate: validate and return the approved enrollment request.

    Does **not** call Saleshandy — promotion only means "this is the plan the operator
    approved." Dispatching it is :func:`agent.email_dispatch.dispatch_approved_enrollment`'s
    job, kept separate so promotion (mechanical, deterministic) and dispatch (the actual PII
    egress) stay two auditable steps, exactly like ``promote_plan_draft`` vs the publish
    dispatch. With ``edited_content``, the operator's bytes REPLACE the draft before
    validation — the approved request is exactly what was approved, never the original draft.

    Raises :class:`EnrollDraftError` when no draft exists or the draft (or the edited
    replacement) is not a valid enrollment-request shape. Does not delete the draft file —
    the caller removes it only after a successful dispatch (so a dispatch failure leaves the
    draft in place for a retry, matching the "never lose the operator's approval" posture).
    """
    if draft_path is None or not draft_path.is_file():
        raise EnrollDraftError("no pending enroll draft found for this run")
    raw = edited_content if edited_content is not None else draft_path.read_text(encoding="utf-8")
    draft = parse_enroll_draft(raw, source=draft_path.name)

    eff_profile = profile or draft.get("profile")
    eff_root = content_root
    if not eff_profile and draft_path is not None:
        for parent in draft_path.resolve().parents:
            if (parent / "settings.json").is_file():
                eff_profile = parent.name
                eff_root = parent.parent
                break
    if eff_profile:
        _bind_draft_provider(draft, eff_profile, profiles_root, source=draft_path.name)
        from gtm_core.capability_ledger import ensure_gate2_compliance_record
        from gtm_core.send_cards import check_gate2_preview

        ok, reason = check_gate2_preview(draft, eff_profile, content_root=eff_root)
        if not ok:
            raise EnrollDraftError(reason or "Gate 2 refused: send-cards review required")
        ensure_gate2_compliance_record(draft, eff_profile, eff_root)

    return draft


def discard_enroll_draft(cfg, profile: str, *, path: Path) -> bool:
    """Reject the `sequence` gate: remove ``path``, the draft shown at the gate. Returns True
    if it existed."""
    if not path.exists():
        return False
    path.unlink(missing_ok=True)
    Ledgers(cfg, profile).append_history({"event": "enroll_rejected", "via": "gate_actions"})
    return True


def clear_enroll_draft(path: Path) -> None:
    """Remove ``path``, the draft shown at the gate, after a successful dispatch (approve)."""
    path.unlink(missing_ok=True)


# --------------------------------------------------------------------------- DNC add (SC9)
#
# The third draft kind, alongside `plan` and `enroll`. Same shape and the same reason: the
# operator approves the exact ADDRESSES before anything reaches the provider's Do Not
# Contact list, and the write happens in Python (`agent/dnc_dispatch.py`), never through a
# tool the brain holds.
#
# What the draft may contain is deliberately tiny — a list of addresses and the ledger
# evidence for each. There is no list id (resolved by the dispatcher), no removal field,
# and no free-form provider payload. A draft is a request to suppress people the ledger
# already says asked to be left alone; anything wider is refused at dispatch.


class DncDraftError(ValueError):
    """Raised when a DNC draft is missing, malformed, or names something it may not."""


def dnc_draft_path(cfg, profile: str, run_id: str) -> Path:
    """This run's DNC draft: ``.pending/<run_id>.dnc-draft.json``.

    Named by run for the same reason the enroll draft is: the profile lock is released
    while a run waits at its gate, so ``.pending`` can also hold another run's draft or a
    leftover from one that timed out (client issue #245).
    """
    return _enroll_pending_dir(cfg, profile) / f"{_safe_segment(run_id, 'run_id')}.dnc-draft.json"


def parse_dnc_draft(raw: str, source: str) -> dict:
    """Parse + shape-validate a DNC draft. Raises :class:`DncDraftError`.

    Validates SHAPE only. Whether each address is actually entitled to be suppressed is
    settled at dispatch against the ledger (`agent.dnc_dispatch.open_candidates`) — the
    draft cannot widen that set, so this does not need to police it twice.
    """
    try:
        draft = json.loads(raw)
    except ValueError as exc:
        raise DncDraftError(f"{source}: not valid JSON ({exc})") from exc
    if not isinstance(draft, dict):
        raise DncDraftError(f"{source}: draft must be a JSON object")

    addresses = draft.get("addresses")
    if not isinstance(addresses, list) or not addresses:
        raise DncDraftError(f"{source}: draft must carry a non-empty 'addresses' list")
    cleaned: list[str] = []
    for i, addr in enumerate(addresses):
        if not isinstance(addr, str) or "@" not in addr or not addr.strip():
            raise DncDraftError(f"{source}: addresses[{i}] is not an email address: {addr!r}")
        cleaned.append(addr.strip().lower())
    if len(set(cleaned)) != len(cleaned):
        raise DncDraftError(f"{source}: the same address appears more than once")

    # A draft that names a list id would let the brain choose WHERE a suppression lands,
    # which is a destination — the one thing a gate artifact never carries here.
    for forbidden in ("dnc_list_id", "list_id", "dncListId"):
        if forbidden in draft:
            raise DncDraftError(
                f"{source}: a draft may not name {forbidden!r} — the DNC list is resolved by "
                "the dispatcher, never chosen by the draft"
            )
    # Add-only, asserted on the artifact as well as in the dispatcher.
    for forbidden in ("remove", "removals", "delete", "unsuppress"):
        if forbidden in draft:
            raise DncDraftError(
                f"{source}: a draft may not name {forbidden!r} — DNC is add-only, and "
                "nothing in this system may un-suppress a person who opted out"
            )

    return {"addresses": cleaned, "evidence": draft.get("evidence") or {}}


def promote_dnc_draft(draft_path: Path | None, *, edited_content: str | None = None) -> dict:
    """The approved DNC draft, from disk or from the operator's edited bytes."""
    if edited_content is not None:
        return parse_dnc_draft(edited_content, "edited DNC draft")
    if draft_path is None or not draft_path.is_file():
        raise DncDraftError("no DNC draft on disk for this run")
    return parse_dnc_draft(draft_path.read_text(encoding="utf-8"), str(draft_path))


def dnc_draft_settled(outcome) -> bool:
    """Whether an approved DNC draft is finished with and may be discarded (D10).

    Only a clean ``added``. On ``added_ledger_failed`` the provider holds the addresses but the local
    opt-out ledger does not, so the draft is kept as the record of what still needs repair, and the
    operator line says so."""
    return getattr(outcome, "status", None) == "added"


def discard_dnc_draft(cfg, profile: str, *, path: Path) -> bool:
    """Remove a declined DNC draft. Returns True if a file was removed."""
    if path.is_file():
        path.unlink()
        return True
    return False


def promote_gate_draft(
    cfg,
    profile: str,
    draft_kind: str | None,
    edited_content: str | None,
    *,
    draft_path: Path | None = None,
    run_id: str | None = None,
    expected_content: str | None = None,
) -> tuple[dict | None, str | None]:
    """Promote whichever draft this gate's kind has, or do nothing for a kind with none.

    Returns ``(draft, error)`` — ``draft`` is the validated, approved request for an
    ``"enroll"``- or ``"dnc"``-kind gate (``None`` for every other kind); ``error`` is a
    message the caller should fail the run on, else ``None``. Shared by the run executor and
    ``agent/__main__.py``'s CLI gate-decision verb, so both promote through one function.
    Only the run executor binds the approval to what the gate showed (it passes
    ``expected_content`` for a plan gate and the shown bytes for an enroll or DNC gate); the
    CLI verb passes neither and promotes the draft as stored, or the operator's edit file.
    """
    if draft_kind == "plan":
        try:
            promote_plan_draft(
                cfg,
                profile,
                edited_content=edited_content,
                draft_path=draft_path,
                run_id=run_id,
                expected_content=expected_content,
            )
        except PlanDraftError as exc:
            return None, str(exc)
        return None, None
    if draft_kind == "enroll":
        try:
            enroll_draft = promote_enroll_draft(
                draft_path,
                edited_content=edited_content,
                profile=profile,
                content_root=getattr(cfg, "content_root", None),
                profiles_root=getattr(cfg, "profiles_root", None),
            )
        except EnrollDraftError as exc:
            return None, str(exc)
        return enroll_draft, None
    if draft_kind == "dnc":
        # SC9. Returned in the same slot as the enroll draft: the caller dispatches on the
        # gate's KIND, so one draft object per gate is enough and a second field would let
        # a caller dispatch the wrong effect with the right bytes.
        try:
            dnc_draft = promote_dnc_draft(draft_path, edited_content=edited_content)
        except DncDraftError as exc:
            return None, str(exc)
        return dnc_draft, None
    return None, None


def gate_draft(
    cfg, profile: str, *, run_id: str, enroll: bool, dnc: bool = False
) -> tuple[Path, str] | None:
    """The draft this gate shows, or ``None`` for a gate with none on disk.

    One lookup for ``_execute_pack_run``'s awaiting_approval branch and the VPS CLI's
    gate-decision verb, so both resolve a gate identically. ``enroll`` is True for the node
    whose approval dispatches ``email_enroll``: it reads only this run's
    :func:`enroll_draft_path` — never a plan draft, never another run's enroll draft (client
    issue #245). ``dnc`` reads only this run's DNC draft the same way. Every other gate reads
    the plan draft through :func:`latest_plan_draft` with this run's id, and never an enroll
    or DNC draft. Returns ``(path, "plan")``, ``(path, "enroll")`` or ``(path, "dnc")``.
    """
    if dnc:
        # SC9: only this run's DNC draft, never a plan or enroll draft — the same
        # per-run isolation client issue #245 forced on the enroll path.
        dnc_path = dnc_draft_path(cfg, profile, run_id)
        return (dnc_path, "dnc") if dnc_path.is_file() else None
    if enroll:
        path = enroll_draft_path(cfg, profile, run_id)
        return (path, "enroll") if path.is_file() else None
    plan_path = latest_plan_draft(cfg, profile, run_id=run_id)
    return (plan_path, "plan") if plan_path is not None else None
