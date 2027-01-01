"""AE-legible negative-ICP exclusions and scoped buyer-intent matching (PRD-111 PD-R3..PD-R5).

Pure stdlib + ``gtm_core`` only; read-only (zero writes, zero network, zero paid calls).

Extracted from ``gtm_core.prospects_backlog`` so backlog selection stays under 500 lines (§R10)
and so standard/curated ``prospect`` runs can screen individual candidates with the exact same
``[exclude]`` and ``[intent].topics`` rules via ``python -m gtm_core.icp_gates check``.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
from pathlib import Path

from .account_relation import COMPETITOR_DIRECT, REFUSE_KINDS, RelationConfigError, RelationIndex
from .account_relation_load import load_index
from .competitor_index import domain_problem, host_chain
from .email_compliance import normalize_market
from .paths import _safe_segment, resolve_knowledge_file, resolve_profiles_root

EXCLUDE_KEYS: frozenset[str] = frozenset(
    {
        "industry_keywords",
        "description_phrases",
        "domains",
        "academic_tlds",
        "use_account_relations",
    }
)
EXCLUDE_PRECEDENCE: tuple[str, ...] = (
    "account_relation",
    "domains",
    "academic_tlds",
    "industry_keywords",
    "description_phrases",
)
_HARD_DROP_RELATIONS: frozenset[str] = REFUSE_KINDS | {COMPETITOR_DIRECT}
_TLD_RE = re.compile(r"^\.[a-z0-9-]+(\.[a-z0-9-]+)*$")


class RubricGateError(ValueError):
    """Invalid ``[exclude]`` or ``[intent].topics`` block in ``icp-scoring.toml``."""

    def __init__(self, section: str, message: str) -> None:
        super().__init__(message)
        self.section = section


def normalise_topic(value: str) -> str:
    """Case-insensitive, whitespace-collapsed topic key for exact scoped intent matching."""
    return " ".join(str(value or "").strip().lower().split())


def merge_intent_topics(first: list[dict], second: list[dict]) -> list[dict]:
    """Union two intent-topic lists, retaining the maximum score per normalized topic."""
    merged: dict[str, dict] = {}
    for item in (*(first or []), *(second or [])):
        if not isinstance(item, dict):
            continue
        raw_topic = str(item.get("topic") or "").strip()
        key = normalise_topic(raw_topic)
        if not key:
            continue
        score = int(item.get("score") or 0)
        prev = merged.get(key)
        if prev is None or score > int(prev.get("score") or 0):
            merged[key] = {"topic": raw_topic, "score": score}
    return sorted(merged.values(), key=lambda t: (-int(t.get("score") or 0), t["topic"].lower()))


def first_int(s: str) -> int:
    """First number in a band string — the range's lower bound (``'500-999' -> 500``)."""
    m = re.search(r"\d+", (s or "").replace(",", ""))
    return int(m.group()) if m else 0


def business_id(row: dict) -> str:
    for key in ("business_id", "id"):
        v = (row.get(key) or "").strip()
        if v:
            return v
    return ""


def merge_backlog_records(prev: dict | None, rec: dict) -> dict:
    """Merge duplicate backlog rows, retaining the richer copy and unioning all intent_topics."""
    if prev is None:
        return rec
    merged_topics = merge_intent_topics(
        prev.get("intent_topics") or [], rec.get("intent_topics") or []
    )
    pick_rec = rec["top_intent_score"] > prev["top_intent_score"]
    winner = dict(rec if pick_rec else prev)
    other = prev if pick_rec else rec
    for key in ("domain", "country", "industry", "description", "employees_range", "revenue_range"):
        if not winner.get(key) and other.get(key):
            winner[key] = other[key]
    winner["intent_topics"] = merged_topics
    winner["top_intent_score"] = max((int(t.get("score") or 0) for t in merged_topics), default=0)
    return winner


def format_intent_topics(topics: list[dict]) -> str:
    ranked = sorted(topics or [], key=lambda t: t.get("score", 0), reverse=True)
    return ";".join(f"{t.get('topic', '')}:{t.get('score', 0)}" for t in ranked if t.get("topic"))


