"""Pure-text shell destination & pattern extraction for :mod:`agent.protected_state` (PRD-089 OP-R3).

Split out from ``agent/protected_state.py`` (§R10 modularity): parses shell redirects, write-program
operands (``tee --``, ``cp``, ``mv``, ``install``, ``ln``, ``rsync --remove-source-files``,
``dd of=``, ``sed -i`` / ``w``, ``perl -i``, ``truncate``), ``-o``/``--output`` flags,
``find ... -exec`` / ``xargs`` pipeline placeholders, pure-text ``cd`` prefixes, recursive
``env -S`` / ``bash -c`` shells (up to depth 3), and ``dispatch-intents`` / ``dispatch_intents_cli``
(source and ``.pyc``) settle spellings using POSIX ``shlex`` without ever reading the filesystem.
"""

from __future__ import annotations

import fnmatch
import re
import shlex

from .ledger_guard import TooMany
from .protected_patterns import (
    _PROTECTED_ANYWHERE,
    KIND_PRIORITY,
    pattern_kind,
    replace_dollars,
)
from .protected_shell_targets import (
    advance_cd,
    apply_cd_prefix,
    copy_like_targets,
    find_pattern_targets,
    sed_perl_inplace_targets,
    tee_targets,
    truncate_targets,
    uses_short_o_output,
    xargs_placeholder,
)
from .shell_normalise import normalise
from .shell_programs import (
    COMMAND_INTRODUCERS,
    WRAPPER_PROGRAMS,
    doppler_command_start,
    find_exec_target,
    is_python_name,
    redirect_width,
    runner_target,
    skip_wrapper_operands,
)
from .shell_split import split_segments
from .shell_substitutions import (
    SHELL_INTERPRETERS,
    expand_braces,
    expand_printf_tokens,
    extract_env_split_string,
    extract_shell_c_command,
    extract_substitutions,
    fnmatch_glob,
    json_tool_targets,
    normalise_for_paths,
    split_command_ops,
    split_python_module_call,
)

_SETTLING_ACTIONS = frozenset(
    {"resolve", "removed"}
    | {f[:k] for f, m in (("--restored", 6), ("--reconcile", 8)) for k in range(m, len(f) + 1)}
)
_COPY_LIKE = frozenset({"cp", "mv", "install", "ln", "rsync"})
_uses_short_o_output = uses_short_o_output
_advance_cd = advance_cd
_PUNCT = "<>&|"
_REDIR_OPS = frozenset({">", ">>", ">|", ">&", "<>"})
_INPUT_REDIR_OPS = frozenset({"<", "<&", "<<", "<<-", "<<<"})
_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_KIND_PRIORITY = KIND_PRIORITY

_CLI_PY_SUFFIX_RE = re.compile(r"(?:\.cpython-[^./]+)?\.py[co]?$")
_DISPATCH_CLI_TARGETS = (
    "dispatch_intents_cli",
    "gtm_core.dispatch_intents_cli",
    "agent.dispatch_intents_cli",
)
_LEDGER_CLI_TARGETS = ("ledger_cli", "gtm_core.ledger_cli", "agent.ledger_cli")
_MAX_INLINE_SHELL_DEPTH = 3
_SUB_INDEX_RE = re.compile(r"(?:\$__GTM_SUB_|/dev/fd/__GTM_PROC_)(\d+)__")


_replace_dollars = replace_dollars


def shlex_partial(segment: str) -> list[str]:
    """POSIX ``shlex`` words keeping parsed prefix tokens even when a quote is unclosed."""
    lex = shlex.shlex(segment, posix=True, punctuation_chars=_PUNCT)
    lex.whitespace_split = True
    lex.commenters = ""
    out: list[str] = []
    try:
        for tok in lex:
            out.append(tok)
    except ValueError:
        pass
    return out


