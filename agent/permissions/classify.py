"""The top-level tool classifier: classify_tool and its unguarded policy proper."""

from __future__ import annotations

from typing import TYPE_CHECKING

from agent.protected_state import protected_path, tool_input_paths

from ..path_confinement import refusal
from .destructive import destructive_refusal
from .mcp import (
    _ALWAYS_ALLOW,
    _MCP_PREFIX,
    Decision,
    _classify_mcp,
)
from .promote import hosted_promote_refusal
from .secret_paths import (
    _SECRET_PATH_RE as _SECRET_PATH_RE,  # imported by identity for built-in surface agreement (T-A6)
)
from .secret_paths import (
    is_secret_path_or_glob,
)
from .shell import _classify_bash
from .stage_only import (
    _declares_a_product,
    _sets_email_tool,
    stage_only_refusal,
)

if TYPE_CHECKING:
    from gtm_core.capture_manifest import CaptureGate

    from ..path_confinement import Confinement

# Export surface re-exported by the package barrel; the underscore names are explicitly exported.
__all__ = [
    "_classify_tool",
    "_classify_unguarded",
    "_forbidden_file_target",
    "classify_tool",
]

# --------------------------------------------------------------------------- #
# Top-level classifier
# --------------------------------------------------------------------------- #


def _forbidden_file_target(tool_name: str, tool_input: dict[str, object] | None) -> bool:
    """Built-in file tools: reading secret material, or WRITING protected cockpit/intent state, is denied."""
    keys = ("file_path", "notebook_path", "path")
    if tool_name == "Glob":
        # Glob matches its target via `pattern` as well as `path` (PRD-112 R1b / T-A6).
        return any(
            is_secret_path_or_glob(p) for p in tool_input_paths(tool_input, *keys, "pattern")
        )
    if tool_name == "Grep":
        # Grep's `glob` filter can target `.env*` / `*.pem` even when `path` is omitted or `~`.
        return any(is_secret_path_or_glob(p) for p in tool_input_paths(tool_input, *keys, "glob"))
    if tool_name in ("Read", "NotebookRead"):
        return any(is_secret_path_or_glob(p) for p in tool_input_paths(tool_input, *keys))
    if tool_name in ("Write", "Edit", "NotebookEdit", "MultiEdit"):
        return any(protected_path(p) for p in tool_input_paths(tool_input, *keys[:2]))
    return False


def classify_tool(
    tool_name: str,
    tool_input: dict[str, object] | None,
    *,
    allowed_skills: frozenset[str] | None = None,
    capture_gate: CaptureGate | None = None,
    confine: Confinement | None = None,
    pack: str | None = None,
    product: str | None = None,
    profile: str | None = None,
) -> Decision:
    """:func:`_classify_unguarded`, except that ANY exception (a parser bug, ``RecursionError``, a
    ``MemoryError``) is a ``deny``: a call this layer could not finish judging does not run."""
    try:
        return _classify_unguarded(
            tool_name,
            tool_input,
            allowed_skills=allowed_skills,
            capture_gate=capture_gate,
            confine=confine,
            pack=pack,
            product=product,
            profile=profile,
        )
    except Exception:  # noqa: BLE001 — fail closed on everything, including a bug in a checker
        return "deny"


