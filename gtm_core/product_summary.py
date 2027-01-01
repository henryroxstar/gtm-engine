"""``knowledge/product.md``: the company's product overview, kept in step with ``PROFILE.md``
(PRD-075 A1-R4, audit F2).

Onboarding renders ``product.md`` once from the draft. A product added, renamed or removed later
changed ``PROFILE.md`` and nothing else, so every skill that read ``product.md`` described a company
that no longer existed. The file is now a **derived view**: its first body line is :data:`BANNER`,
and ``product_declare`` add, edit and remove call :func:`regenerate` after they write.

What regeneration keeps and what it makes up:

* a section already written for a product (matched by the slug in its ``<!-- product: slug -->``
  marker, so a rename keeps its description) is carried over byte for byte, with only the heading
  following the new name;
* a product with no section gets a stub that says it has not been described, and lists its
  capabilities, which ``PROFILE.md`` does hold;
* a product no longer declared loses its section.

A ``product.md`` WITHOUT the banner is hand-kept (some carry tables other readers parse), so it is
never regenerated: the call reports ``not-generated`` and writes nothing. The lifecycle frontmatter
(``source`` / ``refreshed`` / ``review``) stays required and stays on the file: the banner is not a
freshness exemption, and ``refreshed`` moves only when the content does.

Writes one file, atomically, and is called under the caller's ``profile_lock``. It never raises for
a view it cannot rebuild: the product change that triggered it has already succeeded, and the status
it returns (and ``check``) says what state the view is in. ``python -m gtm_core.product_summary
check|regenerate --profile P`` is the operator's drift check.
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import date
from pathlib import Path

from . import run_scope
from .fsio import atomic_write_text
from .knowledge_meta import parse_frontmatter, upsert_frontmatter
from .paths import _safe_segment, resolve_profiles_root

BANNER = "<!-- gtm_core.product_summary:generated -->"
PRODUCT_FILE = "product.md"
_HEADER = "# Product Overview"
_SEPARATOR = "\n\n---\n\n"
_MARKER = re.compile(r"<!-- product: (\S+) -->")


def marker(slug: str) -> str:
    return f"<!-- product: {slug} -->"


def _declared(profiles_root: Path, profile: str) -> list[dict] | None:
    """The products ``PROFILE.md`` declares, in order, or None when they cannot be read."""
    try:
        text = (profiles_root / _safe_segment(profile, "profile") / "PROFILE.md").read_text(
            encoding="utf-8"
        )
        products = run_scope._products_block(text.replace("\r\n", "\n")).get("products")
    except (OSError, UnicodeDecodeError, ValueError, run_scope.ScopeError):
        return None
    return [p for p in products if isinstance(p, dict) and p.get("slug")] if products else None


def _sections(body: str) -> dict[str, str]:
    """Each product section of a generated body, by the slug in its marker."""
    out: dict[str, str] = {}
    for part in body.split(_SEPARATOR):
        start = re.search(r"^## ", part, re.M)  # the first part also holds the banner and title
        found = _MARKER.search(part)
        if start and found:
            out[found.group(1)] = part[start.start() :].strip("\n")
    return out


def _stub(product: dict) -> str:
    caps = ", ".join(str(c) for c in product.get("capabilities") or []) or "_none_"
    return (
        f"## {product['name']}\n{marker(product['slug'])}\n\n"
        "_Not described yet. Add a description on the Products page._\n\n"
        f"**Capabilities:** {caps}"
    )


def _retitled(section: str, name: str) -> str:
    """The carried-over section with its heading following the product's current name."""
    head, _, rest = section.partition("\n")
    return f"## {name}\n{rest}" if head.startswith("## ") else section


def render_body(products: list[dict], existing_body: str) -> str:
    """The generated body for ``products``, reusing the sections ``existing_body`` already has."""
    have = _sections(existing_body)
    parts = [
        _retitled(have[p["slug"]], p["name"]) if p["slug"] in have else _stub(p) for p in products
    ]
    return f"{BANNER}\n{_HEADER}\n\n" + _SEPARATOR.join(parts) + "\n"


def _read(path: Path) -> str | None:
    if path.is_symlink() or not path.is_file():
        return None
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _status(profile: str, profiles_root: Path, *, write: bool, today: date | None = None) -> str:
    path = profiles_root / _safe_segment(profile, "profile") / "knowledge" / PRODUCT_FILE
    if not path.exists() and not path.is_symlink():
        return "missing"
    text = _read(path)
    products = _declared(profiles_root, profile)
    if text is None or products is None:
        return "unreadable"
    meta, body = parse_frontmatter(text)
    if not body.lstrip("\n").startswith(BANNER):
        return "not-generated"
    new_body = render_body(products, body.lstrip("\n"))
    if new_body == body.lstrip("\n"):
        return "current"
    if not write:
        return "stale"
    refreshed = (today or date.today()).isoformat()
    new_text = upsert_frontmatter(new_body, {**meta, "refreshed": refreshed}) if meta else new_body
    atomic_write_text(path, new_text)
    return "regenerated"


def regenerate(profile: str, *, profiles_root: Path, today: date | None = None) -> str:
    """Rebuild ``product.md`` from ``PROFILE.md``. One of ``regenerated``, ``current``,
    ``not-generated`` (hand-kept: untouched), ``missing`` or ``unreadable`` (nothing written)."""
    try:
        return _status(profile, profiles_root, write=True, today=today)
    except (OSError, ValueError):
        return "unreadable"


def check(profile: str, *, profiles_root: Path) -> str:
    """``current``, ``stale`` (a product was declared or removed without a regenerate), or one of
    the statuses :func:`regenerate` returns for a file it would not touch. Writes nothing."""
    try:
        return _status(profile, profiles_root, write=False)
    except (OSError, ValueError):
        return "unreadable"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m gtm_core.product_summary")
    parser.add_argument("action", choices=["check", "regenerate"])
    parser.add_argument("--profile", required=True)
    parser.add_argument("--profiles-root", default=None, help="default: the resolved profiles root")
    args = parser.parse_args(argv)
    root = Path(args.profiles_root) if args.profiles_root else resolve_profiles_root()
    if args.action == "check":
        status = check(args.profile, profiles_root=root)
    else:
        status = _regenerate_locked(args.profile, root)
        if status is None:
            print(f"{args.profile!r} is in use by a run right now: try again when it finishes.")
            return 1
    print(f"product.md: {status}")
    return 1 if status in ("stale", "unreadable") else 0


def _regenerate_locked(profile: str, profiles_root: Path) -> str | None:
    """``regenerate`` under the company lock, as every other ``profiles/`` writer takes it; ``None``
    when a run holds the lock (the operator retries; the file is untouched)."""
    from .locks import LockBusy, profile_lock
    from .paths import resolve_content_root

    try:
        _safe_segment(profile, "profile")
        with profile_lock(resolve_content_root(), profile, blocking=False):
            return regenerate(profile, profiles_root=profiles_root)
    except LockBusy:
        return None


if __name__ == "__main__":
    sys.exit(main())
