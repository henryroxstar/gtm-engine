"""Stage-only packs: the narrow command surface a product-intake or profile-deepen run may use."""

from __future__ import annotations

import posixpath
import re
import shlex
from collections.abc import Callable

from agent.protected_state import tool_input_paths
from gtm_core.product_manifest import PRODUCT_DERIVED, PRODUCT_REQUIRED

from .promote import STAGE_ONLY_PACKS

# Export surface re-exported by the package barrel; the underscore names are explicitly exported.
__all__ = [
    "PROFILE_DEEPEN_BASH",
    "STAGE_ONLY_BASH",
    "STAGE_ONLY_MESSAGE",
    "_FILE_WRITE_TOOLS",
    "_STAGE_ONLY_NAME",
    "_STAGE_ONLY_NO_WRITE_SEGMENTS",
    "_STAGE_ONLY_REQUIRED",
    "_STAGE_ONLY_SHELL_SYNTAX",
    "_STAGE_ONLY_SLUG",
    "_STAGE_ONLY_SOURCE_FILES",
    "_declares_a_product",
    "_sets_email_tool",
    "_stage_only_options",
    "_stage_only_parse",
    "_stage_only_value_ok",
    "_writes_outside_the_intake_folder",
    "stage_only_bash_allowed",
    "stage_only_refusal",
]

#: Shell syntax a stage-only run's Bash may not contain at all. The run reads untrusted material
#: (§R5), so nothing the shell would still expand or ignore — a substitution, a variable, a brace list,
#: a glob, a chain, a pipe, a redirect, a quote-escape, a ``#`` comment (the shell drops what follows,
#: the checker would not) — may stand between what is checked here and what runs.
_STAGE_ONLY_SHELL_SYNTAX = re.compile(r"[$`{}*?\[\]~;&|<>()\\!#\n\r]")

#: A bare file or topic name, or a relative path of such names: every segment starts with a letter or
#: digit, so ``..``, ``.env`` and an absolute path cannot match.
_STAGE_ONLY_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*(/[A-Za-z0-9][A-Za-z0-9._-]*)*")
_STAGE_ONLY_SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")

#: The only topics a product-build run stages: a product's five source files. The derived hook matrix
#: is generated from ``angles.toml`` on promote, so a staged one would be a forgery, and no other name
#: is read by anything.
_STAGE_ONLY_SOURCE_FILES = PRODUCT_REQUIRED - PRODUCT_DERIVED

#: The only Bash a stage-only run may issue, as ``python -m <module> <verb> <options>``:
#: ``module -> verb -> {exact option spelling: kind of value}``. The module must be spelled exactly
#: (``pkg.__main__`` is not ``pkg``), the verb must be the first argument, and EVERY other token must be
#: a listed option, once, with a value of the kind shown (``profile``/``product``: the run's own;
#: ``product_any``: any safe product slug, read-only; ``topic``: a bare name; ``from``: a file under the
#: run's own intake folder). Anything not listed — a path override, another tenant, an abbreviation — is
#: denied, so a flag added to a CLI later is closed to this run by default.
STAGE_ONLY_BASH: dict[str, dict[str | None, dict[str, str]]] = {
    "gtm_core.knowledge_staging": {
        "stage": {
            "--profile": "profile",
            "--product": "product",
            "--topic": "source_topic",
            "--from": "from",
        },
        "list": {"--profile": "profile", "--product": "product"},
        "path": {"--profile": "profile", "--product": "product", "--topic": "source_topic"},
        "diff": {"--profile": "profile", "--product": "product", "--topic": "source_topic"},
    },
    "gtm_core.messaging": {"check": {"--profile": "profile", "--product": "product"}},
    "gtm_core.resolve_knowledge": {None: {"--profile": "profile", "--product": "product_any"}},
}

#: Options a call must carry (a missing one would let a default or the environment choose).
_STAGE_ONLY_REQUIRED: dict[str, frozenset[str]] = {
    "gtm_core.knowledge_staging": frozenset({"--profile", "--product"}),
    "gtm_core.messaging": frozenset({"--profile", "--product"}),
    "gtm_core.resolve_knowledge": frozenset({"--profile"}),
}

