"""agent.protected_state — files and commands only a HUMAN or the Python dispatchers may touch (review finding).

Two kinds of state exist so that the brain cannot talk itself past a safety control:

* the **dispatch-intent ledger** (``dispatch-intents.jsonl``) and the ``dispatch-intents`` operator subcommands
  that settle it (``resolve`` / ``removed`` / ``--restored`` / ``--reconcile``). Resolving is the act a human does
  to say "that send did / did not go out"; if the brain could run it, it could release its own "outcome unknown"
  and re-trigger a duplicate send. ``--unresolved`` (a read) stays allowed.
* the **cockpit's persisted state** (``_cockpit/pending.json``, ``_system/cockpit-state.json``,
  ``_system/cockpit-heartbeat``): pending approvals are re-presented to the operator after a restart, so a file
  the brain could write would be a way to put words in front of the human.
* the **GDPR erasure witness, its erasure journal, and the ledger verifier's two side files** (``erasure-log.jsonl``,
  ``<id>.deleted.jsonl``, ``*.redacted.json``, ``*.accepted-gaps.json`` — ``GE-R3``/``GE-R11``, D7, PRD-089 OP-R3).
  Together they are the only excuse the ledger hash-chain accepts (and the journal a resumed erasure trusts),
  so a brain that could write them could manufacture the excuse for an audit row it had just edited: the one hash
  a forgery needs is a plain SHA-256, and the other is readable verbatim from the next line's ``prev_sha256``.
  ``agent.ledger_guard`` covers ``erasure-log.jsonl``, ``*.redacted.json``, ``*.accepted-gaps.json``,
  ``dispatch-intents.jsonl``, and ``RESERVED_DIRS`` (``_system``, ``_workspace``) on hosted runs
  (:mod:`agent.path_confinement` also keeps ``data/erasure/`` outside ``write_roots``).

:func:`protected_path` is for the built-in file tools; :func:`segment_touches_protected_state` and
:func:`protected_write_refusal` are for shell segments and tool calls. All are pure (never reading the disk),
fold case with ``str.casefold``, remove quotes/escapes with POSIX ``shlex``, expand braces, replace variables
and command substitutions with ``*``, and check every redirect target, write-program operand, ``-o``/``--output``
flag, and ``dispatch-intents`` / ``dispatch_intents_cli`` settle spelling against protected names and suffixes
(PRD-089 ``OP-R3``). On operator sessions, :mod:`agent.operator_verdict` enforces the full classifier in a
``PreToolUse`` hook so no settings allow rule or CLI auto-approval can skip it; the script route (writing a
Python script into an allowed folder and running it with an allowed command) remains ``D-E``'s stated residual.
Tenant runs are confined separately (:mod:`agent.path_confinement`); this layer applies to EVERY run.
"""

from __future__ import annotations

import posixpath
from dataclasses import dataclass
from typing import Any

from .protected_patterns import (
    _PROTECTED,
    ERASURE_JOURNAL_PATTERN,
    ERASURE_LOG_NAME,
    KIND_PRIORITY,
    SIDECAR_SUFFIXES,
    literal_kind,
    pattern_kind,
)
from .protected_shell import (
    command_write_kind,
    mentions_protected_anywhere,
    segment_write_kind,
)

__all__ = [
    "ERASURE_JOURNAL_PATTERN",
    "ERASURE_LOG_NAME",
    "MENTIONS_PROTECTED_MESSAGE",
    "PERSON_TOKEN_ENV",
    "PROTECTED_KINDS",
    "SIDECAR_SUFFIXES",
    "has_gate_decision_flag",
    "mint_person_gate_token",
    "pattern_touches_protected",
    "protected_brain_message",
    "protected_interactive_message",
    "protected_path",
    "protected_write_kind",
    "protected_write_refusal",
    "segment_touches_protected_state",
    "tool_input_paths",
    "verify_person_gate_token",
]

from gtm_core.person_token import (
    PERSON_TOKEN_ENV,
    mint_person_gate_token,
    verify_person_gate_token,
)

#: Suffixes that make a file protected whatever it is beside: the verifier's redaction side file and
#: its accepted-gaps side file (``agent.ledger_guard.SIDECAR_SUFFIXES`` minus ``.folding``). The match
#: rules are asserted against the hosted layer in ``tests/unit/test_ledger_class_shell_confinement.py``.
PROTECTED_SIDECAR_NOTE = (
    SIDECAR_SUFFIXES  # re-exported above as SIDECAR_SUFFIXES; pinned here for clarity
)

#: Programs that only read what they are pointed at (an out-redirect is caught separately). Any other
#: program mentioning a protected filename is still denied at the Bash classifier with
#: ``MENTIONS_PROTECTED_MESSAGE`` while remaining allowed under the interactive command hook (OP-D2 (a)).
_READ_ONLY = frozenset(
    {
        "cat",
        "grep",
        "egrep",
        "head",
        "tail",
        "wc",
        "less",
        "more",
        "jq",
        "ls",
        "stat",
        "file",
        "diff",
        "cmp",
    }
)
_GATE_DECISION_FLAGS = frozenset({"--gate-decision", "--edited-content-file"})
_FILE_WRITE_TOOLS = frozenset({"Write", "Edit", "MultiEdit", "NotebookEdit"})


@dataclass(frozen=True)
class _KindCopy:
    brain: str
    interactive: str


