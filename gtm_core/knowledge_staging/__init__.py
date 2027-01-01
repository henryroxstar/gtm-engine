"""Stage → review → promote for knowledge refreshes (knowledge-lifecycle PRD, Phase 3a).

The safety-critical core of automated refresh. ``profiles/<p>/`` is **read-only at runtime**
(CLAUDE.md tenant boundary — only ``content/<p>/`` is writable), so a refresh can never rewrite the
live corpus. Instead:

  1. the refresh skill writes a candidate to ``content/<p>/knowledge-staging/<topic>`` (``stage``);
  2. an operator reviews the unified ``diff`` against the live file;
  3. an operator runs ``promote`` — the ONLY thing that writes ``profiles/<p>/knowledge/`` — which
     copies the candidate over the live file, re-stamps ``refreshed:`` to today, and clears staging.

``promote`` is an explicit human command (mirroring how onboarding promotes ``profiles/.staging/``);
the headless brain has no path to it. Everything here is deterministic, files-only, and reusable —
it takes ``profiles_root`` + ``content_root`` + ``profile``, never a global.


PRD-101 PI-R4.1 Batch 6.10a: the pre-split ``knowledge_staging.py`` monolith became this
package; every name it exposed is re-exported here, so ``from gtm_core.knowledge_staging import X``
and ``gtm_core.knowledge_staging.<name>`` attribute access are unchanged.
"""

from __future__ import annotations

import argparse as argparse
import difflib as difflib
import os as os
import shutil as shutil
import sys as sys
import tomllib as tomllib
from datetime import UTC as UTC
from datetime import date as date
from datetime import datetime as datetime
from pathlib import Path as Path

from .. import knowledge_meta as km
from .. import run_scope as run_scope
from ..locks import profile_lock as profile_lock
from ..paths import PathConfig as PathConfig
from ..paths import _safe_segment as _safe_segment
from ..paths import resolve_content_root as resolve_content_root
from ..paths import resolve_profiles_root as resolve_profiles_root
from ..product_manifest import PRODUCT_REQUIRED as PRODUCT_REQUIRED
from .cli import main as main
from .deletion import KNOWLEDGE_DRAFT_GENERATED as KNOWLEDGE_DRAFT_GENERATED
from .deletion import KNOWLEDGE_SEED_ONCE as KNOWLEDGE_SEED_ONCE
from .deletion import TopicNotDeletable as TopicNotDeletable
from .deletion import _folded as _folded
from .deletion import _refuse_undeletable as _refuse_undeletable
from .deletion import delete as delete
from .paths import _ALLOWED_CSS_TOPIC_RELPATHS as _ALLOWED_CSS_TOPIC_RELPATHS
from .paths import _ALLOWED_SUFFIXES as _ALLOWED_SUFFIXES
from .paths import _ALLOWED_TXT_TOPIC_NAMES as _ALLOWED_TXT_TOPIC_NAMES
from .paths import _STAGING_DIRNAME as _STAGING_DIRNAME
from .paths import _TOML_PROVENANCE_PREFIX as _TOML_PROVENANCE_PREFIX
from .paths import _TXT_PROVENANCE_PREFIX as _TXT_PROVENANCE_PREFIX
from .paths import _atomic_write_text as _atomic_write_text
from .paths import _refuse_breaking_write as _refuse_breaking_write
from .paths import _safe_topic_relpath as _safe_topic_relpath
from .paths import _utc_stamp as _utc_stamp
from .paths import live_path as live_path
from .paths import resolve_product_topic as resolve_product_topic
from .paths import staged_path as staged_path
from .paths import staging_dir as staging_dir
from .promotion import PromoteBatchResult as PromoteBatchResult
from .promotion import promote as promote
from .promotion import promote_all as promote_all
from .snapshot import _require_valid_css as _require_valid_css
from .snapshot import _require_valid_txt as _require_valid_txt
from .snapshot import _stamp_txt_provenance as _stamp_txt_provenance
from .snapshot import restore as restore
from .snapshot import snapshot_dir as snapshot_dir
from .snapshot import snapshot_topic as snapshot_topic
from .staging import _require_parsable_toml as _require_parsable_toml
from .staging import _stamp_toml_provenance as _stamp_toml_provenance
from .staging import diff as diff
from .staging import diff_all as diff_all
from .staging import list_staged as list_staged
from .staging import stage as stage
