"""The brain: Claude Code via the claude-agent-sdk, with per-chat profile binding.

# deploy-trigger: Model routing P1+P2 — 2026-06-21 r7

Two classes:

  - :class:`AgentSession` — one persistent multi-turn SDK session for a single
    bound profile. Wraps :class:`claude_agent_sdk.ClaudeSDKClient`.
  - :class:`SessionStore` — maps each Telegram ``chat_id`` to its own
    :class:`AgentSession`, resolving the active profile per chat. There is NO
    global mutable ACTIVE_PROFILE — profile is per ``chat_id`` here.

Model discipline: ``build_agent_options`` resolves the ``brain_plan`` role via
:func:`gtm_core.models.resolve_model` — the registry is the single source of truth
for provider, model id, and capability flags. ``HERMES_MODEL`` env var overrides
the model id inside the resolver (break-glass; no redeploy). Request params
``effort`` and ``thinking`` are only included when the resolved spec declares
``supports_effort`` / ``supports_adaptive_thinking`` — this prevents the 400 a
Haiku/DeepSeek swap would otherwise trigger (P4).

The SDK is imported lazily inside the methods that need it so this module can be
imported (for config/profile/ledger work, and for unit tests of the store
plumbing) without ``claude-agent-sdk`` installed.
"""

from gtm_core.models import resolve_model as resolve_model
from gtm_core.secret_names import _ALSO_SECRET as _ALSO_SECRET
from gtm_core.secret_names import _CLI_OWN_PREFIXES as _CLI_OWN_PREFIXES
from gtm_core.secret_names import _SECRET_NAME as _SECRET_NAME
from gtm_core.secret_names import _URL_WITH_PASSWORD as _URL_WITH_PASSWORD

from .env import (
    TENANT_MCP_STARTUP_TIMEOUT_MS as TENANT_MCP_STARTUP_TIMEOUT_MS,
)
from .env import (
    _append_pretooluse_verdict_hooks as _append_pretooluse_verdict_hooks,
)
from .env import (
    _apply_session_env_overrides as _apply_session_env_overrides,
)
from .env import (
    _keep_secrets_off_the_command_line as _keep_secrets_off_the_command_line,
)
from .env import (
    _resume_kw as _resume_kw,
)
from .env import (
    _tenant_env as _tenant_env,
)
from .env import (
    _tenant_env_scrub as _tenant_env_scrub,
)
from .options import (
    build_agent_options as build_agent_options,
)
from .runtime import (
    _CONTEXT_SNAPSHOT_TIMEOUT_S as _CONTEXT_SNAPSHOT_TIMEOUT_S,
)
from .runtime import (
    AgentSession as AgentSession,
)
from .runtime import (
    logger as logger,
)
from .store import (
    SessionStore as SessionStore,
)
from .stream import (
    MCP_READY_TIMEOUT_S as MCP_READY_TIMEOUT_S,
)
from .stream import (
    RequiredMcpServersUnavailable as RequiredMcpServersUnavailable,
)
from .stream import (
    _await_mcp_servers as _await_mcp_servers,
)
from .stream import (
    stream_brain_messages as stream_brain_messages,
)
