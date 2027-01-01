"""The ledger class, and whether a path (or a glob, or a folder) touches it — for a hosted run's tools.

A hosted run may not change an opt-out or audit ledger (PRD-075 A1-R13.9, and carried-forward D9).
The ledger class is:

* the opt-out ledger ``suppression.csv`` and its siblings (``.suppression.lock``,
  ``.suppression-folded``, ``*.folding``, and everything in ``.pool/.snapshots/``);
* everything under ``_workspace/`` (the C1 workspace ledger) and ``_system/`` (platform-metered spend);
* the audit trail: ``history.jsonl``, ``costs.jsonl``, ``denials.jsonl``, ``dispatch-intents.jsonl``;
* the consolidate-time DNC cache ``dnc-emails.json`` (written only by ``write-dnc-cache``);
* the GDPR erasure log ``erasure-log.jsonl`` (``GE-R3``, ``GE-R11``): the witness a recorded
  redaction is checked against, so a tenant that could write it could forge the erasure that excuses
  an edited audit row;
* the verifier's two side files, by suffix (:data:`SIDECAR_SUFFIXES`), read by
  ``gtm_core.ledger_redaction`` and ``gtm_core.ledger_verify``: ``.redacted.json`` and
  ``.accepted-gaps.json``. A tenant that could write either could excuse a row it had edited —
  ``.redacted.json`` names which keys of which line may differ, and ``.accepted-gaps.json`` pins an
  unchained row as documented.

:func:`is_ledger_path` answers for one resolved path. The rest answers the questions a shell command
raises that one path cannot: a GLOB that expands onto a ledger (:func:`expand`), and a FOLDER that
holds one, which ``mv``/``ln``/``find -delete``/an archive extraction can replace or empty without
ever naming it (:func:`encloses_ledger`). This module reads the filesystem as it is at the moment of
the check, which is also the moment the shell would expand the glob. It never writes, and imports
nothing from ``agent`` (``agent.path_confinement`` imports it).

What it cannot know, so nobody reads more into it: the shell is not parsed in full (see
``agent/shell_paths.py``), a command substitution or variable has no answer until it runs (those are
refused, not guessed), and a path computed by a program the policy does not model is invisible.
``tests/unit/test_ledger_class_shell_confinement.py`` pins what IS covered.
"""

from __future__ import annotations

import fnmatch
import glob
import os
from collections.abc import Iterator
from pathlib import Path

#: File names that are ledgers wherever they sit in a content tree. ``dispatch-intents.jsonl`` (F4): a
#: tenant that could edit it could forge "never sent" over a real send. ``suppression.csv`` (A1-R13.9):
#: a tenant that could edit it could erase an opt-out. ``.suppression.lock`` / ``.suppression-folded``
#: are the opt-out writer's own lock and fold marker (``gtm_core.suppression``). ``dnc-emails.json``
#: (2026-11-05 audit F4): the consolidate-time DNC cache, which only ``write-dnc-cache`` writes, merging
#: and never dropping an entry; a tenant that could write it could shrink it to one decoy with a fresh
#: ``fetched_at``. The verb names no path, so it is not refused here. ``erasure-log.jsonl`` (D7,
#: ``GE-R3``/``GE-R11``): the erasure witness ``gtm_core.ledger_redaction`` checks a recorded
#: redaction against; a tenant that could write it could record the erasure that excuses an edited
#: audit row.
LEDGER_FILE_NAMES = frozenset(
    {
        "denials.jsonl",
        "history.jsonl",
        "costs.jsonl",
        "dispatch-intents.jsonl",
        "suppression.csv",
        ".suppression.lock",
        ".suppression-folded",
        "dnc-emails.json",
        "lanes-state.jsonl",
        "erasure-log.jsonl",
    }
)
#: The same names folded for comparison: the file system a hosted run may sit on (macOS APFS) is
#: case-insensitive, so ``Suppression.CSV`` IS the opt-out ledger there.
FOLDED_NAMES = frozenset(n.casefold() for n in LEDGER_FILE_NAMES)
#: The suffix an old ledger carries while a fold reads it (``gtm_core.suppression.FOLDING_SUFFIX``).
FOLDING_SUFFIX = ".folding"
#: Suffixes that make a file ledger-class whatever it is beside: the fold's in-progress copy, and
#: the two files the ledger verifier reads as an excuse for a row that does not chain
#: (``.redacted.json`` for a recorded GDPR redaction, ``.accepted-gaps.json`` for a documented
#: unchained append). A tenant that could write either could excuse a row it had just edited.
SIDECAR_SUFFIXES = (FOLDING_SUFFIX, ".redacted.json", ".accepted-gaps.json")
#: Folders under a content root that no tenant run writes: ``_system`` (platform-metered onboarding
#: spend) and ``_workspace`` (the C1 workspace opt-out ledger, every company's opt-outs).
RESERVED_DIRS = frozenset({"_system", "_workspace"})
#: ``.pool/.snapshots/`` holds the dated copies a fold takes of the opt-out ledger.
_SNAPSHOT_DIR, _POOL_DIR = ".snapshots", ".pool"
_FOLDED_RESERVED = frozenset(d.casefold() for d in RESERVED_DIRS)

