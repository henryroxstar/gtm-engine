"""Brand kit reader — company kit + product kit, merged product-over-company.

The brand kit (``BRAND.toml``) turns "consistent branding" from a discipline problem into a
lookup: palette, typography, asset paths, imagery style, caption style, the disclosure string,
and the render-identity handles (``soul_id`` / ``reference_element_ids`` / ``voice_id`` /
``restyle_preset_id`` / ``consent_note``) all live in tenant data, so a render is on-brand by
config rather than by remembering to prompt for it.

WHY THIS MODULE EXISTS
----------------------
:func:`gtm_core.paths.resolve_knowledge_file` returns exactly ONE path — the product file or
the company file, never both. That is correct for prose knowledge (a product's ICP *replaces*
the company's), but wrong for a brand kit: a product that overrides one palette key would
silently drop every other key, so product kits have to be self-contained and shared keys get
duplicated by hand. That duplication is precisely the drift failure the documentation-map rule
exists to prevent.

So this module calls the resolver TWICE — once profile-wide, once product-bound — and merges.
It builds no paths of its own: every segment still goes through ``_safe_segment`` inside the
resolver, so this adds NO new traversal surface (CLAUDE.md tenant boundary).

MERGE SEMANTICS
---------------
Recursive per-key merge, product wins. A product kit carries only its deltas::

    company [palette] {canvas="#0E0E0E", primary="#E8E8E8", rule="#2A2A2A"}
    product [palette] {primary="#A8512F"}
    merged  [palette] {canvas="#0E0E0E", primary="#A8512F", rule="#2A2A2A"}

Note this differs from whole-file override: ``primary`` is replaced, ``canvas`` and ``rule``
survive. Lists are replaced wholesale, not concatenated — a product that declares
``fallback_stack`` means *that* stack, not the company's plus its own.

Both files are optional. Missing company kit → the product kit alone; missing product kit →
the company kit alone; neither → ``{}``. A profile with no brand kit at all is not an error,
it just has nothing to look up.

CLI (skills are markdown and cannot import Python, so they shell out — same pattern as
``gtm_core.resolve_knowledge``)::

    python -m gtm_core.brandkit --profile P [--product S]                # merged kit as JSON
    python -m gtm_core.brandkit --profile P --product S --key palette.primary   # one value, raw
    python -m gtm_core.brandkit --profile P [--product S] \\
        --set identity.soul_id --value chr_abc123 [--note "…"] [--create]       # WRITE one identity key

IDENTITY WRITES (§5.6 — the ``identity-kit`` skill)
----------------------------------------------------
``[identity]`` holds the opaque handles this module ALSO writes — the authoritative list is
:data:`_WRITABLE_IDENTITY_KEYS` (it has grown four times since this paragraph was written, so
read it there rather than from a count here). Every one is a plain string except
``reference_element_ids``, which is a list of strings. ``voice_engine`` selects which model/engine
renders ``voice_id`` — either a ``variant`` of Higgsfield's own ``text2speech_v2`` model, or (for
``"qwen_audio"``) an entirely different TTS model chosen specifically because it accepts a
per-call emotional-direction ``instruction`` the others don't — empty/absent means "use the
provider's default"; a non-default value is restricted to a fixed enum (see
``_VOICE_ENGINE_VALUES``) so a typo can't silently fall through to a provider error at render
time. Every other section of a brand kit is read-only through this module — writes are
scoped to exactly this one table, on purpose: ``identity-kit`` is the only skill in the
onboarding family allowed to touch ``profiles/<active>/``, and it does so ONLY through
:func:`set_identity_value` (never an ``Edit``/``Write`` tool on the TOML directly), which keeps
``_safe_segment`` in the loop via :func:`brand_kit_paths` exactly like every read here, and
verifies the write round-trips before it lands (a failed verify leaves the file untouched).
The write is a targeted TEXT edit of the ``[identity]`` table only — every other section,
comment, and key ordering in the file survives byte-for-byte.

PRD-101 PI-R4.1 Batch 6.9: the pre-split ``brandkit.py`` monolith became this package;
every name it exposed is re-exported here, so ``from gtm_core.brandkit import X`` and
``gtm_core.brandkit.<name>`` attribute access are unchanged.
"""

from __future__ import annotations

import argparse as argparse
import json as json
import os as os
import re as re
import sys as sys
import tomllib as tomllib
from collections.abc import Iterable as Iterable
from datetime import UTC as UTC
from datetime import datetime as datetime
from pathlib import Path as Path
from typing import Any as Any

from ..brandkit_css import render_tokens_css as render_tokens_css
from ..paths import PathConfig as PathConfig
from ..paths import _safe_segment as _safe_segment
from ..paths import resolve_knowledge_file as resolve_knowledge_file
from .cli import _run_check as _run_check
from .cli import _run_set as _run_set
from .cli import main as main
from .consistency import _check_cross_renderer_agreement as _check_cross_renderer_agreement
from .consistency import check_brand_consistency as check_brand_consistency
from .identity import _CONTROL_CHAR_RE as _CONTROL_CHAR_RE
from .identity import _IDENTITY_HEADER_RE as _IDENTITY_HEADER_RE
from .identity import _LIST_VALUED_KEYS as _LIST_VALUED_KEYS
from .identity import _SECTION_HEADER_RE as _SECTION_HEADER_RE
from .identity import _VOICE_ENGINE_VALUES as _VOICE_ENGINE_VALUES
from .identity import _VOICE_GRADE_VALUES as _VOICE_GRADE_VALUES
from .identity import _WRITABLE_IDENTITY_KEYS as _WRITABLE_IDENTITY_KEYS
from .identity import _toml_scalar as _toml_scalar
from .identity import identity_write_target as identity_write_target
from .identity import set_identity_value as set_identity_value
from .kit import BRAND_FILENAME as BRAND_FILENAME
from .kit import _load_toml as _load_toml
from .kit import brand_kit_paths as brand_kit_paths
from .kit import load_brand_kit as load_brand_kit
from .kit import lookup as lookup
from .kit import merge_kits as merge_kits
from .policy import _SUITE_ONLY_ALLOWED_ASSETS as _SUITE_ONLY_ALLOWED_ASSETS
from .policy import _VALID_ARCHETYPES as _VALID_ARCHETYPES
from .policy import _VALID_OVERRIDE_POLICIES as _VALID_OVERRIDE_POLICIES
from .policy import _VALID_PANEL_STYLES as _VALID_PANEL_STYLES
from .policy import _VALID_VFX_TIERS as _VALID_VFX_TIERS
from .policy import _check_product_kit_policy as _check_product_kit_policy
from .policy import _scan_text_for_denied_tokens as _scan_text_for_denied_tokens
from .policy import design_system_denied as design_system_denied
from .policy import scan_denied as scan_denied
from .policy import validate_design_system_policy as validate_design_system_policy
