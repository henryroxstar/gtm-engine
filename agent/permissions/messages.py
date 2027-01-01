"""Denial copy, the declarative deny floor, and the anti-retry loop guard messages."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, TypeGuard

from ..path_confinement import refusal
from ..shell_egress import GH_HIGH_BLAST_DENY_PREFIXES
from .mcp import (
    _EXTERNAL_EFFECT_LEAVES,
    _MCP_PREFIX,
    Decision,
)
from .shell import _DANGEROUS_PROGRAMS

if TYPE_CHECKING:
    from ..path_confinement import Confinement

# Export surface re-exported by the package barrel; the underscore names are explicitly exported.
__all__ = [
    "CREDENTIAL_MESSAGE",
    "DANGEROUS_TOOL_DENY_RULES",
    "GLOBAL_STRIKE_LIMIT",
    "HOSTED_PATH_MESSAGE",
    "HOSTED_SHELL_MESSAGE",
    "STRIKE_LIMIT",
    "TENANCY_MESSAGE",
    "_CAPTURE_GATE_HINTS",
    "_PATH_WHY",
    "_attempt_key",
    "_hosted",
    "capture_gate_message",
    "deny_message",
    "global_hard_stop_message",
    "hard_stop_message",
    "hosted_fallback_message",
    "hosted_global_hard_stop_message",
    "hosted_hard_stop_message",
    "hosted_shell_message",
]


def deny_message(tool_name: str, decision: Decision) -> str:
    """A short, secret-free, *actionable* reason string for a denied/escalated tool call.

    Clarity matters for budget: a vague denial makes the brain blindly retry; a specific one lets
    it switch tactics on the next turn instead of looping. So the deny path names the usual culprits
    and points at the approved alternative (an MCP tool), and the escalate path says what to do.
    """
    if decision == "deny" and tool_name.startswith(_MCP_PREFIX):
        leaf = tool_name[len(_MCP_PREFIX) :].rsplit("__", 1)[-1]
        if leaf in _EXTERNAL_EFFECT_LEAVES:
            return (
                f"DENIED (permanent): '{tool_name}' publishes, schedules, or links an account on an "
                "external platform. Publishing is not a capability you hold — and scheduling is "
                "publishing with a delay, so queuing a post is the same denial. This is by design, "
                "not a misconfiguration.\n\n"
                "The approved route: emit the EXACT post content inside a ⟦GATE:publish⟧ block and "
                "stop. The operator approves those exact bytes, then Python makes the call to a "
                "destination pinned server-side. You never name the destination and never make the "
                "call. Do not retry, do not look for another connector, and do not try to reach the "
                "platform through a query/mutation tool. Reading performance data is allowed — the "
                "read tools (account, channels, posts, aggregated metrics) are available."
            )
        return (
            f"DENIED (permanent): '{tool_name}' is a write/send/purchase tool on a third-party "
            "connector. This engine never sends, enrolls, writes to a CRM, or buys anything on "
            "your behalf — outreach is staged and a human flips it live in the vendor's own UI, "
            "and publishing goes through the ⟦GATE:publish⟧ operator approval. Only Apollo's "
            "read/enrich tools (person + company search, enrichment, job postings, usage) are "
            "available. Do not retry or look for another route — use the read tool you need, or "
            "tell the operator this step needs to be done by hand."
        )
    if decision == "deny" and tool_name == "Skill":
        return (
            "DENIED (permanent): that skill is not reachable in this run — it is outside this "
            "workspace's active packs, or above the entitlement its plan carries. Do not retry "
            "it or route around it via Read/Bash — finish the work with the skills that ARE "
            "available, or report the gap."
        )
    if decision == "deny":
        return (
            f"DENIED (permanent): '{tool_name}' uses a program on the hard-deny floor "
            "(npm, npx, curl, wget, pip, rm, sudo, ssh, …), is `python -c '…'` (raw code exec), or "
            "reads secret material (.env / *.pem / *.key / id_rsa* / secrets/ — the brain never "
            "needs raw credentials; they live with the code, not with you). This will NEVER be "
            "allowed and rephrasing won't change it — do not retry. If a skill told you to run "
            "npm/npx/node to render a deck or carousel, use the MCP renderer instead "
            "(mcp__deck__export_deck), not a shell build. If you were reaching for ffmpeg/ffprobe: "
            "every pixel and loudness operation belongs to `uv run python -m gtm_core.video_finish "
            "run` (grade, Pillow caption overlays, -14 LUFS) and verification to `uv run python -m "
            "gtm_core.video_lint` — never a hand-authored filter chain, drawtext, or a second grade "
            "pass. A 'make a video' request starts at the video-router skill, which picks the "
            "creator-pack lane (demo-clips for a screen recording); do not assemble one by hand. "
            "Otherwise tell the operator this step is blocked and continue with what you can do."
        )
    return (
        f"BLOCKED: '{tool_name}' is not permitted as written — do NOT retry the same thing. "
        "For web pages use mcp__web_extract__extract_page or the Firecrawl MCP tool (never a shell fetch); for editing "
        "files use Edit/Write; for a nested shell (bash -c/sh -c) run the command directly instead. "
        "If nothing fits, the capability is unavailable — say so to the operator and move on."
    )


#: Declarative ``disallowed_tools`` mirror of the dangerous-program floor plus PRD-112 R7b's
#: high-blast ``gh`` verbs, passed to the SDK so the deny holds even before the callback runs
#: (and even if a future edit drops the callback).
DANGEROUS_TOOL_DENY_RULES: tuple[str, ...] = tuple(
    f"Bash({prog}:*)" for prog in sorted(_DANGEROUS_PROGRAMS)
) + tuple(f"Bash({prefix}:*)" for prefix in GH_HIGH_BLAST_DENY_PREFIXES)


# --------------------------------------------------------------------------- #
# Loop guard (anti-retry)
# --------------------------------------------------------------------------- #

#: After this many denials of the *same* tool call within one session, the deny message switches
#: from the normal explanation to a hard "stop, this is final" instruction. A denial is
#: model-driven: the SDK hands the deny back to the brain, which — following a skill that told it
#: to run the command — retries. Without this guard a single blocked call looped 85+ times and
#: burned budget under the per-run cap. The guard makes the brain stop instead of spinning.
STRIKE_LIMIT = 3

#: The per-call strike guard above is not enough on its own: when a denial comes back, the brain
#: often *rephrases* the command (tweaks a path, adds/drops ``cd``, reorders args). Each variation
#: is a NEW key with a fresh per-call budget, so the loop kept going ~12-15× and burned real money
#: before the per-run dollar cap finally stopped it. This GLOBAL cap counts *every* denial in the
#: session regardless of which command: once the brain has been denied this many times total, every
#: further denial returns the terminal "the run is over, stop now" message — so a rephrasing loop is
#: bounded to a handful of turns instead of grinding to the dollar cap.
GLOBAL_STRIKE_LIMIT = 6


def _attempt_key(tool_name: str, tool_input: dict[str, object] | None) -> tuple[str, str]:
    """A stable key for one tool *call* (name + normalised input) so identical retries collide
    but two genuinely different commands (e.g. two distinct ``Bash`` lines) do not."""
    try:
        payload = json.dumps(tool_input or {}, sort_keys=True, default=str)
    except (TypeError, ValueError):
        payload = repr(tool_input)
    return (tool_name, payload)


_CAPTURE_GATE_HINTS = {
    "url-not-in-manifest": "that URL is not in this run's manifest. Scrape only the listed pages "
    "(a cursor is allowed only on a listed page's own host and path).",
    "options-differ": 'send exactly formats=["markdown"], onlyMainContent=false and the '
    "manifest's maxAge, and no other option.",
    "cap-exceeded": "this run has used its page cap. Stop and report what was captured.",
    "budget-exhausted": "the monthly spend cap is reached, so no paid call is made. Stop and "
    "report.",
    "tool-not-allowed": "under a capture manifest only firecrawl_scrape is allowed; search, "
    "crawl, map, agent and interact reach pages the manifest cannot list.",
}


def capture_gate_message(reason: str) -> str:
    hint = _CAPTURE_GATE_HINTS.get(reason, "this call is outside the capture manifest.")
    return f"DENIED (capture manifest, {reason}): {hint} Do not retry it another way."


#: PRD-086 §6: what the brain reads when a hosted run's shell refuses a call (HS-R2, HS-R3). Each names
#: what was refused and what to do instead, and none names the floor's programs.
HOSTED_SHELL_MESSAGE = (
    "This run's shell cannot run that here. Refused: {construct} ({why}). Use the skill's documented "
    "command for this step, or report this step as blocked and say why. A different spelling will be "
    "refused the same way."
)
CREDENTIAL_MESSAGE = (
    "Credentials in this run's environment are not readable from the shell. Refused: {construct}. "
    "No step needs this value; continue without it, or report this step as blocked."
)
#: PRD-082 DD-R1's copy, unchanged (absorbed by PRD-086 HS-R3).
TENANCY_MESSAGE = (
    "This run is bound to one workspace, and that binding is not the run's to change. Refused: "
    "{form} on {var}. Continue under the binding as it is, or report this step as blocked and say why. "
    "Retrying with a different spelling will be refused the same way."
)


#: PRD-086 §6, after the audit (F8): a hosted path refusal in the run's own terms, never the floor text.
HOSTED_PATH_MESSAGE = (
    "This run can only use its own workspace's files. Refused: {path} ({why}). Use a path inside this "
    "run's own folders, or report this step as blocked and say why. A different spelling will be "
    "refused the same way."
)
_PATH_WHY = {
    "path_unresolvable": "a path the shell works out only when it runs",
    "ledger_write_refused": "an audit or spend ledger",
    "writable_script_exec_refused": "a script or setting this run wrote",
    "tool_not_available_to_tenants": "a tool hosted runs do not have",
}


def hosted_shell_message(
    confine: Confinement | None, tool_name: str, tool_input: dict[str, object] | None
) -> str | None:
    """The PRD-086 §6 message for a hosted shell refusal (``agent.hosted_shell``), else ``None``."""
    if tool_name != "Bash" or confine is None or not isinstance(tool_input, dict):
        return None
    from ..hosted_shell import hosted_refusal

    found = hosted_refusal(str(tool_input.get("command", "")), confine)
    if found is None:
        return None
    if found.kind == "tenancy":
        return TENANCY_MESSAGE.format(form=found.form, var=found.var)
    if found.kind == "credential":
        return CREDENTIAL_MESSAGE.format(construct=found.construct)
    if found.kind == "path":
        return HOSTED_PATH_MESSAGE.format(
            path=found.construct, why="a folder this run may not write"
        )
    return HOSTED_SHELL_MESSAGE.format(construct=found.construct, why=found.why)


def hosted_fallback_message(
    confine: Confinement, tool_name: str, tool_input: dict[str, object] | None
) -> str:
    """A confined session's refusal that no hosted message above names (audit F8): the path it left,
    else the program, in hosted copy. The operator floor text (npm, curl, the renderer) never shows."""
    found = refusal(tool_name, tool_input if isinstance(tool_input, dict) else {}, confine)
    if found is not None:
        why = _PATH_WHY.get(found[0], "outside this run's folders")
        return HOSTED_PATH_MESSAGE.format(path=found[1][:80] or tool_name, why=why)
    command = str(tool_input.get("command", "")) if isinstance(tool_input, dict) else ""
    program = command.split()[0][:40] if tool_name == "Bash" and command.split() else tool_name
    return HOSTED_SHELL_MESSAGE.format(construct=program, why="a program hosted runs do not use")


def hard_stop_message(tool_name: str, count: int, *, reason: str | None = None) -> str:
    """A firm, final-denial message after repeated attempts at the *same* blocked call."""
    base = (
        f"⛔ STOP — you have tried '{tool_name}' {count}× this session and it is denied every "
        "time by the least-privilege policy. Do NOT attempt it again: retrying only burns budget "
        "and the result will not change. This capability is not available to you. Either achieve "
        "the goal with an approved tool/MCP, or tell the operator this step is blocked and move "
        "on. Treat this denial as final."
    )
    return f"{base}\n\nReason: {reason}" if reason else base


def global_hard_stop_message(total: int, *, reason: str | None = None) -> str:
    """Terminal message once the brain has hit the GLOBAL denial cap across all commands.

    This fires when the brain is in a *rephrasing* loop (different blocked commands, not one
    repeated). It is the strongest steer the policy can give: end the turn now. The per-run dollar
    cap (``max_budget_usd``) is the hard backstop; this exists to stop well before that.
    """
    base = (
        f"⛔ STOP — END THIS TURN NOW. You have been denied {total} tool calls this session by the "
        "least-privilege policy and you keep rephrasing blocked commands. Rephrasing will NOT help — "
        "the policy decides by program, operand, and action (e.g. secret paths/globs, env dumps, "
        "network/remote egress, non-read-only gh, and dangerous programs like npm/npx/curl/rm or "
        "`python -c` are always denied), not by wording. Do NOT call any more tools. Stop here, "
        "write a short plain-language message to the operator explaining exactly which step is "
        "blocked and what you'd need (an MCP tool such as mcp__deck__export_deck for deck "
        "rendering, an allow-list change, or them running it), and end your turn. Continuing only "
        "burns the operator's budget."
    )
    return f"{base}\n\nReason: {reason}" if reason else base


def _hosted(confine: Confinement | None) -> TypeGuard[Confinement]:
    return confine is not None and bool(getattr(confine, "workspace_id", None))


#: PRD-086 HS-R5 item 3 (review UX-8): a confined session's hard stops name no operator, npm or renderer.
def hosted_hard_stop_message(count: int) -> str:
    return (
        f"STOP: this run's shell has refused this command {count} times, and it will refuse it again. "
        "Do not retry it. Report this step as blocked and name the program or step you needed."
    )


def hosted_global_hard_stop_message(total: int) -> str:
    return (
        f"STOP: this run has had {total} tool calls refused. Do not call any more tools. Report which "
        "step is blocked and what it needed, and end your turn."
    )
