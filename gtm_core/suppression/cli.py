"""The ``python -m gtm_core.suppression`` command line (stdlib-only, host Python >= 3.11)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .backfill import migrate
from .derive import apply, verify
from .dnc import DncCacheUnreadable, normalize_dnc_payload, reconcile_dnc, write_dnc_cache
from .folding import fold, fold_workspace, merge
from .index import LedgerIndex
from .model import PROVIDER_DNC_REASONS
from .read import LedgerFormatError, load, load_index
from .workspace import _is_hosted_root, load_suppression_index

__all__ = [
    "_cli_fold_workspace",
    "_cli_fold",
    "_cli_merge",
    "_cli_migrate",
    "_gate_index",
    "_args_index",
    "_cli_apply",
    "_cli_verify",
    "_cli_reconcile_dnc",
    "_cli_write_dnc_cache",
    "main",
]


def _cli_fold_workspace(args: argparse.Namespace) -> int:
    try:
        result = fold_workspace(args.workspace)
    except (LedgerFormatError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(
        f"reconciled {result.companies} company ledger(s) into the workspace ledger: "
        f"{result.added} row(s) added, {result.upgraded} upgraded"
        + (f"; {len(result.failed)} could not be read" if result.failed else "")
    )
    print(
        json.dumps(
            {
                "event": "suppression_fold_workspace",
                "rows_added": result.added,
                "upgraded": result.upgraded,
                "companies": result.companies,
                "failed": list(result.failed),
            },
            sort_keys=True,
        )
    )
    return 1 if result.failed else 0


def _cli_fold(args: argparse.Namespace) -> int:
    if args.workspace is not None:
        return _cli_fold_workspace(args)
    try:
        result = fold(args.profile, args.content_root)
    except (LedgerFormatError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(
        f"folded {result.removed} old ledger file(s) into the canonical ledger: "
        f"{result.added} row(s) added, {result.upgraded} upgraded to an opt-out"
    )
    return 0


def _cli_merge(args: argparse.Namespace) -> int:
    if not args.src.is_file():
        print(f"error: {args.src} is not a file; nothing was merged", file=sys.stderr)
        return 2
    try:
        result = merge(args.src, args.dest)
    except LedgerFormatError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"merged {args.src} into {args.dest}: {result.added} added, {result.upgraded} upgraded")
    return 0


def _cli_migrate(args: argparse.Namespace) -> int:
    matched, unmatched, total = migrate(args.ledger, args.source)
    if not total:
        print(f"ledger {args.ledger} is empty or missing — nothing to migrate", file=sys.stderr)
        return 1
    print(f"migrated {args.ledger}")
    print(f"  {matched}/{total} row(s) now carry a person key")
    if unmatched:
        print(
            f"  {unmatched} row(s) kept an address-only key — not in {args.source.name}. "
            f"They still suppress by address; nothing was lost."
        )
    return 0


def _gate_index(ledger: Path) -> LedgerIndex:
    """What ``apply``/``verify`` check against (PRD-081 GE-R13, D8 re-review 1).

    A company's own ledger is read through :func:`load_suppression_index`: company ∪ workspace on a
    hosted tree, where an erased person's kept rows live, refusing on a file it cannot read. Any other
    file is read alone, except on a hosted tree, where reading it alone would miss the workspace
    ledger: refused (:class:`LedgerFormatError`)."""
    from ..prospect_paths import suppression_ledger

    path = Path(os.path.abspath(ledger))
    parents = path.parents
    if len(parents) > 4:
        try:
            if suppression_ledger(parents[3].name, parents[4]) == path:
                return load_suppression_index(parents[3].name, parents[4])
        except ValueError:  # not a profile-shaped folder: not a company's own ledger
            pass
    root = next((p for p in parents if p.name == "content"), None)
    if root is not None and _is_hosted_root(root):
        raise LedgerFormatError(
            f"{ledger} is not a company's own ledger on a hosted tree, so reading it alone would miss "
            "the workspace ledger; pass the company's sequences/.pool/suppression.csv"
        )
    return load_index(path)


def _args_index(args: argparse.Namespace) -> tuple[LedgerIndex, Path]:
    """The index ``apply``/``verify`` check against, and the ledger file it names.

    ``--profile`` names a company and the ledger is resolved here (``--content-root``, else
    ``GTM_CONTENT_ROOT``), through the one gate loader, so a caller never types the path: a
    hand-typed one was refused on a hosted tree and, where it named no file, read as empty.
    ``--ledger`` is a path and keeps :func:`_gate_index`'s rule."""
    from ..prospect_paths import suppression_ledger

    if args.profile:
        index = load_suppression_index(args.profile, args.content_root)
        return index, suppression_ledger(args.profile, args.content_root)
    return _gate_index(args.ledger), args.ledger


