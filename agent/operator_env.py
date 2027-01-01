"""What an operator brain's CLI (Telegram cockpit, scheduled and CLI runs) may inherit from its parent.

The operator shell check allows any program it does not name (#860), so every variable in the CLI's
environment is one prompt injection away from leaving the box. The secrets that authorize an external
effect (publish, reply send, sequencer enrolment) are read by Python dispatchers in the parent process,
and MCP servers get their keys through their own explicit ``env`` (agent/mcp_config.py), so the CLI
needs none of them. It gets every secret-shaped variable blanked, by the same shape rule the hosted
scrub uses (gtm_core.secret_names), except:

- the CLI's own ``ANTHROPIC_*`` / ``CLAUDE_*`` (it cannot talk to the model without them), and
- :data:`OPERATOR_SHELL_KEEP`, the keys a skill script started from the brain's shell reads itself.

Allowlist, not denylist: a secret added to the environment tomorrow is withheld until someone adds
it here on purpose. Hosted runs keep their own, stricter scrub (``agent.session._tenant_env``).
"""

from __future__ import annotations

from collections.abc import Mapping

from gtm_core import keyed_hash
from gtm_core.secret_names import (
    _ALSO_SECRET,
    _CLI_OWN_PREFIXES,
    _SECRET_NAME,
    _URL_WITH_PASSWORD,
    WITHHELD_ENV,
)

#: Keys a skill script run from the operator brain's shell reads from its own environment, each with
#: its reader. Adding one hands it to every operator brain shell: name the reader, and prefer giving
#: the reader an MCP server with its own ``env`` instead.
#: PRD-112 R8 (2026-12-10): ``R2_ACCESS_KEY_ID`` and ``R2_SECRET_ACCESS_KEY`` were removed from
#: this keep-list so cross-tenant object-storage keys never enter the operator shell (not even under
#: residual D-E's written-and-run script path); R2 stays in backend/worker/MCP server processes.
OPERATOR_SHELL_KEEP = frozenset(
    {
        "FIRECRAWL_API_KEY",  # gtm_core/ingest.py, events-tracker script, plugin/.mcp.json `${...}`
        "THEIRSTACK_API_KEY",  # gtm_core/signal_events/providers.py
        "SENTRY_DSN",  # gtm_core/observability.py: a CLI's own error reporting (ingest-only)
    }
)

#: Blanked even when unset, so a value the parent sets later can never reach the CLI (PRD-089 OP-R5 item 6).
_ALWAYS_BLANK = ("GTM_PERSON_TOKEN", "GTM_GATE_TOKEN_SECRET", "BACKEND_JWT_SECRET")


def operator_env_scrub(environ: Mapping[str, str]) -> dict[str, str]:
    """``{name: ""}`` for every secret-shaped variable an operator CLI must not inherit, plus
    :data:`WITHHELD_ENV` naming them, so capability probes still see what the runtime holds."""
    blank = {
        name: ""
        for name, value in environ.items()
        if (
            _SECRET_NAME.search(name)
            or name in _ALSO_SECRET
            or (isinstance(value, str) and _URL_WITH_PASSWORD.search(value))
        )
        and not name.startswith(_CLI_OWN_PREFIXES)
        and name not in OPERATOR_SHELL_KEEP
    }
    withheld = sorted(n for n in blank if (environ.get(n) or "").strip())
    blank.update(dict.fromkeys(_ALWAYS_BLANK, ""))
    if withheld:
        blank[WITHHELD_ENV] = ",".join(withheld)
    # The keyed-hash master is withheld with the rest; the shell's suppression gates get the
    # single-tenant scope's derived key instead, as a hosted run gets its workspace's (gtm_core.keyed_hash).
    if salt := keyed_hash.run_scope_key(keyed_hash.SINGLE_TENANT_SCOPE):
        blank[keyed_hash.RUN_SCOPE_ENV] = salt
    return blank


_VALID_OPERATOR_TOOL_SEARCH = frozenset({"auto", "true"})


def operator_tool_search_env(
    environ: Mapping[str, str],
    overrides: Mapping[str, str] | None = None,
    *,
    scoped_mcp: bool = False,
) -> dict[str, str]:
    """Resolve optional ``ENABLE_TOOL_SEARCH`` override from ``GTM_OPERATOR_TOOL_SEARCH`` (PRD-099 R5).

    Applies only to unscoped operator sessions (``allowed_mcp_servers is None``). Scoped sessions
    or unrecognized/false values fail closed to ``{"ENABLE_TOOL_SEARCH": "false"}`` when the
    variable is set; unset leaves the parent environment behavior untouched.
    """
    is_scoped = scoped_mcp or (overrides is not None and "GTM_STAGE_MCP_SERVERS" in overrides)
    if is_scoped:
        return {"ENABLE_TOOL_SEARCH": "false"}
    raw = (environ.get("GTM_OPERATOR_TOOL_SEARCH") or "").strip().lower()
    if not raw:
        return {}
    if raw in _VALID_OPERATOR_TOOL_SEARCH:
        return {"ENABLE_TOOL_SEARCH": raw}
    return {"ENABLE_TOOL_SEARCH": "false"}


def operator_session_env(
    environ: Mapping[str, str], overrides: Mapping[str, str]
) -> dict[str, str]:
    """Merge scrubbed operator env, caller overrides, and optional tool-search opt-in."""
    return {
        **operator_env_scrub(environ),
        **overrides,
        **operator_tool_search_env(environ, overrides),
    }
