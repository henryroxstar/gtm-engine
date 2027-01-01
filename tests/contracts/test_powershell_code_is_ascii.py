"""PowerShell scripts keep non-ASCII characters in comments only.

Windows PowerShell 5.1 reads a BOM-less script as the system code page (cp1252), not UTF-8. The
last byte of an em dash then decodes to a right double quote, which PowerShell treats as a string
terminator, so one dash inside a string stops the whole script from parsing. Comments are skipped
by the parser, so a dash there is harmless. This only runs on a Windows runner otherwise.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

#: Where a tracked `.ps1` may live. An ALLOWLIST, not a denylist of virtualenv names: an
#: unscoped walk reaches `profiles/` and `content/`, and a hit there would print a tenant path
#: into CI output (§R9). It also cannot be defeated by a venv under an unlisted name, since
#: every venv sits outside these roots. If a `.ps1` is ever added elsewhere, the non-empty
#: guard below stays green but the new file is unchecked — so widen this when that happens.
_SEARCH_ROOTS = ("scripts", "deploy", ".github")


def _ps1_files() -> list[Path]:
    """Every tracked `.ps1`, by git where there is a git, by walk where there is not.

    This runs at COLLECTION (the parametrize below calls it), so when `git ls-files` fails,
    `check=True` raises before any test can run and the whole module errors. That is what
    happened in a tree with no `.git`: `git` exits 128. The **full export** is not that tree —
    it `git init`s its destination before running the gates — but `--carve-only`, an unpacked
    tarball and a plain copy all are, and a contract that cannot be run outside one specific
    harness is not much of a contract.

    It must not *skip* when git is unavailable, either: the carve ships `scripts/bootstrap.ps1`,
    so there is a real file to hold in the public tree, and a Windows reader of that tree is
    exactly who the ASCII rule protects.

    git stays the primary, so in a real checkout untracked and ignored `.ps1` files are still
    ignored. The walk is the fallback and is scoped to :data:`_SEARCH_ROOTS` — an allowlist, so
    it can neither pick up a virtualenv's own `activate.ps1` (not ours to police) nor reach
    tenant state under `profiles/` or `content/`.
    """
    try:
        out = subprocess.run(  # noqa: S603
            ["git", "ls-files", "*.ps1"], cwd=REPO, capture_output=True, text=True, check=True
        ).stdout
        return [REPO / line for line in out.splitlines() if line]
    except (subprocess.CalledProcessError, FileNotFoundError):
        return sorted(path for root in _SEARCH_ROOTS for path in (REPO / root).rglob("*.ps1"))


#: An empty list would collect as ONE skipped item under pytest's default
#: `empty_parameter_set_mark`, so a walk that matched nothing would read as "all clear" —
#: louder before this change, which raised. Pinned non-empty instead (carve review).
_PS1_FILES = _ps1_files()


def test_the_enumeration_is_not_empty():
    """A clean result means nothing if nothing was enumerated."""
    assert _PS1_FILES, (
        "no .ps1 files enumerated, so the ASCII contract below asserts nothing. Both tracked "
        "files live in scripts/; if they moved, widen _SEARCH_ROOTS."
    )


@pytest.mark.parametrize("path", _PS1_FILES, ids=lambda p: p.name)
def test_non_ascii_appears_only_on_comment_lines(path: Path) -> None:
    offenders = [
        f"{path.relative_to(REPO)}:{number}: {line.strip()[:80]}"
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1)
        if not line.lstrip().startswith("#") and not line.isascii()
    ]
    assert not offenders, (
        "non-ASCII outside a comment breaks Windows PowerShell 5.1 parsing:\n"
        + "\n".join(offenders)
    )
