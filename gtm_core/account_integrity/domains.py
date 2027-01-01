"""Domain integrity: re-grade check_row's advisory domain findings at load time.

PI-R4.1 Batch 6.5: moved verbatim from gtm_core/account_integrity.py (domain integrity section).
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

from ..competitor_index import _registrable_stem
from ..merge_hygiene import check_row
from ..paths import resolve_profiles_root

__all__ = ["DomainIssue", "_domains_aliased", "domain_issue", "load_domain_aliases"]


# --- domain integrity --------------------------------------------------------


class DomainIssue:
    NONE = "none"
    #: Free webmail — common for a founder/startup contact, not a hard stop on its own.
    PERSONAL = "personal"
    #: A domain that diverges from the company's own on file. Frequently benign — a
    #: parent/subsidiary or brand-vs-legal-name split (a retail brand mailing from its
    #: holding company's domain, a subsidiary from its parent's) — so this alone is a WARN, not
    #: a block. Escalating every one of these to ERROR was tried first and produced
    #: mostly noise on real accounts; see ACADEMIC below for the one shape worth a hard
    #: stop.
    MISMATCH = "mismatch"
    #: An academic-institution domain (.edu / .ac.xx) on what is supposed to be a
    #: corporate contact — the university-mail-domain shape found
    #: 2026-08-12. A real enterprise buyer does not correspond from their alma mater's
    #: mail server, so this is a hard stop — but see ACADEMIC_MEDICAL for the one class
    #: where the reading IS legitimate.
    ACADEMIC = "academic"
    #: An academic domain on an ACADEMIC MEDICAL CENTRE. This rule used to assert there
    #: was "no legitimate reading" of a .edu contact, and that was simply wrong about a
    #: whole industry: the large academic medical centres genuinely run their corporate
    #: mail on .edu, and for several of them the .edu IS the account's own registered
    #: domain on another TLD. Nine live rows were being
    #: hard-blocked on 2026-08-29 for using their real work address. Downgraded to a WARN
    #: rather than dropped: an academic address on a health system is worth one look
    #: (a clinician is not always the buyer), just never a block.
    ACADEMIC_MEDICAL = "academic-medical"
    #: No ``company_domain`` on file to compare against.
    UNVERIFIABLE = "unverifiable"


_ACADEMIC_RE = re.compile(r"\.(edu|ac\.[a-z]{2,3}|edu\.[a-z]{2,3})$", re.IGNORECASE)

_DOMAIN_ALIASES_FILE = "domain-aliases.toml"


def load_domain_aliases(profile: str, profiles_root: Path | None = None) -> set[frozenset[str]]:
    """Known-benign domain pairs, sourced from the profile's own maintained
    ``knowledge/domain-aliases.toml``.

    ``domain-mismatch`` is right to notice that a contact's email domain diverges from the
    company's own — that is how the university-domain shape was caught. But it is
    also right about a bank's brand domain vs its legal entity's, a print brand vs its
    holding company, a broker vs the trading subsidiary it acquired, a health system vs its
    foundation, and a company vs its own shortened brand domain — five parent/subsidiary and
    brand-vs-legal-name
    pairs across the four re-cut lists, every one benign, every one spending warning budget
    the acting rules need. The rule-lifecycle band for that is explicit: a WARN class that is
    acked every run has not earned its place.

    So the pairs become **data the profile maintains**, exactly like ``competitors.toml``:
    reviewed once, dated in the file, and re-used every run. A missing file simply disables
    the suppression — this module never fabricates a pair, because declaring two domains the
    same company is a fact about the world, not an inference a gate may make.

    Returns a set of unordered pairs, so ``a -> b`` and ``b -> a`` match the same entry.
    """
    root = profiles_root or resolve_profiles_root()
    path = root / profile / "knowledge" / _DOMAIN_ALIASES_FILE
    out: set[frozenset[str]] = set()
    if not path.is_file():
        return out
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    for entry in data.get("alias", []):
        domains = [str(d).strip().lower() for d in (entry.get("domains") or []) if str(d).strip()]
        # An entry naming three domains means all three are the same company, so every
        # pairing among them is benign — not just the first two.
        for i, a in enumerate(domains):
            for b in domains[i + 1 :]:
                out.add(frozenset((a, b)))
    return out


def _domains_aliased(row: dict, aliases: set[frozenset[str]]) -> bool:
    """True when this row's email domain and company domain are a declared alias pair."""
    if not aliases:
        return False
    email_domain = (row.get("email") or "").rsplit("@", 1)[-1].strip().lower()
    company_domain = (row.get("company_domain") or "").strip().lower()
    # `company_domain` is sometimes a URL fragment ("acme.example/us") — take the host only,
    # matching what `merge_hygiene.check_row` compares against.
    company_domain = company_domain.split("/", 1)[0]
    if not email_domain or not company_domain:
        return False
    return frozenset((email_domain, company_domain)) in aliases


