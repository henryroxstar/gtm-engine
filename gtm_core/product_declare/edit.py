"""edit — rename/retarget a declared product; locating a product's flow block.

Split from product_declare.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import contextlib
import copy
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from .. import product_summary, run_scope
from ..locks import profile_lock
from ..run_scope import ScopeError
from .add import _line_ending_is_crlf
from .profile_io import (
    _DEFAULT_KEY_RE,
    _profile_path,
    _refuse_name_taken,
    _require_proven,
    _unverified,
)
from .validate import _clean_capabilities, _clean_name, _quote
from .yaml_flow import _atomic_write, _block_span, _indent, _sequence

__all__ = [
    "_unproven_is_unverified",
    "_Located",
    "_read_profile",
    "_split_flow",
    "_locate",
    "_flow_of",
    "edit",
]


@contextlib.contextmanager
def _unproven_is_unverified() -> Iterator[None]:
    """A block this writer cannot read or reshape is ``product-update-unverified`` here, never a
    different code: the person is told the same thing whichever way the block was unprovable."""
    try:
        yield
    except ScopeError as exc:
        if exc.code in {"profile-unreadable", "products-block-shape"}:
            raise _unverified() from None
        raise


@dataclass(frozen=True)
class _Located:
    """One product's line in the ``products:`` list: its offsets, the parsed entry and its pieces."""

    start: int
    end: int
    prefix: str  # everything on the line before the flow mapping ("  - ")
    tail: str  # whatever follows it: trailing spaces and a comment
    entry: dict


def _read_profile(path: Path) -> tuple[str, bool]:
    """``(LF text, was CRLF)`` of PROFILE.md; refuses a link, an unreadable file, mixed endings."""
    if path.is_symlink():
        raise ScopeError("profile-unreadable", "PROFILE.md is a link, which this will not edit.")
    try:
        text = path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        raise ScopeError("profile-unreadable", "PROFILE.md could not be read.") from None
    with _unproven_is_unverified():
        crlf = _line_ending_is_crlf(text)
    return text.replace("\r\n", "\n"), crlf


def _split_flow(content: str) -> tuple[int, int, dict] | None:
    """The ``{...}`` mapping of one list item line: (start, end, parsed), or None.

    The trailing comment is allowed to hold a ``}``, so the closing brace is the LAST one after which
    only blanks or a ``#`` comment follow and what precedes it parses as a mapping.
    """
    import yaml

    start = content.find("{")
    if start < 0 or content[:start].strip() != "-":
        return None
    for end in sorted((m.end() for m in re.finditer("}", content)), reverse=True):
        rest = content[end:]
        if rest.strip() and not (rest[0].isspace() and rest.lstrip().startswith("#")):
            continue
        try:
            parsed = yaml.safe_load(content[start:end])
        except yaml.YAMLError:
            continue
        if isinstance(parsed, dict):
            return start, end, parsed
    return None


def _locate(text: str, span: tuple[int, int], existing: list, slug: str) -> tuple[_Located, dict]:
    """Find ``slug``'s line and prove the lines of the list are exactly the parsed products.

    Every item must be one flow-mapping line (the renderer's and ``add``'s shape); anything else is
    ``product-update-unverified``. Returns the located entry and ``{"default": [...]}``: the
    ``(start, end, eol)`` of every top-level ``default_product:`` line of the block.
    """
    lines, top, key, first, last = _sequence(text, span)
    items = []
    for j in range(first, last + 1):
        _, _, content, _ = lines[j]
        stripped = content.strip()
        if not stripped or stripped.startswith("#"):
            continue
        flow = _split_flow(content) if _indent(content) == _indent(lines[first][2]) else None
        if flow is None:
            raise _unverified()
        items.append((lines[j], flow))
    if [str(f[2].get("slug")) for _, f in items] != [str(p["slug"]) for p in existing]:
        raise _unverified()
    at = [i for i, (_, f) in enumerate(items) if str(f[2]["slug"]) == slug]
    if len(at) != 1:
        raise ScopeError("product-unknown", "That is not one of this company's products.")
    (line_start, line_end, content, eol), (open_at, close_at, entry) = items[at[0]]
    located = _Located(line_start, line_end, content[:open_at], content[close_at:] + eol, entry)
    default = [
        (s0, e0, eol0)
        for s0, e0, c0, eol0 in lines
        if _indent(c0) == top and _DEFAULT_KEY_RE.fullmatch(c0)
    ]
    return located, {"default": default}


def _flow_of(entry: dict) -> str:
    """The flow mapping for ``entry``, every value JSON-quoted. Only the four known keys: any other
    would be dropped, so an entry carrying one is ``product-update-unverified`` before this runs."""
    parts = []
    for k, v in entry.items():
        if k == "slug":
            parts.append(f"slug: {_quote(str(v))}")
        elif k == "name":
            parts.append(f"name: {_quote(str(v))}")
        elif k == "capabilities":
            parts.append("capabilities: [" + ", ".join(_quote(str(c)) for c in v) + "]")
        elif k == "flagship" and isinstance(v, bool):
            parts.append(f"flagship: {'true' if v else 'false'}")
        else:
            raise _unverified()
    return "{ " + ", ".join(parts) + " }"


def edit(
    profile: str,
    slug: str,
    *,
    name: str | None = None,
    capabilities: tuple[str, ...] | list[str] | None = None,
    profiles_root: Path,
    content_root: Path,
    wait: bool = True,
) -> Path:
    """Change one product's name and/or capabilities in ``PROFILE.md``. Returns the file written.

    ``capabilities=None`` leaves them as they are, ``[]`` clears them. The slug cannot change, and
    nothing but that product's own line is written. ``wait=False`` raises
    :class:`~gtm_core.locks.LockBusy` instead of waiting for a running pipeline.

    Raises :class:`~gtm_core.run_scope.ScopeError` for every refusal; nothing is written then.
    """
    if name is None and capabilities is None:
        raise ScopeError("product-edit-empty", "Give a new name, new capabilities, or both.")
    new_name = _clean_name(name) if name is not None else None
    new_caps = _clean_capabilities(tuple(capabilities)) if capabilities is not None else None
    path = _profile_path(profiles_root, profile)
    with profile_lock(content_root, profile, blocking=wait):
        text, crlf = _read_profile(path)
        with _unproven_is_unverified():
            old = run_scope._products_block(text)
            existing = old.get("products")
            span = _block_span(text)
            if span is None or not isinstance(existing, list) or not existing:
                raise _unverified()
            located, _ = _locate(text, span, existing, slug)
        entry = dict(located.entry)
        if new_name is not None:
            _refuse_name_taken(existing, slug, new_name, str(entry.get("name") or slug))
            entry["name"] = new_name
        if new_caps is not None:
            entry["capabilities"] = list(new_caps)
        new_line = located.prefix + _flow_of(entry) + located.tail
        new_text = text[: located.start] + new_line + text[located.end :]
        expected = copy.deepcopy(old)
        expected["products"] = [entry if str(p["slug"]) == slug else p for p in existing]
        _require_proven(new_text, expected)
        _atomic_write(path, (new_text.replace("\n", "\r\n") if crlf else new_text).encode("utf-8"))
        product_summary.regenerate(profile, profiles_root=profiles_root)  # A1-R4: the derived view
    return path
