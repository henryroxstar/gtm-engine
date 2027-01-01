"""Brand kit read core — company + product TOML, merged product-over-company, dotted lookup.

Split from brandkit.py (PRD-101 PI-R4.1 Batch 6.9); code moved verbatim.
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

from ..paths import resolve_knowledge_file

__all__ = [
    "BRAND_FILENAME",
    "_load_toml",
    "merge_kits",
    "brand_kit_paths",
    "load_brand_kit",
    "lookup",
]


#: The brand kit's bare filename. Flat by necessity — ``_safe_segment`` rejects any resolved
#: filename containing "/", which is the tenant traversal guard. Never make this a subpath.
BRAND_FILENAME = "BRAND.toml"


def _load_toml(path: Path) -> dict[str, Any]:
    """Parse ``path``, or return ``{}`` if it does not exist."""
    if not path.is_file():
        return {}
    with path.open("rb") as fh:
        return tomllib.load(fh)


def merge_kits(company: dict[str, Any], product: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge ``product`` over ``company``; product wins on every conflict.

    Nested tables merge key-by-key. Any non-table value (including lists) is replaced whole.
    Neither input is mutated.
    """
    merged = dict(company)
    for key, value in product.items():
        base = merged.get(key)
        if isinstance(base, dict) and isinstance(value, dict):
            merged[key] = merge_kits(base, value)
        else:
            merged[key] = value
    return merged


def brand_kit_paths(
    profiles_root: Path, profile: str, product: str | None = None
) -> tuple[Path, Path | None]:
    """Return ``(company_path, product_path)`` for the kit, product path ``None`` when absent.

    Delegates both lookups to :func:`resolve_knowledge_file`, which owns the traversal guard.
    ``product_path`` is ``None`` when no product was requested, or when the resolver fell back
    to the company file because the product kit does not exist — so the caller never merges a
    file with itself.
    """
    company = resolve_knowledge_file(profiles_root, profile, BRAND_FILENAME)
    if product is None:
        return company, None
    candidate = resolve_knowledge_file(profiles_root, profile, BRAND_FILENAME, product)
    return company, (None if candidate == company else candidate)


def load_brand_kit(profiles_root: Path, profile: str, product: str | None = None) -> dict[str, Any]:
    """The merged brand kit for ``profile`` (optionally product-bound). ``{}`` if none exists.

    Raises ``ValueError`` for an unsafe profile/product segment (from the resolver) and
    ``tomllib.TOMLDecodeError`` for a malformed kit — a broken kit is a hard failure, not a
    silently-empty one, because an empty kit renders off-brand rather than not at all.
    """
    company_path, product_path = brand_kit_paths(profiles_root, profile, product)
    company = _load_toml(company_path)
    if product_path is None:
        return company
    return merge_kits(company, _load_toml(product_path))


def lookup(kit: dict[str, Any], dotted: str) -> Any:
    """Fetch a dotted key (``"palette.primary"``) from ``kit``. Raises ``KeyError`` if absent."""
    node: Any = kit
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            raise KeyError(dotted)
        node = node[part]
    return node