def _cli_apply(args: argparse.Namespace) -> int:
    try:
        ledger, path = _args_index(args)
    except ValueError as exc:  # LedgerFormatError, or a --profile that is not a bare segment
        print(f"refused: {exc}", file=sys.stderr)
        return 1
    if not ledger:
        print(
            f"suppression ledger {path} is empty or missing — refusing to run",
            file=sys.stderr,
        )
        return 1
    print(f"ledger: {len(ledger)} suppression(s)")
    for target in args.target:
        marked, total = apply(target, ledger)
        print(f"  {target.name}: {marked} marked / {total} rows")
    return 0


def _cli_verify(args: argparse.Namespace) -> int:
    try:
        ledger, _ = _args_index(args)
    except ValueError as exc:  # LedgerFormatError, or a --profile that is not a bare segment
        print(f"refused: {exc}", file=sys.stderr)
        return 1
    findings: list[str] = []
    for target in args.target:
        findings.extend(verify(target, ledger))
    if findings:
        print(f"FAIL — {len(findings)} finding(s):")
        for f in findings[:25]:
            print(f"  - {f}")
        if len(findings) > 25:
            print(f"  ... and {len(findings) - 25} more")
        return 1
    print(f"PASS — {len(ledger)} ledger entries honoured across {len(args.target)} file(s)")
    return 0


def _cli_reconcile_dnc(args: argparse.Namespace) -> int:
    raw = sys.stdin.read().strip()
    if not raw:
        print(
            "FAIL — no payload on stdin. Pipe the provider's DNC read in, e.g. the JSON from "
            "`list_dnc_lists` -> `get_dnc_items_by_id`. This command performs no network I/O "
            "of its own (§R6): the skill calls the MCP tool and pipes the result here.",
            file=sys.stderr,
        )
        return 2
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        print(f"FAIL — payload is not JSON: {exc}", file=sys.stderr)
        return 2

    emails, domains = normalize_dnc_payload(payload)
    ledger = load(args.ledger)
    findings = reconcile_dnc(ledger, emails, domains)
    claimed = sum(
        1 for r in ledger.values() if (r.reason or "").strip().lower() in PROVIDER_DNC_REASONS
    )
    if findings:
        print(f"FAIL — {len(findings)} finding(s):")
        for f in findings:
            print(f"  - {f}")
        return 1
    print(
        f"PASS — all {claimed} provider-DNC row(s) in the ledger are on the provider list "
        f"({len(emails)} email(s), {len(domains)} domain(s) read)"
    )
    return 0


