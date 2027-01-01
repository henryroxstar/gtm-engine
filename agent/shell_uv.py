"""``uv`` under a workspace confinement (PRD-075 A1-R21, the 2026-11-05 audit).

``uv run PROG ARGS`` runs ``PROG ARGS``, so the path policy treats it as a wrapper: the wrapped words
get every check a bare call gets, judged from the folder ``--directory`` moves to. On top of that a
hosted run may only ``uv run`` a hand-pinned program set (:data:`UV_RUN_HOSTED`); ``uv run evil.py``,
``uv run tee <ledger>`` and ``uv run pytest`` are not in it.

``uv`` itself reads ``pyproject.toml`` (and with it a build backend, ``.pth`` files, an index) from the
project it finds, so ANY ``uv`` call whose cwd, project directory or path operand lies in a tenant's own
``content/`` or ``profiles/`` tree is refused: that folder is something the run may have written.

Only the confined path calls this module; ``confine=None`` (the VPS, the cockpit) never reaches it.
"""

from __future__ import annotations

from pathlib import Path

from gtm_core.confine import within_any_root

from .path_confinement import WRITABLE_SCRIPT_EXEC, Confinement, check_read, resolve
from .script_exec import tenant_trees
from .shell_programs import UV_BOOLEAN_FLAGS, UV_VALUE_FLAGS

#: What a hosted run may ``uv run``. Hand-pinned (tests/agent/test_permissions_hosted_script_exec.py
#: holds it); skills call ``uv run python -m gtm_core.*`` from the workspace root.
UV_RUN_HOSTED = frozenset({"python", "python3", "ruff", "pre-commit", "semgrep", "bandit"})

#: A value is checked like a place: one inside a tenant tree is refused (``--find-links content/acme``).
#: The option tables themselves live in agent/shell_programs.py, shared with the operator floor.
#: Short value flags take an attached value too (``-wrequests`` is ``--with requests``).
_SHORT_VALUE_FLAGS = frozenset(f for f in UV_VALUE_FLAGS if len(f) == 2)
#: Package-injection flags refused outright in hosted runs (TI-R15 / N-11).
_REFUSED_WITH_FLAGS = frozenset({"-w", "--with", "--with-requirements", "--with-editable"})
#: Options that move the folder ``uv`` judges relative paths from (``--directory``) or reads its
#: project from (``--project``): each is a ``cd`` for the policy and must be a readable, non-tenant place.
_DIR_FLAGS = frozenset({"--directory", "--project"})


def _bad_place(value: str, c: Confinement, cwds: tuple[Path, ...]) -> bool:
    """A flag value that would put ``uv`` in, or have it read from, a tenant tree (or cannot be placed)."""
    for part in value.split(","):
        for cwd in cwds:
            p = resolve(part, cwd)
            if p is None or within_any_root(p, tenant_trees(c)):
                return True
    return False


def _split_option(word: str) -> tuple[str, str, bool]:
    """``(flag, value, value attached)`` for one option word: ``--x=v``, ``-wv`` or a bare flag."""
    flag, eq, value = word.partition("=")
    if eq:
        return flag, value, True
    if word[:2] in _SHORT_VALUE_FLAGS and len(word) > 2 and not word.startswith("--"):
        return word[:2], word[2:], True
    return word, "", False


def _options(args: list[str], c: Confinement, cwd: Path):
    """Split leading options off ``args``: ``(refusal | None, the rest, the cwd --directory sets,
    the ``(flag, value)`` pairs, the bare flags)``.

    An option in neither table is refused, not skipped: a skipped flag that in fact takes a value
    would hand the next word (``--with``) to uv as that value, past every check here.
    """
    pairs: list[tuple[str, str]] = []
    flags: set[str] = set()
    i = 0
    while i < len(args) and args[i].startswith("-") and args[i] != "--":
        flag, value, attached = _split_option(args[i])
        if flag in _REFUSED_WITH_FLAGS or not (flag in UV_VALUE_FLAGS or flag in UV_BOOLEAN_FLAGS):
            return (WRITABLE_SCRIPT_EXEC, f"uv {args[i]}"[:80]), [], cwd, pairs, flags
        if attached:
            pairs.append((flag, value))
        elif flag in UV_VALUE_FLAGS:
            pairs.append((flag, args[i + 1] if i + 1 < len(args) else ""))
            i += 1
        else:
            flags.add(flag)
        i += 1
    if i < len(args) and args[i] == "--":
        i += 1
    new_cwd = cwd
    for flag, value in pairs:
        if flag == "--directory":
            new_cwd = resolve(value, cwd) or cwd
    cwds = (cwd, new_cwd)  # `--directory` re-bases every other relative value, wherever it stands
    for flag, value in pairs:
        if flag in _DIR_FLAGS and (bad := check_read(value, c, cwd)):
            return bad, [], cwd, pairs, flags
        if _bad_place(value, c, cwds):
            return (WRITABLE_SCRIPT_EXEC, f"uv {flag} {value}"[:80]), [], cwd, pairs, flags
    return None, args[i:], new_cwd, pairs, flags


def _run_words(rest: list[str], pairs: list[tuple[str, str]], flags: set[str]) -> list[str]:
    """The words ``uv run`` runs: ``-m X`` is ``python -m X``; with ``--script`` the first operand
    is a Python file (``python X``)."""
    for flag, value in pairs:
        if flag in ("-m", "--module"):
            return ["python", "-m", value, *rest]
    if flags & {"-s", "--script", "--gui-script"}:
        return ["python", *rest]
    return rest


def _subcommand_refusal(sub: str, rest: list[str], c: Confinement, cwd: Path):
    """Refuse non-``run`` ``uv`` subcommands in hosted runs (TI-R15 / N-11)."""
    return (WRITABLE_SCRIPT_EXEC, f"uv {sub} {' '.join(rest)}".strip()[:80])


def uv_unwrap(args: list[str], c: Confinement, cwd: Path):
    """``uv ARGS`` in a hosted run: ``(refusal | None, wrapped words | None, cwd for them)``.

    ``wrapped words`` is what ``uv run`` runs (to be checked like a bare call from that cwd); ``None``
    means this is not ``uv run`` and the caller models it as before.
    """
    if within_any_root(cwd, tenant_trees(c)):
        return (
            (WRITABLE_SCRIPT_EXEC, f"uv in {cwd.name}"),
            None,
            cwd,
        )  # it reads pyproject.toml there
    bad, rest, cwd2, _, _ = _options(args, c, cwd)
    if bad or not rest:
        return bad, None, cwd
    sub = rest[0]
    bad, rest, run_cwd, pairs, flags = _options(rest[1:], c, cwd2)
    if bad or sub != "run":
        return bad or _subcommand_refusal(sub, rest, c, cwd2), None, cwd
    words = _run_words(rest, pairs, flags)
    if not words or words[0] not in UV_RUN_HOSTED:
        return (WRITABLE_SCRIPT_EXEC, f"uv run {words[0] if words else ''}".strip()[:80]), None, cwd
    return None, words, run_cwd
