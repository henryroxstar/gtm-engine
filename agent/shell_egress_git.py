"""Git remote-operand and config-override egress checks (PRD-112 R4a/R4b).

Split out of ``agent/shell_egress.py`` to keep both modules concise and readable (§R10).
Pure text-only leaf module: never touches the filesystem or spawns subprocesses.
"""

from __future__ import annotations

import re

__all__ = [
    "_SCP_REMOTE_RE",
    "_URL_SCHEME_RE",
    "_check_git",
    "_skip_global_flags",
]

_URL_SCHEME_RE = re.compile(
    r"(?:^|[\s@])(?:https?|ssh|git|ftp|ftps|file)://|"
    r"(?:^|[\s@])(?:git|hg|svn|bzr)\+|"
    r"(?:^|[\s@])ext::",
    re.IGNORECASE,
)
_SCP_REMOTE_RE = re.compile(
    r"^(?![A-Za-z]:[/\\])(?:[A-Za-z0-9._-]+@)?(?:\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9._-]+):[^\s]+$"
)

_GIT_ARG_FLAGS = frozenset(
    "-C -c --git-dir --work-tree --namespace --super-prefix --config-env --exec-path "
    "--attr-source".split()
)
_GIT_CONFIG_READ_FLAGS = frozenset("--get --get-all --get-regexp --get-urlmatch --list -l".split())
_GIT_CONFIG_VALUE_FLAGS = frozenset(
    "-f --file --blob -t --type --default --comment --value".split()
)
#: Value-taking options for ``git clone`` (note: ``-s`` is ``--shared``, a boolean flag in clone!).
_GIT_CLONE_VALUE_FLAGS = frozenset(
    "-o --origin -b --branch -u --upload-pack --template --reference --reference-if-able "
    "--separate-git-dir --depth --shallow-since --shallow-exclude -c --config -j --jobs "
    "--server-option --filter --bundle-uri --revision".split()
)
_GIT_FETCH_VALUE_FLAGS = frozenset(
    "-j --jobs -o --server-option -s --strategy -X --strategy-option --depth --deepen "
    "--shallow-since --shallow-exclude --negotiation-tip --refmap --upload-pack -u "
    "--recurse-submodules-default --filter --sort --submodule-prefix --cleanup".split()
)
_DANGEROUS_GIT_CONFIG_EXACT = frozenset(
    "core.sshcommand core.fsmonitor core.gitproxy core.hookspath core.pager core.editor "
    "core.askpass core.alternaterefscommand interactive.difffilter uploadpack.packobjectshook "
    "diff.external credential.helper include.path sequence.editor transfer.bundleuri".split()
)
_DANGEROUS_GIT_CONFIG_PREFIXES = (
    "url.",
    "http.",
    "protocol.",
    "includeif.",
    "alias.",
    "gpg.",
    "pager.",
    "sendemail.",
)
_DANGEROUS_REMOTE_SUFFIXES = (".url", ".pushurl", ".proxy", ".uploadpack", ".receivepack")


def _skip_global_flags(args: list[str], arg_flags: frozenset[str]) -> list[str]:
    """Skip leading flags (and their values when in ``arg_flags``) before the subcommand."""
    i = 0
    while i < len(args):
        tok = args[i]
        if tok == "--":
            return args[i + 1 :]
        if not tok.startswith("-") or tok == "-":
            return args[i:]
        if "=" in tok:
            i += 1
            continue
        if tok in arg_flags:
            i += 2
            continue
        if any(len(f) == 2 and tok.startswith(f) and len(tok) > 2 for f in arg_flags):
            i += 1
            continue
        i += 1
    return []


def _is_dangerous_git_config_key(key: str) -> bool:
    """True when git config ``key`` can redirect network traffic or run an external program."""
    k = key.strip().lower()
    if not k:
        return False
    return (
        k in _DANGEROUS_GIT_CONFIG_EXACT
        or k.startswith(_DANGEROUS_GIT_CONFIG_PREFIXES)
        or (k.startswith("remote.") and k.endswith(_DANGEROUS_REMOTE_SUFFIXES))
        or (k.startswith("credential.") and k.endswith(".helper"))
        or (k.startswith("merge.") and k.endswith(".driver"))
        or (k.startswith("filter.") and k.endswith((".clean", ".smudge", ".process")))
        or (k.startswith("branch.") and k.endswith((".remote", ".pushremote")))
        or (k.startswith(("difftool.", "mergetool.", "browser.", "man.")) and k.endswith(".cmd"))
        or (k.startswith("submodule.") and k.endswith(".url"))
        or (k.startswith("diff.") and k.endswith((".textconv", ".command")))
        or (k.startswith("bundle.") and k.endswith(".uri"))
    )


