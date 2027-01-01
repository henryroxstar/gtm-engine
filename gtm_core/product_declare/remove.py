"""remove — drop a declared product and its derived tree.

Split from product_declare.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import copy
import shutil
from dataclasses import dataclass
from pathlib import Path

from .. import knowledge_staging, product_summary, run_scope
from ..locks import profile_lock
from ..paths import _safe_segment
from ..run_scope import ScopeError
from .edit import _locate, _read_profile, _unproven_is_unverified
from .profile_io import _profile_path, _require_proven, _unverified
from .validate import _quote
from .yaml_flow import _atomic_write, _block_span, _indent

__all__ = [
    "Removed",
    "_remove_tree",
    "remove",
]


@dataclass(frozen=True)
class Removed:
    """What a removal did: the product, which default is now in force, and what files it removed."""

    slug: str
    name: str
    was_default: bool
    default_product: str | None
    folder_removed: bool
    staged_removed: bool


def _remove_tree(folder: Path, parent: Path) -> bool:
    """Remove ``folder`` (a direct child of ``parent``) if it exists; True when it did.

    A link is refused rather than followed or unlinked: it may point out of the company's tree.
    One retry, then the error: the caller repeats the whole call, which resumes here."""
    if folder.is_symlink() or (folder.exists() and not folder.is_dir()):
        raise ScopeError(
            "product-folder-unsafe",
            "A product folder is a link or not a folder, which this will not remove.",
        )
    if not folder.exists():
        return False
    if folder.resolve().parent != parent.resolve():
        raise ScopeError(
            "product-folder-unsafe", "A product folder resolves outside the company's own folder."
        )
    for attempt in (1, 2):
        try:
            shutil.rmtree(folder)
            return True
        except FileNotFoundError:
            return True
        except OSError:
            if attempt == 2:
                raise
    return True  # pragma: no cover - the loop always returns or raises


def remove(
    profile: str,
    slug: str,
    next_default: str | None = None,
    *,
    profiles_root: Path,
    content_root: Path,
    wait: bool = True,
) -> Removed:
    """Remove one product: its ``PROFILE.md`` entry, its folder and its staged candidates.

    The last product is refused. When ``slug`` is the default, ``next_default`` must name another
    declared product and becomes the value of ``default_product``; it is ignored otherwise. The new
    text is proven first, the files are removed next, and ``PROFILE.md`` is rewritten last, so a
    failure leaves a declared product with no files (not selectable), never an unlisted folder.
    A repeat call resumes. ``wait=False`` raises :class:`~gtm_core.locks.LockBusy`.
    """
    path = _profile_path(profiles_root, profile)
    with profile_lock(content_root, profile, blocking=wait):
        text, crlf = _read_profile(path)
        with _unproven_is_unverified():
            old = run_scope._products_block(text)
            existing = old.get("products")
            span = _block_span(text)
            if span is None or not isinstance(existing, list) or not existing:
                raise _unverified()
            located, extra = _locate(text, span, existing, slug)
        if len(existing) == 1:
            raise ScopeError("last-product", "A company needs at least one product.")
        remaining = [p for p in existing if str(p["slug"]) != slug]
        declared_default = str(old.get("default_product") or "")
        was_default = declared_default == slug
        edits: list[tuple[int, int, str]] = [(located.start, located.end, "")]
        expected = copy.deepcopy(old)
        expected["products"] = remaining
        if was_default:
            if not next_default:
                raise ScopeError(
                    "next-default-required",
                    "This is the default product. Choose which of the others becomes the default.",
                )
            if next_default == slug or next_default not in {str(p["slug"]) for p in remaining}:
                raise ScopeError(
                    "next-default-unknown", "The new default must be one of the remaining products."
                )
            if len(extra["default"]) != 1:
                raise _unverified()
            d_start, d_end, d_eol = extra["default"][0]
            indent = " " * _indent(text[d_start:d_end])
            edits.append(
                (d_start, d_end, f"{indent}default_product: {_quote(next_default)}{d_eol}")
            )
            expected["default_product"] = next_default
        new_text = text
        for start, end, repl in sorted(edits, reverse=True):
            new_text = new_text[:start] + repl + new_text[end:]
        _require_proven(new_text, expected)

        try:
            segment = _safe_segment(slug, "product")
        except ValueError:
            raise ScopeError(
                "product-folder-unsafe",
                "That product's id cannot name a folder, so none is removed.",
            ) from None
        products_dir = path.parent / "products"
        folder_removed = _remove_tree(products_dir / segment, products_dir)
        staged_dir = knowledge_staging.staging_dir(content_root, profile) / "products"
        staged_removed = _remove_tree(staged_dir / segment, staged_dir)
        _atomic_write(path, (new_text.replace("\n", "\r\n") if crlf else new_text).encode("utf-8"))
        product_summary.regenerate(profile, profiles_root=profiles_root)  # A1-R4: the derived view
    return Removed(
        slug=slug,
        name=str(located.entry.get("name") or slug),
        was_default=was_default,
        default_product=next_default if was_default else (declared_default or None),
        folder_removed=folder_removed,
        staged_removed=staged_removed,
    )
