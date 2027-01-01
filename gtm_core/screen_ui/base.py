from __future__ import annotations

import os
from pathlib import Path

from gtm_core.runtime_state import LEASE_HEADER, STATE_RELAY_LEASE_FILE_ENV


class SceneError(ValueError):
    """A scene could not be built or written. The message names exactly what is wrong."""


class HtmlBackendError(SceneError):
    """An error occurred in the HTML motion scene backend."""


def motion_sidecar_endpoint_and_headers(sidecar_host: str) -> tuple[str, dict[str, str]]:
    """Return ``(endpoint_url, headers)`` for direct or relay-mediated motion rendering (SBX-C1).

    In ``ephemeral`` sandbox mode ``GTM_MOTION_RENDERER_HOST`` is set to the fixed relay route
    ``http://127.0.0.1:18082/v1/sidecar/motion-render``. That value already carries a scheme and
    path and expects ``X-GTM-Run-Lease`` from ``GTM_STATE_RELAY_LEASE_FILE``; prepending ``http://``
    or appending ``/render`` produces a broken double-prefixed URL.
    """
    raw = sidecar_host.strip().rstrip("/")
    headers: dict[str, str] = {"Content-Type": "application/json"}
    if raw.startswith(("http://", "https://")) and raw.endswith("/v1/sidecar/motion-render"):
        lease_path = (os.environ.get(STATE_RELAY_LEASE_FILE_ENV) or "").strip()
        if lease_path:
            try:
                token = Path(lease_path).read_text(encoding="utf-8").strip()
                if token:
                    headers[LEASE_HEADER] = token
            except OSError:
                pass
        return raw, headers
    if raw.startswith(("http://", "https://")):
        return f"{raw}/render", headers
    return f"http://{raw}/render", headers
