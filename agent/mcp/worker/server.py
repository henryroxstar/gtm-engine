"""The DeepSeek worker MCP server (FastMCP, stdio).

A deliberately thin wrapper: two tools (``summarize`` / ``draft``) that each shape
a prompt and call the DeepSeek chat-completions endpoint (OpenAI-compatible) with
a PINNED model id.

Cost metering at the code boundary (NIST AU-12; budget integrity): the worker
writes its OWN cost record to ``content/<profile>/costs.jsonl`` after each call,
computed from the response's token ``usage`` × pinned per-token rates. This does
NOT depend on the brain remembering to log the call — the component that spends
the money records the spend (the same principle the publish path already uses for
its audit record). The owning profile is passed in at spawn via ``GTM_PROFILE``
(see :func:`agent.mcp_config.build_mcp_servers`); if it is absent or the ledger
write fails, metering is skipped silently — it must never break a generation.

Robustness contract: every tool returns a string. On any failure (no key, HTTP
error, malformed response) it returns a ``[worker-error] …`` string rather than
raising — so the brain sees a tool result it can react to (fall back to doing the
work itself), and the SDK ↔ MCP connection never breaks.
"""

from __future__ import annotations

import os

import httpx
from mcp.server.fastmcp import FastMCP

from gtm_core.metering.money import token_cost_usd, usd_for_ledger
from gtm_core.models import resolve_model
from gtm_core.observability import audit_write_failed

# --- DeepSeek wiring (registry-resolved) ------------------------------------- #
# The model id, base_url, key-env name, and cost rates all come from the single
# source of truth (gtm_core/models.toml, role `worker_draft`) — no hardcoded id
# here, so a provider/version swap is a config edit and the P5 deprecation gate
# can assert no model id is hardcoded outside the registry. Env vars still win
# (break-glass) so a price/endpoint change is config, not a code edit.
_SPEC = resolve_model("worker_draft")
DEEPSEEK_BASE_URL = os.getenv("DEEPSEEK_BASE_URL", _SPEC.base_url).rstrip("/")
DEEPSEEK_MODEL = _SPEC.model  # resolved from the registry (single source of truth)
_HTTP_TIMEOUT_S = 60.0

# Per-1K-token rates (USD) for the cost ledger — sourced from the registry spec
# (V4 Flash), env-overridable so a price change doesn't require a code edit. Cost
# is an estimate logged alongside the raw token counts so it can be recomputed.
_INPUT_USD_PER_1K = float(os.getenv("DEEPSEEK_INPUT_USD_PER_1K") or str(_SPEC.input_usd_per_1k))
_OUTPUT_USD_PER_1K = float(os.getenv("DEEPSEEK_OUTPUT_USD_PER_1K") or str(_SPEC.output_usd_per_1k))

mcp = FastMCP("deepseek-worker")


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


