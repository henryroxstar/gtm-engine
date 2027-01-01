"""Pure text-only shell word unquoting, ANSI-C escape decoding, and bounded brace expansion.

Split out of ``agent/permissions/secret_paths.py`` to keep both modules concise and readable
(§R10). Never touches the filesystem, never spawns a subprocess, never raises on malformed input.
"""

from __future__ import annotations

import re
import shlex

__all__ = [
    "_expand_braces",
    "_raw_words",
    "_unquote_word",
]

_BRACE_GROUP_RE = re.compile(r"(?<!\$)\{([^{}]*,[^{}]*)\}")
_BRACE_SEQ_RE = re.compile(
    r"(?<!\$)\{(?:([A-Za-z])\.\.([A-Za-z])(?:\.\.(-?\d+))?|(-?\d+)\.\.(-?\d+)(?:\.\.(-?\d+))?)\}"
)
_ANSI_C_ESC_RE = re.compile(
    r"\\(?:x([0-9a-fA-F]{1,2})|u([0-9a-fA-F]{1,4})|U([0-9a-fA-F]{1,8})|([0-7]{1,3})|(.))"
)
_ANSI_C_SIMPLE: dict[str, str] = {
    "a": "\a",
    "b": "\b",
    "e": "\x1b",
    "E": "\x1b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "v": "\v",
    "\\": "\\",
    "'": "'",
    '"': '"',
}


