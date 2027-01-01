"""What "a secret" means for a variable, in one home (PRD-086 HS-R2 item 3).

Two readers share it: the tenant run's environment scrub (``agent.session._tenant_env_scrub``, which
blanks every secret-shaped variable a tenant CLI would inherit, except the CLI's own ``ANTHROPIC_*`` and
``CLAUDE_*``) and the hosted shell's credential-read rule (``agent.hosted_shell``, which refuses expanding
any variable :func:`is_secret_name` accepts, with **no** CLI-own exemption). By shape rather than by
list, so a secret added to the backend's environment tomorrow is covered without anyone naming it.

A leaf: it imports only ``os`` and ``re``, so either reader can import it without an import cycle (review EA-8).
"""

from __future__ import annotations

import os
import re

#: A variable name that holds a secret. A tenant run's CLI is started from the backend's own environment,
#: which holds every house provider key and the platform's signing, vault and database secrets.
_SECRET_NAME = re.compile(
    r"KEY|KEK|SECRET|TOKEN|DSN|PASSWORD|PASSWD|CREDENTIAL|WEBHOOK", re.IGNORECASE
)
#: A URL that carries a password (``scheme://[user]:password@host``) is a secret whatever the variable is called.
_URL_WITH_PASSWORD = re.compile(r"://[^/\s:@]*:[^/\s@]+@")
#: Secret-bearing names that do not look like one (a connection URL carries its password).
_ALSO_SECRET = frozenset(
    {
        "DATABASE_URL",
        # PRD-109 FS-R6: the unpooled ``:5432`` DSN a session-level advisory lock is taken on when
        # the runtime pool sits behind PgBouncer. Same shape as DATABASE_URL — a URL carrying its
        # own password — so it needs the same explicit listing: no name shape above matches it.
        "DIRECT_DATABASE_URL",
        "REDIS_URL",
        "RATELIMIT_STORAGE_URI",
        "PUSH_FCM_SERVICE_ACCOUNT_JSON",
        "CALENDLY_PAT",  # a personal access token whose name carries none of the shapes above
    }
)
#: What the CLI itself needs to talk to the model; the scrub never blanks these (the shell rule does
#: refuse reading the secret-shaped ones among them, by name).
_CLI_OWN_PREFIXES = ("ANTHROPIC_", "CLAUDE_")

#: Secret-shaped ``_CLI_OWN_PREFIXES`` names the exemption above must NOT cover (PRD-109 ``FS-R2``).
#: The exemption exists because the CLI cannot run without ``ANTHROPIC_API_KEY``; it is a prefix, so
#: without this list it also carries every other platform credential that happens to start with
#: ``ANTHROPIC_``. These are the relay's, held in the worker process and presented upstream on the
#: CLI's behalf — the CLI has no use for them and must never see them.
_CLI_OWN_DENY = frozenset({"ANTHROPIC_FALLBACK_API_KEYS"})


#: Names an operator brain's CLI was started WITHOUT (comma-separated, names only, never values):
#: the runtime holds them, the brain's shell does not (agent.operator_env). Not secret-shaped itself.
WITHHELD_ENV = "GTM_ENV_WITHHELD"


def env_present(name: str) -> bool:
    """True when the runtime has ``name`` set: in this environment, or withheld from it by the operator scrub.
    A capability probe answers "can this runtime do X?", which a blanked shell variable must not flip."""
    if (os.environ.get(name) or "").strip():
        return True
    return name in (os.environ.get(WITHHELD_ENV) or "").split(",")


def is_secret_name(name: str) -> bool:
    """True when ``name`` holds a secret by its shape or is a known secret-bearing name. No exemption:
    ``ANTHROPIC_API_KEY`` is a secret here; ``CLAUDE_PLUGIN_ROOT`` (a path) is not."""
    return bool(_SECRET_NAME.search(name)) or name in _ALSO_SECRET
