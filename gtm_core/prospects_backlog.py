"""Deterministic backlog → enrichment queue selection (the missing first half of the loop).

Resolving a named decision-maker + verified email for a backlog account has two halves.
The second half — the paid MCP person-resolution — always had a home. The FIRST half —
*which* accounts to work, in *what* order — never did: score by ICP fit, drop anyone already
resolved, keep only emailable jurisdictions. That judgment was re-done by hand every pass, so a
~900-account backlog turned into weeks of 300-at-a-time passes that each re-scored the whole set
from scratch and re-derived the same exclusions.

This module makes that half deterministic and one-shot. It reads the account universe (the
Vibe/Explorium ``imports/*.csv`` firmographic pulls), removes every account already in the
consolidated master list, gates to the profile's ``target_markets``, scores each against the
profile's ICP rubric (``knowledge/icp-scoring.toml``), and writes ONE ranked
``enrichment-queue.csv``. The agent/MCP half then just walks that queue in provider-native
batches (:func:`batches`) — Explorium's bulk enrichment takes 50 ids/request, so a whole pass is
a handful of ``fetch → enrich → export`` calls, not a hundred 5-company micro-batches.

Plumbing vs judgment, same split as the rest of gtm_core: stdlib-only, MCP-free, and holds NO
tenant facts — the cohort weights are read from the profile (CLAUDE.md tenant boundary). Re-running
is idempotent and free: an account resolved by a prior pass disappears from the next queue on its
own, so "work the misses again through a second provider" (waterfall) needs no extra state — it is
just the next :func:`select_backlog`.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import tomllib
from pathlib import Path

from gtm_core.account_relation import RelationConfigError
from gtm_core.email_compliance import normalize_market, read_target_markets
from gtm_core.icp_gates import (
    RubricGateError,
    load_strict_relations,
    matched_intent_score,
    normalise_rubric,
)
from gtm_core.icp_gates import build_queue_rows as _build_queue_rows
from gtm_core.icp_gates import business_id as _business_id
from gtm_core.icp_gates import first_int as _first_int
from gtm_core.icp_gates import merge_backlog_records as _merge_records
from gtm_core.icp_gates import print_backlog_banner as _print_banner
from gtm_core.paths import resolve_content_root, resolve_knowledge_file, resolve_profiles_root
from gtm_core.prospects_consolidate import MarketGate, _pool_dir
from gtm_core.prospects_consolidate import org_token as _org_token
from gtm_core.prospects_import import (
    _get as _import_get,
)
from gtm_core.prospects_import import (
    _parse_intent_topics,
    _segment_from_size,
    _title_market,
)

# --- schema -----------------------------------------------------------------

#: Queue columns. ``icp_backlog_score`` is deliberately NOT called ``score``.
#:
#: ``prospects_consolidate.columns`` maps an incoming column named ``score`` onto ``GTM_Score``,
#: which is the per-account QUALIFICATION verdict from ``icp-personas.md`` (a 0-12 rubric). This
#: number is a different thing on a different scale: a weighted SPEND ranking (cohort + segment +
#: intent + geo, observed 0-53) that says which account should draw the next enrichment credit.
#: While both were called ``score``, feeding a queue CSV through the consolidate/import path
#: silently rewrote one as the other — 749 rows across the 2026-07-24 and 2026-08-11 bulk runs
#: landed in published HubSpot CSVs carrying a spend ranking in the qualification column, and
#: one of those runs invented a ``Tier C`` to describe the bottom of a distribution the A/B split
#: was never shaped for. Nothing failed: the CSV schema declares ``GTM_Score`` as "numeric, no
#: denominator", so a 53 was as acceptable as a 9.
#:
#: Renamed 2026-09-04. The two scales stay distinguishable in the historical rows via
#: ``GTM_Rubric_Version`` (``2026-07-24`` = this ranker; ``2026-05-15``/blank = the rubric).
QUEUE_COLS = [
    "business_id",
    "company",
    "domain",
    "country",
    "segment",
    "industry",
    "employees_range",
    "revenue_range",
    "top_intent_score",
    "intent_topics",
    "cohort",
    "icp_backlog_score",
]


# --- rubric (profile-owned ICP weights) -------------------------------------


def rubric_path(
    profile: str,
    profiles_root: Path | None = None,
    product: str | None = None,
    overlay: str | None = None,
) -> Path:
    """Where this run's ICP weights live — overlay, then product, then profile.

    Resolved rather than constructed since 2026-09-21. It used to be a hardcoded
    ``<profile>/knowledge/icp-scoring.toml``, which made the one file that decides where
    enrichment CREDITS go the only targeting file a tenant could not vary per product or per
    experiment. Everything else about an experiment was expressible; the thing it costs money
    to get wrong was not.
    """
    root = profiles_root or resolve_profiles_root()
    return resolve_knowledge_file(root, profile, "icp-scoring.toml", product, overlay)


def load_rubric(
    profile: str,
    profiles_root: Path | None = None,
    product: str | None = None,
    overlay: str | None = None,
) -> dict:
    """Read the profile's ICP scoring rubric.

    A missing rubric is a hard error, not a silent neutral default — an unscored selection would
    spend enrichment credits in arbitrary order, the exact failure this module exists to prevent
    (mirrors :func:`read_target_markets`, which also fails closed on a missing profile fact).
    """
    path = rubric_path(profile, profiles_root, product, overlay)
    if not path.is_file():
        raise FileNotFoundError(
            f"no ICP scoring rubric for profile {profile!r} at {path}. Selection needs cohort "
            "weights — add knowledge/icp-scoring.toml (see an existing tenant profile for the shape)."
        )
    return _normalise_rubric(tomllib.loads(path.read_text(encoding="utf-8")))


def _normalise_rubric(rubric: dict) -> dict:
    """The shape the scorer reads. Shared with :func:`rubric_usable` and :mod:`gtm_core.icp_gates`."""
    return normalise_rubric(rubric)


_RUBRIC_FIX = (
    "Finding prospects needs at least one industry to rank companies by. "
    "Add one in your company settings, or ask us for a draft."
)
_EXCLUDE_FIX = (
    "The list of companies to leave out has a mistake in it. Check each entry and web address."
)
_INTENT_FIX = "The list of topics that show interest has a mistake in it. Add at least one topic, or remove the list."


def rubric_usable(path: Path) -> str | None:
    """Why the rubric at ``path`` cannot rank an account, in plain words, or None when it can.

    Usable means: the scorer can read the file (it is normalised and one empty account is scored through
    the same code a run uses, so a file that parses but would crash the scorer is not usable) and at least
    one ``[[cohort]]`` has a weight above 0 and a keyword or description keyword. The weight-0 ``general``
    cohort onboarding writes for an ICP with no industries does not count: it ranks nothing. This asks
    whether the file CAN rank, never whether the ICP is right, and it does not read the ``# DRAFT`` line.
    The reason is fixed text: the file is operator-edited and untrusted (§R5), so none of it is echoed.
    """
    if not path.is_file():
        return f"Your prospect ranking is missing. {_RUBRIC_FIX}"
    try:
        rubric = _normalise_rubric(tomllib.loads(path.read_text(encoding="utf-8")))
        score_account({}, rubric)
    except RubricGateError as exc:
        return _EXCLUDE_FIX if exc.section == "exclude" else _INTENT_FIX
    except Exception:  # noqa: BLE001 — any way the scorer cannot read it (incl. RecursionError) is "not usable"
        return f"Your prospect ranking could not be read. {_RUBRIC_FIX}"
    cohorts = rubric.get("cohort")
    for cohort in cohorts if isinstance(cohorts, list) else []:
        weight = cohort.get("weight", 0)
        if (
            isinstance(weight, int | float)
            and not isinstance(weight, bool)
            and weight > 0
            and any(
                isinstance(k, str) and k.strip()
                for field in ("keywords", "description_keywords")
                for k in cohort.get(field) or []
            )
        ):
            return None
    return f"Your prospect ranking names no industry. {_RUBRIC_FIX}"


# --- account universe -------------------------------------------------------


def _imports_dir(profile: str, content_root: Path | None) -> Path:
    root = content_root or resolve_content_root()
    return root / profile / "prospects" / "imports"


def load_resolved_org_tokens(profile: str, content_root: Path | None = None) -> set[str]:
    """Org tokens for every account we already hold a contact for (any row in the master list).

    Keyed by :func:`_org_token` (domain-first, so ``vertex.example`` and bare ``"Vertex"`` collapse)
    — the same identity key consolidation uses — so an account resolved under a slightly different
    company string is still recognised as done and never re-enriched.
    """
    master = _pool_dir(profile, content_root) / "master-list.csv"
    resolved: set[str] = set()
    if not master.exists():
        return resolved
    with master.open(newline="", encoding="utf-8", errors="ignore") as f:
        for row in csv.DictReader(f):
            tok = _org_token(row.get("company_domain", ""), row.get("company", ""))
            if tok:
                resolved.add(tok)
    return resolved


def load_backlog_accounts(
    profile: str, content_root: Path | None = None, *, strict: bool = False
) -> list[dict]:
    """Every unique account across ``imports/*.csv`` that carries a ``business_id``.

    Deduped twice: by ``business_id`` (the same account pulled into more than one import file) and
    by org token (two ids at the same root domain — e.g. a conglomerate's sub-brands). On a
    collision the rows merge and union ``intent_topics``, keeping the richest copy.

    ``strict`` controls what happens to a non-UTF-8 byte: the default (``False``, unchanged
    behaviour) repairs it silently (``errors="ignore"``), because this loader feeds
    :func:`select_backlog` and a raise here would stop real credit spend on a byte glitch.
    ``strict=True`` (used by :mod:`gtm_core.icp_check`) raises instead — a critique tool must
    refuse an unreadable row rather than skip it, because skipping LOWERS a hit count, and a
    lower count reads as "safe to add" (the failure would invert the verdict, not shrink it).
    """
    by_id: dict[str, dict] = {}
    errors = "strict" if strict else "ignore"
    for path in sorted(_imports_dir(profile, content_root).glob("*.csv")):
        with path.open(newline="", encoding="utf-8", errors=errors) as f:
            reader = csv.DictReader(f)
            if not reader.fieldnames or "business_id" not in reader.fieldnames:
                continue
            for row in reader:
                bid = _business_id(row)
                company = _import_get(row, "company")
                if not bid or not company:
                    continue
                topics = _parse_intent_topics(_import_get(row, "intent"))
                top = max((t.get("score", 0) for t in topics), default=0)
                rec = {
                    "business_id": bid,
                    "company": company,
                    "domain": _import_get(row, "domain"),
                    "country": _import_get(row, "country"),
                    "industry": _import_get(row, "industry"),
                    "description": _import_get(row, "description"),
                    "employees_range": _import_get(row, "employees_range"),
                    "revenue_range": _import_get(row, "revenue_range"),
                    "segment": _segment_from_size(_import_get(row, "employees_range")),
                    "intent_topics": topics,
                    "top_intent_score": top,
                    "org_token": _org_token(_import_get(row, "domain"), company),
                }
                by_id[bid] = _merge_records(by_id.get(bid), rec)

    by_org: dict[str, dict] = {}
    loose: list[dict] = []
    for rec in by_id.values():
        tok = rec["org_token"]
        if not tok:
            loose.append(rec)
            continue
        by_org[tok] = _merge_records(by_org.get(tok), rec)
    return list(by_org.values()) + loose


# --- scoring ----------------------------------------------------------------


def _cohort_pattern(cohort: dict, key: str) -> re.Pattern | None:
    """Word-boundary regex for a cohort's keyword list, compiled once and cached on the dict.

    `\\b<kw>\\w*` keeps deliberately short stems working (financ -> financial/financing,
    insur -> insurer/insurance) while refusing mid-word matches. Compiled lazily so a rubric
    built inline (tests, callers that skip load_rubric) behaves identically to a loaded one.
    """
    cache_key = f"_pattern__{key}"
    if cache_key not in cohort:
        keywords = [k.lower() for k in cohort.get(key, []) or []]
        cohort[cache_key] = (
            re.compile("|".join(rf"\b{re.escape(k)}\w*" for k in keywords)) if keywords else None
        )
    return cohort[cache_key]


def score_account(rec: dict, rubric: dict) -> tuple[int, str]:
    """Additive ICP score + the cohort label that fired. Deterministic: the same account and rubric
    always yield the same number, so ordering never depends on which pass looked at it."""
    # Match cohort stems against the INDUSTRY field only (NAICS-derived, reliable).
    # The free-text description is not a cohort signal: on 2026-08-11 it put 227/500 accounts
    # into capital-markets because ordinary prose says "financial year" and "we financed our
    # growth" — a senior-care provider drew the syndicated-lending case study that way. A cohort
    # that genuinely needs description evidence declares `description_keywords` (distinctive
    # multi-word phrases), which is matched separately and deliberately.
    industry = str(rec.get("industry", "")).lower()
    description = str(rec.get("description", "")).lower()
    score = 0
    cohort = ""
    for c in rubric.get("cohort", []):
        pattern = _cohort_pattern(c, "keywords")
        desc_pattern = _cohort_pattern(c, "description_keywords")
        if (pattern is not None and pattern.search(industry)) or (
            desc_pattern is not None and desc_pattern.search(description)
        ):
            score += int(c.get("weight", 0))
            cohort = c.get("name", "")
            break

    seg = rubric.get("segment", {})
    employees = _first_int(rec.get("employees_range", ""))
    if employees >= int(seg.get("enterprise_floor", 1_000_000_000)):
        score += int(seg.get("enterprise_bonus", 0))
    elif employees >= int(seg.get("midmarket_floor", 1_000_000_000)):
        score += int(seg.get("midmarket_bonus", 0))

    intent = rubric.get("intent", {})
    top = matched_intent_score(rec, rubric)
    if top >= int(intent.get("high_score", 10_000)):
        score += int(intent.get("high_bonus", 0))
    elif top >= int(intent.get("elevated_score", 10_000)):
        score += int(intent.get("elevated_bonus", 0))

    score += int(rubric["geo_bonus"].get(normalize_market(rec.get("country", "")), 0))
    return score, cohort


# --- selection --------------------------------------------------------------


def enrichment_queue_path(profile: str, content_root: Path | None = None) -> Path:
    """The one ranked queue the enrichment step reads. Hidden in ``.pool/`` with the other
    plumbing files — it is machine input, not a human-facing list."""
    return _pool_dir(profile, content_root) / "enrichment-queue.csv"


def select_backlog(
    profile: str,
    *,
    limit: int | None = None,
    include_unknown_country: bool = False,
    content_root: Path | None = None,
    profiles_root: Path | None = None,
    product: str | None = None,
    overlay: str | None = None,
) -> dict:
    """Rank the not-yet-enriched, in-market backlog and write ``enrichment-queue.csv``.

    ``include_unknown_country=False`` (default) drops accounts with a blank country from the queue:
    an un-targetable account is wasted enrichment spend. The count is always reported so the gap
    stays visible; pass ``True`` to include them (they still face the market gate at consolidation).
    """
    rubric = load_rubric(profile, profiles_root, product=product, overlay=overlay)
    relations = (
        load_strict_relations(profile, profiles_root)
        if (rubric.get("exclude") or {}).get("use_account_relations")
        else None
    )
    markets = read_target_markets(profile, profiles_root)
    gate = MarketGate(markets, strict=not include_unknown_country)
    resolved = load_resolved_org_tokens(profile, content_root)
    accounts = load_backlog_accounts(profile, content_root)

    queue, counters = _build_queue_rows(
        accounts,
        resolved=resolved,
        gate=gate,
        include_unknown_country=include_unknown_country,
        rubric=rubric,
        relations=relations,
        score_fn=score_account,
        title_market_fn=_title_market,
    )
    total_selected = len(queue)
    if limit is not None:
        queue = queue[:limit]

    out_path = enrichment_queue_path(profile, content_root)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=QUEUE_COLS)
        w.writeheader()
        w.writerows(queue)

    by_cohort: dict[str, int] = {}
    for r in queue:
        by_cohort[r["cohort"] or "(none)"] = by_cohort.get(r["cohort"] or "(none)", 0) + 1

    result = {
        "profile": profile,
        "backlog_accounts": len(accounts),
        **counters,
        "queued": len(queue),
        "total_in_market_unresolved": total_selected,
        "by_cohort": dict(sorted(by_cohort.items(), key=lambda kv: -kv[1])),
        "market_gate": ", ".join(markets),
        "rubric_version": rubric.get("rubric_version", ""),
        "queue_path": str(out_path),
        "top_preview": [
            {k: r[k] for k in ("company", "cohort", "icp_backlog_score", "country")}
            for r in queue[:15]
        ],
    }
    _print_banner(result)
    return result


def batches(
    profile: str,
    *,
    batch_size: int = 50,
    limit: int | None = None,
    content_root: Path | None = None,
) -> list[list[str]]:
    """The queue's ``business_id``s chunked for provider-native bulk enrichment (Explorium bulk
    takes 50/request). ``limit`` caps how many ids are drawn from the top of the queue before
    chunking — use it to size a pass to the per-run budget."""
    path = enrichment_queue_path(profile, content_root)
    if not path.exists():
        raise FileNotFoundError(f"no enrichment queue at {path} — run `select` first")
    with path.open(newline="", encoding="utf-8") as f:
        ids = [row["business_id"] for row in csv.DictReader(f) if row.get("business_id")]
    if limit is not None:
        ids = ids[:limit]
    return [ids[i : i + batch_size] for i in range(0, len(ids), batch_size)]


def _cli(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m gtm_core.prospects_backlog", allow_abbrev=False)
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser(
        "select",
        help="rank the in-market, unresolved backlog into enrichment-queue.csv",
        allow_abbrev=False,
    )
    s.add_argument("--profile", required=True)
    s.add_argument(
        "--product", default=None, help="product slug for product-scoped icp-scoring.toml"
    )
    s.add_argument("--limit", type=int, default=None, help="cap the queue to the top N accounts")
    s.add_argument("--overlay", default=None, help="experiment overlay slug")
    s.add_argument("--include-unknown-country", action="store_true")

    b = sub.add_parser(
        "batches",
        help="emit queued business_ids as JSON batches for bulk enrichment",
        allow_abbrev=False,
    )
    b.add_argument("--profile", required=True)
    b.add_argument("--batch-size", type=int, default=50)
    b.add_argument("--limit", type=int, default=None)

    args = ap.parse_args(argv)
    try:
        if args.cmd == "select":
            result = select_backlog(
                args.profile,
                limit=args.limit,
                include_unknown_country=args.include_unknown_country,
                product=args.product,
                overlay=args.overlay,
            )
        else:
            result = {
                "batches": batches(args.profile, batch_size=args.batch_size, limit=args.limit)
            }
    except (ValueError, FileNotFoundError, RelationConfigError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    json.dump(result, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
