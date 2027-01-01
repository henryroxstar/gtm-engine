"""SDK-typed can_use_tool callbacks built lazily by the headless and cockpit run paths."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any, Protocol, cast

from .classify import classify_tool
from .destructive import (
    DESTRUCTIVE_MESSAGE,
    UNREADABLE_COMMAND_MESSAGE,
    destructive_refusal,
    unreadable_command,
)
from .ladder import (
    DenialLadder,
    _protected_state_message,
    deny_with_ladder,
)
from .mcp import Decision
from .messages import (
    GLOBAL_STRIKE_LIMIT,
    STRIKE_LIMIT,
    _attempt_key,
    deny_message,
    global_hard_stop_message,
    hard_stop_message,
)
from .refusal import command_refusal

if TYPE_CHECKING:
    from ..path_confinement import Confinement

# Export surface re-exported by the package barrel; the underscore names are explicitly exported.
__all__ = [
    "AskOperator",
    "BlockedToolNotifier",
    "CanUseTool",
    "_cockpit_denial_message",
    "_denied_after_error",
    "denied_after_error_message",
    "make_cockpit_can_use_tool",
    "make_headless_can_use_tool",
]

# --------------------------------------------------------------------------- #
# SDK-typed callbacks (built lazily by each run path)
# --------------------------------------------------------------------------- #

# can_use_tool signature: async (tool_name, tool_input, context) -> PermissionResult
CanUseTool = Callable[..., Awaitable[object]]
# notifier for the cockpit path: async (tool_name, tool_input, final) -> None
# ``final`` is True on the strike-limit notice (the brain has been told to stop), False on first.
BlockedToolNotifier = Callable[..., Awaitable[None]]
# operator ask for the cockpit approve-and-resume path (P1-6):
# async (tool_name, tool_input) -> True (approved) | False (declined) | None (timeout).
AskOperator = Callable[..., Awaitable[bool | None]]


class _CallbackAttrs(Protocol):
    """The policy markers a ``can_use_tool`` callback carries for the hooks that read them.

    Attached to the callback function object below; consumers read them with ``getattr`` (the
    cockpit callback sets no ``confine``), so this only types the assignment, not the call surface.
    """

    confine: Confinement | None
    classify_kw: dict[str, object]
    asks_on_escalate: bool


def denied_after_error_message(
    on_deny: Callable[[str, dict[str, object], Decision], None] | None,
    tool_name: str,
    tool_input: object,
) -> str:
    """When a judge raised: record an ordinary ``deny`` through ``on_deny`` (best effort) and return a
    message that names no internals (the callback's, and the PRD-086 hook's)."""
    try:
        if on_deny is not None:
            payload = cast(dict[str, object], tool_input) if isinstance(tool_input, dict) else {}
            on_deny(tool_name, payload, "deny")
    except Exception as exc:  # noqa: BLE001 — the record is best effort, not the decision; report loudly to logs and Sentry (PRD-113 M-R6)
        from gtm_core.observability import audit_write_failed

        audit_write_failed(exc, "permissions.gate.denied_after_error_message")
    return (
        "DENIED: this call could not be checked, so it was not run. Do not retry it; "
        "report the step as blocked."
    )


def _denied_after_error(
    on_deny: Callable[[str, dict[str, object], Decision], None] | None,
    tool_name: str,
    tool_input: object,
    deny_type: type,
) -> object:
    """The denial a callback returns when something in it raised (see the function above)."""
    return deny_type(message=denied_after_error_message(on_deny, tool_name, tool_input))


def make_headless_can_use_tool(
    on_deny: Callable[[str, dict[str, object], Decision], None] | None = None,
    *,
    allowed_skills: frozenset[str] | None = None,
    capture_gate: Any = None,
    confine: Any = None,
    pack: str | None = None,
    product: str | None = None,
    profile: str | None = None,
    ladder: DenialLadder | None = None,
) -> CanUseTool:
    """Callback for the unattended/cron path: allow known-safe, otherwise **deny** (fail closed).

    There is no human to ask, so ``escalate`` collapses to ``deny`` — but it returns a decision
    immediately, so the run never hangs (the old reason ``bypassPermissions`` existed). ``on_deny``
    is an optional sink for logging which calls were blocked. A per-callback strike counter swaps
    the deny text for a hard "stop" message after ``STRIKE_LIMIT`` retries of the same call, so a
    denied tool cannot loop and burn budget. ``allowed_skills`` scopes the
    ``Skill`` tool to the caller's reachable set — active packs ∩ entitlement on backend pack
    runs, entitlement alone on backend prompt runs — see :func:`classify_tool`. ``pack`` names the
    pack being run, so a stage-only pack is denied every promoting command (:data:`STAGE_ONLY_PACKS`).
    """
    from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny

    # PRD-086 HS-R5: the strike state, shared with a confined session's hook when the caller passes one
    ladder = ladder if ladder is not None else DenialLadder()

    async def _decide(tool_name: str, tool_input: dict[str, object], context: object) -> object:
        decision = classify_tool(
            tool_name,
            tool_input,
            allowed_skills=allowed_skills,
            capture_gate=capture_gate,
            confine=confine,
            pack=pack,
            product=product,
            profile=profile,
        )
        if decision == "allow":
            return PermissionResultAllow()
        message = deny_with_ladder(
            ladder,
            on_deny,
            tool_name,
            tool_input,
            decision,
            allowed_skills=allowed_skills,
            capture_gate=capture_gate,
            confine=confine,
            pack=pack,
            product=product,
            profile=profile,
        )
        return PermissionResultDeny(message=message)

    async def _cb(tool_name: str, tool_input: dict[str, object], context: object) -> object:
        try:
            return await _decide(tool_name, tool_input, context)
        except Exception:  # noqa: BLE001 — a call that could not be judged is denied, and recorded
            return _denied_after_error(on_deny, tool_name, tool_input, PermissionResultDeny)

    cb = cast(_CallbackAttrs, _cb)
    cb.confine = confine  # read by HS-R9's backstop (audit F6)
    cb.classify_kw = {  # read by OP-R1's operator verdict hook
        "allowed_skills": allowed_skills,
        "capture_gate": capture_gate,
        "confine": confine,
        "pack": pack,
        "product": product,
        "profile": profile,
    }
    cb.asks_on_escalate = False
    return _cb


def _cockpit_denial_message(
    tool_name: str,
    tool_input: Any,
    decision: Decision,
    *,
    hit_global: bool,
    total_denials: int,
    count: int,
    asked: bool,
) -> str:
    """Pick the cockpit callback's denial text: caps first, then ask decline, floor, refusal, or protected state."""
    shell_ref = command_refusal(tool_name, tool_input)
    if hit_global:
        return global_hard_stop_message(
            total_denials, reason=shell_ref.message if shell_ref is not None else None
        )
    if count >= STRIKE_LIMIT:
        return hard_stop_message(
            tool_name, count, reason=shell_ref.message if shell_ref is not None else None
        )
    if asked:
        return (
            f"DENIED: the operator was asked to approve '{tool_name}' and did not "
            "(declined, or no response before the timeout). Do not retry it — continue "
            "with an approved tool, or report this step as blocked and move on."
        )
    if unreadable_command(tool_name, tool_input):
        return UNREADABLE_COMMAND_MESSAGE
    if destructive_refusal(tool_name, tool_input):
        return DESTRUCTIVE_MESSAGE
    if shell_ref is not None:
        return shell_ref.message
    if (protected := _protected_state_message(tool_name, tool_input)) is not None:
        return protected
    return deny_message(tool_name, decision)


