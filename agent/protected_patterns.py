"""Pure-text protected-state naming & pattern matching for :mod:`agent.protected_shell` (PRD-089 OP-R3).

Holds the single closed set of protected filenames/suffixes and pure glob/literal pattern
matching (zero filesystem reads) shared with :mod:`agent.protected_shell` and
:mod:`agent.protected_state`.
"""

from __future__ import annotations

import fnmatch
import posixpath
import re

from .ledger_guard import TooMany
from .shell_substitutions import bracket_end, expand_braces, fnmatch_glob, quote_step

ERASURE_LOG_NAME = "erasure-log.jsonl"
ERASURE_JOURNAL_PATTERN = r"[^/]+\.deleted\.jsonl"
SIDECAR_SUFFIXES = (".redacted.json", ".accepted-gaps.json")

_NAMES = "|".join(
    (
        r"dispatch-intents\.jsonl|_cockpit/pending\.json|_system/cockpit-(?:state\.json|heartbeat)",
        ERASURE_JOURNAL_PATTERN,
        re.escape(ERASURE_LOG_NAME),
    )
)
# PRD-094 OF-R2: write-only ledger files (excluded from `_ANYWHERE_NAMES` so skills running
# `python -m gtm_core.suppression ... --ledger .../suppression.csv` stay allowed).
_LEDGER_NAMES = r"(?:history|costs|denials)\.jsonl|suppression\.csv"
_SUFFIXES = "|".join(re.escape(suffix) for suffix in SIDECAR_SUFFIXES)

_PROTECTED = re.compile(rf"(?:(?:^|/)(?:{_NAMES}|{_LEDGER_NAMES})|{_SUFFIXES})$")
_ANYWHERE_NAMES = _NAMES.replace(ERASURE_JOURNAL_PATTERN, r"[^/]\.deleted\.jsonl")
_PROTECTED_ANYWHERE = re.compile(rf"(?:{_ANYWHERE_NAMES}|{_SUFFIXES})")

_SIMPLE_DOLLAR = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|[0-9*@#?!$-]*")
KIND_PRIORITY = ("witness", "intent", "accepted_gaps", "cockpit", "ledger")

_PATTERN_TARGETS: tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...] = (
    (
        "witness",
        (ERASURE_LOG_NAME, f"example{SIDECAR_SUFFIXES[0]}", "e-1.deleted.jsonl"),
        (ERASURE_LOG_NAME, SIDECAR_SUFFIXES[0], ".deleted.jsonl"),
    ),
    ("intent", ("dispatch-intents.jsonl",), ("dispatch-intents.jsonl",)),
    ("accepted_gaps", (f"example{SIDECAR_SUFFIXES[1]}",), (SIDECAR_SUFFIXES[1],)),
    (
        "cockpit",
        ("pending.json", "cockpit-state.json", "cockpit-heartbeat"),
        ("pending.json", "cockpit-state.json", "cockpit-heartbeat"),
    ),
    (
        "ledger",
        ("history.jsonl", "costs.jsonl", "denials.jsonl", "suppression.csv"),
        ("history.jsonl", "costs.jsonl", "denials.jsonl", "suppression.csv"),
    ),
)  # fmt: skip


def literal_kind(norm: str) -> str | None:
    """Return protected kind for a case-folded, normalized literal path, else ``None``."""
    if not _PROTECTED.search(norm):
        return None
    if norm.endswith(SIDECAR_SUFFIXES[1]):
        return "accepted_gaps"
    if norm.endswith("dispatch-intents.jsonl"):
        return "intent"
    cockpit = ("_cockpit/pending.json", "_system/cockpit-state.json", "_system/cockpit-heartbeat")
    if norm.endswith(cockpit):
        return "cockpit"
    ledgers = ("history.jsonl", "costs.jsonl", "denials.jsonl", "suppression.csv")
    return "ledger" if norm.endswith(ledgers) else "witness"


def _wildcard_fixed_tail(pat: str) -> str:
    """Fixed suffix after the last ``*``, ``?``, or ``[...]`` character class in ``pat``."""
    last_wc, i, n = -1, 0, len(pat)
    while i < n:
        if pat[i] in "*?":
            last_wc = i
        elif pat[i] == "[":
            end = bracket_end(pat, i)
            last_wc = end if end is not None else i
            if end is not None:
                i = end
        i += 1
    return pat[last_wc + 1 :]


def _glob_units(pat: str) -> list[str]:
    """Split a ``*``-free glob into one unit per matched character (``[...]``, ``?``, literal)."""
    units: list[str] = []
    i, n = 0, len(pat)
    while i < n:
        if pat[i] == "[" and (end := bracket_end(pat, i)) is not None:
            units.append(pat[i : end + 1])
            i = end + 1
            continue
        units.append(pat[i])
        i += 1
    return units