def _split_redirs_and_words(toks: list[str]) -> tuple[list[str], list[str]]:
    redirs: list[str] = []
    words: list[str] = []
    i, n = 0, len(toks)
    while i < n:
        tok = toks[i]
        op = tok.lstrip("0123456789")
        if op in _REDIR_OPS:
            nxt = i + 2 if (i + 1 < n and toks[i + 1] == "!") else i + 1
            if nxt < n:
                if not toks[nxt].startswith("&"):
                    redirs.append(toks[nxt])
                i = nxt + 1
                continue
        elif op in _INPUT_REDIR_OPS:
            i += 2
            continue
        words.append(tok)
        i += 1
    return redirs, words


def _output_flag_targets(args: list[str], *, allow_short_o: bool = True) -> list[str]:
    targets: list[str] = []
    i, n = 0, len(args)
    while i < n:
        tok = args[i]
        if tok == "--":
            break
        if tok.startswith("--output="):
            targets.append(tok[9:])
        elif (tok == "--output" or (allow_short_o and tok == "-o")) and i + 1 < n:
            targets.append(args[i + 1])
            i += 1
        elif allow_short_o and len(tok) > 2 and tok.startswith("-o") and not tok.startswith("--"):
            targets.append(tok[2:])
        i += 1
    return targets


def _unwrap_command(
    words: list[str],
    *,
    cwd_prefix: str = "",
) -> tuple[str, list[str], list[str], list[str], bool, str | None, list[str]]:
    """Unwrap assignments, introducers, wrappers, runners, and ``find -exec`` like ``_segment_program``."""
    wrapper_dests: list[str] = []
    find_pats: list[str] = []
    inline_cmds: list[str] = []
    saw_xargs = False
    xargs_repl: str | None = None
    i, n = 0, len(words)
    while i < n:
        tok = words[i]
        if width := redirect_width(words, i):
            i += width
            continue
        if _ASSIGN_RE.match(tok) or tok in COMMAND_INTRODUCERS:
            i += 1
            continue
        base = tok.rsplit("/", 1)[-1].casefold()
        if (target := runner_target(words, i)) is not None:
            if words[target] in ("-m", "--module") or words[target].startswith("--module="):
                return (
                    "python",
                    words[target:],
                    wrapper_dests,
                    find_pats,
                    saw_xargs,
                    xargs_repl,
                    inline_cmds,
                )
            i = target
            continue
        if base == "doppler" and words[i + 1 : i + 2] != ["run"]:
            return (
                base,
                words[i + 1 :],
                wrapper_dests,
                find_pats,
                saw_xargs,
                xargs_repl,
                inline_cmds,
            )
        if base in WRAPPER_PROGRAMS:
            start = doppler_command_start(words, i) if base == "doppler" else i + 1
            if base == "env" and (split_cmd := extract_env_split_string(words[start:])) is not None:
                inline_cmds.append(split_cmd)
            if base == "xargs":
                saw_xargs = True
                xargs_repl = xargs_placeholder(words[start:])
            nxt = skip_wrapper_operands(words, start, base)
            if base == "time":
                wrapper_dests.extend(_output_flag_targets(words[start:nxt], allow_short_o=True))
            if nxt <= i:
                break
            i = nxt
            continue
        if base in ("find", "gfind") and (target := find_exec_target(words, i)) is not None:
            find_pats.extend(find_pattern_targets(words[i:target], cwd_prefix=cwd_prefix))
            end = next((j for j in range(target, n) if words[j] in (";", "+")), n)
            if "-delete" in words[end + 1 :]:
                last_del = len(words) - 1 - words[::-1].index("-delete")
                wrapper_dests.extend(find_pattern_targets(words[i:last_del], cwd_prefix=cwd_prefix))
            words, n, i = words[:end], end, target
            continue
        args = words[i + 1 :]
        if base in SHELL_INTERPRETERS and (c_cmd := extract_shell_c_command(args)) is not None:
            inline_cmds.append(c_cmd)
        return base, args, wrapper_dests, find_pats, saw_xargs, xargs_repl, inline_cmds
    return "", [], wrapper_dests, find_pats, saw_xargs, xargs_repl, inline_cmds


