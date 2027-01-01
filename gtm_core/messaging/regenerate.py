"""Regenerate a product's ``hook-matrix.md`` in-process, after a promote.

The ``messaging matrix`` verb does this from the command line; the knowledge API needs the same
thing without a subprocess, so a user who approves the last of a product's files is not left with a
product that is "being set up" until somebody runs a CLI. This is a thin caller of the same pieces,
in the same order, with the same second lock:

1. ``registry.load`` — which also runs ``run_scope.require``, so an unnamed or unrunnable product
   refuses here exactly as it does for the verb;
2. ``cli._confine_matrix_target`` — the resolved target must be the product's own matrix (or this
   company's, for the default product); nothing else is ever written;
3. ``matrix_view.write_matrix`` — refuses a file it did not write (a hand-authored matrix).

It returns a short status instead of raising, because the caller has *already promoted the file*:
a matrix that cannot be written must be reported, never turn a successful promote into an error.

* ``"regenerated"`` — the matrix now matches ``angles.toml`` (written, or already current).
* ``"pending"`` — a second product's five source files are not all live yet; regeneration is
  refused for an incomplete product by design, and that is the normal state mid-setup.
* ``"failed"`` — the registry or the existing matrix needs a person (a hand-authored matrix, a
  claim an angle names that is gone, an unreadable file). The promote still stands.

Stdlib and ``gtm_core`` only; no network, no paid call (§R6).
"""

from __future__ import annotations

import logging
from pathlib import Path, PurePosixPath

from .. import run_scope
from ..product_manifest import PRODUCT_DERIVED, PRODUCT_REQUIRED
from ..product_status import product_statuses
from . import matrix_view, registry
from .cli import _confine_matrix_target

log = logging.getLogger(__name__)

REGENERATED = "regenerated"
PENDING = "pending"
FAILED = "failed"

#: The files a product supplies; ``hook-matrix.md`` is derived from them and is not one of them.
SOURCE_FILES = PRODUCT_REQUIRED - PRODUCT_DERIVED
_COMPANY_SOURCE_FILES = frozenset(
    {"claims.toml", "proof.toml", "premise-vocab.toml", "role-vocabulary.toml", "angles.toml"}
)
_DEFAULT_TRIGGER = "angles.toml"
_STAGING_DIRNAME = "knowledge-staging"

#: Failures a person fixes by editing a file — the same set ``messaging matrix`` prints plainly.
#: ``OSError`` is added for the write itself. Anything else is a bug and keeps its stack trace.
_EXPECTED = (
    registry.RegistryError,
    run_scope.ScopeError,
    FileNotFoundError,
    UnicodeDecodeError,
    OSError,
)


def regenerate_matrix(profile: str, product: str | None, *, profiles_root: Path) -> str:
    """Regenerate the matrix for ``product`` (``None``: a profile with no second product).

    Returns ``"regenerated"`` or ``"failed"``. Completeness is the caller's question
    (:func:`after_promote`); this refuses an incomplete second product like the verb does, which
    shows up as ``"failed"``.
    """
    try:
        reg = registry.load(profile, profiles_root=profiles_root, product=product)
        target = matrix_view.matrix_path(profiles_root, profile, product=product)
        _confine_matrix_target(target, profiles_root, profile, product)
        matrix_view.write_matrix(reg, target)
    except _EXPECTED as exc:
        log.warning(
            "hook matrix not regenerated for %s/%s: %s", profile, product, type(exc).__name__
        )
        return FAILED
    return REGENERATED


def _feeds_matrix(topic: str) -> str | None:
    """The product slug whose matrix ``topic`` feeds; ``""`` for a company-level registry source
    file; ``None`` when it feeds none."""
    parts = PurePosixPath(topic).parts
    if len(parts) == 1 and parts[0] in _COMPANY_SOURCE_FILES:
        return ""
    if len(parts) == 3 and parts[0] == "products" and parts[2] in SOURCE_FILES:
        return parts[1]
    return None


def _has_staged_company_siblings(content_root: Path, profile: str) -> bool:
    staging_root = content_root / profile / _STAGING_DIRNAME
    if not staging_root.is_dir():
        return False
    return any((staging_root / name).is_file() for name in _COMPANY_SOURCE_FILES)


def _company_matrix_needs_regen(profile: str, default: str | None, *, profiles_root: Path) -> bool:
    try:
        reg = registry.load(profile, profiles_root=profiles_root, product=default)
        target = matrix_view.matrix_path(profiles_root, profile, product=default)
    except _EXPECTED:
        return False
    state = matrix_view.matrix_state(reg, target)
    if state in (matrix_view.ABSENT, matrix_view.STALE):
        return True
    if state == matrix_view.HAND_AUTHORED and matrix_view.is_replaceable_stub(target):
        return True
    return False


def _after_company_promote(
    profile: str,
    topic: str,
    default: str | None,
    *,
    profiles_root: Path,
    content_root: Path,
) -> str | None:
    if _has_staged_company_siblings(content_root, profile):
        return PENDING
    name = PurePosixPath(topic).name
    if name == _DEFAULT_TRIGGER or _company_matrix_needs_regen(
        profile, default, profiles_root=profiles_root
    ):
        return regenerate_matrix(profile, default, profiles_root=profiles_root)
    return None


def after_promote(
    profile: str, topic: str, *, profiles_root: Path, content_root: Path
) -> str | None:
    """The ``hook_matrix`` status to report after ``topic`` was promoted; ``None`` when the file
    feeds no matrix.

    * Company-level registry files (``claims.toml``, ``proof.toml``, ``premise-vocab.toml``,
      ``role-vocabulary.toml``, ``angles.toml``) return ``"pending"`` while sibling registry
      files remain staged in ``content/<profile>/knowledge-staging/`` so alphabetical Web-App
      approval does not fail mid-batch. Once the last staged sibling promotes, ``angles.toml``
      (or any sibling when the matrix is absent, stale, or an unmodified template stub) triggers
      regeneration; an isolated non-angles edit whose matrix is already current returns ``None``.
    * One of a second product's five source files regenerates *that product's* matrix once all five
      are live, and is ``"pending"`` until then. Only the product's own folder is ever written.
    * Every other topic returns ``None``.
    """
    slug = _feeds_matrix(topic)
    if slug is None:
        return None
    try:
        rows = product_statuses(profile, profiles_root=profiles_root, content_root=content_root)
    except _EXPECTED:
        return FAILED
    default = next((r["slug"] for r in rows if r["is_default"]), None)
    if slug in ("", default):
        return _after_company_promote(
            profile, topic, default, profiles_root=profiles_root, content_root=content_root
        )
    row = next((r for r in rows if r["slug"] == slug), None)
    if row is None:
        return None
    if any(m["file"] in SOURCE_FILES for m in row["missing"]):
        return PENDING
    return regenerate_matrix(profile, slug, profiles_root=profiles_root)
