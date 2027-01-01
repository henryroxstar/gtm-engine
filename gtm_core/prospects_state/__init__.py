"""Safe read/merge/write for ``content/<profile>/prospects/latest.json``.

`latest.json` is a **cumulative** dashboard-state file: it grows across every
prospect run and carries the operator's per-account ``status`` edits
(disqualified/replied/do-not-contact) made between runs. A blind full-file
overwrite (writing only the current run's items) silently destroys every prior
account and every status edit — a data-loss class this module exists to prevent.

Guarantees:
  * **Merge, never replace.** New items upsert by a precise identity key
    (:func:`_identity_key` — domain-first, then id, then a non-lossy company
    name); an account already present keeps its operator-edited ``status`` (and
    other sticky fields), and every field the incoming item leaves out or blank
    (:mod:`gtm_core.prospects_merge` — a thin re-emit never erases research).
  * **Never drop an existing account.** The merged result always starts from
    *every* existing item and only appends/updates — even a pre-existing
    duplicate key is retained, never silently collapsed.
  * **Snapshot before every write.** The current file is copied to
    ``prospects/.snapshots/latest-<UTC-timestamp>.json`` first, so any bad write
    is one ``restore`` away. Snapshots are pruned to the most recent N.
  * **Shrink tripwire.** A write that would drop the item count below what's on
    disk is refused unless ``allow_shrink=True``. By construction a merge can't
    shrink, so this is a regression tripwire that catches any future change which
    reintroduces dropping.
  * **Atomic write.** tmp file + ``os.replace`` so a crash mid-write can't leave
    a truncated file.

stdlib-only, to match the rest of gtm_core.
"
PRD-101 PI-R4.1 Batch 6.9: the pre-split ``prospects_state.py`` monolith became this
package; every name it exposed is re-exported here, so ``from gtm_core.prospects_state
import X`` and ``gtm_core.prospects_state.<name>`` attribute access are unchanged.
"""

from __future__ import annotations

import argparse as argparse
import json as json
import os as os
import re as re
import shutil as shutil
import sys as sys
import tempfile as tempfile
import uuid as uuid
from collections.abc import Callable as Callable
from datetime import UTC as UTC
from datetime import datetime as datetime
from pathlib import Path as Path

from gtm_core.paths import _safe_segment as _safe_segment
from gtm_core.paths import resolve_content_root as resolve_content_root
from gtm_core.prospects_item import IDENTITY_FIELDS as IDENTITY_FIELDS
from gtm_core.prospects_item import VocabularyRefusal as VocabularyRefusal
from gtm_core.prospects_item import check_vocabulary as check_vocabulary
from gtm_core.prospects_lock import ledger_lock as ledger_lock
from gtm_core.prospects_lock import serialised as serialised
from gtm_core.prospects_merge import AccountMatcher as AccountMatcher
from gtm_core.prospects_merge import merge_onto as merge_onto

from .cli import _cli as _cli
from .cli import _dispatch as _dispatch
from .cli import scoped_product as scoped_product
from .identity import ACCOUNT_ID_FIELD as ACCOUNT_ID_FIELD
from .identity import _identity_key as _identity_key
from .identity import _identity_keys as _identity_keys
from .identity import _norm as _norm
from .merge import STICKY_FIELDS as STICKY_FIELDS
from .merge import _hold_back_fit as _hold_back_fit
from .merge import _merge_existing_item as _merge_existing_item
from .merge import upsert_latest as upsert_latest
from .mutate import _PROTECTED_ACCOUNT_FIELDS as _PROTECTED_ACCOUNT_FIELDS
from .mutate import _fill_field as _fill_field
from .mutate import fill_accounts as fill_accounts
from .mutate import mutate_account as mutate_account
from .mutate import mutate_accounts_unattended as mutate_accounts_unattended
from .scope import LedgerFitRefused as LedgerFitRefused
from .scope import _is_second_product as _is_second_product
from .status import CLOSED_TO_SENDING as CLOSED_TO_SENDING
from .status import LEDGER_STATUSES as LEDGER_STATUSES
from .status import RETIRED_STATUSES as RETIRED_STATUSES
from .status import mark_replied as mark_replied
from .status import set_status as set_status
from .storage import SNAPSHOT_DIRNAME as SNAPSHOT_DIRNAME
from .storage import SNAPSHOT_KEEP as SNAPSHOT_KEEP
from .storage import _atomic_write as _atomic_write
from .storage import _prune_snapshots as _prune_snapshots
from .storage import _snapshot_dir as _snapshot_dir
from .storage import _utc_stamp as _utc_stamp
from .storage import latest_path as latest_path
from .storage import load_latest as load_latest
from .storage import restore as restore
from .storage import snapshot as snapshot