def _seq_alternatives(match: re.Match[str], cap: int) -> tuple[list[str], bool]:
    """Expand a bash sequence brace ``{a..z}`` or ``{1..5}`` up to ``cap`` items."""
    if match.group(1) is not None:
        start, end = ord(match.group(1)), ord(match.group(2))
        step = abs(int(match.group(3))) if match.group(3) else 1
        step = max(step, 1)
        delta = step if start <= end else -step
        out: list[str] = []
        cur = start
        while (cur <= end) if delta > 0 else (cur >= end):
            if len(out) >= cap:
                return out, True
            out.append(chr(cur))
            cur += delta
        return out, False
    raw_s, raw_e = match.group(4), match.group(5)
    start_i, end_i = int(raw_s), int(raw_e)
    step = abs(int(match.group(6))) if match.group(6) else 1
    step = max(step, 1)
    delta = step if start_i <= end_i else -step
    pad = max(len(raw_s), len(raw_e)) if (raw_s.startswith("0") or raw_e.startswith("0")) else 0
    count = (abs(end_i - start_i) // step) + 1
    if count > cap:
        # Large integer ranges (e.g. `notes-{1..500}.md`) can only generate digits: sample endpoints
        # and `*` so `/proc/{1..500}/environ` and `.env.{1..500}` still match without false positives.
        fmt_s = f"{start_i:0{pad}d}" if pad else str(start_i)
        fmt_e = f"{end_i:0{pad}d}" if pad else str(end_i)
        return [fmt_s, fmt_e, "*"], False
    out_i: list[str] = []
    cur_i = start_i
    while (cur_i <= end_i) if delta > 0 else (cur_i >= end_i):
        out_i.append(f"{cur_i:0{pad}d}" if pad else str(cur_i))
        cur_i += delta
    return out_i, False


def _next_brace_match(item: str) -> tuple[re.Match[str] | None, bool]:
    """Return ``(earliest_match, is_sequence)`` for comma or sequence brace groups."""
    m_grp = _BRACE_GROUP_RE.search(item)
    m_seq = _BRACE_SEQ_RE.search(item)
    if m_grp and m_seq:
        return (m_grp, False) if m_grp.start() <= m_seq.start() else (m_seq, True)
    if m_grp:
        return m_grp, False
    return (m_seq, True) if m_seq else (None, False)


def _expand_braces(word: str, *, limit: int = 32) -> tuple[list[str], bool]:
    """Expand bash brace groups ``a{b,c}d`` and sequences ``{a..z}`` up to ``limit`` candidates.

    Skips ``${...}`` parameter expansions. Returns ``(candidates, truncated)`` so callers can fail
    closed when expansion overflows.
    """
    if "{" not in word or "}" not in word or ("," not in word and ".." not in word):
        return [word], False
    results = [word]
    truncated = False
    while True:
        next_results: list[str] = []
        changed = False
        for item in results:
            match, is_seq = _next_brace_match(item)
            if match is None:
                next_results.append(item)
                continue
            changed = True
            prefix, suffix = item[: match.start()], item[match.end() :]
            if is_seq:
                alts, seq_trunc = _seq_alternatives(match, limit - len(next_results))
                if seq_trunc:
                    truncated = True
            else:
                alts = match.group(1).split(",")
            for alt in alts:
                if len(next_results) >= limit:
                    truncated = True
                    break
                next_results.append(f"{prefix}{alt}{suffix}")
            if truncated:
                break
        results = next_results
        if not changed or truncated:
            break
    if not truncated and any(_next_brace_match(item)[0] is not None for item in results):
        truncated = True
    return results, truncated


def _decode_ansi_c(body: str) -> str:
    """Decode bash ANSI-C ``$'...'`` escape sequences without raising."""

    def _repl(m: re.Match[str]) -> str:
        if m.group(1):
            return chr(int(m.group(1), 16))
        if m.group(2):
            return chr(int(m.group(2), 16))
        if m.group(3):
            code = int(m.group(3), 16)
            return chr(code) if code <= 0x10FFFF else m.group(0)
        if m.group(4):
            return chr(int(m.group(4), 8) & 0xFF)
        ch = m.group(5)
        return _ANSI_C_SIMPLE.get(ch, ch)

    return _ANSI_C_ESC_RE.sub(_repl, body)


def _consume_dollar_quote(raw: str, start: int) -> tuple[str, int]:
    """Decode one ``$'...'`` or ``$"..."`` segment starting at ``start``; return ``(text, next_i)``."""
    q = raw[start + 1]
    j, n = start + 2, len(raw)
    while j < n:
        if raw[j] == "\\" and j + 1 < n:
            j += 2
            continue
        if raw[j] == q:
            break
        j += 1
    body = raw[start + 2 : j]
    next_i = j + 1 if j < n else n
    if q == "'":
        decoded = _decode_ansi_c(body).replace("'", "'\\''")
        return f"'{decoded}'", next_i
    return f'"{body}"', next_i


def _normalise_dollar_quotes(raw: str) -> str:
    """Convert bash ``$'...'`` and ``$"..."`` segments into plain POSIX quotes before ``shlex``."""
    if "$'" not in raw and '$"' not in raw:
        return raw
    out: list[str] = []
    i, n = 0, len(raw)
    quote = ""
    while i < n:
        ch = raw[i]
        if quote == "'":
            out.append(ch)
            if ch == "'":
                quote = ""
            i += 1
            continue
        if ch == "\\" and i + 1 < n:
            out.append(raw[i : i + 2])
            i += 2
            continue
        if quote == '"':
            out.append(ch)
            if ch == '"':
                quote = ""
            i += 1
            continue
        if ch == "$" and i + 1 < n and raw[i + 1] in ("'", '"'):
            seg, i = _consume_dollar_quote(raw, i)
            out.append(seg)
            continue
        if ch in ("'", '"'):
            quote = ch
        out.append(ch)
        i += 1
    return "".join(out)


def _unquote_word(raw: str) -> tuple[str, bool]:
    """Return ``(unquoted_text, was_quoted)`` for a single shell token; never raises."""
    if "'" not in raw and '"' not in raw and "\\" not in raw:
        return raw, False
    normalised = _normalise_dollar_quotes(raw)
    was_quoted = len(normalised) >= 2 and (
        (normalised[0] == "'" and normalised[-1] == "'")
        or (normalised[0] == '"' and normalised[-1] == '"')
    )
    if was_quoted and normalised[0] == "'" and "'" not in normalised[1:-1]:
        return normalised[1:-1], True
    if (
        was_quoted
        and normalised[0] == '"'
        and '"' not in normalised[1:-1]
        and "\\" not in normalised[1:-1]
    ):
        return normalised[1:-1], True
    try:
        parts = shlex.split(normalised, comments=False)
        return (parts[0] if len(parts) == 1 else normalised.strip("'\""), was_quoted)
    except ValueError:
        return normalised.strip("'\""), was_quoted


def _raw_words(segment: str) -> list[str]:
    """Split ``segment`` into quote-preserving words without stripping quotes; never raises.

    Tracks quotes anywhere inside a word (e.g. ``{a' ',.env}`` stays one word, matching POSIX
    shell tokenization rather than ``shlex(posix=False)`` which splits mid-word quotes).
    """
    words: list[str] = []
    buf: list[str] = []
    quote = ""
    i, n = 0, len(segment)
    while i < n:
        ch = segment[i]
        if quote == "'":
            buf.append(ch)
            if ch == "'":
                quote = ""
            i += 1
            continue
        if quote == '"':
            if ch == "\\" and i + 1 < n:
                buf.append(segment[i : i + 2])
                i += 2
                continue
            buf.append(ch)
            if ch == '"':
                quote = ""
            i += 1
            continue
        if ch == "\\" and i + 1 < n:
            buf.append(segment[i : i + 2])
            i += 2
            continue
        if ch in ("'", '"'):
            quote = ch
            buf.append(ch)
            i += 1
            continue
        if ch == "#" and not buf:
            break
        if ch in (" ", "\t", "\n", "\r"):
            if buf:
                words.append("".join(buf))
                buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    if buf:
        words.append("".join(buf))
    return words
