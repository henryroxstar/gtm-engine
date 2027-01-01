"""add — declare a new product in the profile markdown.

Split from product_declare.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import copy
from pathlib import Path

from .. import product_summary, run_scope
from ..locks import profile_lock
from ..paths import _safe_segment
from ..run_scope import ScopeError
from .validate import MAX_PRODUCTS, _keys, _validate
from .yaml_flow import _atomic_write, _block_span, _entry_line, _insertion

__all__ = [
    "add",
    "_line_ending_is_crlf",
    "_refuse_unaddable",
]


def add(
    profile: str,
    slug: str,
    name: str,
    capabilities: tuple[str, ...] | list[str] = (),
    *,
    profiles_root: Path,
    content_root: Path,
    wait: bool = True,
) -> Path:
    """Append one product to ``profiles/<profile>/PROFILE.md``. Returns the file written.

    ``wait=False`` raises :class:`~gtm_core.locks.LockBusy` instead of waiting when the company's
    lock is held (a running pipeline holds it for its whole run); an API caller should be told to
    retry, not left hanging.

    Raises :class:`~gtm_core.run_scope.ScopeError` (a stable ``code``, a plain sentence) for every
    refusal; nothing is written in that case.
    """
    name, caps = _validate(slug, name, tuple(capabilities))
    try:
        path = profiles_root / _safe_segment(profile, "profile") / "PROFILE.md"
    except ValueError:
        raise ScopeError(
            "profile-name-invalid", "That is not a valid company folder name."
        ) from None
    with profile_lock(content_root, profile, blocking=wait):
        if path.is_symlink():
            raise ScopeError(
                "profile-unreadable", "PROFILE.md is a link, which this will not edit."
            )
        try:
            text = path.read_bytes().decode("utf-8")
        except FileNotFoundError:
            text = ""
        except (OSError, UnicodeDecodeError):
            raise ScopeError(
                "profile-unreadable", "PROFILE.md could not be read, so no product was added."
            ) from None
        # A run reads PROFILE.md in text mode (universal newlines), so this reads it the same way:
        # all analysis is on the LF view, and the file's own line ending is put back on the way out.
        crlf = _line_ending_is_crlf(text)
        text = text.replace("\r\n", "\n")
        old = run_scope._products_block(text)
        existing = old.get("products")
        span = _block_span(text)
        if span is None or not isinstance(existing, list) or not existing:
            raise ScopeError(
                "products-block-shape",
                "PROFILE.md has no products list with at least one product to add to.",
            )
        position, indent, eol = _insertion(text, span)
        _refuse_unaddable(old, existing, slug, name)
        new_text = text[:position] + _entry_line(slug, name, caps, indent) + eol + text[position:]
        expected = copy.deepcopy(old)
        expected["products"] = [
            *existing,
            {"slug": slug, "name": name, "capabilities": list(caps), "flagship": False},
        ]
        try:
            ok = run_scope._products_block(new_text) == expected
        except ScopeError:
            ok = False
        if not ok:
            raise ScopeError(
                "declare-unverified",
                "The edit could not be proven to change nothing but the new product, so "
                "PROFILE.md was left as it was.",
            )
        if crlf:
            new_text = new_text.replace("\n", "\r\n")
        _atomic_write(path, new_text.encode("utf-8"))
        product_summary.regenerate(profile, profiles_root=profiles_root)  # A1-R4: the derived view
    return path


def _line_ending_is_crlf(text: str) -> bool:
    """True for an all-CRLF file, False for an all-LF one; refuses anything that mixes the two.

    A file that mixes endings (or holds a bare CR) cannot be put back byte for byte after an edit
    made on its LF view, so it is refused rather than rewritten.
    """
    crlf = "\r\n" in text
    if "\r" in text.replace("\r\n", "\n") or (crlf and text.count("\r\n") != text.count("\n")):
        raise ScopeError(
            "products-block-shape",
            "PROFILE.md mixes line-ending styles, so this change cannot leave every other line "
            "exactly as it is.",
        )
    return crlf


def _refuse_unaddable(old: dict, existing: list, slug: str, name: str) -> None:
    """The refusals that depend on what the profile already declares."""
    if len(existing) >= MAX_PRODUCTS:
        raise ScopeError("product-limit", f"This company already has {MAX_PRODUCTS} products.")
    declared = [str(p["slug"]) for p in existing]
    if str(old.get("default_product") or "") not in declared:
        raise ScopeError(
            "no-default-product",
            "PROFILE.md does not name a default product that is one of its products. Adding "
            "another could silently change which product runs use.",
        )
    new_keys = _keys(slug, name)
    for p in existing:
        if new_keys & _keys(str(p["slug"]), str(p.get("name") or p["slug"])):
            raise ScopeError(
                "product-exists", "A product with that id or name already exists in this company."
            )