#: The profile-deepen pack's Bash, in the same shape. Its research waves stage company-wide topics
#: (``competitors.toml``, ``regulators.toml``) as well as product ones, so ``--product`` is optional
#: here but, when given, must be the run's own; ``--from`` must be a draft under the run's own
#: ``content/<profile>/.runs/profile-deepen/``. ``flag`` options take no value. No promote, restore or
#: delete verb is listed: making staged research live is the owner's act, in the app.
PROFILE_DEEPEN_BASH: dict[str, dict[str | None, dict[str, str]]] = {
    "gtm_core.run_scope": {
        "resolve": {
            "--profile": "profile",
            "--product": "product",
            "--unattended": "flag",
            "--json": "flag",
        }
    },
    "gtm_core.profile_readiness": {
        None: {
            "--profile": "profile",
            "--product": "product",
            "--content-root": "content_root",
            "--json": "flag",
        }
    },
    "gtm_core.resolve_knowledge": {None: {"--profile": "profile", "--product": "product_any"}},
    "gtm_core.knowledge_staging": {
        "stage": {
            "--profile": "profile",
            "--product": "product",
            "--topic": "topic",
            "--from": "deepen_from",
        },
        "list": {"--profile": "profile", "--product": "product"},
        "path": {"--profile": "profile", "--product": "product", "--topic": "topic"},
        "diff": {
            "--profile": "profile",
            "--product": "product",
            "--topic": "topic",
            "--all": "flag",
        },
    },
    # §R2: the skill checks the month's spend against its cap before any metered fetch.
    "gtm_core.ledger_cli": {"month-total": {"--profile": "profile", "--cap": "number"}},
}

_PROFILE_DEEPEN_REQUIRED: dict[str, frozenset[str]] = {
    module: frozenset({"--profile"}) for module in PROFILE_DEEPEN_BASH
}

#: Per stage-only pack: its Bash table, the options each module must carry, and the folder under
#: ``content/<profile>/`` its file-write tools may write into. A pack in :data:`STAGE_ONLY_PACKS`
#: without an entry here gets product-intake's surface, the narrowest.
_STAGE_ONLY_SURFACES: dict[
    str,
    tuple[dict[str, dict[str | None, dict[str, str]]], dict[str, frozenset[str]], tuple[str, ...]],
] = {
    "product-intake": (STAGE_ONLY_BASH, _STAGE_ONLY_REQUIRED, ("material-intake",)),
    "profile-deepen": (PROFILE_DEEPEN_BASH, _PROFILE_DEEPEN_REQUIRED, (".runs", "profile-deepen")),
}

_STAGE_ONLY_NUMBER = re.compile(r"[0-9]{1,9}(\.[0-9]{1,4})?")


def _surface(
    pack: str | None,
) -> tuple[dict[str, dict[str | None, dict[str, str]]], dict[str, frozenset[str]], tuple[str, ...]]:
    return _STAGE_ONLY_SURFACES.get(pack or "", _STAGE_ONLY_SURFACES["product-intake"])


#: Tools that write a file; in a stage-only run none may write under ``profiles/``.
_FILE_WRITE_TOOLS = frozenset({"Write", "Edit", "MultiEdit", "NotebookEdit"})


def _under(prefix: str, value: str) -> bool:
    """True when ``value`` is a safe relative name beneath ``prefix`` (never ``prefix`` itself)."""
    return value.startswith(prefix) and bool(_STAGE_ONLY_NAME.fullmatch(value[len(prefix) :]))


