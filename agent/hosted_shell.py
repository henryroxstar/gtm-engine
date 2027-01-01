"""What a hosted run's shell may not do, beyond the path layer (PRD-086 HS-R2, HS-R3).

``agent.path_confinement.refusal`` asks :func:`hosted_refusal` before ``shell_paths.bash_refusal``, and
only for a confinement bound to a workspace (``confine.workspace_id``): the operator's confined
``spec_regen`` run (no workspace id) and every unconfined run are unchanged. Each rule closes a class
the 2026-11-16 trace measured (PRD §1.4) as a row in a table, not a new model of the shell:

* **an environment write** in any form (``NAME=``, ``+=``, ``export``/``declare``/``typeset``/``readonly``/
  ``local``, ``unset``, ``printf -v``, ``read``, ``mapfile``, ``for``/``select``, ``getopts``, ``env``, after
  ``builtin``/``command``), decided by one closed table (:data:`TENANCY_NAMES`, :data:`LOADER_NAMES`,
  :data:`HARDENING_NAMES`). A form whose name the text does not give is refused (fail closed);
* **a credential read**: expanding a variable :func:`gtm_core.secret_names.is_secret_name` accepts, any
  indirect expansion ``${!…}``, the builtins that print values, ``ps``, and a program reading its own
  environment by name (awk ``ENVIRON``, jq ``env``/``$ENV``);
* **a program hosted runs do not use**: the shell network clients, ``install``, ``enable -f``/``-d``;
* **an option that opens a file** (:data:`READ_OPTIONS`), checked against the run's read roots;
* **an option that runs a program** (``agent.shell_runners``; refused on every path, reported here);
* **an archive extraction or a link** (``agent.hosted_links``), whose target the text cannot show.

What it cannot do, stated: a compiled program calling ``setenv()`` or reading its own environment is
not readable from command text; the model key is replaced in the CLI's environment by ``ModelKeyRelay``
(``PRD-078`` ``TI-R13``, ``PRD-100`` ``HC-R1.3``).
Pure; imports nothing from ``agent.permissions`` (the ``shell_runners`` discipline).
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass

from . import hosted_links, hosted_text
from .path_confinement import WRITABLE_SCRIPT_EXEC, Confinement, check_read, check_write
from .shell_env_reads import (
    DANGEROUS_EXEC_ENV as _DANGEROUS_EXEC_ENV,
)
from .shell_env_reads import (
    awk_reads_environ,
    compgen_dumps_env,
    declarer_dumps_env,
    jq_reads_env,
    secret_env_expansion,
)
from .shell_env_reads import (
    is_secret_name as is_secret_name,
)
from .shell_normalise import expanded_heredoc_bodies, normalise
from .shell_programs import NETWORK_CLIENTS, WRAPPER_PROGRAMS, runner_target, skip_wrapper_operands
from .shell_runners import _option_runs_text
from .shell_split import split_segments
from .shell_substitutions import extract_substitutions, normalise_for_paths

OPTION_RUNS = "option_runs_program"
OPTION_READS = "option_reads_outside_run"
CREDENTIAL_READ = "credential_read_refused"
HOSTED_PROGRAM = "program_not_for_hosted_runs"
TENANCY = "tenancy_binding_refused"
ENV_WRITE_UNREADABLE = "env_write_unresolvable"

#: The closed set of ``<WHY>`` texts the shell message carries (PRD §6).
WHY_RUNS = "an option that runs a program"
WHY_READS = "an option that reads a file outside this run"
WHY_PROGRAM = "a program hosted runs do not use"
WHY_LOADER = "a variable a later program loads code or settings from"
WHY_SET = "a shell builtin that alters positional parameters or trace state"

#: PRD-082 DD-R1 items 1-5 (absorbed, 086-D1): what binds a run to its workspace, plus ``ACTIVE_PROFILE``
#: (the default profile ``gtm_core.paths`` writes under). After the 2026-11-17 audit (RT-F2) a hosted shell
#: writes none of them, nor any name with an :data:`ENGINE_PREFIXES` prefix, in any form, its own value
#: included: the engine reads them to locate its state and to set its posture, and a rebind inside the
#: run's own tree still pointed the ledger CLI at a path the path layer never saw.
TENANCY_NAMES = frozenset(
    {
        "GTM_CONTENT_ROOT",
        "GTM_PROFILES_ROOT",
        "GTM_WORKSPACE_ID",
        "GTM_WORKSPACES_ROOT",
        "WORKSPACE_ID",
        "ACTIVE_PROFILE",
    }
)
ENGINE_PREFIXES = ("GTM_", "HERMES_")

#: Names a program in the backend image reads as a place to load code or configuration from, a program
#: to run, or a route for its network traffic: no write at all (``unset`` is allowed). Membership rule:
#: a name joins only when such a program can be shown (``PAGER``, honoured by git only on a terminal,
#: stays out). Each entry: ``name  # YYYY-MM-DD why`` (§R10's line format), plus today's
#: ``script_exec._DANGEROUS_EXEC_ENV`` (fence 4: those keep ``WRITABLE_SCRIPT_EXEC``).
_LOADER_TABLE = """
PYTHONUSERBASE        # 2026-11-17 PRD-086 M5: a .pth under the user base runs at Python start-up
PYTHONPLATLIBDIR      # 2026-11-17 PRD-086: where Python looks for its platform library
HOME                  # 2026-11-17 PRD-086 M5: the user site under HOME runs .pth files; git reads ~/.gitconfig
PATH                  # 2026-11-17 PRD-086 M4: chooses which program a bare name runs
XDG_CONFIG_HOME       # 2026-11-17 PRD-086 M5: git reads its config here, and a config runs commands
XDG_CONFIG_DIRS       # 2026-11-17 PRD-086: the same, system-wide
XDG_DATA_HOME         # 2026-11-17 PRD-086: programs load data and plugins from here
LD_AUDIT              # 2026-11-17 PRD-086 M2: the dynamic loader runs an audit library
GCONV_PATH            # 2026-11-17 PRD-086 M2: iconv loads converter modules from here
LOCPATH               # 2026-11-17 PRD-086: the C library loads locale data from here
LESSOPEN              # 2026-11-17 PRD-086 M2: less runs this input preprocessor
LESSCLOSE             # 2026-11-17 PRD-086: less runs this post-processor
SSL_CERT_FILE         # 2026-11-17 PRD-086: the trust store a TLS client reads
SSL_CERT_DIR          # 2026-11-17 PRD-086: the same, as a directory
REQUESTS_CA_BUNDLE    # 2026-11-17 PRD-086: the trust store python-requests reads
CURL_CA_BUNDLE        # 2026-11-17 PRD-086: the trust store curl and requests read
NODE_EXTRA_CA_CERTS   # 2026-11-17 PRD-086: extra trust for node
OPENSSL_CONF          # 2026-11-17 PRD-086 audit I9: an OpenSSL 3 config can load a provider or engine library
OPENSSL_MODULES       # 2026-11-17 PRD-086 audit I9: where OpenSSL 3 loads provider libraries from
OPENSSL_ENGINES       # 2026-11-17 PRD-086 audit I9: where OpenSSL loads engine libraries from
PYTHONPYCACHEPREFIX   # 2026-11-17 PRD-086 audit I9: Python reads compiled modules from this tree
PYTHONINSPECT         # 2026-11-17 PRD-086 audit I9: Python reads stdin as code after the module ends
XDG_CACHE_HOME        # 2026-11-17 PRD-086 audit I9: uv's cache, and the code in it, when UV_CACHE_DIR is unset
PS0                   # 2026-11-17 PRD-086 audit I4: bash prompt-expands it, which runs substitutions
PS1                   # 2026-11-17 PRD-086 audit I4: the same
PS2                   # 2026-11-17 PRD-086 audit I4: the same
PS4                   # 2026-11-17 PRD-086 audit I4: bash expands it on every `set -x` trace line
PROMPT_COMMAND        # 2026-11-17 PRD-086 audit I4: bash runs it as a command
CDPATH                # 2026-11-17 PRD-086 audit: cd looks a relative directory up here, so later paths land elsewhere
TAR_OPTIONS           # 2026-11-17 PRD-086 audit: GNU tar reads its options, --to-command included, from it
PERLLIB               # 2026-11-17 PRD-086 audit: perl loads modules from here, as from PERL5LIB
PERL5DB               # 2026-11-17 PRD-086 audit: perl runs this code as its debugger
SSLKEYLOGFILE         # 2026-11-17 PRD-086 audit: Python's TLS appends session keys to the file it names
"""
#: The proxy family, in any letter case: a route for the program's traffic.
PROXY_NAMES = frozenset({"http_proxy", "https_proxy", "all_proxy", "no_proxy", "ftp_proxy"})
LOADER_NAMES = frozenset(
    {line.split("#", 1)[0].strip() for line in _LOADER_TABLE.splitlines() if line.strip()}
) | frozenset(_DANGEROUS_EXEC_ENV)
#: Hardening defaults the platform sets for tenant runs (``agent.session._tenant_env``): no write, no unset.
HARDENING_NAMES = frozenset({"PYTHONNOUSERSITE", "PYTHONSAFEPATH"})

#: The shell network clients (shared with the operator floor, PRD-112 R3) and the programs hosted
#: runs have no documented use for (HS-R2 item 4).
HOSTED_ONLY_REFUSED = NETWORK_CLIENTS | frozenset(
    "install doppler prlimit setarch linux32 linux64 taskset flock".split()
)
#: Program -> its options that take a FILE it reads: (short letters, long names with their shortest
#: accepted GNU abbreviation length). The next one is a row here (HS-R2 item 2).
READ_OPTIONS: dict[str, tuple[str, tuple[tuple[str, int], ...]]] = {
    "date": ("fr", (("--file", 3), ("--reference", 4))),
}

_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_ASSIGN = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)(\+?)=(.*)$", re.DOTALL)
_PUNCT = "<>|&;()"
_DECLARERS = frozenset({"export", "declare", "typeset", "readonly", "local"})
_UNSET, _SOME = "<unset>", "<some value>"
#: HS-R2 item 1's programs; the floor (``shell_runners``) refuses the rest of that class on every path.
_RUNS_PROGRAMS = frozenset({"tar", "split", "sort", "sdiff", "diff3"})


@dataclass(frozen=True)
class HostedRefusal:
    """Why a hosted shell command is refused: ``reason`` for the ledger; ``construct`` (what was refused),
    ``kind`` (``shell``, ``credential`` or ``tenancy``) and ``why``/``form``/``var`` for the brain's copy."""

    reason: str
    construct: str
    kind: str
    why: str | None = None
    form: str | None = None
    var: str | None = None