def build_queue_rows(
    accounts: list[dict],
    *,
    resolved: set[str],
    gate: object,
    include_unknown_country: bool,
    rubric: dict,
    relations: RelationIndex | None,
    score_fn,
    title_market_fn,
) -> tuple[list[dict], dict]:
    """Filter unresolved, in-market, non-excluded accounts and build sorted queue rows + counters."""
    already_resolved = out_of_market = unknown_country = excluded_skipped = 0
    excluded_by_reason: dict[str, int] = {}
    excluded_by_rule: dict[str, int] = {}
    queue: list[dict] = []
    for rec in accounts:
        if rec["org_token"] in resolved:
            already_resolved += 1
            continue
        country = rec.get("country", "")
        blank = not country.strip()
        if blank:
            unknown_country += 1
        if gate.blocks(country) and not (blank and include_unknown_country):  # type: ignore[attr-defined]
            out_of_market += 1
            continue
        hit = exclude_reason(rec, rubric, relations=relations)
        if hit is not None:
            reason_bucket, rule_label = hit
            excluded_skipped += 1
            excluded_by_reason[reason_bucket] = excluded_by_reason.get(reason_bucket, 0) + 1
            rule_key = f"{reason_bucket}:{rule_label}"
            excluded_by_rule[rule_key] = excluded_by_rule.get(rule_key, 0) + 1
            continue
        score, cohort = score_fn(rec, rubric)
        row = {
            k: rec[k]
            for k in (
                "business_id",
                "company",
                "domain",
                "segment",
                "industry",
                "employees_range",
                "revenue_range",
            )
        }
        row.update(
            country=title_market_fn(country),
            top_intent_score=matched_intent_score(rec, rubric),
            intent_topics=format_intent_topics(rec["intent_topics"]),
            cohort=cohort,
            icp_backlog_score=score,
        )
        queue.append(row)
    queue.sort(
        key=lambda r: (-r["icp_backlog_score"], -r["top_intent_score"], r["company"].lower())
    )
    counters = {
        "already_resolved_skipped": already_resolved,
        "out_of_market_skipped": out_of_market,
        "unknown_country": unknown_country,
        "excluded_skipped": excluded_skipped,
        "excluded_by_reason": dict(sorted(excluded_by_reason.items(), key=lambda kv: -kv[1])),
        "excluded_by_rule": dict(sorted(excluded_by_rule.items(), key=lambda kv: -kv[1])),
    }
    return queue, counters


def print_backlog_banner(result: dict) -> None:
    excl = result.get("excluded_skipped", 0)
    excl_part = f" · {excl} excluded" if excl else ""
    print(
        f"queue[{result['profile']}]: {result['queued']} to enrich · "
        f"{result['already_resolved_skipped']} already-resolved skipped · "
        f"{result['out_of_market_skipped']} out-of-market skipped "
        f"({result['unknown_country']} unknown-country){excl_part} · gate: {result['market_gate']}",
        file=sys.stderr,
    )
    if result["queued"] == 0 and excl > 0:
        top_rules = ", ".join(
            f"{k} ({v})" for k, v in list((result.get("excluded_by_rule") or {}).items())[:3]
        )
        print(
            f"warning[{result['profile']}]: 0 accounts queued and {excl} excluded by [exclude] "
            f"({top_rules}) — review icp-scoring.toml [exclude] rules if this looks too broad.",
            file=sys.stderr,
        )


def _validate_string_list(
    raw: object, *, section: str, field: str, allow_empty: bool = True
) -> list[str]:
    if not isinstance(raw, list):
        raise RubricGateError(section, f"[{section}].{field} must be a list of strings")
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            raise RubricGateError(section, f"[{section}].{field} items must be non-blank strings")
        out.append(item.strip())
    if not allow_empty and not out:
        raise RubricGateError(section, f"[{section}].{field} must not be empty when declared")
    return out


