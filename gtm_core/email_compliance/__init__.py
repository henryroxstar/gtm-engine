"""Deterministic pre-load compliance preflight for outbound email.

Three things must be true before a single lead is enrolled in a sequencer, and none of them
live in the copy — so none of them are visible in a sequence spec, and all three default to
off or unset:

1. every attached sending mailbox carries a **physical postal address** (it rides in the
   mailbox signature, appended to every send);
2. the sequence carries a working **opt-out** (one-click ``List-Unsubscribe`` header on, plus a
   visible link or text);
3. every lead sits inside the profile's ``target_markets`` — jurisdictions differ materially
   (see ``docs/playbooks/email-compliance.md``). The lead's ``country`` is **cross-examined against its
   ``city``**, because that column is enrichment-supplied and has twice been wrong in the
   direction that widens the send; a gate that reads only the field it polices is not a gate.

The provider payloads are fetched by the agent over MCP and piped in here as JSON; the judging
is done in code so it is the same every run and cannot be talked out of a FAIL. Exit status is
the gate: ``0`` = safe to load, ``1`` = do not load.

This checks *mechanics*, not legality. It is not legal advice, and a PASS is not a lawyer's
sign-off — the operator still confirms. See ``docs/playbooks/email-compliance.md``.

PRD-101 PI-R4.1 Batch 6.6: the pre-split ``email_compliance.py`` monolith became this
package; every name it defined is re-exported here, so
``from gtm_core.email_compliance import X`` and ``python -m gtm_core.email_compliance``
are unchanged.
"""

from __future__ import annotations

from .checks import CODE_UNSUB_HEADER as CODE_UNSUB_HEADER
from .checks import CODE_UNSUB_LINK as CODE_UNSUB_LINK
from .checks import CODE_UNSUB_TEXT as CODE_UNSUB_TEXT
from .checks import ONE_CLICK_SETTING as ONE_CLICK_SETTING
from .checks import Result as Result
from .checks import check_addresses as check_addresses
from .checks import check_markets as check_markets
from .checks import check_optout as check_optout
from .checks import one_click_required as one_click_required
from .checks import render as render
from .cli import _preflight as _preflight
from .cli import _record_autoset as _record_autoset
from .cli import _resolve_provider as _resolve_provider
from .cli import main as main
from .gazetteer import _AMBIGUOUS_CITIES as _AMBIGUOUS_CITIES
from .gazetteer import _CITY_COUNTRY as _CITY_COUNTRY
from .gazetteer import _CITY_COUNTRY_FOLDED as _CITY_COUNTRY_FOLDED
from .gazetteer import _CITY_NOISE_RE as _CITY_NOISE_RE
from .gazetteer import _CITY_QUALIFIER_RE as _CITY_QUALIFIER_RE
from .gazetteer import city_country as city_country
from .gazetteer import normalize_city as normalize_city
from .markets import _MARKET_ALIASES as _MARKET_ALIASES
from .markets import _REGION_NAMES as _REGION_NAMES
from .markets import _strip_quotes as _strip_quotes
from .markets import normalize_market as normalize_market
from .markets import read_target_markets as read_target_markets
from .payloads import _TAG_RE as _TAG_RE
from .payloads import _load_json as _load_json
from .payloads import _plain as _plain
from .payloads import extract_settings as extract_settings
from .payloads import extract_signatures as extract_signatures

__all__ = [
    "CODE_UNSUB_LINK",
    "CODE_UNSUB_TEXT",
    "CODE_UNSUB_HEADER",
    "ONE_CLICK_SETTING",
    "Result",
    "normalize_city",
    "city_country",
    "normalize_market",
    "read_target_markets",
    "one_click_required",
    "extract_signatures",
    "extract_settings",
    "check_addresses",
    "check_optout",
    "check_markets",
    "render",
    "main",
    "_MARKET_ALIASES",
    "_REGION_NAMES",
    "_CITY_COUNTRY",
    "_AMBIGUOUS_CITIES",
    "_CITY_QUALIFIER_RE",
    "_CITY_NOISE_RE",
    "_CITY_COUNTRY_FOLDED",
    "_strip_quotes",
    "_load_json",
    "_TAG_RE",
    "_plain",
    "_resolve_provider",
    "_record_autoset",
    "_preflight",
]
