"""GTM outcome distiller — the learning tier of the closed loop (PRD Phase 4).

The GTM analogue of ``/lesson-distill``: reads the outcomes ledger (the capture tier,
``gtm_core.outcomes``), correlates results by **tag** (the angle/hook/persona/segment axis), and
writes a human-readable learnings note ``content/<profile>/learnings/<period>.md`` with a
``## Promote?`` section — candidate edits to the knowledge corpus (``hook-matrix.md``, ``voice.md``,
``case-studies.md``) that an operator applies by hand. It **owns** (overwrites) its own note and only
**reads** the tier below (outcomes.jsonl); it never edits the live corpus — closing the loop that
lets skills improve from results (pain #7).

Deterministic + files-only: a promote-worthy learning is one with enough observations and a clear
rate lift over baseline (the GTM analogue of lesson-distill's "appeared 2+ times"). Reusable across
every profile — takes ``content_root`` + ``profile``, never a global.

PRD-101 PI-R4.1 Batch 6.9: the pre-split ``gtm_distill.py`` monolith became this package;
every name it exposed is re-exported here, so ``from gtm_core.gtm_distill import X`` and
``gtm_core.gtm_distill.<name>`` attribute access are unchanged.
"""

from __future__ import annotations

import argparse as argparse
import json as json
import math as math
from collections.abc import Callable as Callable
from collections.abc import Collection as Collection
from datetime import UTC as UTC
from datetime import date as date
from datetime import datetime as datetime
from pathlib import Path as Path

from .. import hooks as hk
from .. import knowledge_staging as knowledge_staging
from .. import outcomes as oc
from .. import tweet_patterns as tp
from ..paths import resolve_content_root as resolve_content_root
from ..paths import resolve_profiles_root as resolve_profiles_root
from ..power import detectable_lift as detectable_lift
from .buckets import _FUNNEL_RATES as _FUNNEL_RATES
from .buckets import _add_content as _add_content
from .buckets import _aggregate_content_rows as _aggregate_content_rows
from .buckets import _blank_content_bucket as _blank_content_bucket
from .buckets import _by_axis as _by_axis
from .buckets import _check_lift as _check_lift
from .buckets import _finalize_content as _finalize_content
from .buckets import _pool_content_buckets as _pool_content_buckets
from .buckets import _row_platform as _row_platform
from .buckets import _tag_value as _tag_value
from .cli import _all_profiles as _all_profiles
from .cli import main as main
from .content import _demote_candidates as _demote_candidates
from .content import _promote_candidates as _promote_candidates
from .content import distill_content as distill_content
from .content import summarize_content as summarize_content
from .content import write_content_models as write_content_models
from .funnel import _FUNNEL_STAGES as _FUNNEL_STAGES
from .funnel import _MIN_EXPECTED_FOR_ZERO as _MIN_EXPECTED_FOR_ZERO
from .funnel import _funnel_ratio as _funnel_ratio
from .funnel import diagnose_content_funnel as diagnose_content_funnel
from .learnings import _MESSAGE_PREFIX as _MESSAGE_PREFIX
from .learnings import _REMEDY as _REMEDY
from .learnings import _STRUCTURAL_PREFIXES as _STRUCTURAL_PREFIXES
from .learnings import DEFAULT_LIFT as DEFAULT_LIFT
from .learnings import DEFAULT_MIN_SENT as DEFAULT_MIN_SENT
from .learnings import _classify_axis as _classify_axis
from .learnings import _membership as _membership
from .learnings import _period_label as _period_label
from .learnings import _rate as _rate
from .learnings import _remedy_line as _remedy_line
from .learnings import _require_list_tags as _require_list_tags
from .learnings import distill as distill
from .learnings import promote_candidates as promote_candidates
from .learnings import render_learnings as render_learnings
