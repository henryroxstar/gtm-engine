"""Least-privilege tool policy for the brain (replaces ``bypassPermissions``).

Phase 0 ran the SDK with ``permission_mode="bypassPermissions"`` — every tool call
auto-approved, including ``Bash``/``Write`` on the VPS. Measured against the repo's own
frameworks that is a least-privilege hole: OWASP **ASI02** (Tool Misuse), **ASI05**
(Unexpected Code Execution), NIST **AC-6** (Least Privilege), AIRQ **D-02/D-03**
(Execution Isolation / Action Controls).

This module is the **authoritative, code-level policy**. It is intentionally pure (no
``claude-agent-sdk`` import in the classifier) so it imports anywhere and is unit-tested
directly. The SDK-typed callbacks at the bottom are thin wrappers built lazily by the two
run paths:

  - **Headless / cron** (no human reachable): unknown ⇒ **deny** (fail closed, never hang).
  - **Telegram cockpit** (human reachable): unknown ⇒ deny **and notify the operator**.
    When the operator arms approve-and-resume (``APPROVE_RESUME_ENABLED``, default off), an
    **escalated** call becomes an inline Approve/Deny ask instead: approve runs it (and is
    remembered for identical calls this session), decline or timeout denies — fail closed.
    Only the escalate class is askable; the dangerous-program floor and secret reads are
    never one approval away.

The classifier returns one of three decisions:

  - ``"allow"``    — a known-safe tool (read/search/todo, writes inside the workspace, an MCP tool
                     from an in-repo worker — that egress is already constrained + pinned), or a
                     Bash command not on the dangerous-program deny list. **Exception:** a hosted
                     third-party connector we do not author (today: Apollo) is allowlisted per tool
                     instead, since the vendor — not this repo — decides what its surface exposes.
  - ``"deny"``     — a dangerous shell/process-exec vector (the ASI05 floor). Mirrored as
                     declarative ``deny`` rules in ``.claude/settings.json`` and as
                     ``disallowed_tools`` so the floor holds even if a callback is misconfigured.
  - ``"escalate"`` — nested shells (_NESTED_SHELLS: bash/sh/zsh/dash/ash/ksh/csh/tcsh/fish); the path
                     decides (cron denies, cockpit denies + notifies).

Design note: ``Bash`` uses a **denylist** model. Anything not in ``_DANGEROUS_PROGRAMS`` and not
a nested shell is allowed — blocking unrecognised programs only breaks legitimate skill scripts
without adding meaningful security, since the real exfiltration/destruction vectors (rm, curl,
wget, sudo, ssh, etc.) are all explicitly denied. ``python -c '...'``, heredoc ``-``, and arbitrary
module invocations (``-m timeit``, ``-m trace``, ``-m profile``, etc.) are denied because they are
arbitrary code execution wearing a safe program name.
"""