def domain_issue(row: dict, aliases: set[frozenset[str]] | None = None) -> tuple[str, str]:
    """Classify a row's email-domain risk by re-running the canonical per-row check
    (:func:`gtm_core.merge_hygiene.check_row`) and re-grading its advisory
    ``email-domain-mismatch`` / ``email-freemail`` findings for a load-time gate.

    Does not re-derive the domain-comparison logic — ``check_row`` already handles it
    correctly (subdomain-aware, blank-``company_domain``-safe). What was missing was a
    moment in the pipeline that re-reads the finding and stops on it before a batch
    loads; this function is that re-grading, not a second implementation. It splits
    the mismatch finding into ACADEMIC (hard stop) vs. a generic MISMATCH (review, not
    a stop) because a flat escalation of every mismatch to ERROR blocked legitimate
    parent/subsidiary and brand-vs-domain rows alongside the real defects.

    Freemail is checked before mismatch on purpose: ``check_row`` raises BOTH findings
    for a freemail address (it is, by definition, also not the company's own domain),
    and PERSONAL is the more useful read of that combination — a founder mailing from
    Gmail is a known, common shape, not evidence of a wrong-entity contact.
    """
    findings = check_row(row)
    freemail = next((f for f in findings if f.rule == "email-freemail"), None)
    if freemail:
        return DomainIssue.PERSONAL, freemail.detail
    mismatch = next((f for f in findings if f.rule == "email-domain-mismatch"), None)
    if mismatch:
        email_domain = (row.get("email") or "").rsplit("@", 1)[-1].strip().lower()
        # ACADEMIC is still resolved BEFORE the general alias suppression below: an .edu
        # contact on a corporate account is never silenced to NONE by an alias file. An
        # alias can only DOWNGRADE it to a warning (see ACADEMIC_MEDICAL), so the finding
        # always survives to a human.
        if _ACADEMIC_RE.search(email_domain):
            company_domain = (row.get("company_domain") or "").strip().lower()
            # Same registrable stem: the .edu is the ACCOUNT'S OWN domain on another TLD
            # (riverbend.edu / riverbend.org), so there is no divergence to report at all. This is
            # a structural fact about the two strings, not a declared alias, which is why
            # it may sit ahead of the hard stop where the alias file may not.
            if company_domain and _registrable_stem(email_domain) == _registrable_stem(
                company_domain
            ):
                return DomainIssue.NONE, ""
            # A DECLARED alias pair downgrades to a warning — it never buys silence.
            # A health system's .edu beside its differently-named .org (the clinic brand and
            # the medical school) are real sibling domains that no structural test can
            # derive, so the operator declares them per pair in domain-aliases.toml and
            # the finding survives as something a human still reads. Judging this from the
            # COMPANY NAME was tried first and rejected: "Health System" in a name would
            # have exempted a stranger's riverbend.edu on an unrelated account, which is
            # the exact wrong-entity defect this rule exists to catch.
            if _domains_aliased(row, aliases or set()):
                return DomainIssue.ACADEMIC_MEDICAL, mismatch.detail
            return DomainIssue.ACADEMIC, mismatch.detail
        if _domains_aliased(row, aliases or set()):
            return DomainIssue.NONE, ""
        return DomainIssue.MISMATCH, mismatch.detail
    if not (row.get("company_domain") or "").strip():
        return DomainIssue.UNVERIFIABLE, "no company_domain on file to check against"
    return DomainIssue.NONE, ""
