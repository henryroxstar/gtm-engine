"""Which sequencer a deployment admits, and for what — the ONE admission function (PRD §5).

Two switches, read here and nowhere else:

* ``GTM_SEQUENCER_PROVIDERS_ENABLED`` — the closed list of providers this deployment lets a run
  STAGE on or ENROLL into. Unset means ``saleshandy`` (today's behaviour). Values are
  comma-separated, trimmed and case-folded; a name outside :data:`PROVIDERS` is ignored; an
  explicitly empty value admits none.
* ``GTM_EMAIL_ENROLL_ENABLED`` — an EMERGENCY-OFF switch for enrolment on every provider.
  Absent or empty means ON (no deployment silently stops enrolling because a compose file lacks a
  line). ``1/true/on/yes`` is on, ``0/false/off/no`` is off, and anything else is OFF: an
  operator who typed something into an emergency switch meant to pull it.

``purpose="read"`` is deliberately wider than staging: opt-out mirroring must keep draining a
provider that was switched off for new work while its old campaigns still send (PRD R17).
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Literal

from gtm_core.sequencer_vocab import PROVIDERS

Purpose = Literal["stage", "enroll", "read"]

PROVIDERS_ENV = "GTM_SEQUENCER_PROVIDERS_ENABLED"
ENROLL_ENV = "GTM_EMAIL_ENROLL_ENABLED"
DEFAULT_PROVIDERS: frozenset[str] = frozenset({"saleshandy"})

#: How far back an enrolment keeps a disabled provider readable for opt-out mirroring.
RECENT_ENROLLMENT_DAYS = 60

_ON = frozenset({"1", "true", "on", "yes"})
_OFF = frozenset({"0", "false", "off", "no"})


def enabled_providers(env: Mapping[str, str] | None = None) -> frozenset[str]:
    """The providers this deployment admits for staging and enrolment."""
    env = os.environ if env is None else env
    raw = env.get(PROVIDERS_ENV)
    if raw is None:
        return DEFAULT_PROVIDERS
    names = {part.strip().casefold() for part in raw.split(",")}
    return frozenset(name for name in names if name in PROVIDERS)


def enroll_enabled(env: Mapping[str, str] | None = None) -> bool:
    """False only when the emergency-off switch is pulled (see module docstring)."""
    env = os.environ if env is None else env
    raw = (env.get(ENROLL_ENV) or "").strip().casefold()
    if not raw or raw in _ON:
        return True
    return False if raw in _OFF else False


def sequencer_admitted(
    provider: str | None,
    purpose: Purpose,
    *,
    has_key: bool = False,
    recent_enrollment: bool = False,
    env: Mapping[str, str] | None = None,
) -> bool:
    """Whether ``provider`` may be used for ``purpose`` on this deployment.

    ``has_key`` / ``recent_enrollment`` are facts only the caller can read (the workspace's BYOK
    store, the enrol ledger); they matter only for ``purpose="read"``. An unknown provider or an
    unknown purpose is refused.
    """
    name = (provider or "").strip().casefold()
    if name not in PROVIDERS:
        return False
    enabled = name in enabled_providers(env)
    if purpose == "stage":
        return enabled
    if purpose == "enroll":
        return enabled and enroll_enabled(env)
    if purpose == "read":
        return enabled or (has_key and recent_enrollment)
    return False
