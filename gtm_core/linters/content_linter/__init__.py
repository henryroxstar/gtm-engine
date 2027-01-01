"""Content linter (spec §13.1, build-first) — enforces the platform playbooks so every asset
passes before review. Stdlib-only (no deps), runnable as a CLI gate and importable by
content-studio. Rules from docs/{linkedin,x,facebook,instagram}-optimization.md + spec §13.

Two advisory layers ride alongside the structural checks, both WARN-only (they never change the
exit code or block review): the prose-quality (human-voice) checks catch the AI "tells" a regex
can see (docs/playbooks/prose-craft.md); ``--ban-file`` adds the active profile's knowledge/voice-bans.txt.

Split 2026-11-22 (PI-R4.2) from the single 909-line ``tests/linter/content_linter.py`` into
``common`` (types + pattern tables), ``platforms``, ``prose``, ``safe_share`` and ``cli``; this
barrel re-exports the whole former module surface, so ``from gtm_core.linters.content_linter
import lint`` and friends are unchanged. CLI: ``python -m gtm_core.linters.content_linter``.
"""

from __future__ import annotations

from .cli import _DISPATCH, _load_bans, _selftest, lint, main, passes
from .common import (
    _AI_TELLS,
    _ANTITHESIS_RES,
    _EM_DASH_RE,
    _GENERIC_OPENERS,
    _HOSTNAME_RES,
    _QUOTED_SPAN_RE,
    _SECRET_RES,
    _TENANT_TOKENS,
    FB_BODY_MAX,
    FB_HASHTAG_MAX,
    FB_SEE_MORE,
    HASHTAG_RE,
    IG_CAROUSEL_MAX,
    IG_CAROUSEL_MIN,
    IG_REEL_MAX_S,
    IG_REEL_MIN_S,
    LI_BODY_MAX,
    LI_BODY_MIN,
    LI_CAROUSEL_MAX,
    LI_CAROUSEL_MIN,
    LI_HASHTAG_MAX,
    LI_HOOK_MAX,
    LI_HOOK_TARGET,
    URL_RE,
    X_THREAD_MAX,
    X_THREAD_MIN,
    X_TWEET_MAX,
    Violation,
    _load_denylist,
    _mask_quoted,
)
from .platforms import (
    _asset_text,
    _has_url,
    _hashtags,
    lint_facebook,
    lint_instagram,
    lint_linkedin,
    lint_x,
)
from .prose import (
    _ABSTRACT_OPEN_RE,
    _ACRONYM_ALLOWLIST,
    _ACRONYM_RE,
    _FLATTERY_OPEN_RE,
    _LISTICLE_SEMICOLON_MIN,
    _acronym_expanded,
    lint_prose_quality,
)
from .safe_share import lint_safe_to_share, passes_safe_to_share
