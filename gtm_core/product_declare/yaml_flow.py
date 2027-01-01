"""YAML flow-sequence editing helpers: spans, indentation, atomic write.

Split from product_declare.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import os
import re
import stat
import tempfile
from pathlib import Path

from .. import run_scope
from ..run_scope import ScopeError
from .validate import _KEY_ANY_RE, _KEY_LINE_RE, _quote

__all__ = [
    "_block_span",
    "_indent",
    "_is_dash",
    "_lines",
    "_Sequence",
    "_sequence",
    "_insertion",
    "_entry_line",
    "_atomic_write",
]


def _block_span(text: str) -> tuple[int, int] | None:
    """The (start, end) of the fenced block ``run_scope._products_block`` would parse."""
    fences = [m.end() for m in run_scope._FENCE_RE.finditer(text)]
    for start, end in zip(fences[0::2], fences[1::2], strict=False):
        if run_scope._PRODUCTS_KEY_RE.search(text[start : end - 3]):
            return start, end - 3
    return None


def _indent(content: str) -> int:
    return len(content) - len(content.lstrip(" "))


def _is_dash(content: str) -> bool:
    stripped = content.strip()
    return stripped == "-" or stripped.startswith("- ")


def _lines(text: str, span: tuple[int, int]) -> list[tuple[int, int, str, str]]:
    """The block's lines as (start, end, content, eol) of an LF-only text."""
    out = []
    for m in re.finditer(r"[^\n]*\n|[^\n]+", text[span[0] : span[1]]):
        raw = m.group()
        eol = "\n" if raw.endswith("\n") else ""
        out.append((span[0] + m.start(), span[0] + m.end(), raw[: len(raw) - len(eol)], eol))
    return out


_Sequence = tuple[list[tuple[int, int, str, str]], int, int, int, int]


def _sequence(text: str, span: tuple[int, int]) -> _Sequence:
    """The ``products:`` list of the block: (lines, top indent, key line, first item, last line).

    Raises ``products-block-shape`` unless ``products:`` is exactly one top-level key of the block,
    written as a block list with at least one item. The sequence is every line after the key that
    is deeper than it, or a ``- `` line at its own indent; blank lines and shallower comments are
    skipped, and the first other line ends it.
    """
    shape = ScopeError(
        "products-block-shape",
        "PROFILE.md's products list is not a block list with at least one product that this "
        "change can extend.",
    )
    lines = _lines(text, span)
    real = [c for _, _, c, _ in lines if c.strip() and not c.lstrip().startswith("#")]
    top = min((_indent(c) for c in real), default=0)
    keys = [i for i, (_, _, c, _) in enumerate(lines) if _indent(c) == top and _KEY_ANY_RE.match(c)]
    if len(keys) != 1 or not _KEY_LINE_RE.fullmatch(lines[keys[0]][2]):
        raise shape
    first = last = None
    for j in range(keys[0] + 1, len(lines)):
        content = lines[j][2]
        stripped = content.strip()
        deeper = _indent(content) > top
        if not stripped or (stripped.startswith("#") and not deeper):
            continue
        if not (deeper or (_indent(content) == top and _is_dash(content))):
            break
        last = j
        if first is None and not stripped.startswith("#"):
            first = j
    if first is None or last is None or not _is_dash(lines[first][2]):
        raise shape
    return lines, top, keys[0], first, last


def _insertion(text: str, span: tuple[int, int]) -> tuple[int, str, str]:
    """Where the new line goes: (offset after the last line of the sequence, its indent, its eol)."""
    lines, _, _, first, last = _sequence(text, span)
    if not lines[last][3]:
        raise ScopeError(
            "products-block-shape",
            "PROFILE.md's products list is not a block list with at least one product that this "
            "change can extend.",
        )
    return lines[last][1], " " * _indent(lines[first][2]), lines[last][3]


def _entry_line(slug: str, name: str, capabilities: tuple[str, ...], indent: str) -> str:
    caps = ", ".join(_quote(c) for c in capabilities)
    return (
        f"{indent}- {{ slug: {_quote(slug)}, name: {_quote(name)}, "
        f"capabilities: [{caps}], flagship: false }}"
    )


def _atomic_write(path: Path, data: bytes) -> None:
    """Replace ``path`` with ``data`` so a reader sees the old file or the new one, never a mix."""
    mode = stat.S_IMODE(path.stat().st_mode)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".PROFILE.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
