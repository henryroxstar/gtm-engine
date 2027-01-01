"""Learning cells — the unit of analysis a PMF question can actually be asked of.

A *sequence* is not a readable experimental unit. It bundles segment + seat + copy +
list source + send window, and all five vary together, so no per-sequence number is
ever a clean read. The 2026-08-18 seat split made this sharper rather than softer:
``Enterprise / Technical`` and ``Enterprise / Exec`` now differ in **audience and
message at the same time**, so a gap between them confounds the two and cannot be
read as either.

A **cell** is the smallest unit that holds one audience and one message::

    cell_id = "<segment>:<seat>:<variant>"      # e.g. "enterprise:technical:run500-enterprise-technical"

``segment`` comes from the enrolment CSV's own column, ``seat`` from
:func:`outreach_pack_linter.seat_of` on the recipient's title (the same resolver the
persona-lead gate uses, so the page and the gate can never disagree about who someone
is), and ``variant`` from the spec filename — one spec file is one variant by
construction since the 2026-08-18 split, which is what makes the filename a sound key.

The cell id is written onto an outcome row's existing ``tags`` list
(:mod:`gtm_core.outcomes`), whose docstring already names that field "the learning
axis". No schema change: the axis was designed for exactly this and never populated.

Stdlib-only and provider-free, like the dashboards that consume it. The
sequence → (list, spec) join is *data*, not inference: it is read from
``prospects/sequences/cells.toml`` rather than guessed from filenames, because a
wrong join silently attributes one seat's replies to another — the same class of
error as the wrong-copy incident this model exists to make visible.

CLI::

    python -m gtm_core.cells --profile P                 # cell table as JSON
    python -m gtm_core.cells --profile P --format text   # human-readable


PRD-101 PI-R4.1 Batch 6.10a: the pre-split ``cells.py`` monolith became this
package; every name it exposed is re-exported here, so ``from gtm_core.cells import X``
and ``gtm_core.cells.<name>`` attribute access are unchanged.
"""

from __future__ import annotations

import argparse as argparse
import csv as csv
import json as json
import tomllib as tomllib
from pathlib import Path as Path

from gtm_core.linters.outreach import seat_of as seat_of
from gtm_core.list_fit import role_fit as role_fit
from gtm_core.paths import _safe_segment as _safe_segment
from gtm_core.prospects_consolidate import _prospects_dir as _prospects_dir

from ..power import Z_CONF as Z_CONF
from ..power import Z_POWER as Z_POWER
from ..power import detectable_lift as detectable_lift
from ..power import wilson as wilson
from .build import _by_lane as _by_lane
from .build import _mark_comparability as _mark_comparability
from .build import build_cells as build_cells
from .cli import _cli as _cli
from .identity import BASE_OVERLAY as BASE_OVERLAY
from .identity import UNKNOWN as UNKNOWN
from .identity import _enrolled_cells as _enrolled_cells
from .identity import _resolver_overlay as _resolver_overlay
from .identity import cell_id as cell_id
from .identity import cells_by_sequence as cells_by_sequence
from .identity import cells_map_path as cells_map_path
from .identity import lane_by_sequence as lane_by_sequence
from .identity import lane_index as lane_index
from .identity import load_cell_map as load_cell_map
from .identity import variant_of as variant_of
from .overlaps import email_index as email_index
from .overlaps import list_overlaps as list_overlaps
from .overlaps import resolve_reply_cell as resolve_reply_cell
from .register import register_enrolled_sequence as register_enrolled_sequence
from .register import register_sequence as register_sequence
from .supply import _SIGNAL_KINDS as _SIGNAL_KINDS
from .supply import INTENT_FEEDS as INTENT_FEEDS
from .supply import classify_signal as classify_signal
from .supply import intent_profile as intent_profile
from .supply import supply_profile as supply_profile
