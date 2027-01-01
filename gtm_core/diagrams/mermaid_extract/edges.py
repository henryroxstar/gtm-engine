"""Mermaid IR extraction — edges slice of the pre-split monolith (bodies verbatim)."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .text import _top_level_mask, clean_label

__all__ = [
    "_Operator",
    "_operator_style",
    "_edge_operators",
]


@dataclass
class _Operator:
    start: int
    end: int
    label: str
    style: str
    arrowhead: str
    bidirectional: bool = False
    undirected: bool = False


def _operator_style(token: str) -> tuple[str, str, bool, bool]:
    style = "dashed" if "." in token else "thick" if "=" in token else "solid"
    arrowhead = "cross" if token.endswith("x") else "circle" if token.endswith("o") else "arrow"
    undirected = ">" not in token and not token.endswith(("x", "o"))
    bidirectional = (token.startswith("<") and token.endswith(">")) or (
        token.startswith(("x", "o")) and token.endswith(("x", "o"))
    )
    return style, arrowhead, bidirectional, undirected


def _edge_operators(text: str) -> list[_Operator]:
    mask = _top_level_mask(text)
    operators: list[_Operator] = []
    occupied: list[tuple[int, int]] = []

    # Labeled links carry the label between the opening and closing operator:
    # `A-- text -->B`, `A-. retry .-> B`, `A== critical ==> B`, and the
    # undirected forms of each. The compact form drops the spaces —
    # `B--yes-->C` — and may retain a left arrow/circle/cross marker, as in
    # `A<--yes-->B` or `A o--yes--o B`. Its label may not contain whitespace,
    # and the operator characters themselves may not open one (keeping
    # `A----->B` unlabeled and `A --o B --> C` two separate links).
    text_edge = re.compile(
        r"(?P<opening>"
        r"<(?:--|-\.|==)"
        r"|(?<![\w.:-])[xo](?:--|-\.|==)"
        r"|(?:--|-\.|==)"
        r")"
        r"(?:\s+(?P<spaced>.+?)\s+|(?![-=.\s])(?P<compact>[^\s|<>]+?))"
        r"(?P<closing>\.-+[>xo]|\.-+|-{2,}>|--[xo]|=+>|={2,}|-{3,})"
    )
    trailing_operator = re.compile(
        r"(?:\.-+[>xo]|\.-+|-{2,}>|--[xo]|=+>|={2,}|-{3,})"
        r"(?:\|[^|\n]*\|)?\s*$"
    )
    for match in text_edge.finditer(mask):
        opening = match.group("opening")
        operator_start = match.start()
        if opening.startswith(("x", "o")):
            prefix = mask[:operator_start]
            if not prefix.strip() or trailing_operator.search(prefix):
                # Here x/o is the endpoint before a regular opening operator,
                # not a left marker: `x--yes-->B` or `A-->x--go-->B`.
                operator_start += 1
                opening = opening[1:]
        token = opening + match.group("closing")
        style, arrowhead, bidirectional, undirected = _operator_style(token)
        # Read the label from the whole span between the operators rather than
        # from the matched group. The mask blanks quoted spans, so a quoted
        # label — `A-- "text" -->B` — leaves the spaced group nothing but
        # blanks to settle on, and slicing that group returns a stray quote
        # instead of the text. `clean_label` strips the padding and quotes.
        operators.append(
            _Operator(
                operator_start,
                match.end(),
                clean_label(text[match.end("opening") : match.start("closing")]),
                style,
                arrowhead,
                bidirectional,
                undirected,
            )
        )
        occupied.append((operator_start, match.end()))

    pattern = re.compile(r"[xo][-=.]+[xo]|<[-=.]+>|-+\.-+>|=+>|-+(?:>|x|o)|-+\.-+|={3,}|-{3,}")
    for match in pattern.finditer(mask):
        if any(start <= match.start() < end for start, end in occupied):
            continue
        token = match.group()
        end = match.end()
        label = ""
        if end < len(text) and text[end] == "|":
            close = text.find("|", end + 1)
            if close != -1:
                label = clean_label(text[end + 1 : close])
                end = close + 1
        style, arrowhead, bidirectional, undirected = _operator_style(token)
        operators.append(
            _Operator(match.start(), end, label, style, arrowhead, bidirectional, undirected)
        )
        occupied.append((match.start(), end))
    return sorted(operators, key=lambda operator: operator.start)
