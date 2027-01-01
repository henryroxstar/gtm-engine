"""Shell-operand secret-path & glob scanning (PRD-112 R1/R1b).

Split out of ``agent/permissions/secret_paths.py`` to keep both modules concise and readable
(§R10). Pure text-only policy: never touches the filesystem, never spawns a subprocess.
"""

from __future__ import annotations

import re

from ..shell_sed import iter_sed_cmds
from .secret_paths import is_secret_glob, is_secret_path
from .word_unquote import _expand_braces, _raw_words, _unquote_word

__all__ = [
    "secret_operand_refusal",
]

_ASSIGNMENT_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\+?=(.*)$", re.DOTALL)
_REDIRECT_TARGET_RE = re.compile(
    r"(?:^|[\s;|&(])\d*(?:&>>|&>|<<<|<<-|<<|<>|<|>>|>\||>)\s*([^\s<>|&;()]+)"
)
_SEARCH_PROGRAMS: frozenset[str] = frozenset({"rg", "grep", "egrep", "fgrep", "ggrep", "ag"})
_EXCLUDE_PROGRAMS: frozenset[str] = _SEARCH_PROGRAMS | frozenset({"tar", "gtar", "zip", "rsync"})
_SEARCH_PATTERN_FLAGS: frozenset[str] = frozenset({"-e", "-f", "--regexp", "--file"})
_EXCLUDE_VALUE_FLAGS: frozenset[str] = frozenset({"--exclude", "--exclude-dir", "--exclude-glob"})
_RG_ONLY_VALUE_FLAGS: frozenset[str] = frozenset(
    {"-T", "-g", "-t", "-j", "--type", "--type-not", "--glob", "--iglob"}
)
_SEARCH_VALUE_FLAGS: frozenset[str] = frozenset(
    {
        "-A",
        "-B",
        "-C",
        "-m",
        "-d",
        "-D",
        "--max-count",
        "--after-context",
        "--before-context",
        "--context",
        "--label",
        "--include",
    }
)
_GLUED_PREFIX_CAP = 16


def _check_candidate_word(word: str) -> tuple[str, str] | None:
    """Judge one unquoted candidate word; words with spaces are prose/messages unless brace-glob."""
    if not word or "\n" in word:
        return None
    if " " in word or "\t" in word:
        return (
            ("secret_glob", word)
            if ("{" in word and "}" in word and is_secret_glob(word))
            else None
        )
    if is_secret_glob(word):
        return ("secret_glob", word)
    if is_secret_path(word):
        return ("secret_path", word)
    return None


def _is_negated_glob_flag(flag: str, value: str) -> bool:
    return flag in ("-g", "--glob", "--iglob") and value.startswith("!")


def _check_search_short_cluster(
    tok: str, *, base_prog: str
) -> tuple[tuple[str, str] | None, str, bool] | None:
    """Handle search short-flag clusters containing ``e``, ``f``, ``g``, or value-taking flags."""
    val_stop = (
        "mABCdDTgtjrME" if base_prog == "rg" else ("mABCdDg" if base_prog == "ag" else "mABCdD")
    )
    for idx, ch in enumerate(tok[1:]):
        if not ch.isalnum():
            break
        tail = tok[idx + 2 :]
        if ch == "e":
            return None, ("" if tail else "pattern"), True
        if ch == "f":
            return (_check_candidate_word(tail) if tail else None), ("" if tail else "-f"), True
        if ch == "g":
            if not tail:
                return None, "-g", False
            return (None if tail.startswith("!") else _check_candidate_word(tail)), "", False
        if ch in val_stop:
            return None, ("" if tail else f"-{ch}"), False
    return None


