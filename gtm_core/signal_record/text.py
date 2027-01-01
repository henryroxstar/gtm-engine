"""Text normalisation and evidence matching: company name forms, content tokens, claim numbers, evidence support.

Split from signal_record.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import datetime
import re

from ..merge_hygiene import clean_company

__all__ = [
    "_HTTPS_RE",
    "_SEARCH_PAGE_RE",
    "_ISO_RE",
    "_parse_observed",
    "_NON_ALNUM_RE",
    "normalise_company",
    "_DESCRIPTOR_WORDS",
    "_LEGAL_FORMS",
    "_QUALIFIER_WORDS",
    "_WORD_RE",
    "_name_forms",
    "_company_core",
    "_named_in",
    "_STOPWORDS",
    "_TOKEN_RE",
    "EVIDENCE_SUPPORT_THRESHOLD",
    "_STEM",
    "content_tokens",
    "_NUMBER_RE",
    "claim_numbers",
    "_stems",
    "evidence_supports",
]


# --- source URL ----------------------------------------------------------

_HTTPS_RE = re.compile(r"^https://[^\s/]+\.[a-z]{2,}(?:/|$)", re.IGNORECASE)

# A results page is not a source: it is where you went looking. It also rots — the
# same query returns something else next month, so the claim becomes uncheckable
# exactly when someone tries to check it.
_SEARCH_PAGE_RE = re.compile(
    r"(?:google\.[a-z.]+/search|bing\.com/search|duckduckgo\.com/\?|/search\?|"
    r"linkedin\.com/search|news\.google\.com/search)",
    re.IGNORECASE,
)

# --- observed date -------------------------------------------------------

_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _parse_observed(value: str) -> datetime.date | None:
    v = (value or "").strip()
    if not _ISO_RE.match(v):
        return None
    try:
        return datetime.date.fromisoformat(v)
    except ValueError:
        return None


# --- subject identity ----------------------------------------------------

_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def normalise_company(name: str) -> str:
    """Reduce a company name to a comparable identity token.

    Reuses :func:`gtm_core.merge_hygiene.clean_company` for legal-suffix and
    headline stripping rather than re-deriving that logic, then flattens what is
    left. "Vertex Systems, Inc." and "Vertex Systems" compare equal; "Vertex
    Systems" and "Halden Rail" do not.
    """
    return _NON_ALNUM_RE.sub("", clean_company(name or "").lower())


#: Trailing words that describe WHAT a company is rather than WHICH company it is. A source
#: names a company the way people say it — "Halden's efforts", "Halden ClaimsDesk" — while the
#: row carries the filing-style "Halden Systems". Used only on the subject checks below; never
#: applied to the rendered name (``clean_company`` owns that, and stays legal-suffix-only).
#: Kept small and explicit: every word added here widens what counts as "the same company".
_DESCRIPTOR_WORDS = frozenset(
    "ai card center centre clinical communications companies financial group health "
    "healthcare holdings insurance system systems technologies technology".split()
)

#: Legal forms. After the FULL name they are that name's own filing form ("Halden Inc." —
#: ``normalise_company`` already equates the two); after a shortened core they are a
#: namesake's ("Acme plc" is not "Acme Financial").
_LEGAL_FORMS = frozenset(
    "ag bv co company corp corporation gmbh inc incorporated limited llc llp lp ltd nv plc "
    "pte pty sa".split()
)

#: A word that, written straight after a name, makes it a DIFFERENT entity's name unless the
#: subject carries it too: "Acme Insurance" is not "Acme Health", "Acme Capital" not "Acme".
_QUALIFIER_WORDS = (
    _DESCRIPTOR_WORDS | _LEGAL_FORMS | frozenset("bancorp bank capital partners".split())
)

_WORD_RE = re.compile(r"[A-Za-z0-9]+")


def _name_forms(name: str) -> list[list[str]]:
    """The full name, then its core: a leading "The" and trailing descriptors dropped.

    Never empty for a non-empty name — the last word always survives. A core under three
    characters is not offered: too short to identify anything."""
    words = _WORD_RE.findall(clean_company(name or "").lower())
    if len(words) > 1 and words[0] == "the":
        words = words[1:]
    core = list(words)
    while len(core) > 1 and core[-1] in _DESCRIPTOR_WORDS:
        core = core[:-1]
    forms = [words] if words else []
    if core != words and len("".join(core)) >= 3:
        forms.append(core)
    return forms


def _company_core(name: str) -> str:
    forms = _name_forms(name)
    return "".join(forms[-1]) if forms else ""


def _named_in(name: str, evidence: str) -> bool:
    """Does the evidence name THIS company — full name or core — and not a namesake?

    Conservative by design: a gate that passes a wrong-company row is worse than one that
    warns on a right one. Every occurrence must be word-bounded and start capitalised, and
    the word after it decides:

    * a possessive (``'s``/``’s``) — accepted;
    * a dot straight after the name, with no space ("acme.ai", "acme.io", "Acme.com") —
      rejected: a domain-style name is a namesake ("acme.ai" is not "Acme Card");
    * a qualifier written straight after it (a space or "&" between) that the subject does
      not itself carry — rejected ("Acme Insurance announced" is another company when the
      subject is "Acme Health"; so is "Acme plc" for "Acme Financial"). A legal form after
      the FULL name is its own ("Acme Inc."). Across punctuation the next word belongs to
      something else: "Bank of Acme, Harbor Capital" names Bank of Acme;
    * a one-word CORE (a name shortened to its first word) additionally needs a capitalised
      non-qualifier after it ("Halden ClaimsDesk"). A bare shortened word is how a
      sentence-initial dictionary word ("Cascade of alerts", "First, the bank") or a
      same-named stranger ("Acme announced") would read as the company. The full name, even
      one word long, is the name the row itself carries, so it does not need this.

    Accepted residual (2026-09-25): a ONE-word company name that is also a dictionary word
    passes on a sentence-initial use ("Level of adoption…" for a company named "Level"),
    because removing the full-name exemption added ~52 budgeted warnings per batch on rows
    that DO name the company. Pinned by a test so tightening it later is a decision.
    """
    carried = set(_WORD_RE.findall((name or "").lower()))
    toks = list(_WORD_RE.finditer(evidence or ""))
    low = [t.group().lower() for t in toks]
    forms = _name_forms(name)
    for k, form in enumerate(forms):
        n = len(form)
        is_full = k == 0
        one_word_core = not is_full and n == 1
        for i in range(len(toks) - n + 1):
            first = toks[i].group()[0]
            if low[i : i + n] != form or not (first.isupper() or first.isdigit()):
                continue
            nxt = toks[i + n] if i + n < len(toks) else None
            gap = evidence[toks[i + n - 1].end() : nxt.start()] if nxt else ""
            if nxt and gap in ("'", "’") and low[i + n] == "s":
                return True
            if nxt and gap == ".":
                continue
            joined = nxt is not None and gap.strip() in ("", "&")
            word = low[i + n] if joined else ""
            own_legal_form = is_full and word in _LEGAL_FORMS
            if word in _QUALIFIER_WORDS and word not in carried and not own_legal_form:
                continue
            if not one_word_core:
                return True
            capitalised_next = nxt is not None and gap.strip() == "" and nxt.group()[0].isupper()
            if capitalised_next and word not in _QUALIFIER_WORDS:
                return True
    return False


# --- evidence support ----------------------------------------------------

_STOPWORDS = frozenset(
    "about after also been before being between both came come could does done down "
    "each even ever from give goes going have here into just like made make many "
    "more most much must near need next only other over said same seen shall since "
    "some such take than that their them then there these they this those through "
    "time upon used uses using very want ways well were what when where which while "
    "with would your".split()
)

_TOKEN_RE = re.compile(r"[a-z0-9]+")

#: Below this, the clause is asserting things the quoted source does not say.
EVIDENCE_SUPPORT_THRESHOLD = 0.6

#: How much of a word has to match. Long enough that "examiner" and "example" stay
#: apart, short enough that "verification"/"verified" and "acquires"/"acquisition"
#: do not read as different claims.
_STEM = 5


def content_tokens(text: str) -> list[str]:
    """Meaning-bearing tokens: length >= 4, not a stopword, lowercased."""
    return [
        t for t in _TOKEN_RE.findall((text or "").lower()) if len(t) >= 4 and t not in _STOPWORDS
    ]


_NUMBER_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")


def claim_numbers(text: str) -> set[str]:
    """Every number a text asserts, normalised so "1,200" and "1200" are one claim.

    A number is the part of a claim that survives paraphrase and travels furthest
    from its source: it gets copied into a guidance doc, then into copy, keeping its
    digits while quietly changing what it measures.
    """
    out = set()
    for raw in _NUMBER_RE.findall(text or ""):
        v = raw.replace(",", "").rstrip(".")
        if v:
            out.add(v.rstrip("0").rstrip(".") if "." in v else v)
    return out


def _stems(tokens: list[str]) -> set[str]:
    return {t[:_STEM] if len(t) >= _STEM else t for t in tokens}


def evidence_supports(
    clause: str, evidence: str, *, threshold: float = EVIDENCE_SUPPORT_THRESHOLD
) -> tuple[bool, list[str], set[str]]:
    """Does the quoted source span actually support the clause?

    Returns ``(supported, unsupported_words, unsourced_numbers)``.

    Two independent tests, because they catch different drift:

    * **word support** — what share of the clause's meaning-bearing words appear in
      the evidence. Catches a clause that has quietly acquired a subject, a verb, or
      a qualifier the source never had.
    * **number provenance** — every number in the clause must appear in the evidence,
      with no threshold. This is not a similarity heuristic; a number the source does
      not contain is fabricated, however plausible the sentence around it.

    Deliberately *not* semantic. A paraphrase that shares no vocabulary with its
    source fails here, and that is the intended trade: the clause contract already
    requires a verbatim reduction of our own research, so vocabulary drift IS the
    defect, not an artefact of measuring it this way.
    """
    c_tokens = content_tokens(clause)
    if not c_tokens:
        return True, [], set()
    e_stems = _stems(content_tokens(evidence))
    unsupported = [t for t in c_tokens if (t[:_STEM] if len(t) >= _STEM else t) not in e_stems]
    share = 1.0 - (len(unsupported) / len(c_tokens))
    unsourced = claim_numbers(clause) - claim_numbers(evidence)
    # Preserve first-seen order, drop duplicates, so the finding names each word once.
    seen: set[str] = set()
    ordered = [t for t in unsupported if not (t in seen or seen.add(t))]
    return (share >= threshold and not unsourced), ordered, unsourced
