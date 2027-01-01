"""The manifest writer the verification rules assume exists (F5).

``identity_used``, ``lip_sync_source``, asset paths, and the would-post binary are, today,
model-emitted markdown prose — no Python code writes or validates them. That means every "assert
the writer, not the gate" claim in the verification table has nothing to assert against,
and it is why silent errors #3, #4, #8, #11, and #15 (a manifest naming a path that was never
written; an empty ``identity_used`` on a generated asset; a VO asset with no ``lip_sync_source``)
have shipped live at least once (``render-9x16.json`` names ``…-final.mp4``, which does not exist
in the tree today — reproduced by :func:`test_write_refuses_a_manifest_naming_a_missing_path`).

This module is a thin, refusing writer for two sibling JSON documents per ``(profile, slug,
ratio)``:

``render-<ratio>.json``
    What the generation layer produced — provider job ids, cost, ``identity_used``,
    ``lip_sync_source``, and the raw asset path.

``finish-<ratio>.json``
    What :mod:`gtm_core.video_finish` did to it — the ordered stage list, the plan census
    (grade/overlay/loudnorm counts), and the finished asset path. Written by that module, not
    this one; :func:`load_finish` reads it back for :func:`gtm_core.video_lint` and
    :func:`gtm_core.outcomes`.

Both are validated with the same refusal rules on write, so a bad manifest never lands on disk:

* a generated or restyled asset (``identity_used`` non-empty by *provenance*, tracked via the
  caller-supplied ``synthetic`` flag — see :func:`write_render_manifest`) may not claim an empty
  ``identity_used``;
* an asset carrying ``"voice"`` in ``identity_used`` must record ``lip_sync_source``;
* a synthetic asset must record the verbatim ``prompt`` that produced it (Phase 18, R2 —
  0/3 manifests shipped before this rule carried the prompt, so the exact bytes sent for
  every asset were unrecoverable, including the ad-hoc wardrobe fix behind a 22.5-credit
  discard);
* every path field named in the manifest must exist on disk at write time.

CLI is read-only (validate an existing manifest against the same rules the writer enforces)::

    uv run python -m gtm_core.render_manifest validate render-9x16.json


PRD-101 PI-R4.1 Batch 6.10a: the pre-split ``render_manifest.py`` monolith became this
package; every name it exposed is re-exported here, so ``from gtm_core.render_manifest import X``
and ``gtm_core.render_manifest.<name>`` attribute access are unchanged.
"""

from __future__ import annotations

import argparse as argparse
import hashlib as hashlib
import json as json
import sys as sys
from dataclasses import asdict as asdict
from dataclasses import dataclass as dataclass
from dataclasses import field as field
from dataclasses import fields as fields
from pathlib import Path as Path

from ..render_manifest_pool import validate_draft_pool as validate_draft_pool
from .cli import main as main
from .load import load_finish as load_finish
from .load import validate_render_file as validate_render_file
from .model import CAPTION_ROUTES as CAPTION_ROUTES
from .model import KNOWN_IDENTITY_VALUES as KNOWN_IDENTITY_VALUES
from .model import LIP_SYNC_SOURCES as LIP_SYNC_SOURCES
from .model import FinishManifest as FinishManifest
from .model import ManifestError as ManifestError
from .model import RenderManifest as RenderManifest
from .validate import COST_SOURCES as COST_SOURCES
from .validate import _sha256 as _sha256
from .validate import _validate_caption_route as _validate_caption_route
from .validate import _validate_cost as _validate_cost
from .validate import _validate_engine as _validate_engine
from .validate import _validate_identity as _validate_identity
from .validate import _validate_lip_sync as _validate_lip_sync
from .validate import _validate_paths_exist as _validate_paths_exist
from .validate import _validate_prompt as _validate_prompt
from .validate import _validate_storyboard as _validate_storyboard
from .write import _REQUIRED_FIELDS as _REQUIRED_FIELDS
from .write import _fill_identity_fields as _fill_identity_fields
from .write import load_render as load_render
from .write import write_finish_manifest as write_finish_manifest
from .write import write_render_manifest as write_render_manifest