def _check_glued_short_flag(
    tok: str, *, base_prog: str, is_search: bool
) -> tuple[tuple[str, str] | None, str, bool]:
    """Inspect single-dash glued short flags like ``-i.env``, ``-inHvlf.env``, ``-if``, ``-0a.env``."""
    if (
        is_search
        and (search_hit := _check_search_short_cluster(tok, base_prog=base_prog)) is not None
    ):
        return search_hit
    # Bounded O(1) prefix scan (<=16 flags) plus single O(N) non-alnum jump so a 10k-char flag
    # token never triggers quadratic suffix rescanning (C11) while still catching `-uuu...u.env`.
    if len(tok) > _GLUED_PREFIX_CAP and tok[1:].isalnum():
        return None, "", False
    prefix_end = min(len(tok), _GLUED_PREFIX_CAP)
    for k in range(2, prefix_end):
        if not tok[1:k].isalnum():
            break
        if hit := _check_candidate_word(tok[k:]):
            explicit = is_search and "f" in tok[1:k]
            return hit, "", explicit
    if len(tok) > _GLUED_PREFIX_CAP:
        first_sep = next((j for j in range(1, len(tok)) if not tok[j].isalnum()), -1)
        if first_sep != -1:
            for start in range(max(2, first_sep - _GLUED_PREFIX_CAP), first_sep + 1):
                if hit := _check_candidate_word(tok[start:]):
                    return hit, "", False
    return None, "", False


def _sed_flag_script(tok: str) -> str | None:
    """Extract inline sed script from ``--expression=<script>`` or ``-e<script>``/``-ne<script>``."""
    if tok.startswith("--expression="):
        return tok.split("=", 1)[1]
    if tok.startswith("-") and not tok.startswith("--") and len(tok) > 2:
        for idx, ch in enumerate(tok[1:]):
            if not ch.isalnum():
                break
            if ch == "e":
                return tok[idx + 2 :] or None
    return None


def _check_search_flag(
    base_prog: str, flag: str, eq: str, value: str
) -> tuple[tuple[str, str] | None, str, bool] | None:
    if flag in _SEARCH_PATTERN_FLAGS:
        if flag in ("-f", "--file"):
            return (_check_candidate_word(value) if eq else None), ("" if eq else flag), True
        return None, ("" if eq else "pattern"), True
    if flag in _SEARCH_VALUE_FLAGS or (base_prog == "rg" and flag in _RG_ONLY_VALUE_FLAGS):
        if eq:
            hit = None if _is_negated_glob_flag(flag, value) else _check_candidate_word(value)
            return hit, "", False
        return None, flag, False
    return None


def _check_flag_token(
    tok: str, *, base_prog: str, is_search: bool
) -> tuple[tuple[str, str] | None, str, bool]:
    """Inspect an option token ``-…``. Returns ``(hit, next_val_mode, saw_explicit_pattern)``."""
    flag, eq, value = tok.partition("=")
    if base_prog in ("sed", "gsed"):
        if (script := _sed_flag_script(tok)) is not None and (hit := _sed_r_secret_hit(script)):
            return hit, "", False
    if base_prog in _EXCLUDE_PROGRAMS and flag in _EXCLUDE_VALUE_FLAGS:
        return None, ("" if eq else "exclude"), False
    if base_prog in ("find", "gfind") and flag in ("-regex", "-iregex"):
        return None, ("" if eq else "pattern"), False
    if is_search and (search_res := _check_search_flag(base_prog, flag, eq, value)) is not None:
        return search_res
    if eq:
        return _check_candidate_word(value), "", False
    if not tok.startswith("--") and len(tok) > 2:
        return _check_glued_short_flag(tok, base_prog=base_prog, is_search=is_search)
    return None, "", False


def _is_quoted_search_pattern(tok: str, *, was_quoted: bool) -> bool:
    """Quoted search pattern operand for rg/grep/ag without path separators or home prefix."""
    return was_quoted and "/" not in tok and not tok.startswith(("~", "$HOME", "${HOME}"))


def _redirect_secret_refusal(segment: str) -> tuple[str, str] | None:
    """Check redirect targets (``cat < .env``, ``xargs cat <<< .env``, ``cat <.env``)."""
    for match in _REDIRECT_TARGET_RE.finditer(segment):
        target, _ = _unquote_word(match.group(1))
        if hit := _check_candidate_word(target):
            return hit
    return None


def _check_pending_value(mode: str, tok: str) -> tuple[str, str] | None:
    if mode in ("exclude", "pattern") or _is_negated_glob_flag(mode, tok):
        return None
    return _check_candidate_word(tok)


