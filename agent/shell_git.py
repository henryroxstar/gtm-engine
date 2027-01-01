"""``git`` under a workspace confinement (PRD-075 A1-R21, the 2026-11-05 audit).

There was no git table: ``git rm``/``mv``/``restore`` were refused only because their path operands hit
the ledger guard, and ``git clean -fdx``, ``reset --hard``, ``stash -u`` or ``pull`` named no ledger and
ran. A hosted run needs git to READ history (skills run ``git log``), so the subcommand is an
allowlist, not a list of the writers someone thought of: ``cherry-pick``, ``branch -D``, ``add`` and
``update-ref`` write too.

Git's global options are modelled because several name a program or a repository the run could have
written: ``-c`` / ``--config-env`` (``core.pager``, ``alias.x=!cmd``), ``--exec-path``, ``--git-dir``
and ``--work-tree``. ``-C DIR`` is a ``cd``. A repository inside a tenant tree is one the run wrote,
and git reads its ``.git/config`` (``core.fsmonitor``, a pager, filter drivers), so a cwd there is
refused too. (``--output FILE`` needs no rule here: the generic option model checks it as a write.)

Only the confined path calls this module; ``confine=None`` (the VPS, the cockpit) never reaches it.
"""

from __future__ import annotations

from pathlib import Path

from gtm_core.confine import within_any_root

from .path_confinement import WRITABLE_SCRIPT_EXEC, Confinement, check_read, resolve
from .script_exec import tenant_trees

#: The subcommands a hosted run may use: they read the repository and print. Hand-pinned in
#: tests/agent/test_permissions_hosted_script_exec.py.
GIT_HOSTED_READ = frozenset(
    "status log diff show blame ls-files rev-parse rev-list describe shortlog ls-tree cat-file "
    "show-ref merge-base name-rev diff-tree version".split()
)
#: Global options that take no value, and print-and-exit options.
_GLOBAL_FLAGS = frozenset(
    "--no-pager -p --paginate -P --bare --no-replace-objects --literal-pathspecs --glob-pathspecs "
    "--noglob-pathspecs --icase-pathspecs --no-optional-locks --no-advice --version -v --help -h "
    "--html-path --man-path --info-path".split()
)


def git_refusal(args: list[str], c: Confinement, cwd: Path) -> tuple[tuple[str, str] | None, Path]:
    """``(refusal | None, cwd git runs in)`` for the words after ``git`` in a hosted run."""
    if within_any_root(cwd, tenant_trees(c)):
        return (WRITABLE_SCRIPT_EXEC, f"git in {cwd.name}"), cwd  # its .git/config is the run's own
    i = 0
    while i < len(args) and args[i].startswith("-"):
        tok = args[i]
        if tok in _GLOBAL_FLAGS:
            i += 1
        elif tok == "-C" or (tok.startswith("-C") and len(tok) > 2):
            target = tok[2:] or (args[i + 1] if i + 1 < len(args) else "")
            i += 1 if len(tok) > 2 else 2
            if bad := check_read(target, c, cwd):
                return bad, cwd
            new = resolve(target, cwd)
            if new is None or within_any_root(new, tenant_trees(c)):
                return (WRITABLE_SCRIPT_EXEC, f"git -C {target}"[:80]), cwd
            cwd = new
        else:  # -c, --config-env, --exec-path, --git-dir, --work-tree, --namespace, anything unknown
            return (WRITABLE_SCRIPT_EXEC, f"git {tok}"[:80]), cwd
    if i >= len(args):
        return None, cwd  # `git`, `git --version`
    sub = args[i]
    if sub not in GIT_HOSTED_READ:
        return (WRITABLE_SCRIPT_EXEC, f"git {sub}: not a read-only subcommand"[:80]), cwd
    return None, cwd
