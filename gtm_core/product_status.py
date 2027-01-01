"""Where each declared product stands: ready, being set up, or not started — structured, read-only.

``messaging_intake.describe_product_readiness`` answers the same question as prose for one named
second product and refuses the default product. A screen needs a row per product, the default
included, with the files still owed and the files waiting for review. This is that row, built on the
facts a run uses (``run_scope._load_facts``) so the list and the run can never disagree about which
product has which files.

**Judging the default product.** A second product's files live in ``products/<slug>/``. The default
product is the company's own, so it owns the company-level ``knowledge/`` files; a copy under
``products/<default>/`` wins when there is one, as it does for a run. It is judged on the same
five source files and the same rule as any other product: nothing present is ``not-started``,
everything present is ``ready``, anything between is ``being-set-up``.

**The derived matrix.** ``hook-matrix.md`` is generated from ``angles.toml``, so it is something to
supply only once ``angles.toml`` exists. It is listed as missing exactly then, and a product whose
matrix has not been generated is reported ``being-set-up`` rather than ``ready``: the readers of the
matrix refuse without it. (``run_scope`` offers such a product to a run, because the matrix is the
one required file a run scope does not insist on; this list is the stricter of the two.)

**Live means current.** A matrix this system generated (banner on line 1) is live only while it
still equals a render of the product's ``angles.toml`` and the files it names. One generated from
earlier angles, or one whose registry no longer loads (the promote that moved the angles stood, the
regeneration failed), stays in place but is not live, so the product is ``being-set-up`` until the
owner fixes the cause and the matrix is regenerated. A hand-authored matrix is the tenant's own and
is not judged against ``angles.toml``. :func:`matrix_is_live` is the one rule; ``product_choice``
uses it too, so the status list and run selection cannot disagree.

Staged is not live. Files under ``content/<profile>/knowledge-staging/products/<slug>/`` are
listed so a person can find what awaits review, but they never move a product's status.

Read-only: nothing here creates a folder, takes a lock or writes a file. A profile whose PROFILE.md
cannot be read raises :class:`~gtm_core.run_scope.ScopeError` (``profile-unreadable``), as a run
would.
"""

from __future__ import annotations

from pathlib import Path

from . import run_scope
from .field_labels import copy_for
from .messaging import matrix_view, registry
from .messaging_intake import PRODUCT_ONBOARD_FILES, STAGING_DIRNAME
from .paths import _safe_segment
from .product_manifest import PRODUCT_DERIVED, PRODUCT_REQUIRED

_PURPOSE = {name: purpose for name, purpose, _how in PRODUCT_ONBOARD_FILES}
#: The files a person supplies, in the order the intake describes them.
_SOURCES = [n for n, _p, _h in PRODUCT_ONBOARD_FILES if n in PRODUCT_REQUIRED - PRODUCT_DERIVED]
_MATRIX = "hook-matrix.md"
_BASIS = "angles.toml"


def _staged(content_root: Path, profile: str, slug: str) -> list[str]:
    try:
        folder = (
            content_root / profile / STAGING_DIRNAME / "products" / _safe_segment(slug, "product")
        )
    except ValueError:
        return []
    if not folder.is_dir():
        return []
    return sorted(
        p.relative_to(folder).as_posix()
        for p in folder.rglob("*")
        if p.is_file() and not p.is_symlink() and not any(s.startswith(".") for s in p.parts)
    )


def _not_stale(profiles_root: Path, profile: str, slug: str) -> bool:
    """False for a generated matrix that no longer matches its ``angles.toml``, or whose registry
    cannot be loaded to prove it does. A hand-authored matrix is not ours to judge: True."""
    try:
        path = matrix_view.matrix_path(profiles_root, profile, product=slug)
        if not path.is_file() or not matrix_view.is_generated(
            path.read_text(encoding="utf-8", errors="replace")
        ):
            return True
        reg = registry.load(profile, profiles_root=profiles_root, product=slug)
        return matrix_view.matrix_state(reg, path) == matrix_view.CURRENT
    except (registry.RegistryError, run_scope.ScopeError, OSError, UnicodeDecodeError, ValueError):
        return False


def matrix_is_live(
    profiles_root: Path, profile: str, slug: str, *, is_default: bool = False
) -> bool:
    """Whether ``slug``'s derived ``hook-matrix.md`` is live: a file that says something (the
    default product may keep it at company level) and, when generated, still current."""
    try:
        folder = profiles_root / profile / "products" / _safe_segment(slug, "product")
    except ValueError:
        return False
    company = profiles_root / profile / "knowledge" / _MATRIX
    present = run_scope._has_content(folder / _MATRIX) or (
        is_default and run_scope._has_content(company)
    )
    return present and _not_stale(profiles_root, profile, slug)


def _live(
    facts: run_scope._Facts, profiles_root: Path, profile: str, slug: str, is_default: bool
) -> tuple[list[str], bool]:
    """(source files still missing, whether the derived matrix is live) for one product."""
    profile_dir = profiles_root / profile
    try:
        folder = profile_dir / "products" / _safe_segment(slug, "product")
    except ValueError:
        return list(_SOURCES), False
    matrix_live = matrix_is_live(profiles_root, profile, slug, is_default=is_default)
    if is_default:
        company = profile_dir / "knowledge"

        def has(name: str) -> bool:
            return run_scope._has_content(folder / name) or run_scope._has_content(company / name)

        return [n for n in _SOURCES if not has(n)], matrix_live
    if slug in facts.second:
        owed: set[str] = set()
    else:
        owed = set(facts.partial.get(slug, _SOURCES))
    return [n for n in _SOURCES if n in owed], matrix_live


def product_statuses(profile: str, *, profiles_root: Path, content_root: Path) -> list[dict]:
    """One row per declared product, in declaration order:
    ``{slug, name, is_default, status, missing: [{file, what_it_is_for}], staged: [file]}``."""
    facts = run_scope._load_facts(profile, profiles_root)
    rows = []
    for product in facts.products:
        is_default = product.slug == facts.default
        owed, matrix_live = _live(facts, profiles_root, profile, product.slug, is_default)
        missing = list(owed)
        if _BASIS not in owed and not matrix_live:
            missing.append(_MATRIX)
        nothing_live = len(owed) == len(_SOURCES) and not matrix_live
        rows.append(
            {
                "slug": product.slug,
                "name": run_scope._clean(product.name),
                "is_default": is_default,
                "status": "not-started" if nothing_live else "being-set-up" if missing else "ready",
                "missing": [
                    {"file": f, "what_it_is_for": _PURPOSE[f], **copy_for("knowledge", f)}
                    for f in missing
                ],
                "staged": _staged(content_root, profile, product.slug),
            }
        )
    return rows
