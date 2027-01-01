"""Deck-export MCP server — thin bridge from the brain to the deck-renderer sidecar.

Exposes one tool:
  export_deck(slides_md_path, format) → output file path or [deck-error]

The sidecar (a Node container) renders a brain-authored slides.md against the
baked default deck-theme using Slidev/Playwright/Chromium. Composition (inputs →
slides.md) is the brain's job; this server handles path validation and the
MCP ↔ HTTP bridge only.

Design note: FastMCP is imported lazily in _build_mcp() so that server.py can be
imported (and export_deck tested) without the mcp package being importable in the
test environment. Only __main__.py triggers the MCP import at server start.

Robustness contract: always returns a string. On any failure returns "[deck-error] …"
so the brain can surface the blocker. Never raises.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from urllib.parse import urlsplit

import httpx


# Lazily read env so tests can monkeypatch without module reload.
def _content_root() -> Path:
    return Path(os.getenv("GTM_CONTENT_ROOT") or "/app/content").resolve()


_DEFAULT_RENDERER_URL = "http://deck-renderer:3000"

#: Hosts the sidecar bridge may POST to. An allow-list rather than a private-IP
#: block-list because the legitimate sidecar *is* an internal service on the compose
#: bridge — blocking private ranges would reject the real thing. Matching on the host
#: string (no DNS resolution) also means a hostname cannot be pointed at a blocked
#: address, which is how block-list SSRF guards get bypassed. Covers every shipped
#: config: the compose service name is `deck-renderer` in single- and second-stack
#: deployments alike.
_DEFAULT_ALLOWED_RENDERER_HOSTS = frozenset({"deck-renderer", "localhost", "127.0.0.1", "::1"})


def _allowed_renderer_hosts() -> frozenset[str]:
    """Default hosts plus any comma-separated additions in DECK_RENDERER_ALLOWED_HOSTS."""
    extra = os.getenv("DECK_RENDERER_ALLOWED_HOSTS") or ""
    return _DEFAULT_ALLOWED_RENDERER_HOSTS | {
        host.strip().lower() for host in extra.split(",") if host.strip()
    }


def _renderer_url() -> tuple[str, str]:
    """Resolve DECK_RENDERER_URL, rejecting any host outside the allow-list.

    Returns ``(url, "")`` on success, ``("", error_string)`` on failure. The error
    names only the offending host — never the raw URL, which can carry userinfo.
    """
    raw = (os.getenv("DECK_RENDERER_URL") or _DEFAULT_RENDERER_URL).rstrip("/")
    try:
        parsed = urlsplit(raw)
        # .hostname drops userinfo and port and unwraps IPv6 brackets, so
        # http://deck-renderer@169.254.169.254/ resolves to the real target.
        host = (parsed.hostname or "").lower()
    except ValueError as exc:
        return "", f"[deck-error] malformed DECK_RENDERER_URL: {exc}"
    if parsed.scheme not in ("http", "https"):
        return "", f"[deck-error] DECK_RENDERER_URL scheme {parsed.scheme!r} must be http or https"
    if host not in _allowed_renderer_hosts():
        return "", (
            f"[deck-error] DECK_RENDERER_URL host {host!r} is not in the allow-list "
            f"— add it to DECK_RENDERER_ALLOWED_HOSTS if it is a legitimate renderer"
        )
    return raw, ""


_ALLOWED_FORMATS = frozenset({"pdf", "png", "pptx"})
_HTTP_TIMEOUT_S = 300.0  # Slidev/Playwright can be slow (Chromium cold start + per-slide render)


def _validate_content_path(raw: str, label: str) -> tuple[Path, str]:
    """Resolve and validate that `raw` is inside the content root.

    Returns ``(resolved_path, "")`` on success, ``(Path(), error_string)`` on failure.
    """
    try:
        target = Path(raw).resolve()
    except (TypeError, ValueError) as exc:
        return Path(), f"[deck-error] bad {label}: {exc}"
    try:
        target.relative_to(_content_root())
    except ValueError:
        return Path(), f"[deck-error] {label} must be inside the content root ({_content_root()})"
    return target, ""


def _validate_export_request(format: str, slides_md_path: str) -> tuple[str, Path, str]:
    # ── 1. Validate format ─────────────────────────────────────────────────────
    fmt = (format or "").lower().strip()
    if fmt not in _ALLOWED_FORMATS:
        return "", Path(), f"[deck-error] unsupported format {format!r} — use pdf, png, or pptx"
    # ── 2. Validate slides_md_path ─────────────────────────────────────────────
    slides_path, err = _validate_content_path(slides_md_path, "slides_md_path")
    if err:
        return "", Path(), err
    if slides_path.name != "slides.md":
        return "", Path(), "[deck-error] slides_md_path must point to a file named slides.md"
    if not slides_path.is_file():
        return "", Path(), f"[deck-error] slides.md not found: {slides_path}"
    return fmt, slides_path, ""


async def export_deck(slides_md_path: str, format: str = "pdf", with_clicks: bool = False) -> str:
    """Export a brain-authored Slidev deck to PDF, per-slide PNGs, or a compressed PPTX.

    The brain composes slides.md (studio stage) and calls this tool to render it.
    The sidecar pins the deck to the baked deck-theme and runs Slidev export —
    the brain never touches node/npm.

    Args:
        slides_md_path: Absolute path to a file named slides.md inside the content
            root. Any relative asset refs in it (./images/…) must live beside it.
        format: "pdf" | "png" (per-slide folder) | "pptx" (flattened, fast-loading).
        with_clicks: pass through to Slidev's own `--with-clicks` export flag — each
            `v-click` step becomes its own page instead of the PDF collapsing every
            reveal onto the slide's final state. Off by default (fewer pages, matches
            prior behaviour); turn on when the deliverable needs the reveal sequence
            itself (e.g. printed handouts that walk a build-up). Passthrough only — no
            new destination or path is representable, same as `format`.

    Returns the output file/folder path on success, or a "[deck-error] …" string.
    The brain MUST NOT retry on [deck-error] — surface it to the operator.
    """
    # ── 1+2. Validate format and slides_md_path ────────────────────────────────
    fmt, slides_path, err = _validate_export_request(format, slides_md_path)
    if err:
        return err

    # ── 3. Validate the sidecar destination ────────────────────────────────────
    renderer_url, err = _renderer_url()
    if err:
        return err

    # ── 4. Call sidecar ────────────────────────────────────────────────────────
    payload = {"slides_md_path": str(slides_path), "format": fmt, "with_clicks": bool(with_clicks)}
    headers: dict[str, str] = {}
    if renderer_url.endswith("/v1/sidecar/deck-render"):
        target_url = renderer_url
        from gtm_core.runtime_state import LEASE_HEADER, STATE_RELAY_LEASE_FILE_ENV

        lease_path = (os.getenv(STATE_RELAY_LEASE_FILE_ENV) or "").strip()
        if lease_path:
            try:
                token = Path(lease_path).read_text(encoding="utf-8").strip()
                if token:
                    headers[LEASE_HEADER] = token
            except OSError:
                pass
    else:
        target_url = f"{renderer_url}/export"
    try:
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT_S) as client:
            if headers:
                resp = await client.post(target_url, json=payload, headers=headers)
            else:
                resp = await client.post(target_url, json=payload)
            resp.raise_for_status()
            data = resp.json()
    except httpx.HTTPStatusError as exc:
        return f"[deck-error] sidecar HTTP {exc.response.status_code}: {exc.response.text[:200]}"
    except httpx.HTTPError as exc:
        return f"[deck-error] sidecar unreachable: {type(exc).__name__}"
    except ValueError:
        return "[deck-error] sidecar returned non-JSON"

    output_path = data.get("output_path")
    if not output_path:
        return f"[deck-error] sidecar returned no output_path: {data}"
    return str(output_path)


#: PRD-108 ``ES-R3``: the largest deck-render payload the runtime-state relay's sidecar route
#: forwards. Bounded here, at the module that already owns the renderer's host allow-list, so the
#: sidecar cannot be used as a memory amplifier by a sandbox posting an unbounded body.
MAX_SIDECAR_PAYLOAD_BYTES = 4 * 1024 * 1024


async def forward_render(payload: object) -> tuple[int, dict]:
    """Forward one bounded deck-export request to the sidecar and return ``(status, body)``.

    The sandbox half of PRD-108 ``ES-R3``: a sandbox on ``sandbox_egress`` cannot reach
    ``deck-renderer:3000`` at all, because ``ES-R4``'s host firewall drops RFC1918 from
    ``br-gtm-sbx`` by design. It posts here through the worker's relay instead, and the WORKER holds
    the internal address. That is also why this lives in this module and not in the relay: this is
    the file that already owns :func:`_renderer_url` and its host allow-list, and it is inside the
    ``/agent/mcp/deck/**`` §R6 registration, so the sidecar adds no new egress surface.

    Returns a status and a JSON body rather than a ``[deck-error] …`` string, because the caller is
    an HTTP route that has to answer with a status code. The payload is forwarded verbatim after the
    size bound: this function invents no fields, so a destination or a path is still not
    representable from the sandbox side.

    ⚠️ **Shared-filesystem caveat (measured, not assumed).** The deck sidecar's contract is a
    ``slides_md_path``, not inline markdown, so a forwarded render only succeeds when the renderer
    can see that path. ``/var/lib/gtm-scratch/<run_id>`` is bind-mounted into the sandbox at the
    identical path (PRD-108 ``EA-16``) and is the only tree both sides share; a sandbox asking for a
    render of a file under the content root gets the sidecar's own "not found", not a silent success.
    Changing the renderer to accept inline markdown is a change to a separate service and is
    deliberately NOT made here.
    """
    renderer_url, err = _renderer_url()
    if err:
        return 502, {"error": err}
    if not isinstance(payload, dict):
        return 422, {"error": "the deck-render payload must be a JSON object"}
    try:
        encoded = json.dumps(payload).encode("utf-8")
    except (TypeError, ValueError) as exc:
        return 422, {"error": f"the deck-render payload is not JSON-serialisable: {exc}"}
    if len(encoded) > MAX_SIDECAR_PAYLOAD_BYTES:
        return 413, {"error": f"the deck-render payload exceeds {MAX_SIDECAR_PAYLOAD_BYTES} bytes"}
    try:
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT_S) as client:
            resp = await client.post(
                f"{renderer_url}/export",
                content=encoded,
                headers={"Content-Type": "application/json"},
            )
    except httpx.HTTPError as exc:
        return 502, {"error": f"deck sidecar unreachable: {type(exc).__name__}"}
    try:
        body = resp.json()
    except ValueError:
        body = {"raw": resp.text[:2000]}
    return resp.status_code, body if isinstance(body, dict) else {"result": body}


def _build_mcp():
    """Build and return the FastMCP server with export_deck registered.

    Called only by __main__.py — lazy so that server.py can be imported
    (and export_deck tested) without mcp being on sys.path.
    """
    from mcp.server.fastmcp import FastMCP  # noqa: PLC0415 — intentional lazy import

    mcp = FastMCP("deck-renderer")
    mcp.tool()(export_deck)
    return mcp
