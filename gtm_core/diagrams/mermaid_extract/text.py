"""Mermaid IR extraction — text slice of the pre-split monolith (bodies verbatim)."""

from __future__ import annotations

import html
import re

from .model import _fail

__all__ = [
    "clean_label",
    "_top_level_mask",
    "_split_top_level",
    "_statement_complete",
    "_logical_statements",
]


def clean_label(value: str) -> str:
    """Flatten Mermaid label markup without interpreting it."""
    text = value.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'`":
        text = text[1:-1]
    if text.startswith("`") and text.endswith("`"):
        text = text[1:-1]
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"(?<!&)#(quot|apos|amp|lt|gt);", r"&\1;", text)
    text = html.unescape(text)
    text = re.sub(r"\*\*(.*?)\*\*", r"\1", text)
    text = re.sub(r"__(.*?)__", r"\1", text)
    text = re.sub(r"(?<!\w)[*_](.*?)[*_](?!\w)", r"\1", text)
    text = text.replace('\\"', '"').replace("\\'", "'")
    return "\n".join(part.strip() for part in text.splitlines()).strip()


def _top_level_mask(text: str) -> str:
    """Keep top-level syntax positions and blank quoted/bracketed content."""
    output = list(text)
    stack: list[str] = []
    quote: str | None = None
    escaped = False
    pairs = {"]": "[", ")": "(", "}": "{"}
    for index, character in enumerate(text):
        if quote is not None:
            output[index] = " "
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == quote:
                quote = None
            continue
        if character in "\"'`":
            quote = character
            output[index] = " "
            continue
        if character in "[({":
            stack.append(character)
            output[index] = " "
            continue
        if character in "])}":
            if stack and stack[-1] == pairs[character]:
                stack.pop()
            output[index] = " "
            continue
        if stack:
            output[index] = " "
    return "".join(output)


def _split_top_level(text: str, delimiter: str) -> list[str]:
    mask = _top_level_mask(text)
    parts: list[str] = []
    start = 0
    for index, character in enumerate(mask):
        if character == delimiter:
            parts.append(text[start:index])
            start = index + 1
    parts.append(text[start:])
    return parts


def _statement_complete(text: str) -> bool:
    """Return whether quotes and node delimiters close within a statement."""
    stack: list[str] = []
    quote: str | None = None
    escaped = False
    pairs = {"]": "[", ")": "(", "}": "{"}
    for character in text:
        if quote is not None:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == quote:
                quote = None
            continue
        if character in "\"'`":
            quote = character
        elif character in "[({":
            stack.append(character)
        elif character in "])}":
            if stack and stack[-1] == pairs[character]:
                stack.pop()
    return quote is None and not stack


def _logical_statements(
    lines: list[tuple[int, str]],
) -> list[tuple[int, str]]:
    """Join multiline Mermaid strings before parsing semicolon statements."""
    logical: list[tuple[int, str]] = []
    pending: list[str] = []
    start_line = 0
    for line_number, raw in lines:
        if not pending and not raw.strip():
            continue
        if not pending:
            start_line = line_number
        pending.append(raw)
        combined = "\n".join(pending)
        if not _statement_complete(combined):
            continue
        logical.extend((start_line, statement) for statement in _split_top_level(combined, ";"))
        pending = []
    if pending:
        _fail(f"unterminated statement at line {start_line}")
    return logical
