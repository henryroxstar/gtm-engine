"""Signal classification, supply profile and intent feeds/profile.

Split from cells.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import csv
from pathlib import Path

from gtm_core.linters.outreach import seat_of
from gtm_core.list_fit import role_fit
from gtm_core.paths import _safe_segment
from gtm_core.prospects_consolidate import _prospects_dir

from .identity import UNKNOWN, _resolver_overlay, load_cell_map

__all__ = [
    "_SIGNAL_KINDS",
    "classify_signal",
    "supply_profile",
    "INTENT_FEEDS",
    "intent_profile",
]


#: Coarse classification of a "why now" clause, so a reader can see WHAT KIND of reason
#: each email opens on rather than being told they all carry one. Keyword-matched and
#: deliberately coarse — the split that matters is *event* (something happened on a date)
#: vs *capability* (a durable description of what the company does), because only the
#: first decays and only the first justifies "why now".
_SIGNAL_KINDS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("funding", "event", ("raised", "raises", "funding", "seed round", "series ", "secures $")),
    ("leadership", "event", ("appoints", "appointed", "names ", "hires", "joins as")),
    ("partnership", "event", ("partners", "partnership", "teams up", "collaborat")),
    ("m&a", "event", ("acquires", "acquired", "acquisition", "merges")),
    ("certification", "event", ("iso ", "soc 2", "certified", "certification", "accredit")),
    ("expansion", "event", ("expands", "opens ", "launches in", "enters the")),
    ("launch", "event", ("launch", "ships", "releases", "unveils", "rolls out", "introduc")),
)


def classify_signal(clause: str) -> tuple[str, str]:
    """``(kind, shape)`` for one why-now clause. ``shape`` is ``event`` or ``capability``.

    A capability clause ("X runs an agent that screens resumes") is durable and true
    next quarter; an event clause ("X raised a Series B") decays. Both are legitimate
    openers, but they are not the same claim, and a campaign that describes itself as
    event-led should be able to see which it actually shipped.
    """
    low = (clause or "").strip().lower()
    if not low:
        return ("none", "none")
    for kind, shape, cues in _SIGNAL_KINDS:
        if any(c in low for c in cues):
            return (kind, shape)
    return ("capability", "capability")


def supply_profile(profile: str, content_root: Path | None = None) -> dict:
    """Who is enrolled, cut the ways a reader actually asks: by country, by seat, and by
    the kind of reason each email opens on.

    Also returns the titles the seat resolver could not place. That list is the answer to
    "why are so many unknown?", and it is usually a *resolver* gap rather than a data gap:
    the linter's cue lists cover fewer seats than a tenant's own voice guide defines, so a
    perfectly ordinary title lands in "unknown" and the persona gate then stays silent on it.
    """
    base = _prospects_dir(profile, content_root) / "sequences"
    countries: dict[str, int] = {}
    fits: dict[str, int] = {}
    supp = 0
    q_sendable = 0
    supp_reasons: dict[str, int] = {}
    seats: dict[str, int] = {}
    unplaced: dict[str, int] = {}
    signals: dict[str, dict] = {}
    total = 0

    for src in load_cell_map(profile, content_root):
        csv_path = base / _safe_segment(src["csv"], "csv")
        if not csv_path.is_file():
            continue
        with csv_path.open(newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                total += 1
                country = (row.get("country") or "unknown").strip() or "unknown"
                countries[country] = countries.get(country, 0) + 1
                title = (row.get("title") or "").strip()
                seat = seat_of(title, profile, overlay=_resolver_overlay(src))
                seats[seat or UNKNOWN] = seats.get(seat or UNKNOWN, 0) + 1
                if not seat and title:
                    unplaced[title] = unplaced.get(title, 0) + 1
                suppressed = bool((row.get("suppression") or "").strip())
                if suppressed:
                    supp += 1
                    supp_reasons[(row.get("suppression") or "").strip().split(":")[0]] = (
                        supp_reasons.get((row.get("suppression") or "").strip().split(":")[0], 0)
                        + 1
                    )
                fit = role_fit(title)
                fits[fit] = fits.get(fit, 0) + 1
                if not suppressed and fit == "in":
                    q_sendable += 1
                kind, shape = classify_signal(row.get("signal_clause") or "")
                bucket = signals.setdefault(kind, {"kind": kind, "shape": shape, "n": 0})
                bucket["n"] += 1

    def _sorted(d):
        return [{"name": k, "n": v} for k, v in sorted(d.items(), key=lambda kv: -kv[1])]

    sig = sorted(signals.values(), key=lambda s: -s["n"])
    return {
        "total": total,
        "countries": _sorted(countries),
        "seats": _sorted(seats),
        "unplaced_titles": _sorted(unplaced)[:25],
        "unplaced_total": sum(unplaced.values()),
        "unplaced_distinct": len(unplaced),
        "signals": sig,
        # Role fit from the repo's own pre-enrolment gate. "unclear" is NOT a soft pass —
        # it means nobody has read that title yet — so targets are stated on "in" only.
        "qualified": fits.get("in", 0),
        # The number that actually matters: role-fit AND not suppressed. Targets are set
        # on this. Reporting only "qualified" credits the campaign with people a later
        # signal-quality pass already ruled unmailable.
        "qualified_sendable": q_sendable,
        "suppressed": supp,
        "sendable": total - supp,
        "suppression_reasons": [
            {"reason": k, "n": v} for k, v in sorted(supp_reasons.items(), key=lambda kv: -kv[1])
        ],
        "unclear": fits.get("unclear", 0),
        "not_qualified": fits.get("out", 0),
        "event_shaped": sum(s["n"] for s in sig if s["shape"] == "event"),
        "capability_shaped": sum(s["n"] for s in sig if s["shape"] == "capability"),
    }


#: Buyer-intent feeds this pipeline can source, and whether a feed is company-level or
#: person-level. Listing the full roster — not only what happens to be present — is the
#: point: a reader cannot tell "we have no hiring signal on this list" from "hiring signal
#: does not exist as a concept here" unless both are shown.
INTENT_FEEDS = (
    ("vibe-topic", "Vibe / Bombora topic intent", "company", "surging research on a topic"),
    (
        "rr-intentsify",
        "RocketReach / Intentsify topic intent",
        "company",
        "surging research on a topic",
    ),
    ("rr-news", "RocketReach news signal", "company", "a published company event"),
    ("rr-hiring", "RocketReach hiring signal", "company", "roles being opened"),
    ("job-change", "Job-change timing (new in role)", "person", "recently started the job"),
)


def _accumulate_intent(
    rec: dict,
    scores: list[float],
    feeds: dict[str, int],
    topics: dict[str, dict],
    paths: dict[str, int],
    new_in_role: dict[str, int],
) -> None:
    if isinstance(rec.get("score"), (int, float)):
        scores.append(float(rec["score"]))
    raw = rec.get("intent_feeds")
    for f in raw if isinstance(raw, list) else ([raw] if raw else []):
        feeds[str(f)] = feeds.get(str(f), 0) + 1
    raw = rec.get("intent_topics")
    for t in raw if isinstance(raw, list) else ([raw] if raw else []):
        name = str(t.get("topic") if isinstance(t, dict) else t).strip()
        if not name:
            continue
        b = topics.setdefault(name, {"topic": name, "n": 0, "scores": []})
        b["n"] += 1
        if isinstance(t, dict) and isinstance(t.get("score"), (int, float)):
            b["scores"].append(float(t["score"]))
    p = str(rec.get("qualification_path") or "unrecorded")
    paths[p] = paths.get(p, 0) + 1
    nir = rec.get("new_in_role")
    new_in_role["unknown" if nir is None else ("true" if nir else "false")] += 1


def intent_profile(profile: str, content_root: Path | None = None) -> dict:
    """What buyer-intent evidence stands behind the enrolled list, and for how much of it.

    The enrolment CSVs carry no intent columns, so this joins each enrolled person back to
    the prospect pool (``prospects/latest.json``). Two properties make the result honest
    rather than flattering:

    * **Coverage is reported, not assumed.** A person who cannot be traced back to a pool
      record has *no* known ICP score or intent, and is counted as such instead of being
      dropped from the denominator.
    * **The join is company-level.** Enrolled addresses almost never match the pool's own
      contact address, so the fallback is the company domain. Topic intent is a
      company-level measure anyway, so that is sound for intent and score — but it means
      an intent reading describes the person's *employer*, never the person.
    """
    import json as _json

    base = _prospects_dir(profile, content_root)
    pool_path = base / "latest.json"
    pool: list[dict] = []
    if pool_path.is_file():
        try:
            doc = _json.loads(pool_path.read_text(encoding="utf-8"))
            pool = doc.get("items", []) if isinstance(doc, dict) else (doc or [])
        except (OSError, ValueError):
            pool = []

    by_email: dict[str, dict] = {}
    by_domain: dict[str, dict] = {}
    for it in pool:
        if not isinstance(it, dict):
            continue
        e = str(it.get("contact_email") or "").strip().lower()
        if e:
            by_email.setdefault(e, it)
        d = str(it.get("domain") or "").strip().lower()
        if d:
            by_domain.setdefault(d, it)

    seq_dir = base / "sequences"
    total = matched = 0
    scores: list[float] = []
    feeds: dict[str, int] = {}
    topics: dict[str, dict] = {}
    paths: dict[str, int] = {}
    new_in_role = {"true": 0, "false": 0, "unknown": 0}

    for src in load_cell_map(profile, content_root):
        csv_path = seq_dir / _safe_segment(src["csv"], "csv")
        if not csv_path.is_file():
            continue
        with csv_path.open(newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                total += 1
                email = (row.get("email") or "").strip().lower()
                rec = by_email.get(email) or by_domain.get(
                    (row.get("company_domain") or "").strip().lower()
                )
                if not rec:
                    continue
                matched += 1
                _accumulate_intent(rec, scores, feeds, topics, paths, new_in_role)

    for b in topics.values():
        b["avg_score"] = round(sum(b["scores"]) / len(b["scores"]), 1) if b["scores"] else None
        b.pop("scores")

    present = set(feeds)
    return {
        "total": total,
        "matched": matched,
        "unmatched": total - matched,
        "score_n": len(scores),
        "score_min": min(scores) if scores else None,
        "score_max": max(scores) if scores else None,
        "score_avg": round(sum(scores) / len(scores), 1) if scores else None,
        "feeds": [
            {
                "key": k,
                "label": label,
                "level": level,
                "means": means,
                "n": feeds.get(k, 0),
                "present": k in present,
            }
            for k, label, level, means in INTENT_FEEDS
        ],
        "topics": sorted(topics.values(), key=lambda t: -t["n"])[:12],
        "paths": [{"name": k, "n": v} for k, v in sorted(paths.items(), key=lambda kv: -kv[1])],
        "new_in_role": new_in_role,
    }