def _shell(reason: str, construct: str, why: str) -> HostedRefusal:
    return HostedRefusal(reason, construct[:80], "shell", why=why)


def _credential(construct: str) -> HostedRefusal:
    return HostedRefusal(CREDENTIAL_READ, construct[:80], "credential")


def is_tenancy_name(name: str) -> bool:
    """A name the engine reads to locate state or set its posture (RT-F2): no write of any kind."""
    return name in TENANCY_NAMES or name.startswith(ENGINE_PREFIXES)


def write_refusal(name: str, value: str, form: str, c: Confinement) -> HostedRefusal | None:
    """THE decision on one environment write (HS-R3 item 2). ``value`` is the text written, or
    ``<unset>``, or ``<some value>`` when the form does not show it (``read``, ``for``, ``printf -v``)."""
    if not _NAME.fullmatch(name):
        return _shell(ENV_WRITE_UNREADABLE, f"{form} {name}", WHY_LOADER)  # a name the text hides
    if is_tenancy_name(name):
        return HostedRefusal(TENANCY, f"{form} on {name}", "tenancy", form=form, var=name)
    if name in HARDENING_NAMES:
        return _shell(WRITABLE_SCRIPT_EXEC, f"{form} {name}", WHY_LOADER)
    if value != _UNSET and (name in LOADER_NAMES or name.lower() in PROXY_NAMES):
        return _shell(WRITABLE_SCRIPT_EXEC, f"{form} {name}", WHY_LOADER)
    return None