#: Per-kind copy shared across every brain callback, the operator verdict hook, and the interactive
#: command hook (PRD-089 OP-R1 item 6, OP-R2 item 3, §6): tells the caller who writes each file kind
#: and the sanctioned next step without ever naming ``gtm_core.erasure`` as a remedy.
_PROTECTED_KINDS: dict[str, _KindCopy] = {
    "witness": _KindCopy(
        brain=(
            "DENIED (permanent): only the erasure code writes this file, when a person is erased. "
            "Do not retry it or look for another route; tell the person what you were trying to do."
        ),
        interactive="Only an erasure writes this file; nothing to do here.",
    ),
    "accepted_gaps": _KindCopy(
        brain=(
            "DENIED (permanent): a person writes this file by hand in their own editor. "
            "Tell the person which gap you found; do not write it."
        ),
        interactive="Write this file yourself in your own editor.",
    ),
    "intent": _KindCopy(
        brain=(
            "DENIED (permanent): a person settles a send whose outcome is unknown, with the buttons "
            "in Telegram or in the app. Tell the person what you found; do not retry."
        ),
        interactive="Settle a send with the Telegram buttons or the app.",
    ),
    "cockpit": _KindCopy(
        brain=(
            "DENIED (permanent): only the cockpit writes this file. "
            "Do not retry it; report what you were trying to do."
        ),
        interactive="Only the cockpit writes this file.",
    ),
    "ledger": _KindCopy(
        brain=(
            "DENIED (permanent): these ledgers are append-only and written only by engine Python "
            "(gtm_core.ledgers / gtm_core.suppression). Read with cat or grep, or run the verify CLIs "
            "(gtm_core.ledger_verify / gtm_core.suppression verify)."
        ),
        interactive="Only engine Python (gtm_core.ledgers / gtm_core.suppression) writes these ledgers.",
    ),
}
PROTECTED_KINDS: dict[str, tuple[str, str]] = {
    kind: (copy.brain, copy.interactive) for kind, copy in _PROTECTED_KINDS.items()
}

MENTIONS_PROTECTED_MESSAGE = (
    "DENIED: this command names a file only the engine writes, with a program that is not "
    "read-only. Use grep or cat to read it, or ask the person to run the command."
)


def protected_brain_message(kind: str) -> str:
    """Return the brain-facing denial string for a protected-state file kind."""
    return _PROTECTED_KINDS[kind].brain


def protected_interactive_message(kind: str) -> str:
    """Return the short interactive next-step clause for a protected-state file kind."""
    return _PROTECTED_KINDS[kind].interactive


def has_gate_decision_flag(tokens: list[str]) -> bool:
    """True when shell tokens carry the CLI gate-decision verb or its draft-replacement flag (OA-R14)."""
    return any(
        tok in _GATE_DECISION_FLAGS
        or tok.startswith(("--gate-decision=", "--edited-content-file="))
        for tok in tokens
    )


def protected_path(path: str) -> bool:
    """True when ``path`` names protected state (``..`` segments are resolved first; case-folded).

    Covers ``erasure-log.jsonl``, ``<id>.deleted.jsonl``, ``*.redacted.json``, ``*.accepted-gaps.json``,
    ``dispatch-intents.jsonl``, ``_cockpit/pending.json``, and ``_system/cockpit-(state.json|heartbeat)``.
    """
    if not path:
        return False
    norm = posixpath.normpath(path.replace("\\", "/")).casefold()
    return bool(_PROTECTED.search(norm))


def pattern_touches_protected(pattern: str) -> bool:
    """True when destination ``pattern`` could match a protected-state file (pure text).

    Brace lists are expanded, ``$NAME`` and ``${...}`` become ``*`` (command substitutions are
    pre-lifted to ``$...`` by :mod:`agent.protected_shell`), and the last path segment is
    checked against protected basenames and suffixes with zero disk reads (OP-R3).
    """
    return pattern_kind(pattern) is not None


def segment_touches_protected_state(segment: str, program: str, tokens: list[str]) -> bool:
    """True when one shell segment settles an intent, decides a gate, writes, or mentions protected state.

    Signature is intentionally kept at ``(segment, program, tokens)`` with no ``cwd`` argument so the
    classifier remains completely pure and independent of the Python process working directory (OP-R3).
    """
    if has_gate_decision_flag(tokens):
        return True
    if segment_write_kind(segment) is not None:
        return True
    return program not in _READ_ONLY and mentions_protected_anywhere(segment, tokens)


def tool_input_paths(tool_input: Any, *keys: str) -> list[str]:
    """Return every non-empty string path value present across ``keys`` in ``tool_input``."""
    if not isinstance(tool_input, dict):
        return []
    return [val for k in keys if isinstance(val := tool_input.get(k), str) and val]


def protected_write_kind(tool_name: str, tool_input: dict[str, Any] | None) -> str | None:
    """Return the protected file kind for a write or settle tool call, else ``None``.

    Judges file-write built-ins (``Write``/``Edit``/``MultiEdit``/``NotebookEdit``) on literal paths
    and shell-carrying calls (``Bash``/``Monitor``) across every redirect target, write-program operand,
    ``-o``/``--output`` flag, and ``dispatch-intents``/``dispatch_intents_cli`` settle spelling.
    """
    if not isinstance(tool_input, dict):
        return None
    if tool_name in _FILE_WRITE_TOOLS:
        hits = {
            k
            for p in tool_input_paths(tool_input, "file_path", "notebook_path")
            if (k := literal_kind(posixpath.normpath(p.replace("\\", "/")).casefold())) is not None
        }
        return next((k for k in KIND_PRIORITY if k in hits), None)
    command = tool_input.get("command")
    if tool_name == "Bash" or isinstance(command, str):
        if not isinstance(command, str) or not command.strip():
            return None
        return command_write_kind(command)
    return None


def protected_write_refusal(tool_name: str, tool_input: dict[str, Any] | None) -> bool:
    """True when ``tool_name`` / ``tool_input`` writes protected state or settles a send."""
    return protected_write_kind(tool_name, tool_input) is not None