def _is_cli_token(tok: str, targets: tuple[str, ...]) -> bool:
    """True when script path, ``.pyc`` path, or ``-m`` module token matches any CLI target."""
    try:
        alts = expand_braces(_replace_dollars(tok))
    except TooMany:
        return True
    for alt in alts:
        clean = alt.casefold().rsplit("/", 1)[-1]
        if clean.startswith("--module="):
            clean = clean[9:]
        elif clean.startswith("-m"):
            clean = clean[2:]
        clean = fnmatch_glob(_CLI_PY_SUFFIX_RE.sub("", clean.removesuffix(".__main__")))
        literal_chars = sum(c.isalnum() or c == "_" for c in re.sub(r"\[[^\]]*\]", "", clean))
        if literal_chars < 3:
            continue
        if any(fnmatch.fnmatchcase(target, clean) for target in targets):
            return True
    return False


def _is_dispatch_cli_token(tok: str) -> bool:
    return _is_cli_token(tok, _DISPATCH_CLI_TARGETS)


def _is_ledger_cli_token(tok: str) -> bool:
    return _is_cli_token(tok, _LEDGER_CLI_TARGETS)


def _matches_pattern(tok: str, targets: frozenset[str] | tuple[str, ...]) -> bool:
    """True when ``tok`` (``$`` -> ``*``, brace/range/charclass normalized) matches ``targets``."""
    try:
        alts = expand_braces(_replace_dollars(tok))
    except TooMany:
        return True
    return any(fnmatch.fnmatchcase(target, fnmatch_glob(alt)) for alt in alts for target in targets)


def _ledger_cli_settles(after: list[str]) -> bool:
    """True when ``ledger_cli`` args may invoke ``dispatch-intents`` with a settling verb."""
    i, n = 0, len(after)
    while i < n and after[i].startswith("-"):
        i += 2 if after[i] in ("--repo-root", "--profile") else 1
    for k, cand in enumerate(after):
        if not _matches_pattern(cand, ("dispatch-intents",)):
            continue
        if (k == i and "$" in cand) or any(
            _matches_pattern(w, _SETTLING_ACTIONS) for w in after[k + 1 :]
        ):
            return True
    return False


def _segment_settles_intent(words: list[str]) -> bool:
    for idx, word in enumerate(words):
        try:
            is_bare_subcmd = "dispatch-intents" in expand_braces(word)
        except TooMany:
            is_bare_subcmd = True
        if (is_bare_subcmd or _is_dispatch_cli_token(word)) and any(
            _matches_pattern(w, _SETTLING_ACTIONS) for w in words[idx + 1 :]
        ):
            return True
        if _is_ledger_cli_token(word) and _ledger_cli_settles(words[idx + 1 :]):
            return True
    return False


def _eval_words_once(
    redirs: list[str],
    words: list[str],
    *,
    cwd_prefix: str = "",
) -> tuple[set[str], list[str], bool]:
    """Evaluate one resolved word list for settle commands, write targets, and inline shells."""
    hits: set[str] = set()
    if _segment_settles_intent(words):
        hits.add("intent")
    prog, args, wrapper_dests, find_pats, saw_xargs, _, inline_cmds = _unwrap_command(
        words, cwd_prefix=cwd_prefix
    )
    dests = list(redirs) + (
        _output_flag_targets(args, allow_short_o=_uses_short_o_output(prog, args)) if args else []
    )
    if prog == "tee":
        dests.extend(tee_targets(args))
    elif prog in _COPY_LIKE:
        dests.extend(copy_like_targets(prog, args, cwd_prefix=cwd_prefix))
    elif prog == "dd":
        dests.extend(a[3:] for a in args if a.startswith("of="))
    elif prog in ("sed", "gsed", "perl"):
        dests.extend(sed_perl_inplace_targets(prog, args))
    elif prog == "truncate":
        dests.extend(truncate_targets(args))
    # Evaluate find -delete predicates up to the last -delete and python -m json.tool outfiles.
    elif prog in ("find", "gfind") and "-delete" in args:
        last_del = len(args) - 1 - args[::-1].index("-delete")
        dests.extend(find_pattern_targets([prog, *args[:last_del]], cwd_prefix=cwd_prefix))
    elif (
        is_python_name(prog)
        and (py_mod := split_python_module_call(args)) is not None
        and _matches_pattern(py_mod[0].casefold(), ("json.tool",))
    ):
        dests.extend(json_tool_targets(py_mod[1]))
    dests.extend(wrapper_dests)
    if find_pats and any("{}" in d for d in dests):
        dests.extend(find_pats)
    if (
        find_pats
        and any("{}" in w for w in words)
        and any(
            _is_dispatch_cli_token(w) or _is_ledger_cli_token(w) or w == "dispatch-intents"
            for w in words
        )
    ):
        for pat in find_pats:
            if _segment_settles_intent([pat if w == "{}" else w for w in words]):
                hits.add("intent")
    expanded = [d.replace("{}", "*") if "{}" in d and d != "{}" else d for d in dests]
    hits.update(
        k for d in expanded if (k := pattern_kind(apply_cd_prefix(d, cwd_prefix))) is not None
    )
    return hits, inline_cmds, saw_xargs