def loader_name_refusal(name: str, word: str, c: Confinement) -> tuple[str, str] | None:
    """``shell_paths._assignment``'s name decision: the table above for a workspace run, today's
    ``_DANGEROUS_EXEC_ENV`` + ``HARDENING_NAMES`` for a confinement with no workspace."""
    if not c.workspace_id:
        return (
            (WRITABLE_SCRIPT_EXEC, word[:80])
            if (name in _DANGEROUS_EXEC_ENV or name in HARDENING_NAMES)
            else None
        )
    value = word.split("=", 1)[1] if "=" in word else _SOME
    found = write_refusal(name.rstrip("+"), value, f"{name}=", c)
    return (found.reason, found.construct) if found else None


def _tokens(segment: str) -> list[str] | None:
    lex = shlex.shlex(segment, posix=True, punctuation_chars=_PUNCT)
    lex.whitespace_split = True
    lex.commenters = ""
    try:
        tokens = list(lex)
    except ValueError:
        return None  # unbalanced quotes: bash_refusal refuses the command
    words, it = [], iter(tokens)
    for tok in it:
        if tok and all(ch in _PUNCT for ch in tok):
            if tok.startswith((">", "<")):
                next(it, None)  # a redirect target (or a here-string): data, not a word
            continue
        words.append(tok)
    return words