def _classify_unguarded(
    tool_name: str,
    tool_input: dict[str, object] | None,
    *,
    allowed_skills: frozenset[str] | None = None,
    capture_gate: CaptureGate | None = None,
    confine: Confinement | None = None,
    pack: str | None = None,
    product: str | None = None,
    profile: str | None = None,
) -> Decision:
    """Return the policy decision for one tool call. Pure; safe to unit-test directly.

    ``confine`` (:class:`agent.path_confinement.Confinement`) confines a tenant run to its own workspace
    (MM9); ``None`` — the VPS and the cockpit — changes nothing (``test_permissions_golden.py`` pins it).

    ``capture_gate`` (a :class:`gtm_core.capture_manifest.CaptureGate`) scopes Firecrawl to a
    source-capture run's manifest. It is stateful (its cap counts allowed calls), so a call that
    passes a gate is the one place this function is not pure. ``None`` changes nothing.

    ``pack`` is the name of the pack the run executes. In a stage-only pack (:data:`STAGE_ONLY_PACKS`)
    a Bash call naming a promoting command (:data:`PROMOTING_COMMANDS`) is denied. ``None`` changes
    nothing, which is every interactive session and every other pack.
    """
    if destructive_refusal(tool_name, tool_input):
        return "deny"  # A1-R21: on every confinement, hosted or not, pack or not
    if capture_gate is not None and capture_gate.check(tool_name, tool_input) is not None:
        return "deny"
    if stage_only_refusal(pack, tool_name, tool_input, product, profile):
        return "deny"
    if hosted_promote_refusal(confine, tool_name, tool_input) is not None:
        return "deny"
    if (pack is not None and (_declares_a_product(tool_input) or _sets_email_tool(tool_input))) or (
        # TI-R14: any confinement, not only a workspace one, so the operator's confined spec_regen run
        # loses WebFetch too (stricter than hosted_promote_refusal's workspace_id test, by choice)
        (pack is not None or confine is not None) and tool_name == "WebFetch"
    ):
        return "deny"
    decision = _classify_tool(
        tool_name,
        tool_input,
        allowed_skills=allowed_skills,
        confined=confine is not None,
    )
    if confine is not None and decision != "deny" and refusal(tool_name, tool_input, confine):
        return "deny"
    return decision


def _classify_tool(
    tool_name: str,
    tool_input: dict[str, object] | None,
    *,
    allowed_skills: frozenset[str] | None = None,
    confined: bool = False,
) -> Decision:
    """The policy proper (see :func:`classify_tool`).

    ``allowed_skills`` is the caller's skill scope (SECURITY-SELF-ASSESSMENT
    residuals #11/#12): when set, a ``Skill`` invocation is allowed only for a
    skill in the set and DENIED otherwise — deactivating a pack in ``packs.toml``
    now blocks its skills at the tool layer, not just in the listing, and a skill
    priced above the workspace's entitlement is blocked the same way. ``None``
    preserves the pre-reachability behaviour exactly (``Skill`` escalates), so
    unscoped VPS/cockpit paths are byte-identical.
    """
    if not tool_name:
        return "escalate"
    if tool_name == "Skill":
        # Unscoped path (VPS cron + Telegram cockpit): every skill the plugin ships is reachable.
        # This MUST be an explicit allow. ``Skill`` is not in ``_ALWAYS_ALLOW``, so it used to fall
        # through to the catch-all ``escalate`` — which the cockpit turns into a deny plus a
        # "🛡 Blocked a tool the brain tried to use" notice. Since the CLI invokes every packaged
        # skill through this tool, that denied EVERY skill run (account-dossier, prospect,
        # solution-design, …) on the cockpit path; the brain's usual recovery was to Read the
        # SKILL.md and follow it by hand, which is why the failure surfaced as a blocked *Bash*
        # step rather than a blocked skill. Skills are in-repo, de-branded, and reviewed — they are
        # the product surface, not an escalation vector; the tools a skill then calls are still
        # classified individually by this same policy.
        if allowed_skills is None:
            return "allow"
        requested = ""
        if isinstance(tool_input, dict):
            requested = str(tool_input.get("skill") or tool_input.get("name") or "")
        # Plugin-scoped invocations arrive as "plugin:skill" — reachability is keyed
        # on the bare skill name (the packs' vocabulary).
        bare = requested.rsplit(":", 1)[-1]
        return "allow" if bare and bare in allowed_skills else "deny"
    if tool_name.startswith(_MCP_PREFIX):
        return _classify_mcp(tool_name)
    # Deny reads of secret material through the built-in read tools before the always-allow pass
    # (self-assessment §6.8). A `Read`/`Grep`/`Glob`/`NotebookRead` whose target is a secret path is
    # blocked; the exception set keeps committed `.env.example` templates readable.
    if _forbidden_file_target(tool_name, tool_input):
        return "deny"
    if tool_name == "Bash" or (
        tool_name == "Monitor" and isinstance(tool_input, dict) and "command" in tool_input
    ):
        command = tool_input.get("command", "") if isinstance(tool_input, dict) else ""
        # `str()` of a list or a number is not what the tool would run: a non-string command is denied
        return _classify_bash(command, confined=confined) if isinstance(command, str) else "deny"
    if tool_name in _ALWAYS_ALLOW:
        return "allow"
    # Unrecognised tool ⇒ fail closed; the run path decides deny vs deny+notify.
    return "escalate"
