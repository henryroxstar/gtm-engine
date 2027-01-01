"""GitHub CLI (``gh``) closed read-only allowlist and foreign-host checks (PRD-112 R5/R7b).

Split out of ``agent/shell_egress.py`` to keep both modules concise and readable (§R10).
Pure text-only leaf module: never touches the filesystem or spawns subprocesses.
"""

from __future__ import annotations

from urllib.parse import urlsplit

from .shell_egress_git import _SCP_REMOTE_RE, _URL_SCHEME_RE, _skip_global_flags

__all__ = [
    "GH_HIGH_BLAST_DENY_PREFIXES",
    "GH_READ_VERBS",
    "_check_gh",
]

#: Closed allowlist of read-only ``gh`` subcommands and verbs (PRD-112 R5).
#: ``None`` means the subcommand itself is handled specially (``search``, ``help``, or GET-only ``api``
#: without ``--hostname``). Any subcommand or verb outside this mapping is refused by default.
GH_READ_VERBS: dict[str, frozenset[str] | None] = {
    "search": None,
    "api": None,
    "pr": frozenset({"list", "view", "diff", "checks", "status"}),
    "issue": frozenset({"list", "view", "status"}),
    "run": frozenset({"list", "view", "watch"}),
    "repo": frozenset({"list", "view"}),
    "release": frozenset({"list", "view"}),
    "workflow": frozenset({"list", "view"}),
    "label": frozenset({"list"}),
    "gist": frozenset({"list", "view"}),
    "auth": frozenset({"status"}),
    "help": None,
}
#: High-blast ``gh`` prefixes denied declaratively in both ``DANGEROUS_TOOL_DENY_RULES`` and
#: ``.claude/settings.json`` so interactive owner sessions cannot run them by accident (PRD-112 R7b).
GH_HIGH_BLAST_DENY_PREFIXES: tuple[str, ...] = tuple(
    p.strip()
    for p in (
        "gh repo edit,gh repo delete,gh repo rename,gh repo archive,gh gist create,gh secret set,"
        "gh variable set,gh ssh-key add,gh gpg-key add,gh auth token,gh auth login,"
        "gh extension install,gh alias set"
    ).split(",")
)
_GH_REPO_FLAGS = frozenset({"-R", "--repo"})
_GH_ALLOWED_HOSTS = frozenset({"github.com", "www.github.com"})


def _gh_api_is_mutation(args: list[str]) -> bool:  # noqa: C901, PLR0912
    i = 0
    while i < len(args):
        tok = args[i]
        if tok == "--":
            i += 1
            continue
        if tok in ("-f", "-F", "--field", "--raw-field", "--input"):
            return True
        if tok.startswith(("--field=", "--raw-field=", "--input=")):
            return True
        if tok.lower().startswith(("http://", "https://")) or "$(" in tok or "`" in tok:
            return True  # full URL or command substitution can hide host/method (PRD-112 R5)
        if tok == "--method":
            method = args[i + 1] if i + 1 < len(args) else ""
            if method.upper() != "GET":
                return True
            i += 2
            continue
        if tok.startswith("--method="):
            if tok.split("=", 1)[1].upper() != "GET":
                return True
            i += 1
            continue
        if tok.startswith("-") and not tok.startswith("--") and len(tok) > 1:
            consumed_next = False
            for idx, ch in enumerate(tok[1:]):
                if ch in ("f", "F"):
                    return True
                if ch == "X":
                    rest_val = tok[idx + 2 :]
                    method = rest_val if rest_val else (args[i + 1] if i + 1 < len(args) else "")
                    if method.upper() != "GET":
                        return True
                    if not rest_val:
                        consumed_next = True
                    break
                if ch in ("H", "t", "q", "p"):
                    if idx + 2 == len(tok):
                        consumed_next = True
                    break
            i += 2 if consumed_next else 1
            continue
        i += 1
    return False


def _gh_auth_status_bad_flag(args: list[str]) -> str | None:
    """Refuse ``--show-token``/``-t``, ``-h`` (``--hostname`` on ``gh auth status``), and ``$(...)``."""
    for tok in args:
        if "$(" in tok or "`" in tok:
            return "gh auth status --show-token"
        if tok == "--show-token" or tok.startswith("--show-token="):
            return "gh auth status --show-token"
        if tok.startswith("-") and not tok.startswith("--"):
            if "t" in tok[1:]:
                return "gh auth status --show-token"
            if "h" in tok[1:]:
                return "gh auth status -h"
    return None