def _git_global_config_refusal(args: list[str]) -> str | None:
    """Inspect leading ``git -c key=val`` and ``--config-env=key=ENV`` overrides before subcommand."""
    i = 0
    while i < len(args):
        tok = args[i]
        if tok == "--" or not tok.startswith("-") or tok == "-":
            break
        if tok in ("-c", "--config-env"):
            val = args[i + 1] if i + 1 < len(args) else ""
            key = val.split("=", 1)[0]
            if _is_dangerous_git_config_key(key):
                return f"git {tok} {key}"
            i += 2
            continue
        if tok.startswith("-") and not tok.startswith("--") and len(tok) > 2:
            for idx, ch in enumerate(tok[1:]):
                if ch == "C":
                    break
                if ch == "c":
                    val = tok[idx + 2 :] or (args[i + 1] if i + 1 < len(args) else "")
                    key = val.split("=", 1)[0]
                    if _is_dangerous_git_config_key(key):
                        return f"git -c {key}"
                    i += 1 if tok[idx + 2 :] else 2
                    break
            else:
                i += 1
            continue
        if tok.startswith("--config-env="):
            key = tok.split("=", 1)[1].split("=", 1)[0]
            if _is_dangerous_git_config_key(key):
                return f"git --config-env={key}"
            i += 1
            continue
        if tok in _GIT_ARG_FLAGS and "=" not in tok:
            i += 2
            continue
        i += 1
    return None


def _has_cmd_subst(tok: str) -> bool:
    return "$(" in tok or "`" in tok


def _is_remote_operand(tok: str) -> bool:
    return bool(_URL_SCHEME_RE.search(tok) or _SCP_REMOTE_RE.match(tok) or _has_cmd_subst(tok))


def _git_positionals(args: list[str], value_flags: frozenset[str]) -> list[str]:
    pos: list[str] = []
    i = 0
    after_dd = False
    while i < len(args):
        tok = args[i]
        if not after_dd and tok == "--":
            after_dd = True
            i += 1
            continue
        if not after_dd and tok.startswith("-") and tok != "-":
            if "=" not in tok and tok in value_flags:
                i += 2
                continue
            i += 1
            continue
        pos.append(tok)
        i += 1
    return pos


def _git_short_exec_cluster(sub: str, tok: str, next_arg: str) -> tuple[str | None, int]:
    """Scan clustered short flags (``clone -qu``, ``clone -qc``, ``fetch -qu``) for ``u``/``c``."""
    stop = "obj" if sub == "clone" else ("josX" if sub == "fetch" else "")
    for idx, ch in enumerate(tok[1:]):
        if not ch.isalpha():
            return None, 1
        tail = tok[idx + 2 :]
        if ch == "u" and sub in ("clone", "fetch", "ls-remote"):
            return f"git {sub} -u", 1
        if ch == "c" and sub == "clone":
            cfg = tail or next_arg
            key = cfg.split("=", 1)[0]
            if _is_dangerous_git_config_key(key):
                return f"git clone -c {key}", 1
            return None, (1 if tail else 2)
        if ch in stop:
            return None, (1 if tail else 2)
    return None, 1


def _git_exec_flag_refusal(sub: str, sub_args: list[str]) -> str | None:
    """Refuse ``--upload-pack`` / ``-u`` / ``--receive-pack`` / ``--exec`` / ``clone -c``."""
    i = 0
    while i < len(sub_args):
        tok = sub_args[i]
        if tok == "--":
            break
        flag, eq, val = tok.partition("=")
        if flag in ("--upload-pack", "--receive-pack") or (
            sub in ("clone", "fetch", "ls-remote") and flag == "-u"
        ):
            return f"git {sub} {flag}"
        if sub == "archive" and flag == "--exec":
            return "git archive --exec"
        if sub == "clone":
            if flag == "--bundle-uri":
                return "git clone --bundle-uri"
            if flag in ("-c", "--config"):
                cfg = val if eq else (sub_args[i + 1] if i + 1 < len(sub_args) else "")
                key = cfg.split("=", 1)[0]
                if _is_dangerous_git_config_key(key):
                    return f"git clone {flag} {key}"
                if not eq:
                    i += 2
                    continue
        if tok.startswith("-") and not tok.startswith("--") and len(tok) > 2:
            nxt = sub_args[i + 1] if i + 1 < len(sub_args) else ""
            bad, step = _git_short_exec_cluster(sub, tok, nxt)
            if bad is not None:
                return bad
            i += step
            continue
        i += 1
    return None


