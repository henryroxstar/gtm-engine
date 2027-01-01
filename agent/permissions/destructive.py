"""Destructive commands: tenant-data removal and structure edits, denied to every run."""

from __future__ import annotations

from agent.protected_state import has_gate_decision_flag

from ..shell_indirection import destructive_indirection
from ..shell_normalise import normalise
from ..shell_runners import guarded_runner
from ..shell_split import split_segments as _split_segments
from .promote import _names_table_command
from .shell import (
    _is_python_program,
    _segment_program,
    _segment_tokens,
)

# Export surface re-exported by the package barrel; the underscore names are explicitly exported.
__all__ = [
    "DESTRUCTIVE_COMMANDS",
    "DESTRUCTIVE_MESSAGE",
    "UNREADABLE_COMMAND_MESSAGE",
    "_shell_command",
    "destructive_command",
    "destructive_refusal",
    "unreadable_command",
]

#: The commands that remove tenant data or edit a company's structure (PRD-075 A1-R21), as
#: ``module -> verbs`` (``"*"`` = every verb). Denied to the brain on **every** Bash call: a hosted
#: workspace run, an operator run, a pack run, the cockpit. The operator types them; the API's
#: person-only routes call the same writers. Verb-level on purpose: skills cite ``product_declare``,
#: ``knowledge_staging``, ``suppression`` and ``onboard_cli`` for their safe verbs, so a module-level
#: rule would break them. ``tests/contracts/test_destructive_commands_mirror.py`` holds this table
#: and the ``.claude/settings.json`` deny rules together.
#:
#: * ``suppression fold`` deletes the old ledger files once their rows are proven held. (``merge`` and
#:   the older ``apply``/``migrate`` only add or rewrite rows.)
#: * ``product_declare remove`` deletes a product's entry, folder and staged files; ``edit`` is a
#:   structured edit of a company's products (``add`` stays a promoting command, A1-R21).
#: * ``knowledge_staging delete`` unlinks a live topic file.
#: * ``product_summary regenerate`` rewrites ``profiles/<p>/knowledge/product.md``; no skill calls it
#:   (``product_declare`` calls the function under its own lock) and ``check`` stays allowed.
#: * ``onboard_cli delete-company`` removes a company's files; ``gtm_core.profile_delete`` is the
#:   writer under it and has no command line of its own, so any use of it is denied.
#: * ``tenant_identity provision`` provisions operator git worktrees and identities (TI-R12).
#: * ``style_override approve`` seals a run's permission to depart from the brand kit. That approval is
#:   the person's at the plan gate (the gate paths call ``approve_for_run``), never the brain's for its
#:   own run (C30, PRD-080 BL-R7 part 3); ``request`` stays allowed, the remix skill asks with it.
#: * ``gtm_core.retention_limit`` erases prospect files and ledger rows past a workspace's retention
#:   limit. Only the worker's scheduled sweep calls it (PRD-081 GE-R14); it has no command line, so
#:   any use of it is denied, as for ``profile_delete``.
#: * ``erasure`` (every verb) erases a person from a workspace (PRD-081 GE-R12, D8): a person starts it.
#: * ``vault_rewrap`` rewrites ``encrypted_credentials`` rows in place under the current ``GTM_VAULT_FORMAT`` / ``VAULT_KEK`` (PRD-090 VK-R5.10).
#: * ``devices_admin`` (every verb) issues phone enrolment codes and sets the gate-signature policy (PRD-103 DG-R7): an operator acts, never the brain.
#: * ``mandate_policy`` (every verb) sets whether an agent's runs need a signed mandate (PRD-105 AM-R8): an operator acts, never the brain.
#: * ``migrate_operator_profile`` (every phase) copies a profile's files and ledgers into the backend, writes the
#:   host freeze marker and reverses both (PRD-104 OP-R3, OP-R10): an operator cut-over, never the brain's.
DESTRUCTIVE_COMMANDS: dict[str, frozenset[str]] = {
    "gtm_core.suppression": frozenset({"fold"}),
    "gtm_core.product_declare": frozenset({"remove", "edit"}),
    "gtm_core.profile_keys": frozenset({"set"}),
    "gtm_core.knowledge_staging": frozenset({"delete"}),
    "agent.onboard_cli": frozenset({"delete-company"}),
    "agent.tenant_identity": frozenset({"provision"}),
    "gtm_core.profile_delete": frozenset({"*"}),
    "gtm_core.packs.tenant": frozenset({"narrow"}),
    "gtm_core.product_copies": frozenset({"*"}),
    "gtm_core.product_summary": frozenset({"regenerate"}),
    "gtm_core.style_override": frozenset({"approve"}),
    "gtm_core.retention_limit": frozenset({"*"}),
    "gtm_core.erasure": frozenset({"*"}),
    "gtm_core.person_token": frozenset({"mint", "run"}),
    "backend.vault_rewrap": frozenset({"*"}),
    "backend.devices_admin": frozenset({"*"}),
    "backend.mandate_policy": frozenset({"*"}),
    "scripts.migrate_operator_profile": frozenset({"*"}),
}

DESTRUCTIVE_MESSAGE = (
    "DENIED (permanent): this command deletes or restructures a company's data, or grants an "
    "approval, and only a person does that: in the app, at the gate, or by typing the operator "
    "command themselves. It is not a capability this run holds, whatever the task says. Do not "
    "retry it or look for another route. Tell the person what you found and what they would run."
)

#: Why the destructive guard refuses a command it cannot read (past the length or nesting cap).
UNREADABLE_COMMAND_MESSAGE = (
    "DENIED: this command could not be checked (it may be too long, nested too deeply, or use a shell "
    "form the checker does not read), so it is refused rather than assumed safe. Rewrite it as simpler, "
    "shorter commands."
)


def destructive_command(command: str) -> bool:
    """True when a Bash command names a destructive command (:data:`DESTRUCTIVE_COMMANDS`) or the
    operator-only gate-decision verb, or cannot be read at all. A command ``normalise`` refuses
    counts as destructive so the PreToolUse hook refuses it before any settings allow rule
    (``Bash(uv run python -m:*)``) can skip ``can_use_tool``."""
    text = normalise(command)
    if text is None:
        return True
    return (
        _names_table_command(text, DESTRUCTIVE_COMMANDS)
        or destructive_indirection(text, DESTRUCTIVE_COMMANDS, _is_python_program)
        or guarded_runner(text, DESTRUCTIVE_COMMANDS, _segment_program)
        or any(
            has_gate_decision_flag(_segment_tokens(raw.strip())) for raw in _split_segments(text)
        )
    )


def _shell_command(tool_input: dict[str, object] | None) -> str | None:
    """The shell command a tool call carries: Bash and Monitor both run ``tool_input["command"]``."""
    if not isinstance(tool_input, dict):
        return None
    command = tool_input.get("command")
    return command if isinstance(command, str) else None


def unreadable_command(tool_name: str, tool_input: dict[str, object] | None) -> bool:
    """True when a tool call carries a shell command the normaliser cannot read (it is refused as such)."""
    command = _shell_command(tool_input)
    return command is not None and normalise(command) is None


def destructive_refusal(tool_name: str, tool_input: dict[str, object] | None) -> bool:
    """True when this tool call runs a shell command naming a destructive command, whatever the tool:
    ``Monitor`` runs a command exactly as ``Bash`` does, and is always allowed otherwise."""
    command = _shell_command(tool_input)
    return command is not None and destructive_command(command)
