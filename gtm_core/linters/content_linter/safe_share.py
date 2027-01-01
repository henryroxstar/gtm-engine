"""Content linter — the safe-to-share pass: tenant names and credential patterns in free text.

ERROR severity (blocks Gate 2). Designed for builder-studio outputs. Tenant tokens mirror
debrand_check.sh so the list is single-sourced.
"""

from __future__ import annotations

import re

from . import common
from .common import _SECRET_RES, Violation


def lint_safe_to_share(text: str, allow_tenants: tuple[str, ...] = ()) -> list[Violation]:
    """Scan free text for tenant names and credential patterns.

    ``allow_tenants`` downgrades the named tenants to WARNING instead of ERROR —
    for the one legitimate case where the ACTIVE profile's own brand appears by
    design (e.g. a founder-byline post). It must name each tenant explicitly;
    the cross-tenant hard block is unaffected for every other token.
    """
    allowed = {t.lower() for t in allow_tenants}
    v: list[Violation] = []
    # Read through the module, not a from-import: the denylist is loaded at import time and a
    # test reloads `common` after pointing GTM_SAFE_SHARE_DENYLIST_FILE at a synthetic file.
    for token in common._TENANT_TOKENS:
        if re.search(rf"\b{re.escape(token)}\b", text, re.IGNORECASE):
            if token.lower() in allowed:
                v.append(
                    Violation(
                        "warning",
                        "safe.tenant.allowed",
                        f"contains tenant name {token!r} — allowed via --allow-tenant "
                        "(active-profile brand; verify the byline is intentional)",
                    )
                )
            else:
                v.append(
                    Violation(
                        "error",
                        "safe.tenant",
                        f"contains tenant name {token!r} — remove before publishing",
                    )
                )
    for pattern in _SECRET_RES:
        if pattern.search(text):
            v.append(
                Violation(
                    "error", "safe.credential", f"credential pattern matched ({pattern.pattern!r})"
                )
            )
    for pattern in common._HOSTNAME_RES:
        if pattern.search(text):
            v.append(
                Violation(
                    "error",
                    "safe.hostname",
                    f"internal hostname matched ({pattern.pattern!r}) — use a placeholder host",
                )
            )
    return v


def passes_safe_to_share(text: str) -> bool:
    """True if text has no ERROR-severity safe-to-share violations."""
    return not any(x.severity == "error" for x in lint_safe_to_share(text))
