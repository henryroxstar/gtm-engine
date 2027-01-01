"""One verdict per confined session, held at ``PreToolUse`` as well as at ``can_use_tool`` (PRD-086 HS-R5).

The CLI decides some tool calls without asking the permission callback (the repo's own probe shows the
``Agent`` launch never reaches it, ``agent/subagent_limit.py``), and the CLI version moves every week. So a
confined session's policy is judged twice over, from ONE object built once per session:

* :attr:`HostedVerdict.can_use_tool`, the headless callback, for every call the CLI asks about;
* :meth:`HostedVerdict.matchers`, one ``PreToolUse`` hook that polices a closed set
  (:func:`polices`): ``Bash`` and any tool carrying a ``command``, the file tools when the input names a
  path, and ``Grep``/``Glob`` when the input names a ``path``. It denies exactly when ``classify_tool``
  would, and otherwise answers ``{}``, **never** an allow, so it can never skip a check the callback makes.
  ``Agent``/``Task`` (``subagent_limit``'s hook), path-less ``Grep``/``Glob`` (they search the run's own
  cwd), ``Skill``, ``TodoWrite``, ``WebFetch`` and every MCP tool get no decision from it.

Both halves share one :class:`agent.permissions.DenialLadder` and one ``denied`` sink, so a call is
counted and recorded once whichever half refuses it (``permissions.deny_with_ladder``). A hook that times
out blocks the call on the pinned CLI (2.1.301: "the tool call was not executed") without reaching the
callback, so it writes no ``denied`` row and does not advance the ladder: a CLI-side residual (audit F7).

Tools the CLI runs without asking either half are not given to a tenant session at all
(:data:`TENANT_DISALLOWED_TOOLS`, audit F4/F5), and the session is built only with a callback confined
to its own workspace (:func:`refuse_unconfined_tenant`, audit F6).
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from . import permissions
from .permissions.secret_paths import is_secret_path_or_glob

logger = logging.getLogger(__name__)

#: The file tools the hook polices when their input names a path.
PATH_TOOLS = frozenset({"Read", "Write", "Edit", "MultiEdit", "NotebookEdit", "NotebookRead"})
SEARCH_TOOLS = frozenset({"Grep", "Glob"})


def polices(tool_name: str, tool_input: Any) -> bool:
    """Whether the hook judges this call (``HOOK_POLICED``, PRD-086 HS-R5 item 2)."""
    inp = tool_input if isinstance(tool_input, dict) else {}
    if tool_name == "Bash" or "command" in inp:
        return True
    if tool_name in PATH_TOOLS:
        return any(
            isinstance(inp.get(k), str) and inp[k] for k in ("file_path", "notebook_path", "path")
        )
    if tool_name in SEARCH_TOOLS:
        if isinstance(inp.get("path"), str) and bool(inp["path"]):
            return True
        target_key = "pattern" if tool_name == "Glob" else "glob"
        target = inp.get(target_key)
        return (
            isinstance(target, str)
            and bool(target)
            and (is_secret_path_or_glob(target) or target.startswith(("/", "~")) or ".." in target)
        )
    return False


#: Built-in CLI tools a tenant session is never given (PRD-086 HS-R5 item 5, audit F4/F5). Measured on
#: the CLI this repo pins (2.1.301, 2026-11-17): each runs WITHOUT asking ``can_use_tool`` (``Workflow``
#: and ``ExitPlanMode`` are asked, and are here because no pack needs them), and none is used by a pack
#: skill. ``CronCreate`` planted a recurring prompt outside the write root that later runs obeyed;
#: ``EnterWorktree`` moved the session out of its tree; ``SendMessage``/``ListAgents`` reach other
#: sessions; the MCP resource tools read a server's resources unjudged. The last three are not offered
#: on that CLI today and are named so a CLI bump that turns them on cannot hand them to a tenant.
TENANT_DISALLOWED_TOOLS = (
    "CronCreate",
    "CronDelete",
    "CronList",
    "ScheduleWakeup",
    "EnterWorktree",
    "ExitWorktree",
    "EnterPlanMode",
    "ExitPlanMode",
    "SendMessage",
    "ListAgents",
    "ReportFindings",
    "Workflow",
    "ListMcpResourcesTool",
    "ReadMcpResourceTool",
    "ReadMcpResourceDirTool",
    "Monitor",
    "PushNotification",
    "RemoteTrigger",
)
#: The built-in tools a tenant session IS offered on that CLI (MCP tools come from its own servers).
#: ``Agent`` and ``Skill`` run without the callback too: ``agent/subagent_limit.py``'s hook and the SDK's
#: ``skills=`` list police them. The ``Task*`` tools keep the session's own to-do list and touch nothing
#: outside it (a stated residual). HS-T22d holds this against the real CLI.
TENANT_TOOLS = frozenset(
    {
        "Agent",
        "AskUserQuestion",
        "Bash",
        "Edit",
        "NotebookEdit",
        "Read",
        "Skill",
        "TaskCreate",
        "TaskGet",
        "TaskList",
        "TaskStop",
        "TaskUpdate",
        "WebFetch",
        "WebSearch",
        "Write",
    }
)


def disallowed_tools(cfg, hosted_workspace: bool) -> list[str]:
    """``build_agent_options``' ``disallowed_tools``: the shell deny floor, plus
    :data:`TENANT_DISALLOWED_TOOLS` for a tenant session (hosted, or a workspace-scoped config)."""
    rules = list(permissions.DANGEROUS_TOOL_DENY_RULES)
    if hosted_workspace or not getattr(cfg, "persist_sessions", True):
        rules += TENANT_DISALLOWED_TOOLS
    return rules


def refuse_unconfined_tenant(cfg, hosted_workspace: bool, cwd, confine=None) -> None:
    """PRD-086 HS-R9 item 1: a tenant session is built only confined to its own workspace tree, and
    (audit F6) only with a callback confined to that same workspace: the flags alone are not enough."""
    if getattr(cfg, "persist_sessions", True):
        return
    tree = Path(cfg.content_root).parent.resolve()
    if not (
        hosted_workspace
        and cwd is not None
        and Path(cwd).resolve().is_relative_to(tree)
        and getattr(confine, "workspace_id", None) == tree.name
    ):
        raise ValueError("a tenant run needs its workspace confinement (HS-R9)")


def session_callback(cfg, hosted_workspace: bool, cwd, hosted_verdict, can_use_tool):
    """``build_agent_options``' callback: refuse an unconfined tenant session (HS-R9 item 1), then take
    the callback from the session's verdict when it has one (HS-R5), never beside a second callback."""
    if hosted_verdict is not None and can_use_tool is not None:
        raise ValueError("pass hosted_verdict or can_use_tool, not both")
    confine = (
        hosted_verdict.confine
        if hosted_verdict is not None
        else getattr(can_use_tool, "confine", None)
    )
    refuse_unconfined_tenant(cfg, hosted_workspace, cwd, confine)
    return can_use_tool if hosted_verdict is None else hosted_verdict.can_use_tool