def _normalise_exclude(raw_exclude: object) -> dict:
    if raw_exclude is None:
        return {}
    if not isinstance(raw_exclude, dict):
        raise RubricGateError("exclude", "[exclude] must be a TOML table")
    unknown = sorted(set(raw_exclude) - EXCLUDE_KEYS)
    if unknown:
        raise RubricGateError(
            "exclude",
            f"[exclude] has unknown key(s): {', '.join(unknown)} (allowed: {', '.join(sorted(EXCLUDE_KEYS))})",
        )
    out: dict = {}
    for field in ("industry_keywords", "description_phrases"):
        if field in raw_exclude:
            out[field] = [
                k.lower()
                for k in _validate_string_list(raw_exclude[field], section="exclude", field=field)
            ]
    if "domains" in raw_exclude:
        domains: list[str] = []
        for raw_dom in _validate_string_list(
            raw_exclude["domains"], section="exclude", field="domains"
        ):
            host, problem = domain_problem(raw_dom)
            if not host:
                raise RubricGateError("exclude", f"[exclude].domains entry {raw_dom!r} {problem}")
            domains.append(host)
        out["domains"] = domains
    if "academic_tlds" in raw_exclude:
        tlds: list[str] = []
        for raw_tld in _validate_string_list(
            raw_exclude["academic_tlds"], section="exclude", field="academic_tlds"
        ):
            norm = raw_tld.lower() if raw_tld.startswith(".") else "." + raw_tld.lower()
            if not _TLD_RE.match(norm):
                raise RubricGateError(
                    "exclude",
                    f"[exclude].academic_tlds entry {raw_tld!r} is not a valid dotted TLD",
                )
            tlds.append(norm)
        out["academic_tlds"] = tlds
    if "use_account_relations" in raw_exclude:
        flag = raw_exclude["use_account_relations"]
        if not isinstance(flag, bool):
            raise RubricGateError(
                "exclude", "[exclude].use_account_relations must be a boolean (true or false)"
            )
        out["use_account_relations"] = flag
    return out


def normalise_rubric(rubric: dict) -> dict:
    """Validate and normalize an ``icp-scoring.toml`` dictionary in place."""
    for cohort in rubric.get("cohort", []):
        cohort["keywords"] = [k.lower() for k in cohort.get("keywords", [])]
    rubric.setdefault("segment", {})
    raw_intent = rubric.get("intent")
    if raw_intent is None:
        rubric["intent"] = {}
    elif not isinstance(raw_intent, dict):
        raise RubricGateError("intent", "[intent] must be a TOML table")
    else:
        if "topics" in raw_intent:
            topics = _validate_string_list(
                raw_intent["topics"], section="intent", field="topics", allow_empty=False
            )
            raw_intent["topics"] = topics
            raw_intent["_topics_norm"] = frozenset(normalise_topic(t) for t in topics)
    if "exclude" in rubric:
        rubric["exclude"] = _normalise_exclude(rubric["exclude"])
    else:
        rubric["exclude"] = {}
    rubric["geo_bonus"] = {normalize_market(k): v for k, v in rubric.get("geo_bonus", {}).items()}
    return rubric


def _validate_competitors_strict(profile: str, profiles_root: Path) -> None:
    path = profiles_root / _safe_segment(profile, "profile") / "knowledge" / "competitors.toml"
    if not path.is_file():
        return
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, OSError, UnicodeDecodeError) as exc:
        raise RelationConfigError(f"competitors.toml: cannot be parsed: {exc}") from exc
    entries = data.get("competitor", [])
    if not isinstance(entries, list):
        raise RelationConfigError("competitors.toml: `competitor` must be an array of tables")
    for idx, entry in enumerate(entries, start=1):
        if not isinstance(entry, dict):
            raise RelationConfigError(f"competitors.toml: competitor #{idx} is not a table")
        name = entry.get("name")
        if not isinstance(name, str) or not name.strip():
            raise RelationConfigError(
                f"competitors.toml: competitor #{idx} needs a non-blank `name`"
            )
        raw_domains = entry.get("domains")
        if raw_domains is None:
            continue
        if not isinstance(raw_domains, list):
            raise RelationConfigError(f"competitors.toml: {name!r} `domains` must be a list")
        for dom in raw_domains:
            if not isinstance(dom, str):
                raise RelationConfigError(
                    f"competitors.toml: {name!r} domain {dom!r} must be a string"
                )
            host, problem = domain_problem(dom)
            if not host:
                raise RelationConfigError(f"competitors.toml: {name!r} domain {dom!r} {problem}")


def load_strict_relations(profile: str, profiles_root: Path | None = None) -> RelationIndex:
    """Load ``regulators.toml`` + ``competitors.toml`` fail-closed (raising ``RelationConfigError``)."""
    root = profiles_root or resolve_profiles_root()
    _validate_competitors_strict(profile, root)
    return load_index(profile, profiles_root=root)


def _collect_hosts(domain: str, email: str) -> list[str]:
    email_host = email.rsplit("@", 1)[1].strip() if "@" in email else ""
    hosts = list(host_chain(domain))
    for eh in host_chain(email_host):
        if eh not in hosts:
            hosts.append(eh)
    return hosts