def _check_raw_unquoted_braces(raw: str) -> tuple[str, str] | None:
    """Expand unquoted bash braces BEFORE quote removal so ``{a' ',.env}`` checks ``.env``."""
    if "{" not in raw or "}" not in raw or ("," not in raw and ".." not in raw):
        return None
    if len(raw) >= 2 and raw[0] in ("'", '"') and raw[-1] == raw[0]:
        return None
    expanded, truncated = _expand_braces(raw)
    if truncated:
        return ("secret_glob", raw)
    if len(expanded) > 1 or expanded[0] != raw:
        for cand_raw in expanded:
            cand, _ = _unquote_word(cand_raw)
            if _check_candidate_word(cand) is not None:
                return ("secret_glob", raw)
    return None


def _sed_r_secret_hit(tok: str) -> tuple[str, str] | None:
    """Detect ``sed`` ``r``/``R`` secret-file reads (including ``!r``, ``1r.env``, ``\\%p%r .env``)."""
    if "r" not in tok and "R" not in tok:
        return None
    for op, arg in iter_sed_cmds(tok):
        if op in ("r", "R") and arg and (hit := _check_candidate_word(arg)):
            return hit
    return None


def _assignment_value_hit(tok: str) -> tuple[bool, tuple[str, str] | None]:
    """If ``tok`` is ``NAME=value``, return ``(True, secret_hit_or_None)`` else ``(False, None)``."""
    m = _ASSIGNMENT_RE.match(tok)
    if not m:
        return False, None
    val_clean, _ = _unquote_word(m.group(2))
    return True, _check_candidate_word(val_clean)


def _check_positional_operand(raw: str, tok: str, *, is_sed: bool) -> tuple[str, str] | None:
    if is_sed and (sed_hit := _sed_r_secret_hit(tok)):
        return sed_hit
    if brace_hit := _check_raw_unquoted_braces(raw):
        return brace_hit
    return _check_candidate_word(tok)


def secret_operand_refusal(segment: str, program: str = "") -> tuple[str, str] | None:  # noqa: C901, PLR0912
    """Return ``("secret_glob" | "secret_path", offending_word)`` if any operand in ``segment``
    names or can glob-match a secret file, else ``None``. Never raises."""
    if hit := _redirect_secret_refusal(segment):
        return hit

    base_prog = program.rsplit("/", 1)[-1] if program else ""
    is_search = base_prog in _SEARCH_PROGRAMS
    is_sed = base_prog in ("sed", "gsed")
    saw_program = saw_explicit_pattern = saw_positional_pattern = after_dd = False
    next_val_mode = ""

    for raw in _raw_words(segment):
        tok, was_quoted = _unquote_word(raw)
        if not tok:
            # An explicit empty quoted operand (`grep -e '' .env`, `grep '' '.env'`) satisfies a
            # pending option value or consumes the positional pattern slot so the next file is judged.
            if was_quoted and next_val_mode:
                next_val_mode = ""
                continue
            saw_positional_pattern = saw_positional_pattern or (
                was_quoted and is_search and not saw_explicit_pattern
            )
            continue
        if next_val_mode:
            mode, next_val_mode = next_val_mode, ""
            if hit := _check_pending_value(mode, tok):
                return hit
            continue
        if not after_dd:
            is_assign, assign_hit = _assignment_value_hit(tok)
            if assign_hit is not None:
                return assign_hit
            if is_assign and not saw_program:
                continue
        if not saw_program and not tok.startswith("-"):
            saw_program = True
            if hit := _check_candidate_word(tok):
                return hit
            continue
        if not after_dd and tok == "--":
            after_dd = True
            continue
        if not after_dd and tok.startswith("-") and tok != "-":
            hit, next_val_mode, explicit = _check_flag_token(
                tok, base_prog=base_prog, is_search=is_search
            )
            saw_explicit_pattern = saw_explicit_pattern or explicit
            if hit is not None:
                return hit
            continue
        if is_search and not saw_explicit_pattern and not saw_positional_pattern:
            saw_positional_pattern = True
            if _is_quoted_search_pattern(tok, was_quoted=was_quoted):
                continue
        if hit := _check_positional_operand(raw, tok, is_sed=is_sed):
            return hit
    return None
