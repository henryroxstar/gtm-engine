"""Ledger-class guards for the shell that do not depend on which program is run (PRD-075 A1 Cut 3, D9).

``shell_ledger`` models the programs it knows (``cp``, ``mv``, ``find``, an archive extraction). This
module holds the rules for what it does NOT know, so an unknown writer fails closed:

* a word that NAMES a ledger anywhere in it (:func:`mentions_ledger`), handed to a program nobody modelled
  (:func:`unmodelled_ledger_refusal`) or written inside a ``sed``/``awk`` script
  (:func:`script_ledger_refusal`);
* a symbolic link created to a ledger, or to a folder that holds one (:func:`symlink_guard`), and the use
  of any link created earlier in the same command line (checked in ``shell_paths``).

Nothing here writes. It cannot know a path a program computes by itself; that class is the job of
``GTM_TENANT_LAUNCHER=1`` and ``GTM_RUN_ISOLATION=container``.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from pathlib import Path

from . import ledger_guard
from .path_confinement import LEDGER, UNRESOLVABLE, Confinement, resolve

Guard = Callable[[Confinement, Path], "tuple[str, str] | None"]

_RESERVED_TEXT = re.compile(r"(^|[/\\\s=\"'])(_system|_workspace)([/\\\s\"']|$)")


def mentions_ledger(token: str, cwd: Path) -> bool:
    """Whether a word names a ledger-class path ANYWHERE in it (``--output=x/<ledger>``, a script's
    ``w <ledger>``) or is a glob that expands onto one. Case-insensitive, like the file system."""
    low = token.casefold()
    if (
        any(name in low for name in ledger_guard.FOLDED_NAMES)
        or ledger_guard.FOLDING_SUFFIX in low
        or ".pool/.snapshots" in low
        or _RESERVED_TEXT.search(low)
    ):
        return True
    try:
        return any(ledger_guard.is_ledger_path(m) for m in ledger_guard.expand(token, cwd))
    except ledger_guard.TooMany:
        return True


def unmodelled_ledger_refusal(
    base: str, words: list[str], cwd: Path, modelled: frozenset[str]
) -> tuple[str, str] | None:
    """A program the policy does not model, handed a ledger-class path: refused.

    The path rules know what ``cp``, ``sed -i`` or ``tee`` do with an operand. For any other program
    (``git diff --output=...``, ``gzip``, a tool nobody listed) there is no way to say whether the
    operand is read or written, so a ledger-class operand is refused rather than guessed.
    """
    if base in modelled:
        return None
    return next(((LEDGER, w) for w in words if mentions_ledger(w, cwd)), None)


def script_ledger_refusal(
    args: list[str], operands: list[str], pattern_given: bool, cwd: Path
) -> tuple[str, str] | None:
    """A ``sed``/``awk`` SCRIPT that names a ledger (``w <ledger>``, ``print > "<ledger>"``).

    The script is text, so no path rule sees the file it writes. The files it READS are operands and are
    not checked here.
    """
    texts: list[str] = []
    it = iter(args)
    for tok in it:
        if tok in ("-e", "--expression"):
            texts.append(next(it, ""))
        elif tok.startswith(("--expression=", "-e")) and len(tok) > 2:
            texts.append(tok.split("=", 1)[1] if "=" in tok else tok[2:])
    if not pattern_given and operands:
        texts.append(operands[0])
    return next(((LEDGER, t[:80]) for t in texts if mentions_ledger(t, cwd)), None)


def makes_symlinks(base: str, flags: list[str]) -> bool:
    """Whether this ``ln``/``cp`` command line creates symbolic links (flags only)."""
    if base == "ln":
        long, letters = "--symbolic", "s"
    elif base == "cp":
        long, letters = "--symbolic-link", "s"
    else:
        return False
    return any(
        f == long or (f[:2] != "--" and f.startswith("-") and letters in f[1:]) for f in flags
    )


def symlink_guard(target: str, link: str) -> Guard:
    """Creating ``link`` -> ``target``: refused when the target is a ledger-class path or a folder that
    holds one. A relative target is read from the link's own folder, as the kernel does."""

    def run(c: Confinement, cwd: Path):
        made = resolve(link, cwd)
        if made is None:
            return (UNRESOLVABLE, link)
        home = made if (made.is_dir() or link.endswith("/")) else made.parent
        where = Path(os.path.expanduser(target))
        real = resolve(str(where if where.is_absolute() else home / where), cwd)
        if real is None:
            return (UNRESOLVABLE, target)
        try:
            bad = mentions_ledger(target, cwd) or ledger_guard.encloses_ledger(real)
        except ledger_guard.TooMany:
            bad = True
        return (LEDGER, target) if bad else None

    return run


def links_made(base: str, args: list[str], writes: list[str], cwd: Path) -> list[Path]:
    """The link names an ``ln -s`` / ``cp -s`` command creates (where it writes), as resolved paths."""
    flags = [a for a in args if a.startswith("-")]
    if not makes_symlinks(base, flags):
        return []
    return [p for tok in writes if (p := resolve(tok, cwd)) is not None]