def exclude_reason(
    rec: dict,
    rubric: dict,
    *,
    relations: RelationIndex | None = None,
) -> tuple[str, str] | None:
    """Return ``(reason_bucket, rule_label)`` for the first matching ``[exclude]`` rule, or ``None``.

    Precedence is fixed: ``account_relation`` -> ``domains`` -> ``academic_tlds`` ->
    ``industry_keywords`` -> ``description_phrases``. ``HOLD_KINDS`` and ``competitor-adjacent``
    are never dropped.
    """
    exclude = rubric.get("exclude") or {}
    if not exclude:
        return None
    company = str(rec.get("company") or "")
    domain = str(rec.get("domain") or "")
    email = str(rec.get("email") or "")

    if exclude.get("use_account_relations") and relations is not None:
        rel = relations.classify(company, domain, email)
        if rel is not None and rel.kind in _HARD_DROP_RELATIONS:
            return ("account_relation", rel.kind)

    hosts = _collect_hosts(domain, email)
    excluded_domains = set(exclude.get("domains") or ())
    for h in hosts:
        if h in excluded_domains:
            return ("domains", h)

    for h in hosts:
        for tld in exclude.get("academic_tlds") or ():
            if h.endswith(tld):
                return ("academic_tlds", tld)

    industry = str(rec.get("industry") or "").lower()
    for kw in exclude.get("industry_keywords") or ():
        if re.search(rf"(?<!\w){re.escape(kw)}\w*", industry):
            return ("industry_keywords", kw)

    description = str(rec.get("description") or "").lower()
    for phrase in exclude.get("description_phrases") or ():
        if re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", description):
            return ("description_phrases", phrase)

    return None


def matched_intent_score(rec: dict, rubric: dict) -> int:
    """Return the account's intent score, scoped to ``[intent].topics`` when declared."""
    intent = rubric.get("intent") or {}
    if "topics" not in intent:
        return int(rec.get("top_intent_score") or 0)
    allowed = intent.get("_topics_norm")
    if allowed is None:
        allowed = frozenset(normalise_topic(t) for t in intent.get("topics") or ())
    best = 0
    for item in rec.get("intent_topics") or ():
        if not isinstance(item, dict):
            continue
        if normalise_topic(str(item.get("topic") or "")) in allowed:
            score = int(item.get("score") or 0)
            if score > best:
                best = score
    return best


def check_candidate(
    profile: str,
    *,
    domain: str = "",
    company: str = "",
    industry: str = "",
    description: str = "",
    email: str = "",
    profiles_root: Path | None = None,
    product: str | None = None,
    overlay: str | None = None,
) -> dict:
    """Screen a single prospect candidate against ``icp-scoring.toml`` ``[exclude]`` rules."""
    root = profiles_root or resolve_profiles_root()
    path = resolve_knowledge_file(
        root, profile, "icp-scoring.toml", product=product, overlay=overlay
    )
    if not path.is_file():
        raise FileNotFoundError(f"no ICP scoring rubric for profile {profile!r} at {path}")
    rubric = normalise_rubric(tomllib.loads(path.read_text(encoding="utf-8")))
    relations = (
        load_strict_relations(profile, root)
        if (rubric.get("exclude") or {}).get("use_account_relations")
        else None
    )
    hit = exclude_reason(
        {
            "company": company,
            "domain": domain,
            "industry": industry,
            "description": description,
            "email": email,
        },
        rubric,
        relations=relations,
    )
    return {
        "profile": profile,
        "excluded": hit is not None,
        "reason": hit[0] if hit else None,
        "rule": hit[1] if hit else None,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m gtm_core.icp_gates",
        description="Evaluate negative-ICP [exclude] rules against a candidate account (read-only).",
        allow_abbrev=False,
    )
    sub = parser.add_subparsers(dest="cmd", required=True)
    chk = sub.add_parser("check", allow_abbrev=False)
    chk.add_argument("--profile", required=True)
    for flag in ("--product", "--overlay", "--profiles-root"):
        chk.add_argument(flag, default=None)
    for flag in ("--domain", "--company", "--industry", "--description", "--email"):
        chk.add_argument(flag, default="")
    args = parser.parse_args(argv)
    root = (
        Path(args.profiles_root).expanduser().resolve()
        if args.profiles_root
        else resolve_profiles_root()
    )
    try:
        res = check_candidate(
            args.profile,
            domain=args.domain,
            company=args.company,
            industry=args.industry,
            description=args.description,
            email=args.email,
            profiles_root=root,
            product=args.product,
            overlay=args.overlay,
        )
    except (FileNotFoundError, RelationConfigError, ValueError, tomllib.TOMLDecodeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
