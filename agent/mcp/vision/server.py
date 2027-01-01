"""The Haiku vision worker MCP server (FastMCP, stdio).

A deliberately thin wrapper: one tool (``extract_text``) that loads an image file,
sends it to the Anthropic Messages API with a PINNED cheap model, and returns the
extracted text. The brain reasons over the returned text — it never spends its own
(expensive) vision tokens on the screenshot.

Cost metering at the code boundary (NIST AU-12; budget integrity): the worker
writes its OWN cost record to ``content/<profile>/costs.jsonl`` after each call,
computed from the response's token ``usage`` × pinned per-token rates — the
component that spends the money records the spend. The owning profile is passed in
at spawn via ``GTM_PROFILE`` (see :func:`agent.mcp_config.build_mcp_servers`); if
it is absent or the ledger write fails, metering is skipped silently — it must
never break an extraction.

Robustness contract: the tool returns a string. On any failure (no key, bad path,
oversize/unsupported image, HTTP error, malformed response) it returns a
``[vision-error] …`` string rather than raising — so the brain sees a tool result
it can react to (read the image itself, or ask for pasted text), and the SDK ↔ MCP
connection never breaks.
"""

from __future__ import annotations

import base64
import os
from pathlib import Path

import httpx
from mcp.server.fastmcp import FastMCP

from gtm_core.confine import ConfinementError, confined_source_file
from gtm_core.metering import resolve_rates
from gtm_core.metering.money import token_cost_usd, usd_for_ledger
from gtm_core.models import anthropic_base_url, resolve_model
from gtm_core.observability import audit_write_failed
from gtm_core.paths import resolve_content_root

# --- Anthropic wiring (registry-resolved) ------------------------------------ #
# The model id and base_url come from the single source of truth (gtm_core/models.toml,
# role `vision`) — no hardcoded id here, so a version swap is a config edit and the P5
# deprecation gate can assert no model id is hardcoded outside the registry. image→text
# OCR runs on the cheapest vision-capable Claude model. See docs/RULES.md (model discipline).
_SPEC = resolve_model("vision")
ANTHROPIC_BASE_URL = anthropic_base_url(_SPEC)
ANTHROPIC_VERSION = "2023-06-01"
VISION_MODEL = _SPEC.model  # resolved from the registry (single source of truth)
_HTTP_TIMEOUT_S = 60.0
_MAX_OUTPUT_TOKENS = 3072

# Image guards: the worker reads a local file and ships its bytes to Anthropic, so
# bound what it will open. Bare image suffixes only; cap size at the API's per-image limit.
_MEDIA_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}
_MAX_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MB — Anthropic base64 per-image ceiling.

# Per-1K-token rates (USD) for the cost ledger resolve through the shared metering
# contract: env override (HAIKU_*) → the registry rate pinned for the resolved vision
# model → list-pricing default. Sourcing from _SPEC keeps the rate aligned with the
# model id the registry hands us. Image tokens are billed as input.
_INPUT_USD_PER_1K, _OUTPUT_USD_PER_1K = resolve_rates(
    _SPEC, env_input="HAIKU_INPUT_USD_PER_1K", env_output="HAIKU_OUTPUT_USD_PER_1K"
)

_DEFAULT_INSTRUCTIONS = (
    "Extract all text visible in this image, verbatim and in reading order. "
    "Output only the extracted text — no commentary, no description of the layout."
)

mcp = FastMCP("vision-worker")