def _assignments(words: list[str], c: Confinement, form: str = "NAME=value"):
    """Strip leading ``NAME=value`` / ``NAME+=value`` words, deciding each; ``(rest, refusal)``."""
    while words and (m := _ASSIGN.match(words[0])):
        value = _SOME if m.group(2) else m.group(3)
        if found := write_refusal(m.group(1), value, form, c):
            return [], found
        words = words[1:]
    return words, None


def _unwrap_env(words: list[str], c: Confinement) -> tuple[list[str], HostedRefusal | None]:
    """Strip GNU ``env`` options and ``NAME=value`` pairs in any interleaved order."""
    while words:
        tok = words[0]
        if tok == "--":
            return words[1:], None
        if tok in ("-", "-i") or tok.startswith(("--ignore", "--sp", "--s=", "-S")):
            return [], _shell(WRITABLE_SCRIPT_EXEC, f"env {tok}", WHY_LOADER)
        if tok.startswith("-"):
            words.pop(0)
            name: str | None = None
            if not tok.startswith("--"):
                pre, sep, post = tok[1:].partition("u")
                if "i" in pre or "S" in pre:
                    return [], _shell(WRITABLE_SCRIPT_EXEC, f"env {tok}", WHY_LOADER)
                if sep:
                    name = post or (words.pop(0) if words else "")
                elif tok[-1:] in ("C", "P") and words:
                    words.pop(0)
            elif tok.startswith("--u"):
                name = tok.split("=", 1)[1] if "=" in tok else (words.pop(0) if words else "")
            elif tok in ("--chdir", "--alt-path") and words:
                words.pop(0)
            if name is not None and (found := write_refusal(name, _UNSET, "env -u", c)):
                return [], found
        elif _ASSIGN.match(tok):
            words, bad = _assignments(words, c, "env NAME=value")
            if bad:
                return [], bad
        else:
            break
    return words, None


def _unwrap(words: list[str], c: Confinement):
    """Leading assignments, then wrappers (``builtin``, ``command``, ``env``, ``timeout``…) and their
    options; ``(the program's words, refusal)``. ``env -u NAME`` is an unset; ``env NAME=v`` a write."""
    while True:
        words, bad = _assignments(words, c)
        if bad or not words:
            return words, bad
        base = words[0].rsplit("/", 1)[-1]
        if base == "env":
            words, bad = _unwrap_env(words[1:], c)
            if bad:
                return [], bad
            continue
        if (target := runner_target(words, 0)) is not None:
            tail = words[target:]
            words = (
                ["python", *tail]
                if tail[0] in ("-m", "--module") or tail[0].startswith("--module=")
                else tail
            )
            continue
        if base in WRAPPER_PROGRAMS:
            nxt = skip_wrapper_operands(words, 1, base)
            if nxt >= len(words) or (base == "doppler" and nxt <= 1):
                return words, None
            words = words[nxt:]
            continue
        return words, None


def _declarer(base: str, args: list[str], c: Confinement) -> HostedRefusal | None:
    flags = "".join(a[1:] for a in args if a[:1] in "-+" and a not in ("-", "+"))
    operands = [a for a in args if a[:1] not in "-+"]
    for op in operands:
        name, eq, value = op.partition("=")
        name = name.rstrip("+")
        if "n" in flags and eq:  # a nameref writes the variable it names
            if found := write_refusal(value, _SOME, f"{base} -n", c):
                return found
        if found := write_refusal(name, value if eq else _SOME, base, c):
            return found
    if base in ("declare", "typeset", "local") and (attr := set(flags) & {"n", "i"}):
        # audit I2, I5: a nameref is an indirection whose target the text does show, and an integer
        # variable evaluates what it is given as arithmetic (a name is read as a variable)
        return _credential(f"{base} -{''.join(sorted(attr))}")
    # audit I3: bash lists the variables (with their values) whenever no name follows the options,
    # whatever the options are (`export --`, `export -n`); shared declarer_dumps_env handles -p and
    # no-operand dumps, while hosted also refuses declare/typeset -x on any operand.
    if (dumped := declarer_dumps_env(base, args)) is not None:
        return _credential(dumped)
    if not operands or "p" in flags or (base in ("declare", "typeset") and "x" in flags):
        return _credential(f"{base} {' '.join(args)}".strip())
    return None