def _meter(op: str, usage: dict | None) -> None:
    """Append a cost record for one worker call to the owning profile's cost ledger.

    Uses exact Decimal arithmetic (:func:`token_cost_usd`). On any failure (including missing,
    empty, non-int, or negative ``usage`` on an HTTP 200), logs loudly with ``audit_write_failed``
    (ERROR + Sentry) and appends one ``metering_lost`` row when the ledger is reachable
    (PRD-113 M-R4). Never breaks a generation.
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
        prompt_tokens = _require_token_int(usage, "prompt_tokens")
        completion_tokens = _require_token_int(usage, "completion_tokens")
        cost_dec = token_cost_usd(
            prompt_tokens,
            completion_tokens,
            in_per_1k=_INPUT_USD_PER_1K,
            out_per_1k=_OUTPUT_USD_PER_1K,
        )
        # Imported lazily so importing the worker stays cheap and SDK-free.
        from agent.config import Config
        from agent.ledgers import Ledgers

        Ledgers(Config.from_env(), profile).append_cost(
            {
                "tool": "deepseek-worker",
                "op": op,
                "model": DEEPSEEK_MODEL,
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "cost_usd": usd_for_ledger(cost_dec),
            }
        )
    except Exception as exc:  # noqa: BLE001 — metering must never break a generation
        audit_write_failed(exc, f"worker._meter({op})")
        try:
            from agent.config import Config
            from agent.ledgers import Ledgers

            Ledgers(Config.from_env(), profile).append_cost(
                {
                    "kind": "metering_lost",
                    "tool": "deepseek-worker",
                    "op": op,
                    "model": DEEPSEEK_MODEL,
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
            audit_write_failed(lost_exc, f"worker._meter.metering_lost({op})")


async def _chat(
    messages: list[dict],
    *,
    op: str = "chat",
    max_tokens: int = 1024,
    temperature: float = 0.3,
    transport: httpx.AsyncBaseTransport | None = None,
) -> str:
    """Call DeepSeek chat-completions and return the assistant text (or an error string).

    Consults §R2 budget before calling the provider (when ``GTM_PROFILE`` is set) and meters
    from ``data["usage"]`` immediately after JSON parsing, before content extraction (M-R4).
    Never raises: a missing key / exhausted budget / HTTP error / bad payload all map to a
    ``[worker-error] …`` string so the brain gets a usable tool result.
    """
    profile = _profile()
    if profile and not _budget_ok(profile):
        return "[worker-error] budget exhausted"

    key = _SPEC.api_key()  # reads the registry-named env var (DEEPSEEK_API_KEY) at call time
    if not key:
        return f"[worker-error] {_SPEC.api_key_env} is not set — worker cannot generate."

    payload = {
        "model": DEEPSEEK_MODEL,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "stream": False,
    }
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    url = f"{DEEPSEEK_BASE_URL}/chat/completions"
    try:
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT_S, transport=transport) as client:
            resp = await client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()
    except httpx.HTTPStatusError as exc:  # 4xx/5xx — surface status, redact body
        return f"[worker-error] DeepSeek HTTP {exc.response.status_code}."
    except httpx.HTTPError as exc:  # network/timeout
        return f"[worker-error] DeepSeek request failed: {type(exc).__name__}."
    except ValueError:  # non-JSON body
        return "[worker-error] DeepSeek returned a non-JSON response."

    # Meter immediately once the JSON body parses (before content extraction), so a malformed
    # choices payload still records the tokens the provider billed (PRD-113 M-R4).
    _meter(op, data.get("usage") if isinstance(data, dict) else None)

    try:
        content = data["choices"][0]["message"]["content"].strip()
    except (KeyError, IndexError, TypeError, AttributeError):
        return "[worker-error] DeepSeek response missing choices[0].message.content."

    return content


@mcp.tool()
async def summarize(texts: list[str], style: str = "concise") -> str:
    """Bulk-summarise source snippets into tight, factual notes.

    Args:
        texts: One or more source snippets (article blurbs, story rows) to summarise.
        style: ``"concise"`` (default), ``"bullets"``, or ``"headline"``.

    Returns one block of text: a numbered summary per input snippet. Used by
    content-radar to summarise clustered stories before Claude ranks them. Output
    is a DRAFT — the brain reviews it.
    """
    if not texts:
        return "[worker-error] no texts provided to summarize."
    joined = "\n\n".join(f"[{i + 1}] {t}" for i, t in enumerate(texts))
    style_hint = {
        "bullets": "Summarise each numbered item as 2-3 terse bullets.",
        "headline": "Give each numbered item a single ≤12-word headline.",
    }.get(style, "Summarise each numbered item in 1-2 factual sentences.")
    messages = [
        {
            "role": "system",
            "content": (
                "You are a fast summarisation worker for a GTM content engine. "
                "Be factual and specific; never invent facts not present in the input. "
                "Preserve the input numbering exactly."
            ),
        },
        {"role": "user", "content": f"{style_hint}\n\n{joined}"},
    ]
    return await _chat(messages, op="summarize", max_tokens=1200, temperature=0.2)


@mcp.tool()
async def draft(brief: str, format: str = "linkedin-post") -> str:
    """Produce first-draft copy from a brief. Claude always reviews the result.

    Args:
        brief: What to write — topic, angle, key facts, audience, constraints.
        format: ``"linkedin-post"`` (default), ``"linkedin-carousel"``,
            ``"x-thread"``, ``"x-single"``, ``"instagram-reel"``,
            ``"instagram-carousel"``, or ``"notes"``.

    Returns draft copy as text. This is a fast first pass, NOT publish-ready: the
    brain edits it and every asset still passes the content linter before review.
    """
    if not brief.strip():
        return "[worker-error] empty brief provided to draft."
    fmt_hint = {
        "linkedin-carousel": (
            "Draft a LinkedIn carousel as 8-12 slides. One idea per slide. "
            "Slide 1 is a hook ≤140 characters. No URLs in the body."
        ),
        "x-thread": (
            "Draft an X thread as 5-9 tweets, each ≤280 characters, numbered 1/, 2/, …. "
            "Tweet 1/ must stand alone and contain NO link (it is the whole hook + promise). "
            "One idea per tweet; the last tweet recaps with a CTA."
        ),
        "x-single": "Draft a single X post ≤280 characters. Strong standalone POV, no link.",
        "instagram-reel": (
            "Draft a 30-90s Instagram Reel: a 1-2 second hook line, then a short beat/shot list, "
            "plus an SEO-friendly caption. Keep it punchy and visual."
        ),
        "instagram-carousel": (
            "Draft an Instagram carousel as 7-10 slides, one idea per slide, plus an SEO caption. "
            "Slide 1 is the hook."
        ),
        "notes": "Draft working notes / an outline — not finished prose.",
    }.get(format, "Draft a single LinkedIn post. Strong POV, no body URLs, ≤2 hashtags.")
    messages = [
        {
            "role": "system",
            "content": (
                "You are a fast first-draft copy worker for a GTM content engine. "
                "Write in a direct, signal-first voice with no fluff or buzzwords. "
                "Only use facts present in the brief; flag anything you are unsure of."
            ),
        },
        {"role": "user", "content": f"{fmt_hint}\n\nBrief:\n{brief}"},
    ]
    return await _chat(messages, op="draft", max_tokens=1500, temperature=0.4)
