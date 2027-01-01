"""What a hosted shell may not make: an archive's members, or a link (PRD-086 HS-R2 item 5, audit RT-F1).

The path layer decides by where a path RESOLVES when the command is classified. An archive's members are
not in the command text, and neither is where a link made in the same command will point: a ``tar -x``
that plants ``e -> /proc/1/environ`` and a ``cat e`` in the same command read a file outside every root,
and a link to another workspace's tree let one run read and write the other's files (the 2026-11-17 red
team, finding F1). A link that already exists is followed (``path_confinement.resolve``); a link that does
not exist yet cannot be. So a hosted shell makes neither: every archive extraction, and every command
that creates a symbolic or hard link, is refused. Creating and listing an archive stay allowed.

:func:`refusal` is the one decision, by program, from one table each. Pure; imports nothing from
``agent.permissions``.
"""

from __future__ import annotations

from .shell_indirection import PY_M_CLUSTER_RE
from .shell_programs import UV_VALUE_FLAGS

ARCHIVE_OR_LINK = "archive_or_link_refused"
WHY_LINKS = "an archive extraction or a link, whose target this command cannot show"

#: tar spellings: short options that take a value (so a later letter in the cluster is that value).
_TAR = frozenset({"tar", "gtar", "bsdtar"})
_TAR_VALUED = frozenset("bCfFgHIKLNTVX")
#: Long options that extract, with the shortest prefix GNU or argparse could read as them (an
#: ambiguous prefix the program would reject is refused too: fail closed).
_TAR_LONG = (("--extract", 4), ("--get", 4))
_CPIO_VALUED = frozenset("CEFHIMOR")
_CPIO_LONG = (("--extract", 4), ("--pass-through", 4))
_PAX_VALUED = frozenset("bfopsxBGTU")
_CP_VALUED = frozenset("St")
_CP_LONG = (("--link", 3), ("--symbolic-link", 4))
_RSYNC_LONG = (("--archive", 4), ("--links", 4), ("--hard-links", 4), ("--link-dest", 4))
_PY_EXTRACT_LONG = (("--extract", 3),)
#: unzip modes that write no file: list, test, verbose list, zipinfo, comment, pipe, stdout.
_UNZIP_NO_FILES = frozenset("lptvzZc")


def _long(tokens: list[str], table: tuple[tuple[str, int], ...]) -> str | None:
    for tok in tokens:
        name = tok.partition("=")[0]
        if name.startswith("--") and any(
            len(name) >= n and full.startswith(name) for full, n in table
        ):
            return tok
    return None


def _cluster_has(tok: str, letters: str, valued: frozenset[str]) -> bool:
    """Whether a single-dash option cluster holds one of ``letters`` before a letter that takes a value."""
    if not tok.startswith("-") or tok.startswith("--") or len(tok) < 2:
        return False
    for ch in tok[1:]:
        if ch in letters:
            return True
        if ch in valued:
            return False
    return False


def _clusters(args: list[str], letters: str, valued: frozenset[str]) -> str | None:
    return next((a for a in args if _cluster_has(a, letters, valued)), None)


def _tar(args: list[str]) -> str | None:
    if args and not args[0].startswith("-") and "x" in args[0]:
        return f"tar {args[0]}"  # old-style options: `tar xf a.tar`
    found = _clusters(args, "x", _TAR_VALUED) or _long(args, _TAR_LONG)
    return f"tar {found}" if found else None


def _python_extract(args: list[str]) -> str | None:
    """``python -m tarfile|zipfile -e``/``--extract`` (any argparse abbreviation)."""
    it = iter(args)
    for tok in it:
        if tok == "-m" or (tok.startswith("-m") and len(tok) > 2):
            module = tok[2:] or next(it, "")
            rest = list(it)
            if module in ("tarfile", "zipfile") and ("-e" in rest or _long(rest, _PY_EXTRACT_LONG)):
                return f"python -m {module} --extract"
            return None
        if not tok.startswith("-"):
            return None
    return None