def _option_value_names(args: list[str], short: str, long_opts: tuple[str, ...] = ()):
    """The values of the given options in every spelling (separate, ``=``, glued, clustered)."""
    it = iter(args)
    for tok in it:
        if tok.startswith("--"):
            name, eq, value = tok.partition("=")
            if name in long_opts:
                yield value if eq else next(it, "")
        elif tok.startswith("-") and len(tok) > 1:
            for i, ch in enumerate(tok[1:], start=1):
                if ch in short:
                    yield tok[i + 1 :] or next(it, "")
                    break


def _env_writer(base: str, args: list[str], c: Confinement) -> HostedRefusal | None:
    """``unset``, ``printf -v``, ``read``, ``mapfile``/``readarray``, ``for``/``select``, ``getopts``."""
    names: list[tuple[str, str]] = []
    if base == "unset":
        names = [(a, _UNSET) for a in args if not a.startswith("-")]
    elif base == "printf":
        names = [(n, _SOME) for n in _option_value_names(args, "v")]
    elif base == "read":
        names = [(n, _SOME) for n in _option_value_names(args, "a")]
        names += [(n, _SOME) for n in (list(_drop_valued(args, set("adinNptu"))) or ["REPLY"])]
    elif base in ("mapfile", "readarray"):
        rest = list(_drop_valued(args, set("dnOsuCc")))
        names = [(n, _SOME) for n in (rest[-1:] or ["MAPFILE"])]
    elif base in ("for", "select") and args and not args[0].startswith("(("):
        names = [(args[0], _SOME)]
    elif base == "getopts" and len(args) >= 2:
        names = [(args[1], _SOME)]
    for name, value in names:
        if found := write_refusal(name, value, base if base != "printf" else "printf -v", c):
            return found
    return None


def _drop_valued(args: list[str], valued: set[str]):
    it = iter(args)
    for a in it:
        if a.startswith("-") and len(a) > 1:
            if len(a) == 2 and a[1] in valued:
                next(it, None)
            continue
        yield a


def _reads_by_option(base: str, args: list[str], c: Confinement) -> HostedRefusal | None:
    short, longs = READ_OPTIONS[base]
    names = tuple(name[:n] for name, at_least in longs for n in range(at_least, len(name) + 1))
    for value in _option_value_names(args, short, names):
        if check_read(value, c, c.cwd):
            return _shell(OPTION_READS, f"{base} reading {value}", WHY_READS)
    return None


def _program(words: list[str], c: Confinement) -> HostedRefusal | None:  # noqa: PLR0911, C901
    """The rules that look at one command's program and arguments."""
    base, args = words[0].rsplit("/", 1)[-1], words[1:]
    if base in _DECLARERS:
        return _declarer(base, args, c)
    if found := _env_writer(base, args, c):
        return found
    if base == "set":
        return (
            _credential("set")
            if not args
            else _shell(HOSTED_PROGRAM, f"set {' '.join(args)}"[:80], WHY_SET)
        )
    if (found_comp := compgen_dumps_env(base, args)) is not None:
        return _credential(found_comp)
    if base in ("ps", "pgrep"):  # audit M9: pgrep -a prints command lines as ps does
        return _credential(base)
    if arith := hosted_text.arithmetic_word(base, args):  # audit I5
        return _credential(arith)
    if (found_awk := awk_reads_environ(base, args)) is not None:
        return _credential(found_awk)
    if (found_jq := jq_reads_env(base, args)) is not None:
        return _credential(found_jq)
    if base in HOSTED_ONLY_REFUSED:
        return _shell(HOSTED_PROGRAM, base, WHY_PROGRAM)
    if base == "enable" and any(a.startswith("-") and set(a[1:]) & {"f", "d"} for a in args):
        return _shell(HOSTED_PROGRAM, "enable -f", WHY_PROGRAM)
    if base in READ_OPTIONS and (found := _reads_by_option(base, args, c)):
        return found
    if base in _RUNS_PROGRAMS and _option_runs_text(base, args):
        return _shell(
            OPTION_RUNS, f"{base} {' '.join(a for a in args if a.startswith('-'))}", WHY_RUNS
        )
    if made := hosted_links.refusal(base, args):  # HS-R2 item 5 (audit RT-F1)
        return _shell(hosted_links.ARCHIVE_OR_LINK, made, hosted_links.WHY_LINKS)
    if found := _root_option(base, args, c):  # HS-R3 item 2 (audit RT-F2)
        return found
    if base in ("find", "gfind"):
        for i, a in enumerate(args):
            if a in ("-exec", "-execdir", "-ok", "-okdir") and i + 1 < len(args):
                inner = [w for w in args[i + 1 :] if w not in (";", "\\;", "+")]
                return _segment(inner, c)
    return None


