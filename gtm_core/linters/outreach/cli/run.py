"""Pack/render lint runs and the CLI main.

Split from cli.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
from pathlib import Path

from gtm_core.finding_budget import budget_verdict, render_budget

from ..driver import _craft_report, _report, _write_qa_record, lint_merge_render
from ..model import ALL_RULE_IDS, RULES_VERSION, Violation
from ..parse import (
    DEFAULT_FIELD_LABELS,
    _load_bans,
    _load_domain_aliases,
    _load_premise_vocab,
    parse_followup,
    parse_spec,
)
from ..rules_batch import (
    lint_body_homogeneity,
    lint_formatted_pack,
    lint_subject_homogeneity,
    lint_tracker_csv,
)
from .parser import _load_registry, _notice_retired_flags, _scoped, _source_ctx, build_parser
from .selftests import selftest

__all__ = [
    "_run_pack",
    "_run_render",
    "main",
]


def _run_pack(ap: argparse.ArgumentParser, args: argparse.Namespace) -> int:
    if not args.pack and not args.csv and not args.batch:
        ap.error("pack path, --batch or --csv required")

    kw = {
        "extra_bans": _load_bans(args.ban_file),
        "signoff": args.signoff,
        "case_studies": _load_bans(args.case_study_file),
        "banned_stems": _load_bans(args.stem_file),
        # Loaded once and shared by the single-pack and the --batch loop, so a batch cannot
        # silently run a narrower gate than the same packs linted one at a time.
        "registry": _load_registry(args.profile, args.product),
    }
    _notice_retired_flags(args)
    violations: list[Violation] = []
    if args.pack:
        violations += lint_formatted_pack(
            Path(args.pack).read_text(encoding="utf-8"), args.format, **kw
        )[0]
    if args.batch:
        # Each entry is a literal path or a glob. Python's glob has no brace expansion, so an
        # unexpanded "{a,b}" would silently match nothing — resolve explicit paths directly.
        seen: dict[str, Path] = {}
        for pat in args.batch:
            p = Path(pat)
            for hit in [p] if p.is_file() else sorted(Path().glob(pat)):
                seen[str(hit)] = hit
        paths = [seen[k] for k in sorted(seen)]
        if not paths:
            print(f"no files matched {args.batch!r} (brace globs are not expanded — pass paths)")
            return 1
        subjects: list[tuple[str, str]] = []
        bodies: list[tuple[str, str]] = []
        fu_subjects: list[tuple[str, str]] = []
        fu_bodies: list[tuple[str, str]] = []
        for p in paths:
            vs, blocks = lint_formatted_pack(p.read_text(encoding="utf-8"), args.format, **kw)
            violations += [Violation(x.level, f"{p.name}:{x.email}", x.rule, x.detail) for x in vs]
            subjects += [(p.name, b.subject) for b in blocks]
            bodies += [(p.name, b.body) for b in blocks]
            fu = parse_followup(p.read_text(encoding="utf-8"))
            if fu:
                fu_subjects.append((p.name, fu[0]))
                fu_bodies.append((p.name, fu[1]))
        shared = _load_bans(args.shared_phrase_file)
        violations += lint_subject_homogeneity(subjects)
        violations += lint_body_homogeneity(bodies, shared_phrases=shared)
        violations += [
            Violation(v.level, "BATCH-followup", v.rule, v.detail)
            for v in lint_subject_homogeneity(fu_subjects)
            + lint_body_homogeneity(fu_bodies, shared_phrases=shared)
        ]
        print(f"linted {len(paths)} pack(s) from {args.batch!r}\n")
    if args.csv:
        violations += lint_tracker_csv(Path(args.csv))

    errors = [x for x in violations if x.level == "ERROR"]
    warns = [x for x in violations if x.level != "ERROR"]

    # Errors always enumerate: they block, so every one has to be actionable.
    for x in errors:
        print(x)

    # Warnings are budgeted. Past the budget this prints rates and exemplars instead of a
    # wall, and BLOCKS — because a wall of warnings is read as "noisy but fine" and the
    # findings that mattered go out with the batch. 388 of them once did exactly that.
    verdict = budget_verdict(
        [f"{x.rule}: {x.detail}" for x in warns],
        denominator=max(len(warns), 1),
        acked=tuple(args.ack),
        budget=args.budget,
    )
    if verdict.enumerable:
        for x in warns:
            print(x)
    else:
        print(render_budget(verdict, unit="warning"))

    print(f"\n{len(errors)} error(s), {len(warns)} warning(s) — rules {RULES_VERSION}")
    return 1 if (errors or verdict.blocked) else 0


def _run_render(ap: argparse.ArgumentParser, args: argparse.Namespace) -> int:
    # `--craft-report` reads the TEMPLATE only, so requiring a CSV it never opens made the
    # one mode an author runs BEFORE editing the copy the one mode that needs the send list.
    # `--anchor-report` genuinely needs rows (it scores every render), so the check stays there.
    if not args.spec or (not args.csv and not args.craft_report):
        ap.error("spec path is required, and --csv for everything but --craft-report")

    spec_header_text = Path(args.spec).read_text(encoding="utf-8")
    touches = parse_spec(spec_header_text)
    if not args.signoff:
        m = re.search(r"^Sign-off:\s*(\S+)", spec_header_text, re.MULTILINE)
        args.signoff = m.group(1) if m else "Alex"
    if args.craft_report and not args.csv:
        return _craft_report(touches)
    with Path(args.csv).open(encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))

    # A suppressed row is not being sent, so linting it reports defects nobody can act on
    # and — worse — keeps a gate red for copy that will never render. `account_integrity`
    # already reads the column this way (`--ignore-suppressed`); this makes the copy gate
    # agree with it. Reported, never silent: a shrinking send list is a fact the operator
    # must see next to the PASS.
    suppressed = [r for r in rows if (r.get("suppression") or "").strip()]
    if suppressed:
        rows = [r for r in rows if not (r.get("suppression") or "").strip()]
        print(
            f"skipping {len(suppressed)} suppressed row(s); linting {len(rows)} live",
            file=sys.stderr,
        )

    if args.craft_report:
        return _craft_report(touches)

    _notice_retired_flags(args)
    labels = tuple(_load_bans(args.fields)) if args.fields else DEFAULT_FIELD_LABELS
    violations, stats = lint_merge_render(
        touches,
        rows,
        signoff=args.signoff,
        extra_bans=_load_bans(args.ban_file),
        case_studies=_load_bans(args.case_study_file),
        banned_stems=_load_bans(args.stem_file),
        field_labels=labels,
        spec_text=spec_header_text,
        premise_vocab=(
            _load_premise_vocab(args.profile, _scoped(args.profile, args.product))
            if args.profile
            else None
        ),
        domain_aliases=(_load_domain_aliases(args.profile) if args.profile else None),
        require_dated_opener=args.require_dated_opener,
        registry=_load_registry(args.profile, args.product),
        source_ctx=_source_ctx(args.profile, args.product),
        profile=args.profile,
    )
    rc = _report(violations, stats, show=args.show, daily_cap=args.daily_cap)
    if args.json_out:
        _write_qa_record(
            Path(args.json_out),
            violations,
            stats,
            spec=args.spec,
            csv_path=args.csv,
            sequence_id=args.sequence_id or "",
            verdict="FAIL" if rc else "PASS",
        )
    return rc


def main(argv: list[str] | None = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)

    if args.selftest:
        return selftest()
    if args.list_rules:
        text = "\n".join(ALL_RULE_IDS) + "\n"
        if args.list_rules == "-":
            print(text, end="")
            return 0
        out = Path(args.list_rules)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print(f"wrote {len(ALL_RULE_IDS)} rule name(s) to {out}")
        return 0
    if args.mode == "pack":
        return _run_pack(ap, args)
    if args.mode == "render":
        return _run_render(ap, args)
    ap.error("choose a mode: `pack` or `render` (or pass --selftest / --list-rules)")
    return 2
