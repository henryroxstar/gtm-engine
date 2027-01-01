"""Startup guards on setting VALUES, called by ``gtm_core.settings.validate_security_posture``.

Split out of ``settings.py`` by the §R10 500-line file ratchet (``tests/lint/complexity_check.py``):
that module keeps the posture derivation, this one keeps the two value guards that are not posture.
Both raise ``RuntimeError`` so a bad value stops the process at boot with the reason in the message,
instead of leaving a container that boots and then fails at first use.
"""

from __future__ import annotations

from collections.abc import Mapping

#: ``GTM_RLIMIT_AS``, the address-space ceiling ``deploy/launcher/gtm_launch.c`` puts on a tenant
#: run. A JS runtime reserves virtual address space far past its resident size, so a tight ceiling
#: kills the bundled CLI at startup: 16 GiB is the floor that still leaves a V8 pointer-compression
#: cage room, and 128 GiB the ceiling that still catches a runaway. Keep in step with the parser in
#: ``gtm_launch.c`` (``tests/agent/test_tenant_identity.py`` pins that file's bounds).
RLIMIT_AS_MIN_BYTES = 17_179_869_184
RLIMIT_AS_MAX_BYTES = 137_438_953_472


def parse_rlimit_as(raw: object) -> int:
    """The configured ceiling in bytes, or ``0`` for "no ceiling". Every other value is refused.

    ``""`` and ``"0"`` mean unset, which is what the launcher's ``rlim_as = 0`` default applies.
    Anything else must be an integer inside the bounds above: a non-numeric string, a negative
    number, or a non-zero value below 16 GiB raises rather than silently running a tenant with no
    address-space bound, or with one so tight the CLI cannot start.
    """
    text = str(raw or "").strip()
    if not text or text == "0":
        return 0
    if not text.lstrip("-").isdigit():
        raise RuntimeError(f"GTM_RLIMIT_AS={text!r} is not a number of bytes")
    value = int(text)
    if not RLIMIT_AS_MIN_BYTES <= value <= RLIMIT_AS_MAX_BYTES:
        raise RuntimeError(
            f"GTM_RLIMIT_AS={text!r} outside [16 GiB, 128 GiB] "
            f"({RLIMIT_AS_MIN_BYTES}..{RLIMIT_AS_MAX_BYTES} bytes); use 0 to leave it unset"
        )
    return value


def require_signup_grant_key(env: str, service: str, env_map: Mapping[str, str]) -> None:
    """PI-R3.4: a once-only signup grant must not be keyed by the JWT signing secret."""
    try:
        grant_credits = float(env_map.get("SIGNUP_GRANT_CREDITS", "0") or 0)
    except ValueError:
        grant_credits = 0.0
    if grant_credits > 0 and not (env_map.get("SIGNUP_GRANT_HMAC_KEY") or "").strip():
        raise RuntimeError(
            f"Hardened ENV={env!r} ({service}) with SIGNUP_GRANT_CREDITS>0 requires a dedicated "
            "SIGNUP_GRANT_HMAC_KEY (PI-R3.4): the once-only grant record must not be keyed by the JWT "
            "signing secret. Set SIGNUP_GRANT_CREDITS=0 or provision SIGNUP_GRANT_HMAC_KEY."
        )
