"""The outcomes ledger — the capture tier of the closed learning loop (PRD Phase 4).

Records GTM *results* (email replies, meetings booked, publish engagement) as an append-only
``content/<profile>/outcomes.jsonl``, alongside the existing activity/cost ledgers. Nothing captures
outcomes today, so this is the sink: a Saleshandy ``get_outcomes`` consumer, the publish path, or a
manual entry all append here through :func:`append_outcome` / the CLI. The distiller
(``gtm_core.gtm_distill``) reads it back and turns it into learnings.

:func:`attribute` / the CLI ``attribute`` subcommand is the video-finish half of the loop
(PRD 2026-08-15-video-quality-master.md §5 Phase B): it turns a ``finish-<ratio>.json``
(:mod:`gtm_core.render_manifest`) into one ``outcome:"published"`` row keyed on the finished
file's own sha256 (``asset_sha256`` — survives a rename, unlike a path), so a lint/score/cost
property recorded at finish time can later be correlated against real performance rows appended
by ``content-outcomes-sync``. :func:`unattributed` / the CLI ``unattributed`` subcommand lists
every finished asset with no matching row — the gap list a daily cadence prints so the loop
staying open is visible rather than silently assumed closed.

Files-only, no DB — same shape and conventions as ``gtm_core.ledgers`` (per-profile JSONL under
``content/<profile>/``, an auto-stamped ``ts``, robust line-skipping reads). Reusable across every
profile: takes ``content_root`` + ``profile``, never a global.

An outcome record (all fields optional except ``channel`` + ``outcome``)::

    {
      "ts":      "2026-07-18T12:00:00Z",   # auto-stamped if absent
      "channel": "email" | "linkedin" | "publish" | ...,
      "outcome": "sent" | "reply" | "meeting" | "open" | "click" | "engagement" | ...,
      "ref":     "<sequence/step/post id>",   # what produced it, for attribution
      "account": "<account-slug>",            # optional (PII — stays under content/)
      "tags":    ["myth-bust", "regtech", "ciso"],  # angle/hook/persona/segment — the learning axis
      "value":   1,                            # count this row contributes (aggregate rows use >1)
      "meta":    { ... }
    }


PRD-101 PI-R4.1 Batch 6.10a: the pre-split ``outcomes.py`` monolith became this
package; every name it exposed is re-exported here, so ``from gtm_core.outcomes import X``
and ``gtm_core.outcomes.<name>`` attribute access are unchanged.
"""

from __future__ import annotations

import argparse as argparse
import hashlib as hashlib
import json as json
import re as re
from datetime import UTC as UTC
from datetime import date as date
from datetime import datetime as datetime
from datetime import timedelta as timedelta
from pathlib import Path as Path

from ..append_only import append as append
from ..paths import _safe_segment as _safe_segment
from ..paths import resolve_content_root as resolve_content_root
from .attribute import _caption_attribution as _caption_attribution
from .attribute import _predictor_band as _predictor_band
from .attribute import _resolve as _resolve
from .attribute import _sha256_file as _sha256_file
from .attribute import _story_format as _story_format
from .attribute import attribute as attribute
from .attribute import unattributed as unattributed
from .cli import _all_profiles as _all_profiles
from .cli import main as main
from .ledger import _utc_now_iso as _utc_now_iso
from .ledger import append_outcome as append_outcome
from .ledger import outcomes_path as outcomes_path
from .ledger import read_outcomes as read_outcomes
from .schema import _FINISH_MANIFEST_NAME_RE as _FINISH_MANIFEST_NAME_RE
from .schema import ATTEMPT_OUTCOMES as ATTEMPT_OUTCOMES
from .schema import CONTENT_CLICK_OUTCOMES as CONTENT_CLICK_OUTCOMES
from .schema import CONTENT_ENGAGEMENT_OUTCOMES as CONTENT_ENGAGEMENT_OUTCOMES
from .schema import CONTENT_PROFILE_VISIT_OUTCOMES as CONTENT_PROFILE_VISIT_OUTCOMES
from .schema import CONTENT_SAVE_OUTCOMES as CONTENT_SAVE_OUTCOMES
from .schema import CONTENT_SHARE_COMMENT_OUTCOMES as CONTENT_SHARE_COMMENT_OUTCOMES
from .schema import IMPRESSION_OUTCOMES as IMPRESSION_OUTCOMES
from .schema import MEETING_OUTCOMES as MEETING_OUTCOMES
from .schema import OPTOUT_OUTCOMES as OPTOUT_OUTCOMES
from .schema import RATE_OUTCOME_NAMES as RATE_OUTCOME_NAMES
from .schema import REPLY_OUTCOMES as REPLY_OUTCOMES
from .summarize import _add as _add
from .summarize import _blank_bucket as _blank_bucket
from .summarize import _finalize as _finalize
from .summarize import summarize as summarize