#: Each option-value kind's check, as ``kind -> (value, product, profile) -> ok``.
_STAGE_ONLY_KINDS: dict[str, Callable[[str, str | None, str | None], bool]] = {
    "profile": lambda v, product, profile: profile is not None and v == profile,
    "product": lambda v, product, profile: product is not None and v == product,
    "product_any": lambda v, product, profile: bool(_STAGE_ONLY_SLUG.fullmatch(v)),
    "topic": lambda v, product, profile: bool(_STAGE_ONLY_NAME.fullmatch(v)),
    "source_topic": lambda v, product, profile: v in _STAGE_ONLY_SOURCE_FILES,
    "from": lambda v, product, profile: (
        profile is not None
        and v.startswith(f"content/{profile}/material-intake/")
        and bool(_STAGE_ONLY_NAME.fullmatch(v))
    ),
    "deepen_from": lambda v, product, profile: (
        profile is not None and _under(f"content/{profile}/.runs/profile-deepen/", v)
    ),
    "content_root": lambda v, product, profile: v == "content",
    "number": lambda v, product, profile: bool(_STAGE_ONLY_NUMBER.fullmatch(v)),
}


def _stage_only_value_ok(kind: str, value: str, product: str | None, profile: str | None) -> bool:
    check = _STAGE_ONLY_KINDS.get(kind)
    return check is not None and bool(check(value, product, profile))


def _stage_only_parse(
    command: str, table: dict[str, dict[str | None, dict[str, str]]] = STAGE_ONLY_BASH
) -> tuple[str, str | None, list[str]] | None:
    """``(module, verb, rest)`` of ``[uv run] python -m <module> [<verb>] ...``, or None for any other
    shape (shell syntax, an option before the module, a path to python, an unlisted module or verb)."""
    if _STAGE_ONLY_SHELL_SYNTAX.search(command):
        return None
    try:
        tokens = shlex.split(command)
    except ValueError:
        return None
    if tokens[:2] == ["uv", "run"]:
        tokens = tokens[2:]
    if len(tokens) < 3 or tokens[0] not in ("python", "python3") or tokens[1] != "-m":
        return None
    module, args = tokens[2], tokens[3:]
    verbs = table.get(module)
    if verbs is None:
        return None
    verb, rest = (None, args) if None in verbs else ((args[0] if args else None), args[1:])
    return (module, verb, rest) if verb in verbs else None


def _stage_only_options(
    spec: dict[str, str], rest: list[str], product: str | None, profile: str | None
) -> tuple[set[str], list[str]] | None:
    """The options (each listed, once, with a value of its kind) and positionals of ``rest``, or None."""
    seen: set[str] = set()
    positionals: list[str] = []
    i = 0
    while i < len(rest):
        tok = rest[i]
        i += 1
        if not tok.startswith("-"):
            positionals.append(tok)
            continue
        name, eq, inline = tok.partition("=")
        kind = spec.get(name)
        if kind is None or name in seen:
            return None
        if kind == "flag":
            if eq:
                return None  # a flag takes no value, inline or otherwise
            seen.add(name)
            continue
        if not eq and i >= len(rest):
            return None
        value = inline if eq else rest[i]
        i += 0 if eq else 1
        if not _stage_only_value_ok(kind, value, product, profile):
            return None
        seen.add(name)
    return seen, positionals


def stage_only_bash_allowed(
    command: str, product: str | None, profile: str | None = None, pack: str | None = None
) -> bool:
    """True when ``command`` is one of the few commands a stage-only run of ``pack`` may issue
    (:data:`STAGE_ONLY_BASH` for product-intake, :data:`PROFILE_DEEPEN_BASH` for profile-deepen)."""
    table, required_by_module, _folder = _surface(pack)
    parsed = _stage_only_parse(command, table)
    if parsed is None:
        return False
    module, verb, rest = parsed
    options = _stage_only_options(table[module][verb], rest, product, profile)
    if options is None:
        return False
    seen, positionals = options
    required = required_by_module[module] | (
        {"--topic", "--from"} if verb == "stage" else set[str]()
    )
    wanted = 1 if module == "gtm_core.resolve_knowledge" else 0
    return (
        required <= seen
        and len(positionals) == wanted
        and all(_STAGE_ONLY_NAME.fullmatch(t) for t in positionals)
    )