from .classify import (
    _classify_tool as _classify_tool,
)
from .classify import (
    _classify_unguarded as _classify_unguarded,
)
from .classify import (
    _forbidden_file_target as _forbidden_file_target,
)
from .classify import (
    classify_tool as classify_tool,
)
from .contexts import (
    _dnc_context as _dnc_context,
)
from .contexts import (
    _email_context as _email_context,
)
from .contexts import (
    _publish_context as _publish_context,
)
from .contexts import (
    dnc_context as dnc_context,
)
from .contexts import (
    email_context as email_context,
)
from .contexts import (
    in_dnc_context as in_dnc_context,
)
from .contexts import (
    in_email_context as in_email_context,
)
from .contexts import (
    in_publish_context as in_publish_context,
)
from .contexts import (
    publish_context as publish_context,
)
from .destructive import (
    DESTRUCTIVE_COMMANDS as DESTRUCTIVE_COMMANDS,
)
from .destructive import (
    DESTRUCTIVE_MESSAGE as DESTRUCTIVE_MESSAGE,
)
from .destructive import (
    UNREADABLE_COMMAND_MESSAGE as UNREADABLE_COMMAND_MESSAGE,
)
from .destructive import (
    _shell_command as _shell_command,
)
from .destructive import (
    destructive_command as destructive_command,
)
from .destructive import (
    destructive_refusal as destructive_refusal,
)
from .destructive import (
    unreadable_command as unreadable_command,
)
from .gate import (
    AskOperator as AskOperator,
)
from .gate import (
    BlockedToolNotifier as BlockedToolNotifier,
)
from .gate import (
    CanUseTool as CanUseTool,
)
from .gate import (
    _cockpit_denial_message as _cockpit_denial_message,
)
from .gate import (
    _denied_after_error as _denied_after_error,
)
from .gate import (
    denied_after_error_message as denied_after_error_message,
)
from .gate import (
    make_cockpit_can_use_tool as make_cockpit_can_use_tool,
)
from .gate import (
    make_headless_can_use_tool as make_headless_can_use_tool,
)
from .ladder import (
    DenialLadder as DenialLadder,
)
from .ladder import (
    _mentions_protected_only as _mentions_protected_only,
)
from .ladder import (
    _protected_state_message as _protected_state_message,
)
from .ladder import (
    deny_with_ladder as deny_with_ladder,
)
from .mcp import (
    _ALWAYS_ALLOW as _ALWAYS_ALLOW,
)
from .mcp import (
    _APOLLO_READ_TOOLS as _APOLLO_READ_TOOLS,
)
from .mcp import (
    _ENROLL_PREFIXES as _ENROLL_PREFIXES,
)
from .mcp import (
    _EXTERNAL_EFFECT_LEAVES as _EXTERNAL_EFFECT_LEAVES,
)
from .mcp import (
    _FIRECRAWL_TOOLS as _FIRECRAWL_TOOLS,
)
from .mcp import (
    _MCP_CONNECTOR_ALLOWLISTS as _MCP_CONNECTOR_ALLOWLISTS,
)
from .mcp import (
    _MCP_PREFIX as _MCP_PREFIX,
)
from .mcp import (
    _REAP_PUBLISH_LEAVES as _REAP_PUBLISH_LEAVES,
)
from .mcp import (
    _SALESHANDY_DNC_LEAVES as _SALESHANDY_DNC_LEAVES,
)
from .mcp import (
    _SALESHANDY_ENROLL_LEAVES as _SALESHANDY_ENROLL_LEAVES,
)
from .mcp import (
    _SEND_STATE_PREFIXES as _SEND_STATE_PREFIXES,
)
from .mcp import (
    _SEQUENCER_NEVER_PREFIXES as _SEQUENCER_NEVER_PREFIXES,
)
from .mcp import (
    Decision as Decision,
)
from .mcp import (
    _classify_mcp as _classify_mcp,
)
from .messages import (
    _CAPTURE_GATE_HINTS as _CAPTURE_GATE_HINTS,
)
from .messages import (
    _PATH_WHY as _PATH_WHY,
)
from .messages import (
    CREDENTIAL_MESSAGE as CREDENTIAL_MESSAGE,
)
from .messages import (
    DANGEROUS_TOOL_DENY_RULES as DANGEROUS_TOOL_DENY_RULES,
)
from .messages import (
    GLOBAL_STRIKE_LIMIT as GLOBAL_STRIKE_LIMIT,
)
from .messages import (
    HOSTED_PATH_MESSAGE as HOSTED_PATH_MESSAGE,
)
from .messages import (
    HOSTED_SHELL_MESSAGE as HOSTED_SHELL_MESSAGE,
)
from .messages import (
    STRIKE_LIMIT as STRIKE_LIMIT,
)
from .messages import (
    TENANCY_MESSAGE as TENANCY_MESSAGE,
)
from .messages import (
    _attempt_key as _attempt_key,
)
from .messages import (
    _hosted as _hosted,
)
from .messages import (
    capture_gate_message as capture_gate_message,
)
from .messages import (
    deny_message as deny_message,
)
from .messages import (
    global_hard_stop_message as global_hard_stop_message,
)
from .messages import (
    hard_stop_message as hard_stop_message,
)
from .messages import (
    hosted_fallback_message as hosted_fallback_message,
)
from .messages import (
    hosted_global_hard_stop_message as hosted_global_hard_stop_message,
)
from .messages import (
    hosted_hard_stop_message as hosted_hard_stop_message,
)
from .messages import (
    hosted_shell_message as hosted_shell_message,
)
from .promote import (
    _BRANDKIT_MODULE as _BRANDKIT_MODULE,
)
from .promote import (
    _BRANDKIT_SET_RE as _BRANDKIT_SET_RE,
)
from .promote import (
    _EXPANSION_RE as _EXPANSION_RE,
)
from .promote import (
    _JUDGMENT_NAME_COPY as _JUDGMENT_NAME_COPY,
)
from .promote import (
    _JUDGMENT_VERB_COPY as _JUDGMENT_VERB_COPY,
)
from .promote import (
    _PLAIN_MODULE_RE as _PLAIN_MODULE_RE,
)
from .promote import (
    HOSTED_BRAND_COPY as HOSTED_BRAND_COPY,
)
from .promote import (
    HOSTED_KNOWLEDGE_COPY as HOSTED_KNOWLEDGE_COPY,
)
from .promote import (
    HOSTED_ONBOARD_COPY as HOSTED_ONBOARD_COPY,
)
from .promote import (
    HOSTED_PRODUCT_COPY as HOSTED_PRODUCT_COPY,
)
from .promote import (
    HOSTED_SETTINGS_COPY as HOSTED_SETTINGS_COPY,
)
from .promote import (
    IN_RUN_WRITERS as IN_RUN_WRITERS,
)
from .promote import (
    JUDGMENT_PROMOTES as JUDGMENT_PROMOTES,
)
from .promote import (
    PROMOTING_COMMANDS as PROMOTING_COMMANDS,
)
from .promote import (
    STAGE_ONLY_PACKS as STAGE_ONLY_PACKS,
)
from .promote import (
    _copy as _copy,
)
from .promote import (
    _glued_module as _glued_module,
)
from .promote import (
    _names_table_command as _names_table_command,
)
from .promote import (
    _unnamed_module as _unnamed_module,
)
from .promote import (
    _verb as _verb,
)
from .promote import (
    _verbs as _verbs,
)
from .promote import (
    hosted_promote_message as hosted_promote_message,
)
from .promote import (
    hosted_promote_refusal as hosted_promote_refusal,
)
from .promote import (
    promoting_command as promoting_command,
)
from .refusal import (
    SECRET_ROOTS as SECRET_ROOTS,
)
from .refusal import (
    Refusal as Refusal,
)
from .refusal import (
    ShellRefusal as ShellRefusal,
)
from .refusal import (
    command_refusal as command_refusal,
)
from .refusal import (
    shell_refusal as shell_refusal,
)
from .secret_paths import (
    SECRET_BASENAMES as SECRET_BASENAMES,
)
from .secret_paths import (
    is_secret_glob as is_secret_glob,
)
from .secret_paths import (
    is_secret_path as is_secret_path,
)
from .shell import (
    _ASSIGNMENT_RE as _ASSIGNMENT_RE,
)
from .shell import (
    _DANGEROUS_PROGRAMS as _DANGEROUS_PROGRAMS,
)
from .shell import (
    _FILE_READ_PROGRAMS as _FILE_READ_PROGRAMS,
)
from .shell import (
    _NESTED_SHELLS as _NESTED_SHELLS,
)
from .shell import (
    _PYTHON_ARBITRARY_MODULES as _PYTHON_ARBITRARY_MODULES,
)
from .shell import (
    _SECRET_PATH_EXCEPTIONS as _SECRET_PATH_EXCEPTIONS,
)
from .shell import (
    _SECRET_PATH_RE as _SECRET_PATH_RE,
)
from .shell import (
    _WRAPPER_PROGRAMS as _WRAPPER_PROGRAMS,
)
from .shell import (
    _classify_bash as _classify_bash,
)
from .shell import (
    _env_splits_a_string as _env_splits_a_string,
)
from .shell import (
    _is_arbitrary_python_args as _is_arbitrary_python_args,
)
from .shell import (
    _is_python_program as _is_python_program,
)
from .shell import (
    _is_secret_path as _is_secret_path,
)
from .shell import (
    _segment_program as _segment_program,
)
from .shell import (
    _segment_reads_secret as _segment_reads_secret,
)
from .shell import (
    _segment_redirects_from_secret as _segment_redirects_from_secret,
)
from .shell import (
    _segment_tokens as _segment_tokens,
)
from .stage_only import (
    _FILE_WRITE_TOOLS as _FILE_WRITE_TOOLS,
)
from .stage_only import (
    _STAGE_ONLY_NAME as _STAGE_ONLY_NAME,
)
from .stage_only import (
    _STAGE_ONLY_NO_WRITE_SEGMENTS as _STAGE_ONLY_NO_WRITE_SEGMENTS,
)
from .stage_only import (
    _STAGE_ONLY_REQUIRED as _STAGE_ONLY_REQUIRED,
)
from .stage_only import (
    _STAGE_ONLY_SHELL_SYNTAX as _STAGE_ONLY_SHELL_SYNTAX,
)
from .stage_only import (
    _STAGE_ONLY_SLUG as _STAGE_ONLY_SLUG,
)
from .stage_only import (
    _STAGE_ONLY_SOURCE_FILES as _STAGE_ONLY_SOURCE_FILES,
)
from .stage_only import (
    STAGE_ONLY_BASH as STAGE_ONLY_BASH,
)
from .stage_only import (
    STAGE_ONLY_MESSAGE as STAGE_ONLY_MESSAGE,
)
from .stage_only import (
    _declares_a_product as _declares_a_product,
)
from .stage_only import (
    _sets_email_tool as _sets_email_tool,
)
from .stage_only import (
    _stage_only_options as _stage_only_options,
)
from .stage_only import (
    _stage_only_parse as _stage_only_parse,
)
from .stage_only import (
    _stage_only_value_ok as _stage_only_value_ok,
)
from .stage_only import (
    _writes_outside_the_intake_folder as _writes_outside_the_intake_folder,
)
from .stage_only import (
    stage_only_bash_allowed as stage_only_bash_allowed,
)
from .stage_only import (
    stage_only_refusal as stage_only_refusal,
)
