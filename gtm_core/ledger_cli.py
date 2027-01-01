"""CLI over :class:`gtm_core.ledgers.Ledgers` — the skills' write path to the ledgers.

Skills are markdown executed by the brain via tools; they cannot import Python.
So instead of having the LLM hand-write JSONL (wrong ts, wrong paths, tenant
bleed), the content-* skills shell out to this CLI, which delegates to the real
``Ledgers`` (correct ``ts`` stamping, ``content/<profile>/`` layout, tenant
isolation). Stdlib-only and SDK-free so it imports cleanly with no server.

VPS invocation:   python -m gtm_core.ledger_cli <subcommand> ...
Local invocation: python "$CLAUDE_PLUGIN_ROOT/lib/gtm_core/ledger_cli.py" <subcommand> ...

Subcommands::

    python -m gtm_core.ledger_cli append-history     --profile P --json '{...}'
    python -m gtm_core.ledger_cli append-cost        --profile P --json '{...}'
    python -m gtm_core.ledger_cli write-run-manifest --profile P --json '{...}'
    python -m gtm_core.ledger_cli month-total        --profile P [--month YYYY-MM] [--cap USD]
    python -m gtm_core.ledger_cli month-units        --profile P --tool T --unit U [--month YYYY-MM] [--cap N]
    python -m gtm_core.ledger_cli denials            --profile P [--days 7]
    python -m gtm_core.ledger_cli meter-render      --profile P --credits N --op OP [--model M] [--slug S]
    python -m gtm_core.ledger_cli reconcile-renders --profile P [--month YYYY-MM]
    python -m gtm_core.ledger_cli record-manual-publish --profile P --asset PATH --item-id ID [--url U] [--source S] [--platform linkedin] [--media URL ...] [--ref REF]
    python -m gtm_core.ledger_cli record-schedule-void --profile P (--content-sha256 HASH | --post TEXT [--media URL ...]) [--note N]
    python -m gtm_core.ledger_cli dispatch-intents  --profile P (--unresolved | resolve BATCH ... | removed ... | --restored | --reconcile ...)   # see gtm_core/dispatch_intents_cli.py

``denials`` prints a JSON summary of the permission-event ledger (``denials.jsonl``,
written by ``agent.denial_log``) over the trailing window — totals plus by-tool /
by-decision / by-outcome counts and the newest records. This is the review surface for
"what got blocked this week".

``month-total`` prints a JSON line ``{"profile","month","total_usd","cap_usd","over_cap"}``;
with ``--cap`` it also exits 2 when the month total is at/over the cap (a scriptable
hard stop before a metered call).

``month-units`` is the same idiom for a flat-subscription/credit-pool connector whose real
limit is a unit COUNT, not a dollar figure — e.g. Reap's ``media_credits``/``ai_credits`` pools
(no per-call cost, no balance-readback tool at all). Prints
``{"profile","tool","unit","month","total","cap","over_cap"}`` via
:meth:`gtm_core.ledgers.Ledgers.month_unit_total`; with ``--cap`` it exits 2 at/over cap, same
hard-stop idiom as ``month-total``. The cap value itself lives in the profile's ``PROFILE.md``
"Connector plans & entitlements" block (prose, read by the calling skill) — this command only
enforces whatever cap it is given, and always echoes it back so a stale/typo'd cap is visible in
the printed line rather than silently trusted.

``record-manual-publish`` records a ``published`` event for a post the operator put up
**by hand** (no cockpit / Hermes call). It reads the asset's ``body`` (the exact bytes
that go live — see content-publish Step 1), computes the SAME ``content_sha256`` the
automated publisher uses (:func:`gtm_core.publish_hash.content_hash`) — over the body
**and** any ``--media`` urls, matching exactly what :meth:`agent.publish.Publisher.publish`
hashes — and appends the event. Stamping that hash is what makes a manual post visible to
the durable idempotency ledger (:meth:`gtm_core.ledgers.Ledgers.published_content_hashes`),
so later enabling automated publish cannot re-send the same bytes. Omitting ``--media`` for
a post that shipped with media would record the wrong hash (silently missing the automated
path's dedupe), so pass every media url, in the same order the post used. ``--ref`` records
the provider's post id/permalink for cross-referencing against
``content/<profile>/outcomes.jsonl`` (:mod:`gtm_core.outcomes`) — a separate join key from
``item_id``, which only identifies the local content item. Prints the recorded
``content_sha256``.

``record-schedule-void`` is the operator's escape hatch for a scheduled post they
cancelled in the scheduler's own UI (nothing in this system reconciles a fired-or-not
schedule automatically). It appends a
``schedule_voided`` event that ``published_content_hashes`` honours ONLY when the
hash's most recent committed event was ``scheduled`` — it can never unblock a hash
that already went out ``published`` (that would let live bytes be re-approved and
sent a second time). Identify the hash either directly (``--content-sha256``, e.g.
copied from the cockpit's staged preview) or by re-deriving it from the exact approved
bytes (``--post`` [+ repeated ``--media``] — the SAME content_hash the publisher
used, media order matters). Prints the voided ``content_sha256``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from .ledgers import Ledgers
from .paths import PathConfig
from .publish_hash import content_hash


def _load_json(raw: str) -> dict:
    """Parse the --json payload into a dict (clear error on bad input)."""
    try:
        obj = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"[ledger] --json is not valid JSON: {exc}") from exc
    if not isinstance(obj, dict):
        raise SystemExit("[ledger] --json must be a JSON object")
    return obj


def _ledgers(args) -> Ledgers:
    cfg = PathConfig.from_env(repo_root=args.repo_root)
    return Ledgers(cfg, args.profile)


def reconcile_renders(
    profile: str, *, month: str | None = None, repo_root: Path | None = None
) -> dict:
    """Answer "what did video actually cost" from render manifests, not from trust.

    W0.3. In August 2026 the video programme spent ~580 credits that ``costs.jsonl`` records as $0
    — generations drew a pre-purchased credit pool, so nothing forced a metering write and the
    profile's monthly cap never saw it. ``render_manifest`` now refuses an unmetered synthetic
    manifest, but that only binds renders written *after* the gate. This verb reads what is already
    on disk and reports the gap, so the historical spend is recoverable instead of archaeological.

    Returns per-manifest rows plus totals: credits claimed by manifests, how many cite a
    ``costs.jsonl`` row, and which do not (``unmetered``) — the actionable list.

    Totals are reported in **USD as well as credits** where the profile declares a rate
    (:mod:`gtm_core.credit_rates`). Credits alone never answered the question this verb is asked:
    the cap is denominated in dollars, so "529.8 credits unmetered" needs a second lookup before
    anyone can tell whether it mattered. Where no rate is declared the USD figures are ``None``
    and ``rate_error`` says why — never ``0.0``, which is indistinguishable from the free case
    and is precisely the reading that let this spend hide.
    """
    from gtm_core.credit_rates import rate_report

    root = repo_root if repo_root is not None else Path.cwd()
    video_dir = root / "content" / profile / "video"
    rows: list[dict] = []
    for manifest_path in sorted(video_dir.glob("**/render-*.json")):
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            rows.append({"path": str(manifest_path.relative_to(root)), "error": str(exc)})
            continue
        ts = str(data.get("cost_ledger_ts", "") or "")
        if month and not ts.startswith(month):
            # A manifest with no ts cannot be excluded by a month filter — that is exactly the
            # population this verb exists to surface, so keep it and let the caller see it.
            if ts:
                continue
        rows.append(
            {
                "path": str(manifest_path.relative_to(root)),
                "slug": data.get("slug", ""),
                "ratio": data.get("ratio", ""),
                "cost_credits": float(data.get("cost_credits", 0) or 0),
                # A manifest with no `cost_credits` KEY is a different animal from one claiming
                # zero, and collapsing the two is how one tenant's launch film reconciled clean: it
                # spent 405 credits, states them only in a free-text `credits_spent` blob this
                # verb does not read, and so contributed 0.0 to every total while looking
                # accounted for. Recorded as its own fact and counted separately — the credits
                # are UNKNOWN, not absent, and no total may imply otherwise.
                "cost_stated": "cost_credits" in data,
                "cost_source": data.get("cost_source", "") or "",
                "cost_ledger_ts": ts,
                "metered": bool(ts) or data.get("cost_source") == "free",
            }
        )
    priced = [r for r in rows if "error" not in r]
    unmetered = [r for r in priced if not r["metered"]]
    unstated = [r for r in priced if not r["cost_stated"]]
    credits_claimed = round(sum(r["cost_credits"] for r in priced), 4)
    credits_unmetered = round(sum(r["cost_credits"] for r in unmetered), 4)

    rate = rate_report(profile, repo_root=root)
    usd_per_credit = rate["usd_per_credit"]
    for row in priced:
        row["cost_usd"] = (
            None if usd_per_credit is None else round(row["cost_credits"] * usd_per_credit, 6)
        )
    return {
        "profile": profile,
        "month": month,
        "manifests": len(rows),
        "credits_claimed": credits_claimed,
        "credits_unmetered": credits_unmetered,
        "usd_per_credit": usd_per_credit,
        "rate_error": rate["error"],
        "usd_claimed": (
            None if usd_per_credit is None else round(credits_claimed * usd_per_credit, 6)
        ),
        "usd_unmetered": (
            None if usd_per_credit is None else round(credits_unmetered * usd_per_credit, 6)
        ),
        "unmetered_count": len(unmetered),
        "unmetered": [r["path"] for r in unmetered],
        # Manifests that state no cost at all. Their spend is missing from every total above, so
        # a non-zero count here means the credit figures are a FLOOR, not a measurement.
        "cost_unstated_count": len(unstated),
        "cost_unstated": [r["path"] for r in unstated],
        "rows": rows,
    }


def _meter_render(led: Any, args: Any) -> int:
    """``meter-render``: turn a credit spend into a costs.jsonl row, and hand back its ``ts``.

    The bridge that did not exist. A Higgsfield render bills in credits; the monthly cap is in
    USD; nothing in the repo converted between them, so no honest row could be written and none
    was — 405 credits on a tenant's 2026-09-03 launch film sat at ``total_usd: 0.0`` against a $25
    cap the spend had in fact eaten $17.42 of. Doing it as one verb rather than "look up the rate,
    multiply, hand-write the JSON, remember to keep the ts" is the point: every manual step is a
    step a run under time pressure skips.

    Fails CLOSED and writes NOTHING when the profile has no declared rate — an unconvertible
    spend must not become a $0 row, which is the exact defect being closed.
    """
    from gtm_core.credit_rates import CreditRateError, credits_to_usd, usd_per_credit

    try:
        rate = usd_per_credit(args.profile, repo_root=args.repo_root)
        cost_usd = credits_to_usd(args.credits, args.profile, repo_root=args.repo_root)
    except CreditRateError as exc:
        print(f"[ledger] cannot meter {args.credits} credits: {exc}", file=sys.stderr)
        return 1

    record: dict[str, Any] = {
        "tool": args.tool,
        "op": args.op,
        "cost_usd": cost_usd,
        "units": args.credits,
        "unit_kind": "credits",
        "usd_per_credit": rate,
    }
    if args.model:
        record["model"] = args.model
    if args.slug:
        record["slug"] = args.slug
    if args.note:
        record["note"] = args.note
    written = led.append_cost(record)
    print(json.dumps(written, ensure_ascii=False))
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gtm_core.ledger_cli",
        description="Write/read the per-profile content ledgers (history / costs / runs).",
    )
    parser.add_argument("--repo-root", type=Path, default=None, help="Override repo root.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    for name in ("append-history", "append-cost", "write-run-manifest"):
        p = sub.add_parser(name)
        p.add_argument("--profile", required=True)
        p.add_argument("--json", required=True, dest="payload", help="JSON object to record.")

    mt = sub.add_parser("month-total")
    mt.add_argument("--profile", required=True)
    mt.add_argument("--month", default=None, help="YYYY-MM window (default: current UTC month).")
    mt.add_argument("--cap", type=float, default=None, help="If set, exit 2 when total >= cap.")

    mu = sub.add_parser("month-units")
    mu.add_argument("--profile", required=True)
    mu.add_argument("--tool", required=True, help="e.g. 'reap', 'rocketreach'.")
    mu.add_argument("--unit", required=True, help="e.g. 'media_credits', 'ai_credits', 'lookups'.")
    mu.add_argument("--month", default=None, help="YYYY-MM window (default: current UTC month).")
    mu.add_argument("--cap", type=float, default=None, help="If set, exit 2 when total >= cap.")

    dn = sub.add_parser("denials")
    dn.add_argument("--profile", required=True)
    dn.add_argument("--days", type=int, default=7, help="Trailing window in days (default 7).")

    mr = sub.add_parser("meter-render")
    mr.add_argument("--profile", required=True)
    mr.add_argument("--credits", type=float, required=True, help="Credits this call spent.")
    mr.add_argument("--tool", default="higgsfield", help="Ledger 'tool' field (the credit pool).")
    mr.add_argument("--op", required=True, help="e.g. 'video_render', 'virality_predictor'.")
    mr.add_argument("--model", default=None, help="Provider model/SKU, e.g. 'seedance_2_0'.")
    mr.add_argument("--slug", default=None, help="Script/video slug this spend belongs to.")
    mr.add_argument("--note", default=None, help="Free text, e.g. how the credits were measured.")

    rr = sub.add_parser("reconcile-renders")
    rr.add_argument("--profile", required=True)
    rr.add_argument("--month", default=None, help="YYYY-MM window (default: all time).")

    rmp = sub.add_parser("record-manual-publish")
    rmp.add_argument("--profile", required=True)
    rmp.add_argument("--asset", required=True, type=Path, help="Path to the LinkedIn asset.json.")
    rmp.add_argument("--item-id", required=True, dest="item_id")
    rmp.add_argument("--url", default=None, help="Live post URL, if known.")
    rmp.add_argument("--source", default=None, help="Content source, e.g. 'journey' or 'news'.")
    rmp.add_argument("--platform", default="linkedin")
    rmp.add_argument(
        "--media",
        action="append",
        default=[],
        help="Media URL the post shipped with (repeatable, order matters — feeds the same "
        "content_sha256 the automated publisher computes).",
    )
    rmp.add_argument(
        "--ref", default=None, help="Provider post id/permalink — join key for outcomes.jsonl."
    )

    rsv = sub.add_parser("record-schedule-void")
    rsv.add_argument("--profile", required=True)
    rsv.add_argument("--content-sha256", default=None, help="The hash to void directly.")
    rsv.add_argument("--post", default=None, help="Re-derive the hash from the approved post text.")
    rsv.add_argument(
        "--media", action="append", default=[], help="Media URL (repeatable, order matters)."
    )
    rsv.add_argument("--note", default=None, help="Why this schedule was voided.")

    lr = sub.add_parser("latency-report")
    lr.add_argument("--profile", required=True)
    lr.add_argument("--days", type=int, default=30, help="Trailing window in days (default 30).")
    lr.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON summary.")
    return parser


def _cmd_append_history(led, args) -> int:
    led.append_history(_load_json(args.payload))
    print("ok")
    return 0


def _cmd_append_cost(led, args) -> int:
    # Print the row AS WRITTEN, not "ok": the stamped `ts` is the row's natural key and is
    # what a render manifest records as `cost_ledger_ts`. Returning "ok" meant the one value
    # the caller needed next was thrown away at the point it was created.
    print(json.dumps(led.append_cost(_load_json(args.payload)), ensure_ascii=False))
    return 0


def _cmd_write_run_manifest(led, args) -> int:
    path = led.write_run_manifest(_load_json(args.payload))
    print(str(path))
    return 0


def _cmd_denials(led, args) -> int:
    print(json.dumps(led.denials_summary(days=args.days), ensure_ascii=False))
    return 0


def _cmd_record_manual_publish(led, args) -> int:
    try:
        asset = json.loads(args.asset.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise SystemExit(f"[ledger] asset not found: {args.asset}") from exc
    except json.JSONDecodeError as exc:
        raise SystemExit(f"[ledger] asset is not valid JSON: {exc}") from exc
    body = asset.get("body")
    if not isinstance(body, str) or not body.strip():
        raise SystemExit(f"[ledger] asset {args.asset} has no non-empty 'body' to publish")
    # Same bytes content-publish would send (the asset body + any media urls, verbatim),
    # hashed with the same key the automated publisher uses → durable idempotency.
    media = tuple(args.media)
    digest = content_hash(body, media)
    record = {
        "event": "published",
        "platform": args.platform,
        "item_id": args.item_id,
        "content_sha256": digest,
        "manual": True,
    }
    if media:
        record["media"] = list(media)
    if args.source:
        record["source"] = args.source
    if args.url:
        record["url"] = args.url
    if args.ref:
        record["ref"] = args.ref
    led.append_history(record)
    print(digest)
    return 0


def _cmd_record_schedule_void(led, args) -> int:
    if args.content_sha256 and args.post:
        raise SystemExit("[ledger] pass --content-sha256 OR --post, not both")
    if args.content_sha256:
        digest = args.content_sha256
    elif args.post:
        digest = content_hash(args.post, tuple(args.media))
    else:
        raise SystemExit("[ledger] record-schedule-void needs --content-sha256 or --post")
    record = {"event": "schedule_voided", "content_sha256": digest}
    if args.note:
        record["note"] = args.note
    led.append_history(record)
    # The cancelled schedule never went out, so it must be re-approvable: release its publish
    # intent too (F4) — otherwise the dispatch-intent ledger would block those bytes for ever.
    from gtm_core.dispatch_intents import PUBLISH_SCOPE, FileIntentStore

    asyncio.run(FileIntentStore(led).mark_removed(PUBLISH_SCOPE, [digest], actor="cli"))
    print(digest)
    return 0


def _cmd_month_units(led, args) -> int:
    total = led.month_unit_total(args.tool, args.unit, args.month)
    over = args.cap is not None and total >= args.cap
    print(
        json.dumps(
            {
                "profile": args.profile,
                "tool": args.tool,
                "unit": args.unit,
                "month": args.month or "current",
                "total": total,
                "cap": args.cap,
                "over_cap": over,
            }
        )
    )
    return 2 if over else 0


def _cmd_month_total(led, args) -> int:
    total = led.month_cost_total(args.month)
    over = args.cap is not None and total >= args.cap
    print(
        json.dumps(
            {
                "profile": args.profile,
                "month": args.month or "current",
                "total_usd": round(total, 4),
                "cap_usd": args.cap,
                "over_cap": over,
            }
        )
    )
    return 2 if over else 0


def _cmd_reconcile_renders(led, args) -> int:
    print(
        json.dumps(
            reconcile_renders(args.profile, month=args.month, repo_root=args.repo_root),
            indent=2,
        )
    )
    return 0


def _cmd_latency_report(led, args) -> int:
    from .telemetry import render_latency_report

    print(
        render_latency_report(
            led._costs_path,
            profile=args.profile,
            days=args.days,
            as_json=bool(args.as_json),
        )
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if (
        "dispatch-intents" in argv
    ):  # the intent ledger's operator CLI (F4) has its own argument grammar
        i = argv.index("dispatch-intents")
        root = Path(argv[argv.index("--repo-root") + 1]) if "--repo-root" in argv[:i] else None
        from gtm_core.dispatch_intents_cli import main as dispatch_intents_main

        return dispatch_intents_main(argv[i + 1 :], repo_root=root)
    parser = _build_parser()
    args = parser.parse_args(argv)
    led = _ledgers(args)
    handlers = {
        "append-history": _cmd_append_history,
        "append-cost": _cmd_append_cost,
        "meter-render": _meter_render,
        "write-run-manifest": _cmd_write_run_manifest,
        "denials": _cmd_denials,
        "record-manual-publish": _cmd_record_manual_publish,
        "record-schedule-void": _cmd_record_schedule_void,
        "month-units": _cmd_month_units,
        "month-total": _cmd_month_total,
        "reconcile-renders": _cmd_reconcile_renders,
        "latency-report": _cmd_latency_report,
    }
    handler = handlers.get(args.cmd)
    if handler is None:
        # parser.error raises SystemExit, so the return below is unreachable here.
        parser.error(f"unknown command {args.cmd!r}")
    return handler(led, args)


if __name__ == "__main__":
    raise SystemExit(main())
