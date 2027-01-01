"""Cheap pre-render virality scorer for hooks.

Composite score made of three signals:

1. Retention-rubric model — a ``brain_radar`` model scores the script/storyboard
   against ``retention-rubric.md`` Part A.
2. Hook-bank prior — historical performance per ``hook_id × format`` from
   ``outcomes.jsonl``.
3. Pattern linter — deterministic checks from :mod:`gtm_core.hooks_lint`.

The module is stdlib + gtm_core only. The optional model call is isolated in
:func:`score_with_model`, which receives an injected ``model_caller`` so unit tests
can exercise the pure :func:`score` path without ``claude-agent-sdk`` installed and
so ``gtm_core`` never imports ``agent``.


PRD-101 PI-R4.1 Batch 6.10a: the pre-split ``hook_score.py`` monolith became this
package; every name it exposed is re-exported here, so ``from gtm_core.hook_score import X``
and ``gtm_core.hook_score.<name>`` attribute access are unchanged.
"""

from __future__ import annotations

import json as json
import re as re
from collections.abc import Awaitable as Awaitable
from collections.abc import Callable as Callable
from dataclasses import dataclass as dataclass
from pathlib import Path as Path
from typing import Any as Any

from .. import hooks as hk
from .. import hooks_lint as hl
from .. import outcomes as oc
from ..paths import _safe_segment as _safe_segment
from ..paths import resolve_content_root as resolve_content_root
from ..paths import resolve_profiles_root as resolve_profiles_root
from .cli import main as main
from .prior import _compute_pattern as _compute_pattern
from .prior import _compute_prior as _compute_prior
from .prior import _profile_baseline as _profile_baseline
from .prior import _tag_prefix as _tag_prefix
from .retention import build_retention_prompt as build_retention_prompt
from .retention import normalize_retention as normalize_retention
from .retention import parse_retention_response as parse_retention_response
from .scoring import _band_for as _band_for
from .scoring import score as score
from .scoring import score_with_model as score_with_model
from .weights import _BAND_HIGH as _BAND_HIGH
from .weights import _BAND_LOW as _BAND_LOW
from .weights import _BAND_MEDIUM as _BAND_MEDIUM
from .weights import _MIN_PRIOR_IMPRESSIONS as _MIN_PRIOR_IMPRESSIONS
from .weights import _RETENTION_MAX as _RETENTION_MAX
from .weights import DEFAULT_WEIGHTS as DEFAULT_WEIGHTS
from .weights import ScoreError as ScoreError
from .weights import ScoreResult as ScoreResult
from .weights import _weights_path as _weights_path
from .weights import load_weights as load_weights
from .weights import record_override as record_override
from .weights import record_score as record_score
from .weights import save_weights as save_weights