def _pipeline_tokens(words: list[str], *, cwd_prefix: str = "") -> list[str]:
    """Collect literal emitter arguments or ``find`` targets for downstream ``xargs`` stages."""
    if not words:
        return []
    prog, args, _, _, _, _, _ = _unwrap_command(words, cwd_prefix=cwd_prefix)
    if prog in ("find", "gfind"):
        idx = next((i for i, w in enumerate(words) if w.rsplit("/", 1)[-1].casefold() == prog), 0)
        return find_pattern_targets(words[idx:], cwd_prefix=cwd_prefix)
    if prog == "echo":
        out: list[str] = []
        opts = True
        for a in args:
            if opts and a.startswith("-") and set(a[1:]) <= {"n", "e", "E"} and len(a) > 1:
                continue
            opts = False
            out.append(a)
        return out
    if prog in ("ls", "dir"):
        return [a for a in args if not a.startswith("-")]
    if prog == "printf" and args:
        return expand_printf_tokens(args)
    return []


def _evaluate_segment_toks(
    toks: list[str],
    *,
    cwd_prefix: str = "",
    upstream_tokens: list[str] | None = None,
) -> tuple[set[str], list[str], str, list[str], list[str]]:
    """Judge one parsed segment and re-evaluate ``xargs`` with upstream pipeline or ``-I`` placeholders."""
    redirs, words = _split_redirs_and_words(toks)
    hits, inline_cmds, saw_xargs = _eval_words_once(redirs, words, cwd_prefix=cwd_prefix)
    prog, args, _, _, _, xargs_repl, _ = _unwrap_command(words)
    if saw_xargs:
        up = upstream_tokens or []
        variants: list[list[str]] = []
        if xargs_repl is not None and up:
            variants.extend(
                [[w.replace(xargs_repl, u) if xargs_repl in w else w for w in words] for u in up]
            )
        elif up:
            variants.append([*words, *up])
        elif xargs_repl is not None:
            variants.append([w.replace(xargs_repl, "$X") if xargs_repl in w else w for w in words])
        for v_words in variants:
            v_hits, v_inlines, _ = _eval_words_once(redirs, v_words, cwd_prefix=cwd_prefix)
            hits.update(v_hits)
            inline_cmds.extend(v_inlines)
    return hits, inline_cmds, prog, args, words


def segment_write_kind(segment: str, *, _cwd_prefix: str = "") -> str | None:
    """Return protected-state kind for one shell segment's writes/settle, else ``None``."""
    outer, inners = extract_substitutions(
        re.sub(r"\\\r?\n", "", segment), indexed=True, proc_subst=True
    )
    pre = _replace_dollars(
        re.sub(r"(?<!<)<<-", "<< ", normalise_for_paths(outer)), shell_quotes=True
    )
    toks = shlex_partial(pre)
    hits: set[str] = set()
    inline_cmds: list[str] = []
    if toks:
        hits, inline_cmds, _, _, _ = _evaluate_segment_toks(toks, cwd_prefix=_cwd_prefix)
    for inner in inners:
        if (k := command_write_kind(inner, _cwd_prefix=_cwd_prefix)) is not None:
            hits.add(k)
    for sub in inline_cmds:
        if (k := command_write_kind(sub, _depth=1, _cwd_prefix=_cwd_prefix)) is not None:
            hits.add(k)
    return next((k for k in _KIND_PRIORITY if k in hits), None)


