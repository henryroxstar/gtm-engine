"""Hook Library engine — tenant-scoped hook bank schema, persistence, and guards.

A hook is a portable unit of attention: `{ angle, opening_beat, payoff_promise,
format_affinity, proof_required }`. Tenant-specific hooks live in
`profiles/<tenant>/knowledge/hooks.toml`; this module reads/writes that file and
enforces the invariants that let the same hook render across text, image, and
video.

PRD-101 PI-R4.1 Batch 6.9: the pre-split ``hooks.py`` monolith became this package;
every name it exposed is re-exported here, so ``from gtm_core.hooks import X`` and
``gtm_core.hooks.<name>`` attribute access are unchanged.
"""

from __future__ import annotations

import argparse as argparse
import json as json
import re as re
import sys as sys
import tomllib as tomllib
from dataclasses import dataclass as dataclass
from dataclasses import field as field
from datetime import UTC as UTC
from datetime import datetime as datetime
from pathlib import Path as Path
from typing import Any as Any

from .. import fsio as fsio
from .. import outcomes as oc
from ..paths import resolve_knowledge_file as resolve_knowledge_file
from ..paths import resolve_profiles_root as resolve_profiles_root
from .cli import _main as _main
from .cli import main as main
from .ops import _latest_revive_ts as _latest_revive_ts
from .ops import _outcome_uses_hook as _outcome_uses_hook
from .ops import add_candidate as add_candidate
from .ops import demote_hook as demote_hook
from .ops import is_fatigued as is_fatigued
from .ops import list_hooks as list_hooks
from .ops import promote_hook as promote_hook
from .ops import promote_hooks_toml as promote_hooks_toml
from .ops import revive_hook as revive_hook
from .schema import BannedConfig as BannedConfig
from .schema import HistoryEvent as HistoryEvent
from .schema import Hook as Hook
from .schema import HookBank as HookBank
from .schema import OpeningBeat as OpeningBeat
from .schema import _str_list as _str_list
from .schema import _utc_now_iso as _utc_now_iso
from .store import _parse_hook_matrix as _parse_hook_matrix
from .store import _writable_hooks_path as _writable_hooks_path
from .store import hooks_matrix_path as hooks_matrix_path
from .store import hooks_toml_path as hooks_toml_path
from .store import load_hooks as load_hooks
from .store import migrate_from_matrix as migrate_from_matrix
from .store import save_hooks as save_hooks
from .toml_io import _read_toml as _read_toml
from .toml_io import _render_toml as _render_toml
from .toml_io import _toml_escape as _toml_escape
from .toml_io import toml_inline_list as toml_inline_list