def _load_image(image_path: str) -> tuple[str, str]:
    """Resolve, guard, and base64-encode an image file.

    Returns ``(media_type, base64_data)``. Raises ``ValueError`` with a clean,
    operator-readable message on any guard failure (missing/oversize/unsupported)
    — the caller maps that to a ``[vision-error] …`` tool result.
    """
    raw = (image_path or "").strip()
    if not raw:
        raise ValueError("no image_path provided")
    suffix = Path(raw).suffix.lower()
    media_type = _MEDIA_TYPES.get(suffix)
    if media_type is None:
        raise ValueError(
            f"unsupported image type {suffix!r} (expected one of {', '.join(sorted(_MEDIA_TYPES))})"
        )
    # Confine BEFORE reading. This is a file-path parameter on a tool that ships the bytes
    # to a third party, so an unconfined path is an arbitrary-file exfiltration primitive:
    # `expanduser()` alone resolved ~/.ssh/id_rsa.png or any absolute path the brain composed
    # from untrusted text. Same treatment as the other workers in this class
    # (gemini_image/references.py, higgsfield_video/server.py). confined_source_file also
    # performs the is-a-file and size checks, so there is one refusal path rather than three.
    try:
        path = confined_source_file(
            raw,
            content_root=resolve_content_root(),
            max_bytes=_MAX_IMAGE_BYTES,
            action="read",
        )
    except ConfinementError as exc:
        # Keep the guidance accurate per failure. Appending "must live under the content
        # root" to a SIZE refusal would send the caller to fix the wrong thing, and the
        # brain acts on these strings — a misleading refusal costs a retry loop.
        text = str(exc)
        if "outside the resolved content root" in text:
            raise ValueError(
                f"{text} — images must live under the profile's content root "
                f"(the cockpit saves inbound images to content/<profile>/uploads/)"
            ) from exc
        if "over the" in text and "byte cap" in text:
            raise ValueError(f"{text}; downscale it first") from exc
        if "does not exist" in text:
            raise ValueError(f"no readable image file at {raw} ({text})") from exc
        raise ValueError(text) from exc
    data = base64.standard_b64encode(path.read_bytes()).decode("ascii")
    return media_type, data


def _profile() -> str:
    return (os.getenv("GTM_PROFILE") or "").strip()


def _budget_ok(profile: str) -> bool:
    """Whether ``profile`` is under its monthly §R2 cap (operator runs; hosted uses workspace cap)."""
    if not profile:
        return True
    if (
        os.getenv("GTM_WORKSPACE_ID")
        and not (os.getenv("GTM_WORKSPACE_MONTHLY_CAP_USD") or "").strip()
    ):
        # Hosted backend runs enforce plan + wallet headroom at admission/session level; never
        # compare hosted spend against the $50 operator-VPS PROFILE.md fallback when no workspace cap
        # was forwarded into this stdio child.
        return True
    from gtm_core.errors import GtmError
    from gtm_core.runtime_state import RuntimeStateUnavailable

    try:
        from agent.budget import vps_budget_ok
        from agent.config import Config

        return bool(vps_budget_ok(Config.from_env(), profile))
    except (
        OSError,
        ValueError,
        RuntimeError,
        RuntimeStateUnavailable,
        GtmError,
    ):  # D4: vps_budget_ok fails open on ledger read error
        return True


def _require_token_int(usage: dict, key: str) -> int:
    """Validate that ``usage[key]`` is present and a non-negative strict ``int`` (not bool/None)."""
    from gtm_core.errors import ValidationError

    if key not in usage:
        raise ValidationError(message=f"missing usage key: {key}")
    val = usage[key]
    if isinstance(val, bool) or not isinstance(val, int) or val < 0:
        raise ValidationError(message=f"invalid token count for {key}: {val!r}")
    return val


def _meter(usage: dict | None) -> None:
    """Append a cost record for one extraction to the owning profile's cost ledger.

    Uses exact Decimal arithmetic (:func:`token_cost_usd`). On any failure (including missing,
    empty, non-int, or negative ``usage`` on an HTTP 200), logs loudly with ``audit_write_failed``
    (ERROR + Sentry) and appends one ``metering_lost`` row when the ledger is reachable
    (PRD-113 M-R4). Never breaks an extraction.
    """
    profile = _profile()
    if not profile:
        return
    from gtm_core.errors import GtmError, ValidationError
    from gtm_core.runtime_state import RuntimeStateUnavailable

    try:
        if not isinstance(usage, dict):
            raise ValidationError(
                message=f"missing or non-dict usage payload: {type(usage).__name__}"
            )
        input_tokens = _require_token_int(usage, "input_tokens")
        output_tokens = _require_token_int(usage, "output_tokens")
        cost_dec = token_cost_usd(
            input_tokens,
            output_tokens,
            in_per_1k=_INPUT_USD_PER_1K,
            out_per_1k=_OUTPUT_USD_PER_1K,
        )
        # Imported lazily so importing the worker stays cheap and SDK-free.
        from agent.config import Config
        from agent.ledgers import Ledgers

        Ledgers(Config.from_env(), profile).append_cost(
            {
                "tool": "vision-worker",
                "op": "extract_text",
                "model": VISION_MODEL,
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "cost_usd": usd_for_ledger(cost_dec),
            }
        )
    except Exception as exc:  # noqa: BLE001 — metering must never break an extraction
        audit_write_failed(exc, "vision._meter(extract_text)")
        try:
            from agent.config import Config
            from agent.ledgers import Ledgers

            Ledgers(Config.from_env(), profile).append_cost(
                {
                    "kind": "metering_lost",
                    "tool": "vision-worker",
                    "op": "extract_text",
                    "model": VISION_MODEL,
                    "cost_usd": 0.0,
                    "error": type(exc).__name__,
                }
            )
        except (
            OSError,
            ValueError,
            RuntimeError,
            RuntimeStateUnavailable,
            GtmError,
        ) as lost_exc:  # ledger itself may be unreachable
            audit_write_failed(lost_exc, "vision._meter.metering_lost(extract_text)")


