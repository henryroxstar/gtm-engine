"""Declare a product on an existing company — append ONE entry to ``PROFILE.md``'s ``products`` list.

The ninth writer for ``profiles/`` (see ``docs/RULES.md``, "The writer set for ``profiles/``,
stated once"), and the first a logged-in user can drive through the products API. It is shaped
to be safe to hand to a user:

* **Add-only and key-scoped.** It inserts one flow-style line after the last line of the existing
  ``products:`` sequence. No other byte of the file moves (line endings, comments, key order and a
  missing final newline all survive), and it never writes ``default_product``.
* **Verified by re-parse.** The edited text is parsed with the SAME strict reader a run uses
  (``run_scope._products_block``); the result must be exactly "the old block plus the new entry,
  every other key equal". Anything else leaves the file untouched (``declare-unverified``).
* **Hostile text cannot alter the file.** The slug, name and capabilities are written JSON-quoted,
  with the few characters YAML would treat as line breaks or reject escaped as well.
* **Capped.** At most ``MAX_PRODUCTS`` products per profile, so a user cannot grow ``PROFILE.md``
  without bound.
* **Atomic and serialised.** A temp file in the same folder, ``fsync``, ``os.replace``, under
  ``profile_lock``. The lock is for operator and API use, never inside a run (a run holds it for
  its whole life, so a call from inside one would wait forever).

``edit`` and ``remove`` (PRD-075 A1-R11, A1-R12) keep every one of those guarantees. ``edit`` re-emits
ONE entry's line (name and capabilities; the slug is immutable); ``remove`` deletes one entry's line
and, when it was the default, swaps the value of ``default_product`` for a caller-named product. Both
only handle products written one per line as a flow mapping (what the renderer and ``add`` write): any
other shape, or anything the re-parse cannot prove, is ``product-update-unverified`` and nothing is
written. ``remove`` also deletes the product's folder and its staged candidates, but only after the new
text is proven and before ``PROFILE.md`` is rewritten: a failure in between leaves a declared product
with no files (nothing selects it), never a folder for a product nobody listed (which would refuse
every run). A repeat call resumes.

Declaring a product does not make it selectable. A run offers a product only once its folder holds
every required file (``run_scope``), so a declared product with no files changes no run.

The module has its own write helper on purpose: the writer-set contract
(``tests/contracts/test_profiles_writer_set_is_complete.py``) credits a write to the module that
performs it, and this module's guarantees are the ones its table row states.

CLI::

    python -m gtm_core.product_declare add --profile P --slug S --name N [--capability C ...] \\
        --profiles-root R --content-root C
    python -m gtm_core.product_declare edit --profile P --slug S [--name N] \\
        [--capability C ... | --clear-capabilities] --profiles-root R --content-root C
    python -m gtm_core.product_declare remove --profile P --slug S [--next-default S2] \\
        --profiles-root R --content-root C

Exit 0 = declared, 2 = refused (a code, a plain sentence and the next step, on stderr), 64 = bad
usage, 1 = the file could not be written.


PRD-101 PI-R4.1 Batch 6.10a: the pre-split ``product_declare.py`` monolith became this
package; every name it exposed is re-exported here, so ``from gtm_core.product_declare import X``
and ``gtm_core.product_declare.<name>`` attribute access are unchanged.
"""

from __future__ import annotations

import argparse as argparse
import contextlib as contextlib
import copy as copy
import json as json
import os as os
import re as re
import shutil as shutil
import stat as stat
import sys as sys
import tempfile as tempfile
import unicodedata as unicodedata
from collections.abc import Iterator as Iterator
from dataclasses import dataclass as dataclass
from pathlib import Path as Path

from .. import knowledge_staging as knowledge_staging
from .. import product_summary as product_summary
from .. import run_scope as run_scope
from ..locks import profile_lock as profile_lock
from ..paths import _safe_segment as _safe_segment
from ..product_manifest import PRODUCT_DERIVED as PRODUCT_DERIVED
from ..product_manifest import PRODUCT_REQUIRED as PRODUCT_REQUIRED
from ..run_scope import ScopeError as ScopeError
from .add import _line_ending_is_crlf as _line_ending_is_crlf
from .add import _refuse_unaddable as _refuse_unaddable
from .add import add as add
from .cli import _cli as _cli
from .cli import _Parser as _Parser
from .cli import declared_wording as declared_wording
from .edit import _flow_of as _flow_of
from .edit import _locate as _locate
from .edit import _Located as _Located
from .edit import _read_profile as _read_profile
from .edit import _split_flow as _split_flow
from .edit import _unproven_is_unverified as _unproven_is_unverified
from .edit import edit as edit
from .profile_io import _DEFAULT_KEY_RE as _DEFAULT_KEY_RE
from .profile_io import _UNVERIFIED as _UNVERIFIED
from .profile_io import _profile_path as _profile_path
from .profile_io import _refuse_name_taken as _refuse_name_taken
from .profile_io import _require_proven as _require_proven
from .profile_io import _unverified as _unverified
from .remove import Removed as Removed
from .remove import _remove_tree as _remove_tree
from .remove import remove as remove
from .validate import _CAPABILITY_RE as _CAPABILITY_RE
from .validate import _KEY_ANY_RE as _KEY_ANY_RE
from .validate import _KEY_LINE_RE as _KEY_LINE_RE
from .validate import _NAME_FORBIDDEN as _NAME_FORBIDDEN
from .validate import _SLUG_RE as _SLUG_RE
from .validate import _YAML_UNSAFE_RE as _YAML_UNSAFE_RE
from .validate import MAX_CAPABILITIES as MAX_CAPABILITIES
from .validate import MAX_NAME as MAX_NAME
from .validate import MAX_PRODUCTS as MAX_PRODUCTS
from .validate import NEXT_STEP as NEXT_STEP
from .validate import _clean_capabilities as _clean_capabilities
from .validate import _clean_name as _clean_name
from .validate import _keys as _keys
from .validate import _quote as _quote
from .validate import _validate as _validate
from .yaml_flow import _atomic_write as _atomic_write
from .yaml_flow import _block_span as _block_span
from .yaml_flow import _entry_line as _entry_line
from .yaml_flow import _indent as _indent
from .yaml_flow import _insertion as _insertion
from .yaml_flow import _is_dash as _is_dash
from .yaml_flow import _lines as _lines
from .yaml_flow import _Sequence as _Sequence
from .yaml_flow import _sequence as _sequence