def unwrap_python(base: str, args: list[str]) -> list[str] | None:
    """Return the Python arguments if ``base`` is ``python*`` or ``uv [opts] run python*|-m ...``."""
    if base == "uv" and (inner := under_uv(args)):
        base, args = inner
    return args if base.startswith("python") else None


_PYTHON_VALUE_FLAGS = frozenset({"-W", "-X", "--check-hash-based-pycs"})


def _python_module_name(args: list[str]) -> str | None:
    """Extract module name from ``-m MOD``, ``-mMOD``, ``-ImMOD``, or ``--module[=]MOD``."""
    it = iter(args)
    for tok in it:
        if tok == "--":
            return None
        if tok == "--module":
            return next(it, "")
        if tok.startswith("--module="):
            return tok.split("=", 1)[1]
        if cluster := PY_M_CLUSTER_RE.fullmatch(tok):
            return cluster.group(1) or next(it, "")
        if tok in _PYTHON_VALUE_FLAGS:
            next(it, None)
        elif not tok.startswith("-"):
            return None
    return None


def profile_scope_refusal(args: list[str], profile_name: str | None) -> str | None:
    """Refuse ``gtm_core.knowledge_staging --profile <other>`` when confined to ``profile_name``."""
    if not profile_name or _python_module_name(args) != "gtm_core.knowledge_staging":
        return None
    it = iter(args)
    for tok in it:
        name, eq, val = tok.partition("=")
        if name == "--profile":
            target = val if eq else next(it, "")
            if target != profile_name:
                return f"knowledge_staging --profile {target}"
    return None


def _uv_opt_step(tok: str) -> int:
    flag, eq, _ = tok.partition("=")
    return 2 if (not eq and flag in UV_VALUE_FLAGS) else 1


def under_uv(args: list[str]) -> tuple[str, list[str]] | None:
    """``uv [global opts] run [options] PROGRAM ARGS`` (or ``uv run -m|--module MOD ...``): inner program & args."""
    i = 0
    while i < len(args):
        tok = args[i]
        if tok == "run":
            i += 1
            break
        if tok.startswith("-"):
            i += _uv_opt_step(tok)
        else:
            return None
    else:
        return None
    while i < len(args):
        tok = args[i]
        if tok == "--":
            i += 1
            if i < len(args):
                base = args[i].rsplit("/", 1)[-1]
                if base.startswith("python"):
                    return base, args[i + 1 :]
            return None
        if (
            tok in ("-m", "--module")
            or tok.startswith("--module=")
            or PY_M_CLUSTER_RE.fullmatch(tok)
        ):
            return "python", args[i:]
        if tok.startswith("-"):
            i += _uv_opt_step(tok)
        else:
            base = tok.rsplit("/", 1)[-1]
            return (base, args[i + 1 :]) if base.startswith("python") else None
    return None


def refusal(base: str, args: list[str]) -> str | None:  # noqa: PLR0911 — one return per program
    """The construct when this command extracts an archive or makes a link, else ``None``."""
    if base == "uv" and (inner := under_uv(args)):
        base, args = inner
    if base in _TAR:
        return _tar(args)
    if base == "unzip":
        listing = any(
            a.startswith("-") and not a.startswith("--") and set(a[1:]) & _UNZIP_NO_FILES
            for a in args
        )
        return None if listing else "unzip"
    if base in ("cpio", "bsdcpio"):
        found = _clusters(args, "ip", _CPIO_VALUED) or _long(args, _CPIO_LONG)
        return f"cpio {found}" if found else None
    if base in ("7z", "7za", "7zr"):
        command = next((a for a in args if not a.startswith("-")), "")
        return f"{base} {command}" if command.lower() in ("x", "e") else None
    if base == "pax":
        found = _clusters(args, "r", _PAX_VALUED)
        return f"pax {found}" if found else None
    if base in ("ln", "link"):
        return base
    if base == "cp":
        found = _clusters(args, "sl", _CP_VALUED) or _long(args, _CP_LONG)
        return f"cp {found}" if found else None
    if base == "rsync":
        found = _clusters(args, "alH", frozenset()) or _long(args, _RSYNC_LONG)
        return f"rsync {found}" if found else None
    if base.startswith("python"):
        return _python_extract(args)
    return None
