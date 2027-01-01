"""Deterministic CLI adapter for the onboarding engine — driven by the setup skill in
Claude Code via Bash.

Brain work (ingest a source, run the extraction LLM call, run the interview) stays in the
live agent conversation; this CLI does ONLY the mechanical, deterministic steps that
`agent/onboard.py` already implements — render a draft into files, stage them, diff
against a live profile, promote, cancel, and report status. There is deliberately no
"extract" subcommand: extraction never happens here (see the docstring in onboard.py and
the tenant-boundary rules in the repo's CLAUDE.md).

Each subcommand prints exactly one JSON object to stdout. Anything diagnostic goes to
stderr so the calling skill can safely `json.loads()` stdout.
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agent import onboard
from agent.config import Config

_STALE_DAYS = 3
_PRUNE_DAYS = 14


def _emit(obj: dict) -> None:
    print(json.dumps(obj))


def _load_draft(draft_path: str) -> dict:
    return json.loads(Path(draft_path).read_text(encoding="utf-8"))


def cmd_render_stage(args: argparse.Namespace, cfg: Config) -> None:
    draft = _load_draft(args.draft)
    slug = onboard.slugify(draft["company"]["name"])
    files = onboard.render(
        draft, template_knowledge_dir=cfg.profiles_root / "_template" / "knowledge"
    )
    # draft= persists the draft alongside the staged files so a resumed session (which only
    # has a draft_id from `status`, not the original temp draft file the live agent session
    # wrote) can still promote — see the resume gap surfaced by the Task 6 setup-skill review.
    draft_id, staged = onboard.stage(
        slug, files, cfg, company_name=draft["company"]["name"], draft=draft
    )
    # Front-load the promote()-time "already exists" check here so the skill can ask the
    # founder to choose before ever attempting to promote — staging still proceeds either
    # way (there must be something to review/promote later); promote()'s hard-fail-if-exists
    # check remains the final safety net.
    collision = (cfg.profiles_root / slug).exists()
    _emit(
        {
            "draft_id": draft_id,
            "slug": slug,
            "staged_root": str(staged),
            "file_count": len(files),
            "gaps": draft.get("gaps", []),
            "confidence": draft.get("confidence"),
            "files": sorted(files.keys()),
            "collision": collision,
        }
    )


def cmd_promote(args: argparse.Namespace, cfg: Config) -> None:
    staged = onboard._staged_root_for_draft_id(args.draft_id, cfg)
    if args.draft:
        draft = _load_draft(args.draft)
    else:
        # Resume path: no original draft file (it was a temp file the live agent session
        # wrote and may be long gone). Fall back to the copy persisted at render-stage time.
        draft_copy = staged / ".draft.json"
        if not draft_copy.exists():
            raise FileNotFoundError(
                f"--draft not given and no persisted draft copy at {draft_copy} — "
                "this draft was staged before the resume fix; re-run render-stage."
            )
        draft = _load_draft(str(draft_copy))
    slug = staged.name
    live = onboard.promote(slug, args.draft_id, staged, draft, cfg)
    from gtm_core.runtime_kind import is_desktop_session

    if is_desktop_session():
        from gtm_core.active_profile import set_active

        set_active(slug, content_root=cfg.content_root)
    _emit({"status": "promoted", "slug": slug, "draft_id": args.draft_id, "live_root": str(live)})


def cmd_diff(args: argparse.Namespace, cfg: Config) -> None:
    staged = onboard._staged_root_for_draft_id(args.draft_id, cfg)
    slug = staged.name
    file_diffs = onboard.diff(slug, staged, cfg)
    _emit({"draft_id": args.draft_id, "slug": slug, "diff": file_diffs})


def cmd_cancel(args: argparse.Namespace, cfg: Config) -> None:
    staged = onboard._staged_root_for_draft_id(args.draft_id, cfg)
    slug = staged.name
    onboard.cancel(staged)
    _emit({"status": "cancelled", "draft_id": args.draft_id, "slug": slug})


def cmd_set_email_tool(args: argparse.Namespace, cfg: Config) -> None:
    """Switch a profile's sequencer (the single ``email_tool`` selector). Key-scoped: the closed
    provider set and the re-parse check live in :mod:`gtm_core.email_tool_set`."""
    from gtm_core.email_tool_set import EmailToolError, set_email_tool

    check_only = bool(getattr(args, "check", False))
    confirm_active = bool(getattr(args, "confirm_active_campaigns", False))
    try:
        set_email_tool(
            args.profile,
            args.provider,
            profiles_root=cfg.profiles_root,
            content_root=cfg.content_root,
            check_only=check_only,
            confirm_active_campaigns=confirm_active,
        )
    except EmailToolError as exc:
        _emit({"status": "refused", "code": exc.code, "message": exc.message})
        raise SystemExit(2) from exc
    status_str = "checked" if check_only else "set"
    _emit(
        {
            "status": status_str,
            "profile": args.profile,
            "email_tool": args.provider.strip().casefold(),
        }
    )


def _refuse(code: str, message: str, next_step: str, **extra: object) -> None:
    """One refusal, as the operator reads it: JSON on stdout, exit status 2."""
    _emit({"status": "refused", "code": code, "message": message, "next_step": next_step, **extra})
    raise SystemExit(2)


def _delete_blocks(cfg: Config, profile: str, name: str, email_tool: str) -> list[dict]:
    """The file-side reasons a delete must wait: an unsettled send in the company's intent ledger, and
    an enrolment inside the last 60 days (D18). The hosted route also checks runs and its database
    ledger; an operator box has neither (a running job holds the company lock, checked separately)."""
    import asyncio

    from gtm_core import profile_delete as pd
    from gtm_core.dispatch_intents import IntentLedgerUnreadable

    blocks: list[dict] = []
    try:
        open_ = asyncio.run(pd.open_send_batches(profile, cfg.content_root))
    except IntentLedgerUnreadable as exc:
        blocks.append(
            {
                "code": "profile_has_unresolved_sends",
                "message": f"The send ledger cannot be read faithfully ({exc}).",
                "next_step": "Fix the ledger, then try again.",
                "batch_ids": [],
            }
        )
    else:
        if open_:
            blocks.append(
                {
                    "code": "profile_has_unresolved_sends",
                    "message": f"{len(open_)} send(s) are waiting for someone to confirm whether "
                    "they went out.",
                    "next_step": "Settle them (dispatch-intents resolve), then try again.",
                    "batch_ids": [b.batch_id for b in open_][:50],
                }
            )
    if (seq := pd.enrolment_block(profile, cfg.content_root)) is not None:
        last, after = seq
        blocks.append(
            {
                "code": "profile_has_live_sequences",
                "message": f"{name} enrolled people through {pd.vendor_name(email_tool)} until "
                f"{last.date().isoformat()}. Deleting now would stop us noticing if they opt out.",
                "next_step": f"Try again after {after.date().isoformat()}.",
                "last_enrolled": last.isoformat(),
                "deletable_after": after.isoformat(),
            }
        )
    return blocks


def _delete_next_steps(
    args: argparse.Namespace, timers: list[str], optouts_in: str | None
) -> list[str]:
    vps = args.box == "vps"
    steps = []
    if vps:
        steps.append(
            "The profile folder is git-managed on this box: the next `git pull` removes it once the "
            "laptop's delete is committed and pushed."
        )
    else:
        steps.append(
            f"Commit the removal of profiles/{args.profile}/ and push it (the VPS drops it on its next "
            "`git pull`), then run this command on the VPS with `--box vps`."
        )
    steps += [f"systemctl disable --now {t}" for t in timers if t.endswith(".timer")] or [
        "No timer in the checked folder runs this company."
    ]
    if optouts_in:
        steps.append(
            f"Keep {optouts_in}: it holds the opt-outs. Add them to the ledger of any company that "
            "should still honour them, and check the provider's Do Not Contact list."
        )
    steps.append(
        "Contacts already in the email tool, and copies of this company on other machines, are not "
        "changed by this command."
    )
    return steps


def _delete_preflight(args: argparse.Namespace, cfg: Config) -> tuple[str, str, Any]:
    """Validate the request before anything is touched: the path is a real company folder inside its
    roots, and the typed name matches. Returns ``(name, email_tool, plan)``; a refusal exits 2."""
    from gtm_core import email_tool_set
    from gtm_core import profile_delete as pd

    profile, keep_folders = args.profile, args.box == "vps"
    try:
        pd.plan(
            profile,
            profiles_root=cfg.profiles_root,
            content_root=cfg.content_root,
            hosted=False,
            keep_profile_folders=keep_folders,
        )
    except pd.DeleteRefused as exc:
        _refuse(
            "profile_folder_unsafe",
            f"Cannot delete {profile!r}: {exc}",
            "Nothing was removed. Fix the path, or name a real company folder.",
        )
    expected = pd.company_name(cfg.profiles_root, profile) or profile
    if args.confirm.strip().lower() != expected.lower():
        _refuse(
            "company_name_mismatch",
            "The name doesn't match.",
            "Type the company name exactly as shown in --confirm.",
            expected_company_name=expected,
        )
    email_tool = email_tool_set.read_email_tool(profile, profiles_root=cfg.profiles_root)
    plan = pd.plan(
        profile,
        profiles_root=cfg.profiles_root,
        content_root=cfg.content_root,
        email_tool=pd.vendor_name(email_tool),
        hosted=False,
        keep_profile_folders=keep_folders,
    )
    return expected, email_tool, plan


def _delete_locked(args: argparse.Namespace, cfg: Config, name: str, email_tool: str) -> tuple:
    """The steps that need the company lock, in the order the API runs them: re-check the blocks,
    keep the spend and the opt-outs (each verified), remove the files, then ``.lock`` and the folder.
    Returns ``(retention, file_result, finished)``; ``finished`` is False when anything is left."""
    from gtm_core import profile_delete as pd
    from gtm_core.locks import LockBusy, profile_lock

    profile = args.profile
    keep_in = Path(args.keep_optouts_in) if args.keep_optouts_in else None
    try:
        with profile_lock(cfg.content_root, profile, blocking=False):
            if blocks := _delete_blocks(cfg, profile, name, email_tool):
                _refuse(**blocks[0])
            pd.retain_spend(
                profile, content_root=cfg.content_root
            )  # refused below, before any removal
            try:
                kept = pd.retain_optouts(
                    profile,
                    profiles_root=cfg.profiles_root,
                    content_root=cfg.content_root,
                    elsewhere=keep_in,
                )
            except pd.DeleteRefused as exc:
                _refuse(
                    "suppression_retention_failed",
                    f"We couldn't safely keep this company's opt-outs, so nothing was deleted ({exc}).",
                    "Name a writable ledger file with --keep-optouts-in, then try again.",
                )
            result = pd.remove_files(
                profile,
                profiles_root=cfg.profiles_root,
                content_root=cfg.content_root,
                keep_profile_folders=args.box == "vps",
            )
            # ``.lock`` and the folder go while the lock is still held, as in the API: unlinked after
            # the release, a caller that took the lock in between kept the real file while the next
            # one locked a fresh one (two holders), and the deleted company's folder came back.
            try:
                finished = result.complete and pd.finish(profile, content_root=cfg.content_root)
            except (pd.DeleteUnsafe, pd.LockConflict):
                # The files are gone by now: report incomplete, not "nothing removed". On a
                # LockConflict another caller holds a fresh `.lock`: nothing more is removed here.
                finished = False
    except pd.SpendRetentionFailed as exc:
        _refuse(
            "spend_retention_failed",
            f"We couldn't safely keep this company's spend history, so nothing was deleted ({exc}).",
            "Fix the file named above (content/_system/costs.jsonl), then try again.",
        )
    except LockBusy:
        _refuse(
            "profile_busy", "A run is using this company right now.", "Try again when it finishes."
        )
    except pd.DeleteUnsafe as exc:
        _refuse("profile_folder_unsafe", str(exc), "Nothing was removed.")
    return kept, result, finished


def cmd_delete_company(args: argparse.Namespace, cfg: Config) -> None:
    """Delete a company's files on an operator box (PRD-075 A1-R9, A1-R21).

    The operator's adapter over ``gtm_core.profile_delete``, the writer the API route also calls. It
    never runs ``systemctl``; it names the timers to remove. Denied to the brain in every session
    (``agent.permissions.DESTRUCTIVE_COMMANDS``): the operator types it."""
    from gtm_core import profile_delete as pd

    profile = args.profile
    name, email_tool, plan = _delete_preflight(args, cfg)
    timers = pd.timers_naming(profile, Path(args.systemd_dir)) if args.systemd_dir else []
    if args.dry_run:
        _emit(
            {
                "status": "preview",
                "profile": profile,
                "box": args.box,
                "blocks": _delete_blocks(cfg, profile, name, email_tool),
                "removes": plan.removes,
                "keeps": plan.keeps,
                "timers_to_remove": timers,
            }
        )
        return
    if blocks := _delete_blocks(cfg, profile, name, email_tool):
        _refuse(**blocks[0])
    kept, result, finished = _delete_locked(args, cfg, name, email_tool)
    if not finished:
        _emit(
            {
                "status": "incomplete",
                "profile": profile,
                "removed": result.removed,
                "failed": result.failed,
                "next_step": "Fix what is listed in `failed`, then run the same command again: it resumes.",
            }
        )
        raise SystemExit(3)
    where = None if kept.nothing_to_keep else kept.destination
    _emit(
        {
            "status": "complete",
            "profile": profile,
            "box": args.box,
            "removed": result.removed,
            "kept": plan.keeps,
            "optouts_kept": 0 if kept.nothing_to_keep else kept.retained,
            "optouts_kept_in": where,
            "timers_to_remove": timers,
            "next_steps": _delete_next_steps(args, timers, where),
        }
    )


def _age_days(iso_ts: str | None) -> float | None:
    """Age in days of an ISO 8601 timestamp against now, or None if unparseable."""
    if not iso_ts:
        return None
    try:
        ts = datetime.fromisoformat(iso_ts)
    except ValueError:
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC)
    return (datetime.now(UTC) - ts).total_seconds() / 86400


def cmd_status(args: argparse.Namespace, cfg: Config) -> None:
    staging_root = cfg.profiles_root / ".staging"
    drafts = []
    pruned = []
    if staging_root.exists():
        for slug_dir in sorted(staging_root.iterdir()):
            if not slug_dir.is_dir():
                continue
            meta_file = slug_dir / ".onboard-meta.json"
            if not meta_file.exists():
                continue
            try:
                meta = json.loads(meta_file.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
            age_days = _age_days(meta.get("updated_at"))
            if args.prune and age_days is not None and age_days > _PRUNE_DAYS:
                onboard.cancel(slug_dir)
                pruned.append(meta.get("slug", slug_dir.name))
                continue
            meta["stale"] = age_days is not None and age_days > _STALE_DAYS
            drafts.append(meta)
    if args.prune:
        _emit({"pruned": pruned})
    else:
        _emit({"staged": drafts})


def _build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="agent.onboard_cli")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("render-stage", help="Render a ProfileDraft JSON and stage it.")
    s.add_argument("--draft", required=True, help="Path to a ProfileDraft JSON file.")
    s.set_defaults(fn=cmd_render_stage)

    s = sub.add_parser("promote", help="Promote a staged draft to a live profile.")
    s.add_argument("--draft-id", required=True)
    s.add_argument(
        "--draft",
        required=False,
        default=None,
        help=(
            "Path to the same ProfileDraft JSON file. Optional — defaults to the copy "
            "persisted in the staged directory at render-stage time (needed to resume "
            "after the original temp draft file is gone)."
        ),
    )
    s.set_defaults(fn=cmd_promote)

    s = sub.add_parser("diff", help="Diff a staged draft against the live profile (if any).")
    s.add_argument("--draft-id", required=True)
    s.set_defaults(fn=cmd_diff)

    s = sub.add_parser("cancel", help="Discard a staged draft.")
    s.add_argument("--draft-id", required=True)
    s.set_defaults(fn=cmd_cancel)

    s = sub.add_parser("set-email-tool", help="Set the profile's sequencer (email_tool).")
    s.add_argument("--profile", required=True)
    s.add_argument("--provider", required=True)
    s.add_argument(
        "--check",
        action="store_true",
        default=False,
        help="Check whether the switch is safe without modifying PROFILE.md.",
    )
    s.add_argument(
        "--confirm-active-campaigns",
        action="store_true",
        default=False,
        help="Confirm switching email_tool despite active campaigns on the previous provider.",
    )
    s.set_defaults(fn=cmd_set_email_tool)

    s = sub.add_parser(
        "delete-company",
        help="DESTRUCTIVE, operator only: delete a company's files on this machine.",
    )
    s.add_argument("--profile", required=True)
    s.add_argument(
        "--confirm",
        required=True,
        help="The company name, typed exactly (its slug if its PROFILE.md is gone).",
    )
    s.add_argument("--dry-run", action="store_true", default=False, help="Report; change nothing.")
    s.add_argument(
        "--box",
        choices=("laptop", "vps"),
        default="laptop",
        help="vps: content only (profiles/ is a git checkout; the next `git pull` removes it).",
    )
    s.add_argument(
        "--keep-optouts-in",
        default=None,
        help="A ledger file to keep the company's opt-outs in (required when it has any: a box "
        "has no workspace ledger).",
    )
    s.add_argument(
        "--systemd-dir",
        default=None,
        help="A folder of systemd units to scan for timers that run this company (named, never run).",
    )
    s.set_defaults(fn=cmd_delete_company)

    s = sub.add_parser("status", help="List all currently staged drafts.")
    s.add_argument(
        "--prune",
        action="store_true",
        default=False,
        help="Auto-cancel staged drafts older than 14 days (by updated_at) and report which were pruned.",
    )
    s.set_defaults(fn=cmd_status)

    return ap


def main(argv: list[str] | None = None) -> None:
    ap = _build_parser()
    args = ap.parse_args(argv)
    cfg = Config.from_env()
    args.fn(args, cfg)


if __name__ == "__main__":
    main()
