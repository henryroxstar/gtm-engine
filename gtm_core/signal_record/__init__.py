"""The research record behind a prospect row — provenance and verdict as *data*.

Before this module, a row's whole claim to being researched was one free-text column,
``signal_clause``, whose contract (``merge_hygiene.signal_clause``) deliberately
**forbids dates and digits** so the opener reads as a sentence rather than a data dump.
That contract is right for the prose and catastrophic for verification: with no date,
no number, no source and no named subject anywhere on the row, three whole defect
classes were undetectable *by construction* —

* a clause naming a company that had been renamed years earlier (the source was never
  recorded, so nothing could re-check it);
* a clause about company A opening an email to company B, because the fact's real
  subject was never written down;
* a number that drifted across three documents until it described a mechanism the
  original source never measured — each hop plausible, the endpoint false.

No amount of copy review finds these reliably. They are not judgement calls: they
are **type errors** once the row carries the fields to check against.

Six provenance fields plus a verdict:

``signal_source_url``   where the fact came from — https URL, one source, not a search page.
``signal_observed``     ISO date the source published/showed it. Freshness moves HERE,
                        off the clause, which resolves the "clause must be dated / clause
                        may not contain a date" contradiction rather than living with it.
``signal_evidence``     a verbatim span of the source that supports the clause. Not a
                        summary — the thing the clause is a reduction *of*.
``signal_subject``      the entity the fact is about. Usually the row's company; when it
                        is not, that is the defect, stated as data.
``signal_agent_kind``   what the word "agent" refers to in this clause: ``ai`` | ``human``
                        | ``none`` | ``unclear``. An insurance carrier's "agents" are
                        people; a staffing firm's are recruiters. Both read as an AI-agent
                        signal to a regex and to a hurried human.
``category_relation``   what this account is to us: ``prospect`` | ``competitor`` |
                        ``partner`` | ``adjacent`` | ``unclear``.
``verdict``             ``send`` | ``re-angle`` | ``drop`` — plus ``verdict_reason``.
                        "Not sendable" is a legitimate, first-class output of research.
                        Without it, a research step asked for 442 emails produces 442.

Fail-closed like every other gate here: ``unclear``, blank, unparseable, and stale all
fail. A row whose provenance nobody recorded is a row whose claim nobody can check.

**Migration.** A list written before these columns existed produces ONE file-level
finding, not one per row, avoiding unreadable output flooding.

Stdlib-only, no I/O, tenant-agnostic.


PRD-101 PI-R4.1 Batch 6.10a: the pre-split ``signal_record.py`` monolith became this
package; every name it exposed is re-exported here, so ``from gtm_core.signal_record import X``
and ``gtm_core.signal_record.<name>`` attribute access are unchanged.
"""

from __future__ import annotations

import datetime as datetime
import re as re
from dataclasses import dataclass as dataclass
from pathlib import Path as Path

from ..merge_hygiene import Finding as Finding
from ..merge_hygiene import clean_company as clean_company
from ..merge_hygiene.signal_clean import signal_clause as signal_clause
from ..merge_hygiene.signal_dates import signal_age_limit as signal_age_limit
from ..signal_sources import validate_source_evidence as validate_source_evidence
from .audit import RecordAudit as RecordAudit
from .audit import audit_records as audit_records
from .checks import _AGENT_WORD_RE as _AGENT_WORD_RE
from .checks import _check_observed_date as _check_observed_date
from .checks import _check_quality_columns as _check_quality_columns
from .checks import _check_verdict_and_relation as _check_verdict_and_relation
from .record import check_record as check_record
from .schema import HOOK_CELL_COLUMN as HOOK_CELL_COLUMN
from .schema import JUDGE_COLUMNS as JUDGE_COLUMNS
from .schema import RECORD_COLUMNS as RECORD_COLUMNS
from .schema import SIGNAL_COLUMN as SIGNAL_COLUMN
from .schema import SIGNAL_FIT_COLUMN as SIGNAL_FIT_COLUMN
from .schema import SIGNAL_RECORD_COLUMNS as SIGNAL_RECORD_COLUMNS
from .schema import SIGNAL_VIRALITY_COLUMN as SIGNAL_VIRALITY_COLUMN
from .schema import VERDICT_COLUMNS as VERDICT_COLUMNS
from .schema import AgentKind as AgentKind
from .schema import CategoryRelation as CategoryRelation
from .schema import Verdict as Verdict
from .schema import has_record_columns as has_record_columns
from .schema import missing_record_columns as missing_record_columns
from .text import _DESCRIPTOR_WORDS as _DESCRIPTOR_WORDS
from .text import _HTTPS_RE as _HTTPS_RE
from .text import _ISO_RE as _ISO_RE
from .text import _LEGAL_FORMS as _LEGAL_FORMS
from .text import _NON_ALNUM_RE as _NON_ALNUM_RE
from .text import _NUMBER_RE as _NUMBER_RE
from .text import _QUALIFIER_WORDS as _QUALIFIER_WORDS
from .text import _SEARCH_PAGE_RE as _SEARCH_PAGE_RE
from .text import _STEM as _STEM
from .text import _STOPWORDS as _STOPWORDS
from .text import _TOKEN_RE as _TOKEN_RE
from .text import _WORD_RE as _WORD_RE
from .text import EVIDENCE_SUPPORT_THRESHOLD as EVIDENCE_SUPPORT_THRESHOLD
from .text import _company_core as _company_core
from .text import _name_forms as _name_forms
from .text import _named_in as _named_in
from .text import _parse_observed as _parse_observed
from .text import _stems as _stems
from .text import claim_numbers as claim_numbers
from .text import content_tokens as content_tokens
from .text import evidence_supports as evidence_supports
from .text import normalise_company as normalise_company

__all__ = [
    "AgentKind",
    "CategoryRelation",
    "Verdict",
    "SIGNAL_RECORD_COLUMNS",
    "VERDICT_COLUMNS",
    "RECORD_COLUMNS",
    "JUDGE_COLUMNS",
    "HOOK_CELL_COLUMN",
    "SIGNAL_COLUMN",
    "SIGNAL_FIT_COLUMN",
    "SIGNAL_VIRALITY_COLUMN",
    "RecordAudit",
    "has_record_columns",
    "missing_record_columns",
    "normalise_company",
    "content_tokens",
    "claim_numbers",
    "evidence_supports",
    "check_record",
    "audit_records",
]