def make_cockpit_can_use_tool(
    notify: BlockedToolNotifier,
    *,
    on_deny: Callable[[str, dict[str, object], Decision], None] | None = None,
    ask: AskOperator | None = None,
) -> CanUseTool:
    """Callback for the Telegram path: allow known-safe, deny dangerous, **notify on escalate**.

    An unrecognised (escalated) tool is denied AND surfaced to the operator, so a blocked call is
    visible rather than silent. A per-callback strike counter does two things: (1) after
    ``STRIKE_LIMIT`` retries of the same call the deny text becomes a hard "stop" instruction so
    the brain stops looping; (2) the operator is notified only on the **first** escalation and
    **once** at the strike limit — never on every retry (that was the 85-message spam).

    ``on_deny`` is the observability sink (→ ``denials.jsonl`` via ``agent.denial_log``); it fires
    on every denial and never changes the decision.

    ``ask`` (P1-6 approve-and-resume) restores the interactive "Ask" tier for the **escalate class
    only**: on the first attempt of a distinct escalated call the operator is asked inline —
    ``True`` allows it (remembered for identical calls this session), ``False``/``None``
    (decline/timeout) falls through to the normal deny path. The dangerous-program floor and
    secret reads are never askable, and asking stops once the global loop guard has tripped.
    ``ask=None`` (the default, and whenever ``APPROVE_RESUME_ENABLED`` is off) preserves the
    prior deny+notify behaviour exactly.
    """
    from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny

    attempts: dict[tuple[str, str], int] = {}
    totals = {"denials": 0, "global_notified": 0}  # session-wide denial count + notify-once flag
    approved_keys: set[tuple[str, str]] = set()  # operator-approved calls (this session)

    async def _decide(tool_name: str, tool_input: dict[str, object], context: object) -> object:
        decision = classify_tool(tool_name, tool_input)
        if decision == "allow":
            return PermissionResultAllow()
        key = _attempt_key(tool_name, tool_input)
        if key in approved_keys:
            # The operator already approved this exact call this session — a repeat
            # (e.g. a skill re-running an approved step) does not re-ask or re-count.
            return PermissionResultAllow()
        count = attempts[key] = attempts.get(key, 0) + 1
        # Approve-and-resume: only escalate is askable, only on the first attempt of a
        # distinct call, and never after the global loop guard has tripped.
        asked = False
        if (
            ask is not None
            and decision == "escalate"
            and count == 1
            and totals["denials"] < GLOBAL_STRIKE_LIMIT
        ):
            asked = True
            try:
                approved = await ask(tool_name, tool_input or {})
            except Exception:  # noqa: BLE001 — a broken ask path must fail closed, not crash
                approved = None
            if approved is True:
                approved_keys.add(key)
                attempts[key] = 0  # a granted ask is not a strike
                return PermissionResultAllow()
        totals["denials"] += 1
        shell_ref = command_refusal(tool_name, tool_input)
        from agent.denial_log import ShellDenial

        denial_payload: dict[str, object] = (
            ShellDenial(
                tool_input or {},
                reason=shell_ref.code.value,
                reason_message=shell_ref.message,
            )
            if shell_ref is not None
            else (tool_input or {})
        )
        if on_deny is not None:
            try:
                on_deny(tool_name, denial_payload, decision)
            except Exception as exc:  # noqa: BLE001 — observability must never change the decision; report loudly to logs and Sentry (PRD-113 M-R6)
                from gtm_core.observability import audit_write_failed

                audit_write_failed(exc, "permissions.gate.make_cockpit_can_use_tool")
        hit_global = totals["denials"] >= GLOBAL_STRIKE_LIMIT
        # Notify the operator: on the first escalation of a command, once when it crosses the
        # per-command strike limit (including a PRD-112 refusal stop, never on a one-off deny),
        # and exactly once when the session crosses the GLOBAL cap — the rephrasing-loop signal,
        # which fires regardless of decision type (under the denylist the real loops are ``deny``
        # on npm/npx/`python -c`, not ``escalate``). After the global notice we go fully silent
        # (the brain has been told to end the turn). The dangerous-floor ``deny`` path stays silent
        # for one-offs (it never spammed); the strike/global caps are the loop safety net.
        if totals["global_notified"]:
            notify_now = False
        else:
            # An ask WAS this call's operator-facing notice — don't double-message.
            notify_now = (decision == "escalate" and count in (1, STRIKE_LIMIT) and not asked) or (
                shell_ref is not None and count == STRIKE_LIMIT
            )
            if hit_global:
                totals["global_notified"] = 1
                notify_now = True
        if notify_now:
            try:
                await notify(tool_name, denial_payload, hit_global or count >= STRIKE_LIMIT)
            except Exception:  # noqa: BLE001 — a failed notice must not change the (deny) decision
                pass  # nosec B110 — swallow-and-continue is intentional here, not a missed error
        message = _cockpit_denial_message(
            tool_name,
            tool_input,
            decision,
            hit_global=hit_global,
            total_denials=totals["denials"],
            count=count,
            asked=asked,
        )
        return PermissionResultDeny(message=message)

    async def _cb(tool_name: str, tool_input: dict[str, object], context: object) -> object:
        try:
            return await _decide(tool_name, tool_input, context)
        except Exception:  # noqa: BLE001 — a call that could not be judged is denied, and recorded
            return _denied_after_error(on_deny, tool_name, tool_input, PermissionResultDeny)

    cb = cast(_CallbackAttrs, _cb)
    cb.classify_kw = {}  # read by OP-R1's operator verdict hook
    cb.asks_on_escalate = True
    return _cb
