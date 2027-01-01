"""Signal-content render rules: uniqueness, contradiction, agent homonym, personalisation, relevance, divergence.

Split from rules_render.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import re

from gtm_core.merge_hygiene import (
    signal_clause,
    signal_is_event,
    signal_on_topic,
    signal_stray_digits,
)

from ..model import Touch, Violation
from ..parse import TAG_TO_COLUMN, render

__all__ = [
    "MIN_UNIQUE_SHARE",
    "_unique_share",
    "_SIGNAL_CONTRADICTION_RE",
    "_AGENT_HOMONYM_RE",
    "_AI_MARKER_RE",
    "lint_signal_agent_homonym",
    "lint_signal_contradiction",
    "lint_touch_personalisation",
    "lint_signal_relevance",
    "lint_same_company_divergence",
]


# A touch must carry at least this share of recipient-derived words. Measured 2026-08-19
# on the Run-500 specs: touch 1 was 19-20% recipient-unique and touches 2 and 3 were 3-4%
# each, because the only thing varying in them was {{Company}} substituted twice. 453
# people received a byte-identical step 2. One forward between two recipients ends the
# campaign, and no other rule sees it: every individual render lints clean, and the
# batch-level 6-gram ceiling in `rules_batch` compares FILES in a run, not touches
# in a sequence.
MIN_UNIQUE_SHARE = 0.10


def _unique_share(touch: Touch, rows: list[dict]) -> float:
    """Share of a rendered touch's words that come from the recipient's own row.

    Measured against the mean rendered length rather than any one row, so a single verbose
    clause cannot flatter the whole touch.
    """
    total = uniq = 0.0
    for r in rows:
        body = render(touch.body, r)
        words = len(re.findall(r"[A-Za-z'’-]+", body))
        if not words:
            continue
        filled = 0
        for tag, col in TAG_TO_COLUMN.items():
            hits = len(re.findall(r"\{\{\s*" + re.escape(tag) + r"\s*\}\}", touch.body))
            if hits:
                filled += hits * len(re.findall(r"[A-Za-z'’-]+", (r.get(col) or "")))
        total += words
        uniq += filled
    return (uniq / total) if total else 0.0


_SIGNAL_CONTRADICTION_RE = re.compile(
    r"\b(agent identit(?:y|ies)|its own identity|verified agent identit\w*"
    r"|agent registration|approval scopes?|token auth\w*"
    r"|credentials? (?:per|for) (?:each |every )?agent"
    r"|standardi[sz]e?s? (?:enterprise[- ]wide )?on"
    # Widened 2026-08-19 after a fresh 50-recipient review: the first pass keyed on OUR
    # phrasing and so missed SIX rows whose clause ships the same CATEGORY under a different
    # vocabulary — six vendors across identity, consulting, telco, data privacy and KYB, each
    # with its own name for it. Pitching agent identity to the company selling agent identity
    # is the same defect wearing a different vocabulary.
    #
    # Which vendor said which is deliberately NOT written here (§R9). Their names live in the
    # tenant's `competitors.toml` `aliases`, and this file ships in the public carve — while
    # `tests/lint/third_party_roster.py` derives its roster from account folders and the
    # case-study list ONLY, never from `competitors.toml`, so a competitor's name in a comment
    # here is invisible to every automated gate. The alternation BELOW is different: those
    # literals are the matcher and are load-bearing, so they stay.
    r"|know your agent|agent (?:passport|trust|governance|registry|control plane)"
    r"|identity (?:and payment )?layer for ai agents|governed control plane"
    r"|enforces polic(?:y|ies) on agent|governance and kill switch"
    r"|agentic identity verification)\b",
    re.IGNORECASE,
)

# "Agents" is a homonym, and the insurance/real-estate sense is a person. A body about
# proving which AI agent acted, opening on a clause about a carrier's independent sales
# agents, is nonsense to the reader — and `signal_on_topic` waves it through precisely
# BECAUSE the word "agents" is present. Fires only when the clause carries no AI marker at
# all, so a genuine hybrid ("a multi-agent clinical-assistant system with independent
# agents") still passes.
_AGENT_HOMONYM_RE = re.compile(
    r"\b(independent|insurance|real estate|licensed|captive|travel|booking)\s+agents?\b"
    r"|\bagents?\s+and\s+(advisors|brokers)\b",
    re.IGNORECASE,
)

_AI_MARKER_RE = re.compile(
    r"\b(ai|a\.i\.|artificial intelligence|agentic|multi[- ]agent|llm|copilot|genai"
    r"|autonomous|chatbot|machine learning)\b",
    re.IGNORECASE,
)


def lint_signal_agent_homonym(rows: list[dict]) -> list[Violation]:
    """Fail a row whose clause means human sales agents, not AI agents."""
    out: list[Violation] = []
    col = TAG_TO_COLUMN["Why Now"]
    for r in rows:
        clause = signal_clause(r.get(col) or "")
        m = _AGENT_HOMONYM_RE.search(clause)
        if m and not _AI_MARKER_RE.search(clause):
            out.append(
                Violation(
                    "ERROR",
                    (r.get("email") or "?").strip(),
                    "signal-agent-homonym",
                    f'clause means human agents, not AI agents ("{m.group(0)}") — the body '
                    f"would read as nonsense; re-research or suppress",
                )
            )
    return out


def lint_signal_contradiction(rows: list[dict]) -> list[Violation]:
    """Fail a row whose clause announces the capability the body claims is missing.

    The 2026-08-19 76-recipient persona review found 11 sends whose researched fact
    *refuted* the pitch — a telco, a payments processor and a card network, each whose
    researched clause announced the per-agent identity the body then called missing
    ("requires every AI agent to authenticate with its own identity", "assigns agent
    identities and approval scopes", "agent registration"). The shape is the lesson; the
    roster is theirs, not ours (§R9). Quoting the counter-evidence in line one and asserting the gap in
    line two proves the sender never read their own research — the most expensive send in
    the batch, and invisible to `signal_on_topic`, which these clauses pass *because*
    they are perfectly on-topic. Remedy is per-row: re-angle the clause or suppress the
    row; never soften the body to fit it.
    """
    out: list[Violation] = []
    col = TAG_TO_COLUMN["Why Now"]
    for r in rows:
        clause = signal_clause(r.get(col) or "")
        m = _SIGNAL_CONTRADICTION_RE.search(clause)
        if m:
            out.append(
                Violation(
                    "ERROR",
                    (r.get("email") or "?").strip(),
                    "signal-contradicts-pitch",
                    f'clause says they already have this ("{m.group(0)}") — the body '
                    f"would assert a gap the fact refutes; re-angle or suppress",
                )
            )
    return out


def lint_touch_personalisation(touches: list[Touch], rows: list[dict]) -> list[Violation]:
    """Fail a touch whose copy is effectively identical for every recipient.

    ERROR, not WARN: a follow-up that varies only by the company name is the property a
    recipient detects fastest, and it is invisible to every per-render rule.
    """
    out: list[Violation] = []
    # Only fires when the rows actually carry signal a touch COULD have used. A generic
    # sequence sent to a list with no researched trigger has nothing to personalise with,
    # and failing it would block a legitimate send rather than improve one — the same
    # "report only work that can be done" rule `lint_unused_signal_columns` follows.
    if not rows or not any(signal_clause(r.get(TAG_TO_COLUMN["Why Now"]) or "") for r in rows):
        return out
    for t in touches:
        # A same-thread follow-up (no new subject) is read attached to the touch above it,
        # which already carried the recipient's own signal. Its personalisation lives in
        # the quoted thread, and repeating the clause verbatim three days later is its own
        # tell. A touch that opens a NEW thread has no such context and must stand alone.
        if not t.subject:
            continue
        share = _unique_share(t, rows)
        if share < MIN_UNIQUE_SHARE:
            out.append(
                Violation(
                    "ERROR",
                    "SPEC",
                    "touch-not-personalised",
                    f"step {t.number} is only {share:.0%} recipient-derived "
                    f"(min {MIN_UNIQUE_SHARE:.0%}) — every recipient gets near-identical copy; "
                    f"carry the row's own signal into this touch",
                )
            )
    return out


def lint_signal_relevance(touches: list[Touch], rows: list[dict]) -> list[Violation]:
    """A rendered signal clause must be about the same subject as the body it opens.

    Only fires when the copy actually renders ``{{Why Now}}``: a sequence that does not
    open on the signal has nothing to be irrelevant to.

    ERROR on off-topic, because those two paragraphs visibly do not connect
    ("<Company> advises fintech firms on their sale transactions." then "agents acting on
    regulated records at <Company>..."). WARN on a clause with no event verb, which is a
    weaker opener but still a true, specific fact about the recipient.
    """
    out: list[Violation] = []
    all_copy = "\n".join(t.subject + "\n" + t.body for t in touches)
    if not re.search(r"\{\{\s*Why Now\s*\}\}", all_copy, re.IGNORECASE):
        return out

    column = TAG_TO_COLUMN["Why Now"]
    off = [r for r in rows if (r.get(column) or "").strip() and not signal_on_topic(r[column])]
    static = [
        r
        for r in rows
        if (r.get(column) or "").strip()
        and signal_on_topic(r[column])
        and not signal_is_event(r[column])
    ]
    for r in off:
        out.append(
            Violation(
                "ERROR",
                (r.get("email") or "?").strip(),
                "signal-off-topic",
                f"clause never mentions the subject this body claims: {r[column]!r}",
            )
        )
    for r in rows:
        stray = signal_stray_digits(r.get(column) or "", r.get("company") or "")
        if stray:
            out.append(
                Violation(
                    "ERROR",
                    (r.get("email") or "?").strip(),
                    "signal-stray-digit",
                    f"clause carries a date or metric ({', '.join(stray)}) — an opener states "
                    f"what happened, not when or how much: {r[column]!r}",
                )
            )
    if static:
        who = ", ".join((r.get("email") or "?").strip() for r in static[:3])
        out.append(
            Violation(
                "WARN",
                "SPEC",
                "signal-not-an-event",
                f"{len(static)}/{len(rows)} clauses are standing descriptions with no event "
                f"verb, not dated triggers ({who})",
            )
        )
    return out


def lint_same_company_divergence(touches: list[Touch], rows: list[dict]) -> list[Violation]:
    """Flag two or more contacts at one company receiving byte-identical copy.

    The pack linter enforces divergence for hand-written 1:1 packs. A merge sequence is
    strictly worse: colleagues who compare notes see the same template with their own name
    swapped in. Worth surfacing every run — the list grows, and a normalization pass can
    merge two spellings of one company into a cluster that wasn't there before.
    """
    by_company: dict[str, list[dict]] = {}
    for r in rows:
        key = (r.get("company") or "").strip().lower()
        if key:
            by_company.setdefault(key, []).append(r)

    out: list[Violation] = []
    for _key, group in sorted(by_company.items()):
        if len(group) < 2:
            continue
        for t in touches:
            bodies = {render(t.body, r) for r in group}
            if len(bodies) < len(group):
                who = ", ".join(f"{(r.get('email') or '').strip()}" for r in group[:4])
                out.append(
                    Violation(
                        "WARN",
                        f"touch{t.number}",
                        "same-company-identical-copy",
                        f"{len(group)} contacts at {group[0].get('company')!r} receive identical "
                        f"copy ({who}) — vary the touch or enroll one of them",
                    )
                )
    return out