def _check_git_config(sub_args: list[str]) -> str | None:
    """Refuse ``git config`` writes to remote/url/http/protocol/ssh keys; allow reads."""
    pos: list[str] = []
    is_read = False
    i = 0
    after_dd = False
    while i < len(sub_args):
        tok = sub_args[i]
        if not after_dd and tok == "--":
            after_dd = True
            i += 1
            continue
        if not after_dd and tok.startswith("-") and tok != "-":
            if tok in _GIT_CONFIG_READ_FLAGS:
                is_read = True
                i += 1
                continue
            if "=" not in tok and tok in _GIT_CONFIG_VALUE_FLAGS:
                i += 2
                continue
            i += 1
            continue
        pos.append(tok)
        i += 1
    if is_read or not pos or pos[0] in ("get", "list"):
        return None
    if pos[0] == "set":
        pos = pos[1:]
    if len(pos) >= 2 and _is_dangerous_git_config_key(pos[0]):
        return f"git config {pos[0]}"
    return None


def _check_git_remote_subcmd(sub: str, sub_args: list[str]) -> str | None:
    """Inspect ``clone``/``fetch``/``pull``/``ls-remote``/``submodule``/``archive`` operands."""
    if bad_flag := _git_exec_flag_refusal(sub, sub_args):
        return bad_flag
    if sub == "clone":
        pos = _git_positionals(sub_args, _GIT_CLONE_VALUE_FLAGS)
        return next((f"git clone {t}" for t in pos if _is_remote_operand(t)), None)
    if sub in ("fetch", "pull", "ls-remote"):
        has_multiple = sub == "fetch" and "--multiple" in sub_args
        pos = _git_positionals(sub_args, _GIT_FETCH_VALUE_FLAGS)
        for idx, tok in enumerate(pos):
            if (
                _URL_SCHEME_RE.search(tok)
                or _has_cmd_subst(tok)
                or ((idx == 0 or has_multiple) and _SCP_REMOTE_RE.match(tok))
            ):
                return f"git {sub} {tok}"
        return None
    if sub == "submodule":
        pos = _git_positionals(sub_args, frozenset({"-b", "--branch", "--name", "--reference"}))
        if pos and pos[0] in ("add", "set-url"):
            return next(
                (f"git submodule {pos[0]} {t}" for t in pos[1:] if _is_remote_operand(t)), None
            )
        return None
    if sub == "archive" and any(t == "--remote" or t.startswith("--remote=") for t in sub_args):
        return "git archive --remote"
    return None


def _check_git_remote(sub_args: list[str]) -> str | None:
    """Refuse ``git remote add|set-url`` and URL/SCP targets on any ``git remote`` action."""
    pos = _git_positionals(sub_args, frozenset())
    action = pos[0] if pos else ""
    if action in ("add", "set-url"):
        return f"git remote {action}"
    return next(
        (f"git remote {action} {t}".strip() for t in pos[1:] if _is_remote_operand(t)),
        None,
    )


def _check_git(args: list[str]) -> str | None:
    """Return the offending git construct if ``git`` touches a remote/URL/config route, else None."""
    if bad_cfg := _git_global_config_refusal(args):
        return bad_cfg
    rest = _skip_global_flags(args, _GIT_ARG_FLAGS)
    if not rest:
        return None
    sub, sub_args = rest[0], rest[1:]
    if _has_cmd_subst(sub):
        return f"git {sub}"
    if sub in (
        "push",
        "send-pack",
        "fetch-pack",
        "http-fetch",
        "http-push",
        "send-email",
        "daemon",
        "instaweb",
        "svn",
    ) or sub.startswith("remote-"):
        return f"git {sub}"
    if sub == "remote":
        return _check_git_remote(sub_args)
    if sub == "config":
        return _check_git_config(sub_args)
    return _check_git_remote_subcmd(sub, sub_args)