_GLOB_CHARS = "*?[{"
#: A tree walk or a glob that yields more entries than this is not worth finishing: fail closed.
_WALK_CAP = 50_000
_MATCH_CAP = 5_000
_BRACE_CAP = 256


class TooMany(Exception):
    """A glob or a folder too large to check: the caller treats it as touching a ledger."""


def has_glob(token: str) -> bool:
    return any(ch in token for ch in _GLOB_CHARS)


def is_ledger_path(path: Path) -> bool:
    """True when this (already resolved) path is a ledger-class file or sits under a reserved folder."""
    parts = tuple(part.casefold() for part in path.parts)
    name = path.name.casefold()
    if name in FOLDED_NAMES or name.endswith(SIDECAR_SUFFIXES):
        return True
    if not _FOLDED_RESERVED.isdisjoint(parts):
        return True
    return any(
        part == _SNAPSHOT_DIR and i > 0 and parts[i - 1] == _POOL_DIR
        for i, part in enumerate(parts)
    )


def _braces(token: str) -> list[str]:
    """Bash brace expansion of ``a/{x,y}.z`` (one level at a time, no ranges); ``[token]`` when none."""
    start = token.find("{")
    if start == -1:
        return [token]
    depth, commas, end = 0, [], -1
    for i in range(start, len(token)):
        ch = token[i]
        depth += ch == "{"
        depth -= ch == "}"
        if ch == "," and depth == 1:
            commas.append(i)
        if depth == 0:
            end = i
            break
    if end == -1 or not commas:
        return [token]  # `{x}` or an unterminated brace is literal in bash
    cuts = [start, *commas, end]
    out: list[str] = []
    for a, b in zip(cuts, cuts[1:], strict=False):
        out += _braces(token[:start] + token[a + 1 : b] + token[end + 1 :])
        if len(out) > _BRACE_CAP:
            raise TooMany
    return out


def expand(token: str, cwd: Path) -> list[Path]:
    """The paths a glob token names on disk right now (braces, ``*``, ``?``, ``[..]``, ``**``).

    Empty for a token with no glob character, and for a glob that matches nothing (the shell hands the
    program the literal word, which is then judged by name). Hidden entries are included: erring toward
    matching more is the safe direction. Raises :class:`TooMany` past the cap.
    """
    if not has_glob(token):
        return []
    found: list[Path] = []
    for pattern in _braces(os.path.expanduser(token)):
        pattern = pattern if os.path.isabs(pattern) else os.path.join(cwd, pattern)
        for match in glob.iglob(pattern, recursive=True, include_hidden=True):
            found.append(Path(match))
            if len(found) > _MATCH_CAP:
                raise TooMany
    return found


def _matches_filter(name: str, only: tuple[str, ...] | None) -> bool:
    return only is None or all(fnmatch.fnmatchcase(name, pattern) for pattern in only)


def _entries(root: Path) -> Iterator[Path]:
    """Every file and folder below ``root`` (links listed, not followed), capped."""
    seen = 0
    for here, dirs, files in os.walk(root, followlinks=False):
        for name in (*dirs, *files):
            seen += 1
            if seen > _WALK_CAP:
                raise TooMany
            yield Path(here) / name


def _entry_is_ledger(entry: Path) -> bool:
    if is_ledger_path(entry):
        return True
    try:
        return entry.is_symlink() and is_ledger_path(entry.resolve())
    except (OSError, RuntimeError):
        return True


def encloses_ledger(path: Path, only: tuple[str, ...] | None = None) -> bool:
    """True when ``path`` is a ledger-class path, sits in one, or is a folder holding one.

    ``only`` narrows the folder case to entries whose NAME matches every pattern (the ``-name`` filters
    of a ``find``): a ledger-class entry that cannot match them cannot be reached. A symlink inside the
    tree that resolves onto a ledger counts. Raises :class:`TooMany` for a folder past the cap.
    """
    if is_ledger_path(path):
        return True
    if not path.is_dir():
        return False
    return any(
        _matches_filter(entry.name, only) and _entry_is_ledger(entry) for entry in _entries(path)
    )


def touches_ledger(
    token: str,
    target: Path,
    cwd: Path,
    *,
    tree: bool = False,
    only: tuple[str, ...] | None = None,
) -> bool:
    """Whether writing ``token`` (resolved to ``target``) touches the ledger class.

    A glob is judged by what it expands to (and by whether it already sits inside a ledger folder). With
    ``tree`` the operation removes, replaces or links a whole folder (``mv``, ``ln``, ``find -delete``,
    an archive extraction, a recursive copy): the target counts if it HOLDS a ledger, not only if it is
    one. Fails closed when a glob or folder is too large to check.
    """
    check = (lambda p: encloses_ledger(p, only)) if tree else is_ledger_path
    try:
        matches = expand(token, cwd)
        if has_glob(token):
            return is_ledger_path(target) or any(
                check(candidate) or check(_real(candidate)) for candidate in matches
            )
        return check(target)
    except TooMany:
        return True


def _real(path: Path) -> Path:
    try:
        return path.resolve()
    except (OSError, RuntimeError):
        return path