def _cli_write_dnc_cache(args: argparse.Namespace) -> int:
    """Refresh the consolidate-time DNC cache from the provider's own read.

    Same stdin payload as ``reconcile-dnc`` (``list_dnc_lists`` -> ``get_dnc_items_by_id``,
    piped in by the skill; this command performs no network I/O, §R6). Writes the shape
    ``gtm_core.prospects_consolidate.suppression._load_dnc`` reads — ``{"emails",
    "domains", "fetched_at"}`` — to :func:`gtm_core.prospects_consolidate.paths.dnc_cache_path`,
    the file ``consolidate --require-dnc`` refuses when it is missing, empty, undatable or
    older than its window. Until 2026-09-24 nothing wrote that file but a hand: the loader
    documented its shape, the reconcile verb read the same payload, and the cache went stale
    between them.

    Refuses an empty read rather than writing it. An empty cache is indistinguishable
    downstream from a correct one, and the provider list has never been empty.

    Merges into the existing cache and never drops an entry: a partial or truncated read
    would otherwise un-suppress people already on it. Nothing here removes a person from
    do-not-contact (the same add-only rule as ``dnc_add``). An existing cache that cannot be
    read is refused, not replaced, because its entries could not be carried forward.
    """
    from ..prospects_consolidate.paths import dnc_cache_path

    raw = sys.stdin.read().strip()
    if not raw:
        print(
            "FAIL — no payload on stdin. Pipe the provider's DNC read in as JSON "
            "(`list_dnc_lists` -> `get_dnc_items_by_id`).",
            file=sys.stderr,
        )
        return 2
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        print(f"FAIL — payload is not JSON: {exc}", file=sys.stderr)
        return 2
    emails, domains = normalize_dnc_payload(payload)
    if not emails and not domains:
        print(
            "FAIL — the payload carried no DNC entries; refusing to write an empty cache",
            file=sys.stderr,
        )
        return 1
    out = Path(args.out) if args.out else dnc_cache_path(args.profile)
    try:
        n_emails, n_domains = write_dnc_cache(out, emails, domains)
    except DncCacheUnreadable as exc:
        print(
            f"FAIL — the existing cache cannot be read ({exc}); refusing to replace it, since "
            "its entries could not be kept. Fix or move it by hand.",
            file=sys.stderr,
        )
        return 1
    print(
        f"PASS — read {len(emails)} email(s), {len(domains)} domain(s); the cache at {out} "
        f"now holds {n_emails} email(s), {n_domains} domain(s)"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="gtm_core.suppression",
        description="Durable local suppression ledger: apply it to, or verify it against, "
        "the regenerated pool CSVs.",
    )
    sub = p.add_subparsers(dest="cmd", required=True)
    for name, fn, helptext in (
        ("apply", _cli_apply, "re-derive the suppression columns on build outputs"),
        ("verify", _cli_verify, "fail if a build output has lost a ledger suppression"),
    ):
        s = sub.add_parser(name, help=helptext)
        which = s.add_mutually_exclusive_group(required=True)
        which.add_argument(
            "--profile", help="the company whose own ledger to check against (resolved here)"
        )
        which.add_argument("--ledger", type=Path, help="a ledger file, instead of --profile")
        s.add_argument("--content-root", type=Path, dest="content_root", help="with --profile")
        s.add_argument("--target", required=True, type=Path, nargs="+")
        s.set_defaults(func=fn)

    r = sub.add_parser(
        "reconcile-dnc",
        help="fail if a dnc-optout row is not actually on the provider's DNC list "
        "(reads the provider payload as JSON on stdin; performs no network I/O)",
    )
    r.add_argument("--ledger", required=True, type=Path)
    r.set_defaults(func=_cli_reconcile_dnc)

    w = sub.add_parser(
        "write-dnc-cache",
        help="refresh the consolidate-time DNC cache from the provider's DNC read (reads the "
        "same JSON payload as reconcile-dnc on stdin; performs no network I/O)",
    )
    w.add_argument("--profile", required=True)
    w.add_argument(
        "--out",
        type=Path,
        default=None,
        help="override the cache path (default: the profile's prospects/.cache/dnc-emails.json)",
    )
    w.set_defaults(func=_cli_write_dnc_cache)

    m = sub.add_parser(
        "migrate",
        help="backfill name/company_domain onto ledger rows, so a person stays suppressed "
        "across a change of address format",
    )
    m.add_argument("--ledger", required=True, type=Path)
    m.add_argument(
        "--source",
        required=True,
        type=Path,
        help="pooled list to join on email (it carries first/last/company_domain)",
    )
    m.set_defaults(func=_cli_migrate)

    f = sub.add_parser(
        "fold",
        help="move rows from the old ledger spellings into the canonical ledger, then remove the "
        "old files (re-runnable; a file is removed only once its rows are proven held)",
    )
    f.add_argument("--profile")
    f.add_argument("--content-root", type=Path, dest="content_root")
    f.add_argument(
        "--workspace",
        type=Path,
        default=None,
        help="a hosted workspace's content root: copy every company's opt-outs into its workspace "
        "ledger (re-runnable; reports the rows it added). Instead of --profile/--content-root.",
    )
    f.set_defaults(func=_cli_fold)

    g = sub.add_parser(
        "merge",
        help="union one ledger into another, keeping the stronger reason (replaces cp -p in "
        "prospects-sync.sh); the source is only read",
    )
    g.add_argument("--from", required=True, type=Path, dest="src")
    g.add_argument("--into", required=True, type=Path, dest="dest")
    g.set_defaults(func=_cli_merge)

    args = p.parse_args(argv)
    if args.cmd in ("apply", "verify") and args.content_root and not args.profile:
        p.error("--content-root goes with --profile, not --ledger")
    if args.cmd == "fold":
        if args.workspace is not None and (args.profile or args.content_root):
            f.error("--workspace replaces --profile and --content-root")
        if args.workspace is None and not (args.profile and args.content_root):
            f.error("--profile and --content-root are both required (or --workspace)")
    return args.func(args)