def _gh_is_foreign_repo_spec(val: str) -> bool:
    """True when ``val`` targets a non-GitHub host (``HOST/O/R``, ``git@HOST:O/R``, or URL)."""
    v = val.strip()
    if not v:
        return False
    if "$(" in v or "`" in v:
        return True
    if _URL_SCHEME_RE.search(v):
        host = (urlsplit(v).hostname or "").lower()
        return host not in _GH_ALLOWED_HOSTS
    if _SCP_REMOTE_RE.match(v):
        host_part = v.split(":", 1)[0].rsplit("@", 1)[-1].strip("[]").lower()
        return host_part not in _GH_ALLOWED_HOSTS
    parts = v.split("/")
    return len(parts) >= 3 and parts[0].lower() not in _GH_ALLOWED_HOSTS


def _gh_foreign_repo_host(args: list[str]) -> str | None:
    """Refuse ``gh -R HOST/OWNER/REPO`` or ``git@HOST:OWNER/REPO`` (including bundled ``-cR``)."""
    i = 0
    while i < len(args):
        tok = args[i]
        val = ""
        if tok in _GH_REPO_FLAGS:
            val = args[i + 1] if i + 1 < len(args) else ""
            i += 2
        elif tok.startswith("--repo="):
            val = tok.split("=", 1)[1]
            i += 1
        elif tok.startswith("-") and not tok.startswith("--") and "R" in tok[1:]:
            r_idx = tok.index("R", 1)
            rest_val = tok[r_idx + 1 :]
            if rest_val:
                val = rest_val
                i += 1
            else:
                val = args[i + 1] if i + 1 < len(args) else ""
                i += 2
        else:
            i += 1
            continue
        if _gh_is_foreign_repo_spec(val):
            return f"gh -R {val}"
    return None


def _gh_foreign_url_or_repo(sub: str, args: list[str]) -> str | None:
    """Refuse foreign URLs and foreign ``HOST/OWNER/REPO`` or ``git@HOST:O/R`` on ``gh repo``."""
    for tok in args:
        low = tok.lower()
        if low.startswith(("http://", "https://")) or _URL_SCHEME_RE.search(tok):
            host = (urlsplit(tok).hostname or "").lower()
            if host not in _GH_ALLOWED_HOSTS:
                return f"gh {tok}"
        elif sub == "repo" and not tok.startswith("-") and _gh_is_foreign_repo_spec(tok):
            return f"gh repo {tok}"
    return None


def _check_gh(args: list[str]) -> str | None:  # noqa: PLR0911 — closed allowlist dispatch
    """Refuse any ``gh`` invocation outside :data:`GH_READ_VERBS` or naming a foreign host (R5)."""
    for tok in args:
        if tok == "--hostname" or tok.startswith("--hostname="):
            return "gh --hostname"
    if foreign := _gh_foreign_repo_host(args):
        return foreign
    if any(tok in ("--version", "-v") for tok in args) and not any(
        not t.startswith("-") for t in args
    ):
        return None
    rest = _skip_global_flags(args, _GH_REPO_FLAGS)
    if not rest:
        return None if any(tok in ("--help", "-h") for tok in args) else "gh"
    sub = rest[0]
    if sub not in GH_READ_VERBS:
        return f"gh {sub}"
    if sub == "api":
        # Check ALL args (including flags placed before `api`, e.g. `gh --method=DELETE api ...`).
        api_args = [
            t for idx, t in enumerate(args) if not (t == "api" and idx == len(args) - len(rest))
        ]
        return "gh api" if _gh_api_is_mutation(api_args) else None
    if foreign_url := _gh_foreign_url_or_repo(sub, rest[1:]):
        return foreign_url
    verbs = GH_READ_VERBS[sub]
    if verbs is None:
        return None  # `search`, `help`
    verb_rest = _skip_global_flags(rest[1:], _GH_REPO_FLAGS)
    if not verb_rest:
        return None if any(tok in ("--help", "-h") for tok in rest[1:]) else f"gh {sub}"
    verb = verb_rest[0]
    if verb in verbs:
        if sub == "auth" and verb == "status":
            return _gh_auth_status_bad_flag(verb_rest[1:])
        return None
    return f"gh {sub} {verb}"
