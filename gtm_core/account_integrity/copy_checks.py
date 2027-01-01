"""Merge-field copy checks: stale research-note artifacts and why_now absence clauses.

PI-R4.1 Batch 6.5: moved verbatim from gtm_core/account_integrity.py (stale artifact
strings + why_now-that-records-an-ABSENCE sections).
"""

from __future__ import annotations

import re

__all__ = ["stale_artifact_string", "why_now_not_a_signal"]


# --- stale artifact strings ---------------------------------------------------

# A disambiguation note written to tell two same-named entities apart during research
# ("Northwind Parent" — the Northwind Parent Holdings wrapper vs. plain Northwind) that leaked
# untouched into the live `company` merge field instead of being resolved to the real
# name before the row reached a load file.
_STALE_ARTIFACT_RE = re.compile(
    r"""
    \s+(Parent|Subsidiary|Duplicate|Dup|TBD|Unknown|Unverified)\s*$
    | \s*\(\s*(disambiguat\w*|dup(licate)?|not\s+confirmed|see\s+note)[^)]*\)\s*$
    """,
    re.IGNORECASE | re.VERBOSE,
)


def stale_artifact_string(company: str) -> str:
    """Return the offending suffix if ``company`` carries a research-note artifact
    instead of a clean legal/trade name, else ``""``. Flags only — never rewrites the
    field itself, since the correct name is a fact a human confirms, not one this
    module can safely guess.
    """
    m = _STALE_ARTIFACT_RE.search((company or "").rstrip())
    return m.group(0).strip() if m else ""


# --- why_now that records an ABSENCE ------------------------------------------

# `why_now` is the merge field. Whatever it holds is what the prospect reads, so a
# row whose why_now records the *failure* of the sweep — "no dated public why-now
# found this pass" — ships that sentence as the opening line of the email.
#
# This is not hypothetical and it is not caught by anything else. Measured 2026-08-30
# on a 599-row load-ready list: 16 rows carried a negative why_now, and 3 of them sat
# at `verdict: send`. Only one was stopped, incidentally, by `no-dossier` — the other
# two had a dossier on disk and passed every check the gate ran. The verdict column is
# the control that is *supposed* to catch these, and it had a hole: nothing binds a
# verdict to the text of the clause it is a verdict about.
#
# So this fires on the copy, not on the verdict, and it is an ERROR at any verdict. A
# row that admits it has no signal does not belong on a load-ready list whatever the
# verdict says — and if the verdict already says re-angle, this costs nothing because
# the row was never going to load anyway.
_WHY_NOW_ABSENT_RE = re.compile(
    r"""
      no \s+ (qualifying \s+)? dated \s+ public (\s+ \w+)? \s+ (hit|why-?now|signal)
    | dated \s+ public \s+ why-?now \s+ not \s+ (yet \s+)? (confirmed|found)
    | no \s+ (confirmed \s+)? public \s+ (signal|why-?now)
    | firmographic \s* \+ \s* cohort \s+ fit \s+ only
    | no \s+ intent \s+ signal \s+ and \s+ no \s+ confirmed \s+ public \s+ why-?now
    """,
    re.IGNORECASE | re.VERBOSE,
)

# The account was adjudicated unbuyable and the reason was written into why_now. Same
# rendering defect, different cause — kept separate so the operator is told which.
_WHY_NOW_DISQUALIFIED_RE = re.compile(
    r"""
      ^ \s* DISQUALIFIED \b
    | not \s+ a \s+ plausible \s+ (independent \s+ | commercial \s+)? buyer
    | does \s+ not \s+ clear \s+ (the \s+)? publish \s+ floor
    """,
    re.IGNORECASE | re.VERBOSE,
)


def why_now_not_a_signal(why_now: str) -> str:
    """Return why ``why_now`` fails to state a signal, or ``""`` when it states one.

    Two ways a why_now can be about the absence of a signal rather than a signal:
    the sweep came back empty, or the account was disqualified and the reason landed
    in this field. Both render into the email; the caller is told which so the repair
    is obvious (re-research vs. remove the row).
    """
    w = (why_now or "").strip()
    if not w:
        return ""
    if _WHY_NOW_DISQUALIFIED_RE.search(w):
        return "it records a DISQUALIFICATION, not a signal"
    if _WHY_NOW_ABSENT_RE.search(w):
        return "it records that the sweep found NOTHING, not a signal"
    return ""