#: Folders a stage-only run's file-write tools may not touch: the live corpus, and the staging and
#: snapshot folders, which only ``knowledge_staging`` may write (it pins the product, refuses a
#: company-wide file and snapshots before it changes anything; a direct write skips all of that, and a
#: planted snapshot is a ``restore`` source).
_STAGE_ONLY_NO_WRITE_SEGMENTS = frozenset({"profiles", "knowledge-staging", ".snapshots"})


def _writes_outside_the_intake_folder(
    tool_name: str,
    tool_input: dict[str, object] | None,
    profile: str | None,
    pack: str | None = None,
) -> bool:
    """True when a file-write tool aims anywhere but the run's own folder under ``content/<profile>/``
    (``material-intake/`` for product-intake, ``.runs/profile-deepen/`` for profile-deepen).

    An allowlist, because the file tools write wherever the process can, and a write into the repo
    (``gtm_core/``, then an allowed ``python -m`` that imports it) is code the run planted, not a staged
    file. The ``profiles/`` / staging / snapshot segments stay refused on top, in any letter case (a
    case-insensitive filesystem treats ``Profiles/`` as ``profiles/``).
    """
    if tool_name not in _FILE_WRITE_TOOLS or not isinstance(tool_input, dict):
        return False
    paths = tool_input_paths(tool_input, "file_path", "notebook_path")
    if not paths or profile is None:
        return True
    want = ["content", profile, *_surface(pack)[2]]
    n = len(want)
    for target in paths:
        parts = [seg for seg in posixpath.normpath(target).split("/") if seg]
        if {seg.casefold() for seg in parts} & _STAGE_ONLY_NO_WRITE_SEGMENTS:
            return True
        # a file beneath the folder, not the folder itself
        if not any(parts[i : i + n] == want for i in range(len(parts) - n)):
            return True
    return False


def stage_only_refusal(
    pack: str | None,
    tool_name: str,
    tool_input: dict[str, object] | None,
    product: str | None = None,
    profile: str | None = None,
) -> bool:
    """True when ``pack`` is stage-only and this call is not one it may make.

    Bash is an allowlist (:func:`stage_only_bash_allowed`), staging is pinned to the run's own
    ``product`` and ``profile``, and a file write may land only in the run's own intake folder. Every
    other tool is unaffected.
    """
    if pack not in STAGE_ONLY_PACKS:
        return False
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if tool_name == "Bash" or command is not None:
        # any tool that carries a shell command (``Monitor`` runs one), not only one called Bash
        return not stage_only_bash_allowed(str(command or ""), product, profile, pack)
    return _writes_outside_the_intake_folder(tool_name, tool_input, profile, pack)


def _sets_email_tool(tool_input: dict[str, object] | None) -> bool:
    """True when a shell command names the sequencer-selector writer (`set-email-tool` or the module). Which
    vendor a profile stages and enrolls into is a destination selector: the owner's act (the Settings control,
    or their own CLI). A pack run reads untrusted material (§R5) and must never switch it, least of all for
    another tenant's profile."""
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    text = str(command or "")
    return "email_tool_set" in text or "set-email-tool" in text or "set_email_tool" in text


def _declares_a_product(tool_input: dict[str, object] | None) -> bool:
    """True when a shell command names the product-declare writer. Adding a product is the owner's act
    (the API route, or their own CLI); a pack run reads untrusted material (§R5) and never makes one."""
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    return command is not None and "product_declare" in str(command)


STAGE_ONLY_MESSAGE = (
    "DENIED (stage-only run): this run stages knowledge for the owner to review and never makes "
    "anything live. The only commands it may run are `knowledge_staging stage|list|path|diff` and "
    "`messaging check` for this run's own profile and product, and `resolve_knowledge`, each as "
    "`uv run python -m <module> <verb> --profile <p> --product <slug> ...` with only the options "
    "the skill names, no shell syntax, candidate files read only from "
    "`content/<profile>/material-intake/`, and nothing written under profiles/. Do not retry "
    "another way. Stage the file, report it as staged, and stop."
)