def for_confined_session(cfg, profile: str, confine, pack, product, allowed_skills):
    """A :class:`HostedVerdict` for a session confined to a workspace (``confine.workspace_id``), else
    ``None``: the operator's confined ``spec_regen`` (no workspace) keeps its callback alone."""
    if confine is None or not getattr(confine, "workspace_id", None):
        return None
    return HostedVerdict(
        cfg, profile, confine=confine, pack=pack, product=product, allowed_skills=allowed_skills
    )


class HostedVerdict:
    """The confined session's one verdict: its classify inputs, one ladder and one ``denied`` sink."""

    def __init__(
        self,
        cfg,
        profile: str,
        *,
        confine,
        pack: str | None = None,
        product: str | None = None,
        allowed_skills: frozenset[str] | None = None,
        on_deny=None,
    ) -> None:
        if on_deny is None:
            from .denial_log import make_denial_sink

            on_deny = make_denial_sink(cfg, profile, "hosted-verdict")
        self._kw = {
            "confine": confine,
            "pack": pack,
            "product": product,
            "profile": profile,
            "allowed_skills": allowed_skills,
        }
        self.confine = confine
        self.ladder = permissions.DenialLadder()
        self.on_deny = on_deny
        self.can_use_tool = permissions.make_headless_can_use_tool(
            on_deny=on_deny, ladder=self.ladder, **self._kw
        )
        self._matcher = None

    async def hook(self, input_data: Any, tool_use_id: str | None, context: Any) -> Any:
        data = input_data if isinstance(input_data, dict) else {}
        name = str(data.get("tool_name") or "")
        tool_input = data.get("tool_input")
        tool_input = tool_input if isinstance(tool_input, dict) else {}
        if not polices(name, tool_input):
            return {}
        try:
            decision = permissions.classify_tool(name, tool_input, **self._kw)
            if decision == "allow":
                return {}  # never an allow: the callback still judges what the hook passes
            message = permissions.deny_with_ladder(
                self.ladder, self.on_deny, name, tool_input, decision, **self._kw
            )
        except Exception:  # noqa: BLE001 — a call the hook could not judge is denied, and recorded
            message = permissions.denied_after_error_message(self.on_deny, name, tool_input)
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": message,
            }
        }

    def matchers(self) -> list:
        """The one ``PreToolUse`` entry (every tool; :func:`polices` narrows it)."""
        if self._matcher is None:
            from claude_agent_sdk import HookMatcher

            self._matcher = HookMatcher(matcher=None, hooks=[self.hook])
        return [self._matcher]
