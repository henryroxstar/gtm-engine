"""Judgment promotes: staged content a run may never make live, and the refusal copy."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from ..shell_indirection import PY_M_CLUSTER_RE, names_module
from ..shell_normalise import normalise
from ..shell_runners import unresolved_module_anywhere, unresolved_python_module
from ..shell_split import split_segments as _split_segments
from .messages import capture_gate_message
from .shell import _is_python_program, _segment_tokens

if TYPE_CHECKING:
    from ..path_confinement import Confinement

# Export surface re-exported by the package barrel; the underscore names are explicitly exported.
__all__ = [
    "HOSTED_BRAND_COPY",
    "HOSTED_KNOWLEDGE_COPY",
    "HOSTED_ONBOARD_COPY",
    "HOSTED_PRODUCT_COPY",
    "HOSTED_SETTINGS_COPY",
    "IN_RUN_WRITERS",
    "JUDGMENT_PROMOTES",
    "PROMOTING_COMMANDS",
    "STAGE_ONLY_PACKS",
    "_BRANDKIT_MODULE",
    "_BRANDKIT_SET_RE",
    "_EXPANSION_RE",
    "_JUDGMENT_NAME_COPY",
    "_JUDGMENT_VERB_COPY",
    "_PLAIN_MODULE_RE",
    "_copy",
    "_glued_module",
    "_names_table_command",
    "_unnamed_module",
    "_verb",
    "_verbs",
    "hosted_promote_message",
    "hosted_promote_refusal",
    "promoting_command",
]

# --------------------------------------------------------------------------- #
# Stage-only packs — a run that may STAGE knowledge but can never make it live
# --------------------------------------------------------------------------- #

#: Packs whose runs stage candidate files for an owner to review and never change what is live.
#: ``product-intake`` drafts a product's source files from untrusted material (§R5), so the step
#: that makes them live is the owner's, taken outside the run. ``profile-deepen`` is the same case:
#: its research waves read untrusted web pages (§R5) and stage what they find, and the owner promotes
#: it in the app (Knowledge). The key is the pack's own name, set by the pack executor from the loaded
#: graph — never a skill argument, a profile value or brain output.
STAGE_ONLY_PACKS: frozenset[str] = frozenset({"product-intake", "profile-deepen"})

#: What a hosted run's brain relays to the founder when a judgment promote is refused (PRD-075 A1-R21).
HOSTED_KNOWLEDGE_COPY = "Saved for your review. Approve it in the app under Knowledge."
HOSTED_ONBOARD_COPY = "Your company setup is ready. Approve it in the app."
HOSTED_PRODUCT_COPY = "Add it on the Products page."
#: ``BRAND.toml`` is card-owned (A1-R3); the PRD gives these edits no copy of their own.
HOSTED_BRAND_COPY = "Brand changes are made in the app, on your company card."
#: ``email_tool`` is card-owned too, and the PRD gives it a person-only route (PATCH settings).
HOSTED_SETTINGS_COPY = "Change your email tool in the app, under Settings."

#: The judgment promotes, as ``module -> verb -> denial copy``. Each makes staged or proposed content
#: live, which is a person's act: denied to any run confined to a workspace, whatever its pack
#: (A1-R21, D23). The operator's single-tenant run is unconfined and keeps them.
JUDGMENT_PROMOTES: dict[str, dict[str, str]] = {
    "gtm_core.knowledge_staging": {
        "promote": HOSTED_KNOWLEDGE_COPY,
        "restore": HOSTED_KNOWLEDGE_COPY,
    },
    "gtm_core.brand_intake": {"promote": HOSTED_KNOWLEDGE_COPY},
    "gtm_core.product_declare": {"add": HOSTED_PRODUCT_COPY},
    "gtm_core.elements": {"sync-brandkit": HOSTED_BRAND_COPY},
    "gtm_core.elements.cli": {"sync-brandkit": HOSTED_BRAND_COPY},
    "agent.onboard_cli": {"promote": HOSTED_ONBOARD_COPY, "set-email-tool": HOSTED_SETTINGS_COPY},
}

#: The in-run writers, as ``module -> verbs``: what a run's own skills call while it holds the profile
#: lock (hook bank, angles, hook matrix, competitor registry, knowledge metadata). They write run-time
#: state, not judgment content, so this rule leaves them alone inside a hosted run. One is still refused
#: there by another layer of the same pass: ``gtm_core.knowledge_meta`` has no skill caller, so it is off
#: the hosted module allowlist (``agent/script_exec.py``, TI-R12, reached through the confinement check
#: after this rule) and only the operator's run reaches ``seed``; it stays in this table so the stage-only
#: table still names every ``profiles/`` writer exactly once.
IN_RUN_WRITERS: dict[str, frozenset[str]] = {
    "gtm_core.hooks": frozenset(
        {"migrate", "promote-hooks-toml", "add-candidate", "promote", "demote", "revive"}
    ),
    "gtm_core.messaging": frozenset({"matrix", "angle"}),
    "gtm_core.messaging.cli": frozenset({"matrix", "angle"}),
    "gtm_core.voc.registry": frozenset({"apply"}),
    "gtm_core.knowledge_meta": frozenset({"seed"}),
}

#: The commands a Bash call can reach that write ``profiles/`` (the writer set in docs/RULES.md), as
#: ``module -> verbs``: every judgment promote and every in-run writer, each classified exactly once. A
#: stage-only run is denied any call naming one of these modules together with one of its verbs. Closed
#: on purpose: a new ``profiles/`` writer is added to one of the two tables when it is added to that
#: table. Staging (``knowledge_staging stage``) and every read verb stay allowed.
PROMOTING_COMMANDS: dict[str, frozenset[str]] = {
    **{module: frozenset(verbs) for module, verbs in JUDGMENT_PROMOTES.items()},
    **IN_RUN_WRITERS,
}

#: ``gtm_core.brandkit`` writes only under ``--set``; argparse accepts any unambiguous prefix of a long
#: option, so ``--se`` is the same write and is matched too.
_BRANDKIT_MODULE = "gtm_core.brandkit"
_BRANDKIT_SET_RE = re.compile(r"--se(t(=.*)?)?")

_PLAIN_MODULE_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_.]*")


def _glued_module(tok: str) -> str:
    """The module a ``-mMOD`` word (or a flag cluster ending in it, ``-ImMOD``) names, else the word."""
    cluster = PY_M_CLUSTER_RE.fullmatch(tok)
    return cluster.group(1) if cluster and cluster.group(1) else tok


def _unnamed_module(tokens: list[str]) -> bool:
    """True when a ``-m`` (or flag cluster ending in it) is followed by a word that is not a plain module."""
    for i, tok in enumerate(tokens):
        cluster = PY_M_CLUSTER_RE.fullmatch(tok)
        mod = (
            cluster.group(1) or (tokens[i + 1] if i + 1 < len(tokens) else None)
            if cluster
            else None
        )
        if mod is not None and not _PLAIN_MODULE_RE.fullmatch(mod):
            return True
    return False


def _names_table_command(command: str, table: dict[str, frozenset[str]]) -> bool:
    """True when a Bash command names a ``module -> verbs`` entry of ``table`` (``"*"`` = any verb).

    A module reached through ``python -m`` is judged by its name; one the shell would still expand
    (``-m $MOD``, a glob, a substitution) cannot be named statically, so it counts as naming one —
    fail closed, the same stance as the path confinement for an unresolvable path.
    """
    normalised = normalise(command)
    if normalised is None or unresolved_module_anywhere(normalised):
        return True  # `-m$M`, `-m runpy $M`: a module the shell would still expand
    command = normalised
    for raw in _split_segments(command):
        tokens = _segment_tokens(raw.strip())
        if not tokens:
            continue
        if unresolved_python_module(raw.strip()):
            return True  # the same, inside a `$( )` body that was lifted out of its line
        # `-mgtm_core.x` is `-m gtm_core.x`; PYTHONCASEOK=1 python -m Agent.Onboard_cli imports it.
        folded = {_glued_module(t).casefold() for t in tokens}
        for module, verbs in table.items():
            named = module.casefold() in folded or names_module(module, tokens)  # dotted suffix
            if not named:
                continue
            if "*" in verbs:
                return True
            mod_idx = next(
                (
                    i
                    for i, t in enumerate(tokens)
                    if _glued_module(t).casefold() == module.casefold()
                    or names_module(module, tokens[: i + 1])
                ),
                -1,
            )
            after_mod = set(tokens[mod_idx + 1 :]) if mod_idx >= 0 else set(tokens)
            if verbs & after_mod:
                return True
        if table is PROMOTING_COMMANDS and _BRANDKIT_MODULE in folded:
            if any(_BRANDKIT_SET_RE.fullmatch(t) for t in tokens):
                return True
    return False


def promoting_command(command: str) -> bool:
    """True when a Bash command names a promoting command (:data:`PROMOTING_COMMANDS`)."""
    return _names_table_command(command, PROMOTING_COMMANDS)


#: The copy for a judgment verb whose module cannot be named statically (``-m $MOD``): the first table
#: entry that carries the verb.
_JUDGMENT_VERB_COPY: dict[str, str] = {}
for _verbs in JUDGMENT_PROMOTES.values():
    for _verb, _copy in _verbs.items():
        _JUDGMENT_VERB_COPY.setdefault(_verb, _copy)


#: Shell syntax that can hide a verb or a module from the token reading: a variable, a substitution,
#: ``$'..'``, a backtick, or a ``#`` (a comment to shlex, not always to the shell).
_EXPANSION_RE = re.compile(r"[$`#]")

#: A name that marks a judgment writer anywhere in a command, spelled as a module, a script or a flag
#: (``--module=...``, ``agent/onboard_cli.py``), and the copy its refusal carries.
_JUDGMENT_NAME_COPY: dict[str, str] = {
    "knowledge_staging": HOSTED_KNOWLEDGE_COPY,
    "brand_intake": HOSTED_KNOWLEDGE_COPY,
    "onboard_cli": HOSTED_ONBOARD_COPY,
    "product_declare": HOSTED_PRODUCT_COPY,
    "sync-brandkit": HOSTED_BRAND_COPY,
    "brandkit": HOSTED_BRAND_COPY,
}


def hosted_promote_message(command: str) -> str | None:
    """The denial copy when a Bash command makes judgment content live, else ``None``.

    Judgment promotes are :data:`JUDGMENT_PROMOTES` plus ``gtm_core.brandkit --set``. A module the shell
    would still expand (``-m $MOD``) cannot be named, so it is refused when it carries a judgment verb
    (fail closed); an unresolvable module with no such verb is not this rule's business.
    """
    command = re.sub(r"\\\r?\n", " ", command or "")
    # The token reading below cannot see a verb or module the shell would still expand, and shlex drops
    # what follows a mid-word ``#`` that the shell keeps. A command that names a judgment writer AND
    # carries such syntax is refused as a whole (the stage-only rule does the same by banning the syntax).
    if _EXPANSION_RE.search(command):
        for name, copy in _JUDGMENT_NAME_COPY.items():
            if name in command:
                return copy
    for raw in _split_segments(command):
        tokens = _segment_tokens(raw.strip())
        if not tokens:
            continue
        words = {_glued_module(t) for t in tokens}
        words |= {t[len("--module=") :] for t in tokens if t.startswith("--module=")}
        present = set(tokens)
        for module, verbs in JUDGMENT_PROMOTES.items():
            if module in words:
                for verb, copy in verbs.items():
                    if verb in present:
                        return copy
        if _BRANDKIT_MODULE in words and any(_BRANDKIT_SET_RE.fullmatch(t) for t in tokens):
            return HOSTED_BRAND_COPY
        runs_python = any(_is_python_program(t.rsplit("/", 1)[-1]) for t in tokens)
        unnamed = runs_python and _unnamed_module(tokens)
        if unnamed:
            for verb, copy in _JUDGMENT_VERB_COPY.items():
                if verb in present:
                    return copy
            if any(_BRANDKIT_SET_RE.fullmatch(t) for t in tokens):
                return HOSTED_BRAND_COPY
    return None


def hosted_promote_refusal(
    confine: Confinement | None, tool_name: str, tool_input: dict[str, object] | None
) -> str | None:
    """The denial copy when this call is a judgment promote or multi-page Firecrawl tool in a hosted run."""
    if confine is None or not getattr(confine, "workspace_id", None):
        return None
    if (
        "firecrawl" in (tool_name or "").lower()
        and tool_name.rsplit("__", 1)[-1] != "firecrawl_scrape"
    ):
        return capture_gate_message("tool-not-allowed")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if tool_name != "Bash" and command is None:
        return None
    return hosted_promote_message(str(command or ""))