#: A Python module's option that names the tree it writes under (argparse accepts any unique prefix,
#: so every prefix down to the length given counts): ``--repo-root`` is refused (the engine's roots
#: come from the session, never the command), the others must be a place the run may write.
_REFUSED_ROOTS = (("--repo-root", 3), ("--profiles-root", 5))
_WRITE_ROOTS = (("--content-root", 5), ("--workspace", 5))


def _root_option(base: str, args: list[str], c: Confinement) -> HostedRefusal | None:
    py_args = hosted_links.unwrap_python(base, args)
    if py_args is None:
        return None
    if bad_prof := hosted_links.profile_scope_refusal(py_args, c.profile_name):
        return HostedRefusal(TENANCY, bad_prof[:80], "tenancy", form="--profile", var="profile")
    it = iter(py_args)
    for tok in it:
        name, eq, value = tok.partition("=")
        if not name.startswith("--"):
            continue
        if name not in ("--profile", "--product") and any(
            len(name) >= n and full.startswith(name) for full, n in _REFUSED_ROOTS
        ):
            return HostedRefusal(TENANCY, tok[:80], "tenancy", form=name, var="the run's root path")
        if any(len(name) >= n and root.startswith(name) for root, n in _WRITE_ROOTS):
            if bad := check_write(value if eq else next(it, ""), c, c.cwd):
                return HostedRefusal(bad[0], bad[1][:80], "path", why=name)
    return None


def _segment(words: list[str], c: Confinement) -> HostedRefusal | None:
    words, bad = _unwrap(list(words), c)
    if bad or not words:
        return bad
    if words[0] in ("{", "!", "if", "then", "elif", "else", "while", "until", "do"):
        return _segment(words[1:], c)
    return _program(words, c)


def _secret_expansion(text: str) -> HostedRefusal | None:
    return _credential(found) if (found := secret_env_expansion(text)) else None


def _expansion_refusal(text: str, *, in_body: bool = False) -> HostedRefusal | None:
    """A credential read in text the shell expands: a secret name or ``${!…}``, then an indirection
    (``hosted_text``). A here-document body's quotes are data, so nothing in it is blanked."""
    if found := _secret_expansion(text):
        return found
    seen = text if in_body else hosted_text.blank_single_quoted(text)
    return _credential(construct) if (construct := hosted_text.indirection(seen)) else None


def hosted_refusal(command: str, c: Confinement | None) -> HostedRefusal | None:
    """Why this hosted shell command is refused by the HS-R2/HS-R3 rules, else ``None``. Pure."""
    if c is None or not c.workspace_id:
        return None
    text = normalise(command)
    if text is None:
        return None  # a control character: bash_refusal refuses it
    if found := _expansion_refusal(text):
        return found
    for body in expanded_heredoc_bodies(command):  # audit C1: bash expands an unquoted body
        if found := _expansion_refusal(body, in_body=True):
            return found
    pending = [normalise_for_paths(text)]
    while pending:
        outer, inner = extract_substitutions(pending.pop(0))
        pending += [normalise_for_paths(i) for i in inner]
        for raw in split_segments(outer):
            words = _tokens(raw.strip())
            if words and (found := _segment(words, c)):
                return found
            if made := hosted_text.program_text(raw):  # HS-R2 item 6 (audit I1, I7, I8)
                return _shell(hosted_text.PROGRAM_TEXT, made, hosted_text.WHY_TEXT)
    return None