def replace_dollars(pattern: str, *, shell_quotes: bool = False) -> str:
    """Replace ``${...}`` (tracking nested ``{``/``}``) and ``$NAME``/special vars with ``*``."""
    out: list[str] = []
    in_s = in_d = esc = False
    i, n = 0, len(pattern)
    while i < n:
        ch, was_esc = pattern[i], esc
        if shell_quotes:
            in_s, in_d, esc, _ = quote_step(ch, in_s, in_d, esc)
        if ch != "$" or was_esc or in_s:
            out.append(ch)
            i += 1
        elif pattern[i + 1 : i + 2] == "{":
            depth, j, qs, qd, qe = 1, i + 2, False, False, False
            while j < n and depth:
                if shell_quotes:
                    qs, qd, qe, skip = quote_step(pattern[j], qs, qd, qe, allow_single=not in_d)
                    if skip:
                        j += 1
                        continue
                depth += (pattern[j] == "{") - (pattern[j] == "}")
                j += 1
            out.append("${}" if shell_quotes else "*")
            i = j
        else:
            m = None if shell_quotes else _SIMPLE_DOLLAR.match(pattern, i + 1)
            out.append(ch if shell_quotes else "*")
            i = m.end() if m else i + 1
    return "".join(out)


def _cockpit_dir_matches(norm: str, sample: str, *, var_dir_leaf: bool = False) -> bool:
    """True only when ``norm``'s parent directory can match ``_cockpit`` (for ``pending.json``) or ``_system``."""
    if var_dir_leaf or "**" in norm:
        return True
    if "/" not in norm:
        return False
    expected = "_cockpit" if sample == "pending.json" else "_system"
    parent = norm.rsplit("/", 1)[0].rsplit("/", 1)[-1]
    return fnmatch.fnmatchcase(expected, fnmatch_glob(parent))


def _match_alt_kinds(alt: str, *, var_dir_leaf: bool = False) -> set[str]:
    """Return protected kinds matched by a single dollar-replaced, brace-expanded destination pattern."""
    norm = posixpath.normpath(alt.replace("\\", "/")).casefold()
    raw_base = norm.rsplit("/", 1)[-1]
    if not any(ch in raw_base for ch in "*?["):
        kind = literal_kind(norm)
        if (
            kind is None
            and raw_base in ("pending.json", "cockpit-state.json", "cockpit-heartbeat")
            and _cockpit_dir_matches(norm, raw_base, var_dir_leaf=var_dir_leaf)
        ):
            kind = "cockpit"
        return {kind} if kind is not None else set()

    base = fnmatch_glob(raw_base)
    hits: set[str] = set()
    if "*" in base:
        tail = _wildcard_fixed_tail(base)
        for kind, samples, suffixes in _PATTERN_TARGETS:
            if kind == "cockpit":
                if any(
                    _cockpit_dir_matches(norm, s, var_dir_leaf=var_dir_leaf)
                    and (
                        fnmatch.fnmatchcase(s, base)
                        or (bool(tail) and (tail.endswith(s) or s.endswith(tail)))
                    )
                    for s in samples
                ):
                    hits.add(kind)
            elif any(fnmatch.fnmatchcase(s, base) for s in samples) or (
                bool(tail) and any(tail.endswith(s) or s.endswith(tail) for s in suffixes)
            ):
                hits.add(kind)
        return hits

    units = _glob_units(base)
    for kind, samples, suffixes in _PATTERN_TARGETS:
        if kind == "cockpit":
            if any(
                _cockpit_dir_matches(norm, s, var_dir_leaf=var_dir_leaf)
                and fnmatch.fnmatchcase(s, base)
                for s in samples
            ):
                hits.add(kind)
        elif any(fnmatch.fnmatchcase(s, base) for s in samples) or any(
            suf.startswith(".")
            and len(units) > len(suf)
            and fnmatch.fnmatchcase(suf, "".join(units[-len(suf) :]))
            for suf in suffixes
        ):
            hits.add(kind)
    return hits


def pattern_kind(destination: str) -> str | None:
    """Pure text check returning the protected kind matched by ``destination``, else ``None``."""
    if not destination:
        return None
    var_dir_leaf = destination.replace("\\", "/").rsplit("/", 1)[-1].startswith("$")
    try:
        alts = expand_braces(replace_dollars(destination))
    except TooMany:
        return "witness"
    hits = {k for alt in alts for k in _match_alt_kinds(alt, var_dir_leaf=var_dir_leaf)}
    return next((k for k in KIND_PRIORITY if k in hits), None)