async def _extract(
    image_path: str,
    instructions: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> str:
    """Load the image, call Anthropic with the pinned model, return text or an error string.

    Consults §R2 budget before calling the provider (when ``GTM_PROFILE`` is set) and meters
    from ``body["usage"]`` immediately after JSON parsing, before text-block extraction (M-R4).
    Never raises: a missing key / exhausted budget / bad path / HTTP error / bad payload all map
    to a ``[vision-error] …`` string so the brain gets a usable tool result.
    """
    profile = _profile()
    if profile and not _budget_ok(profile):
        return "[vision-error] budget exhausted"

    key = _SPEC.api_key()  # reads the registry-named env var (ANTHROPIC_API_KEY) at call time
    if not key:
        return f"[vision-error] {_SPEC.api_key_env} is not set — worker cannot extract."

    try:
        media_type, data = _load_image(image_path)
    except ValueError as exc:
        return f"[vision-error] {exc}"

    prompt = instructions.strip() or _DEFAULT_INSTRUCTIONS
    payload = {
        "model": VISION_MODEL,
        "max_tokens": _MAX_OUTPUT_TOKENS,
        # Haiku 5.5 thinks unless told not to, and thinking spends max_tokens; OCR needs none.
        "thinking": {"type": "disabled"},
        "messages": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "image",
                        "source": {"type": "base64", "media_type": media_type, "data": data},
                    },
                    {"type": "text", "text": prompt},
                ],
            }
        ],
    }
    headers = {
        "x-api-key": key,
        "anthropic-version": ANTHROPIC_VERSION,
        "content-type": "application/json",
    }
    url = f"{ANTHROPIC_BASE_URL}/v1/messages"
    try:
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT_S, transport=transport) as client:
            resp = await client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            body = resp.json()
    except httpx.HTTPStatusError as exc:  # 4xx/5xx — surface status, redact body
        return f"[vision-error] Anthropic HTTP {exc.response.status_code}."
    except httpx.HTTPError as exc:  # network/timeout
        return f"[vision-error] Anthropic request failed: {type(exc).__name__}."
    except ValueError:  # non-JSON body
        return "[vision-error] Anthropic returned a non-JSON response."

    # Meter immediately once the JSON body parses (before content extraction) (PRD-113 M-R4).
    _meter(body.get("usage") if isinstance(body, dict) else None)

    try:
        # content is a list of blocks; take the first text block.
        text = next(b["text"] for b in body["content"] if b.get("type") == "text").strip()
    except (KeyError, IndexError, TypeError, StopIteration):
        return "[vision-error] Anthropic response had no text block."

    return text


@mcp.tool()
async def extract_text(image_path: str, instructions: str = "") -> str:
    """Extract text from an image FILE using a cheap pinned model (claude-haiku-5-5).

    Use this to read a screenshot — e.g. a LinkedIn reactions or comments list —
    without spending the brain model's expensive vision tokens. The image must be a
    **file on disk** the worker can open (an absolute path is safest); an image
    pasted directly into chat is already in the brain's context and cannot be routed
    here. Images sent to the Telegram cockpit are persisted to
    ``content/<profile>/uploads/`` (gtm_core.uploads.save_inbound_image) and that
    path is handed to the brain, so this worker is reachable from the cockpit too.

    Args:
        image_path: Absolute path to a local image file (.png/.jpg/.jpeg/.gif/.webp,
            ≤ 5 MB).
        instructions: Optional steer for what to pull out — e.g. "List each person's
            name, headline, and reaction type, one per line." Defaults to a verbatim
            full-text extraction.

    Returns the extracted text as a string. This is a DRAFT perception pass — the
    brain reviews and structures it. On any failure returns a ``[vision-error] …``
    string (the brain should then read the image itself or ask for pasted text).
    """
    return await _extract(image_path, instructions)