def command_write_kind(command: str, *, _depth: int = 0, _cwd_prefix: str = "") -> str | None:
    """Return protected-state kind across all segments, ``cd`` prefixes, pipelines, and nested shells.

    Tracks pure-text directory changes on non-pipeline segments (stacking subshell ``(...)`` frames),
    carries ``echo``/``printf``/``find``/``ls`` tokens across pipes to ``xargs``, evaluates nested
    substitutions in their owning segment's ``cd`` context, and recurses into inline shells.
    """
    norm = normalise(command)
    text = norm if norm is not None else re.sub(r"\\\r?\n", "", command)
    outer, inners = extract_substitutions(text, indexed=True, proc_subst=True)
    pre = _replace_dollars(
        re.sub(r"(?<!<)<<-", "<< ", normalise_for_paths(outer)), shell_quotes=True
    )
    pairs = split_command_ops(pre)
    hits: set[str] = set()
    cwd = _cwd_prefix
    cwd_stack: list[str] = []
    upstream_tokens: list[str] = []
    seen_inners: set[int] = set()
    for idx, (op, raw_seg) in enumerate(pairs):
        if op == "(":
            cwd_stack.append(cwd)
        elif op == ")":
            cwd = cwd_stack.pop() if cwd_stack else _cwd_prefix
        if op not in ("|", "|&"):
            upstream_tokens = []
        in_pipeline = op in ("|", "|&") or (
            idx + 1 < len(pairs) and pairs[idx + 1][0] in ("|", "|&")
        )
        # Judge embedded substitutions and process substitutions under this segment's active cd prefix.
        for m in _SUB_INDEX_RE.finditer(raw_seg):
            sub_idx = int(m.group(1))
            if 0 <= sub_idx < len(inners):
                seen_inners.add(sub_idx)
                if (
                    k := command_write_kind(inners[sub_idx], _depth=_depth, _cwd_prefix=cwd)
                ) is not None:
                    hits.add(k)
        if toks := shlex_partial(raw_seg):
            seg_hits, inline_cmds, prog, args, words = _evaluate_segment_toks(
                toks, cwd_prefix=cwd, upstream_tokens=upstream_tokens
            )
            hits.update(seg_hits)
            if _depth < _MAX_INLINE_SHELL_DEPTH:
                hits.update(
                    k
                    for sub in inline_cmds
                    if (k := command_write_kind(sub, _depth=_depth + 1, _cwd_prefix=cwd))
                )
            if not in_pipeline:
                cwd = _advance_cd(prog, args, cwd, cwd_stack)
            else:
                upstream_tokens.extend(_pipeline_tokens(words, cwd_prefix=cwd))
    for sub_idx, inner in enumerate(inners):
        if (
            sub_idx not in seen_inners
            and (k := command_write_kind(inner, _depth=_depth, _cwd_prefix=cwd)) is not None
        ):
            hits.add(k)
    return next((k for k in _KIND_PRIORITY if k in hits), None)


def command_segments(command: str) -> list[str]:
    """Return outer + inner substitution shell segments using normalised substitutions."""
    norm = normalise(command)
    text = norm if norm is not None else re.sub(r"\\\r?\n", "", command)
    outer, inners = extract_substitutions(text)
    segs = list(split_segments(_replace_dollars(normalise_for_paths(outer), shell_quotes=True)))
    for inner in inners:
        segs.extend(command_segments(inner))
    return segs


def mentions_protected_anywhere(segment: str, tokens: list[str]) -> bool:
    """True when any dequoted token or segment matches a protected-state identifier."""
    return any(
        _PROTECTED_ANYWHERE.search(c.casefold())
        for c in (*shlex_partial(segment), *tokens, segment)
    )
