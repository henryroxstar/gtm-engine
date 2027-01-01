"""Payload build and the schedule/disclosure/post validation gates.

Split from publish.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from .settings import _CONTROL_SENTINEL_RE, _DEFAULT_MAX_HORIZON_DAYS, _SCHEDULE_SKEW_S, _https_ok

__all__ = [
    "build_payload",
    "validate_schedule",
    "validate_disclosure",
    "candidate_disclosure_lines",
    "validate_post",
]


# --------------------------------------------------------------------------- #
# Payload + validation (pure; the single place the body is built)
# --------------------------------------------------------------------------- #


def build_payload(
    post: str,
    media_urls: tuple[str, ...] | list[str],
    scheduled_at: str | None = None,
) -> dict:
    """Construct the EXACT outbound body — and nothing else.

    Returns ``{"post": post}`` plus ``"media_urls"`` when media is present and
    ``"scheduled_at"`` when a (already-validated) send time is present. There is
    deliberately no parameter for an account / channel / route / user id, so this
    function structurally cannot emit one — adding scheduling did not add a way to
    say *where*. Tests assert the key set is a subset of
    :data:`_ALLOWED_PAYLOAD_KEYS` and disjoint from :data:`_FORBIDDEN_PAYLOAD_KEYS`.
    """
    payload: dict = {"post": post}
    if media_urls:
        payload["media_urls"] = list(media_urls)
    if scheduled_at:
        payload["scheduled_at"] = scheduled_at
    return payload


def validate_schedule(
    scheduled_at: str,
    now: datetime,
    max_horizon_days: int = _DEFAULT_MAX_HORIZON_DAYS,
) -> str | None:
    """Return a rejection reason for a requested send time, or ``None`` if valid.

    Treats the timestamp as untrusted. Three guards:

    1. **Explicit UTC only.** ``2026-08-20T09:00:00Z`` or ``+00:00``. A naive
       timestamp is rejected rather than assumed local — "09:00" with no zone is a
       different moment on every host, and silently guessing publishes at the wrong
       hour in a way nobody notices until it is public.
    2. **Future**, within :data:`_SCHEDULE_SKEW_S` tolerance for clock skew. A past
       time means "post immediately" at most schedulers, which is not what an
       operator approving a *scheduled* post agreed to.
    3. **Bounded horizon.** A post cannot be parked years out where no one will
       review it again before it fires.
    """
    raw = (scheduled_at or "").strip()
    if not raw:
        return "empty schedule time"
    try:
        when = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return f"schedule time is not ISO-8601: {raw[:40]!r}"
    if when.tzinfo is None:
        return f"schedule time has no timezone — use explicit UTC (…Z): {raw[:40]!r}"
    when = when.astimezone(UTC)
    if when <= now - timedelta(seconds=_SCHEDULE_SKEW_S):
        return f"schedule time is in the past: {when.isoformat()}"
    if when > now + timedelta(days=max_horizon_days):
        return f"schedule time is more than {max_horizon_days} days out: {when.isoformat()}"
    return None


def validate_disclosure(
    post: str,
    identity_used: tuple[str, ...],
    disclosure_lines: tuple[str, ...] | list[str],
) -> str | None:
    """Return a rejection reason if a synthetic-identity post fails to disclose it, or
    ``None`` if clear. Phase 12 (§6.2) — the EU AI Act Article 50 duty, enforced the same
    way the schedule time is: at STAGING, so the operator is never shown a preview they
    could approve into a refusal.

    ``identity_used`` empty ⇒ nothing to disclose, always clears. Non-empty ⇒ fail
    CLOSED: no configured line at all is a refusal, not a silent pass — an operator who
    never set ``BRAND.toml``'s ``[disclosure].line`` has not opted out of the duty, they
    have not configured how to meet it yet.

    ``disclosure_lines`` accepts more than one candidate on purpose: the caller (the
    cockpit) knows the profile but not which kit — company or a specific product — the
    draft's identity came from, so it passes every configured line it can find and ANY
    exact match clears the draft.
    """
    if not identity_used:
        return None
    lines = [line.strip() for line in disclosure_lines if line and line.strip()]
    if not lines:
        return (
            "synthetic likeness/voice used but no disclosure line is configured "
            "(BRAND.toml [disclosure].line)"
        )
    if not any(line in post for line in lines):
        return (
            "synthetic likeness/voice used but the post does not carry a configured disclosure line"
        )
    return None


def candidate_disclosure_lines(profiles_root: Path, profile: str) -> list[str]:
    """Every configured ``[disclosure].line`` for ``profile`` — the company kit's,
    plus each declared product's (merged, so a product that doesn't override the line
    still contributes the company's own). Shared by every caller of
    :func:`validate_disclosure` (the cockpit at staging, :func:`dispatch_approved
    _publish <agent.publish_dispatch.dispatch_approved_publish>` at dispatch) so the
    disclosure line is resolved exactly one way regardless of which runtime — VPS
    cockpit or backend — is publishing. The caller knows the PROFILE a draft belongs
    to but not which brand kit — company or a specific product — produced its
    identity, so every candidate line is returned and :func:`validate_disclosure`
    accepts any exact match. Never raises: a malformed or absent kit just
    contributes nothing.
    """
    from gtm_core.brandkit import load_brand_kit, lookup

    from ..profiles import load_products

    lines: list[str] = []

    def _line_from(product: str | None) -> None:
        try:
            kit = load_brand_kit(profiles_root, profile, product)
            line = lookup(kit, "disclosure.line")
        except (ValueError, KeyError):
            return
        if isinstance(line, str) and line.strip():
            lines.append(line)

    _line_from(None)
    for product in load_products(profiles_root, profile):
        slug = product.get("slug")
        if isinstance(slug, str) and slug:
            _line_from(slug)
    return lines


def validate_post(post: str, media_urls: tuple[str, ...] | list[str], max_chars: int) -> str | None:
    """Return a human-readable rejection reason, or ``None`` if the draft is valid.

    Treats post/media as untrusted data: a blank post is rejected (covers the
    "missing/blank approval has nothing to publish" case) and every media url must
    be ``https://`` (no ``http``, ``data:``, ``file:``, or relative).

    Also refuses raw control sentinels in the post body. ``parse_publish_block``
    already strips these from a well-formed gate block, so this never trips for the
    cockpit's normal path — it exists for callers that hand a post straight to
    ``validate_post``/``LinkedInPublisher.publish`` without parsing it first (the
    backend Gate-2 path historically did this), where an unparsed
    ``⟦GATE:publish⟧``/``⟦POST⟧``/``⟦SCHEDULE⟧`` blob would otherwise be posted
    verbatim as literal text.
    """
    if not post or not post.strip():
        return "empty post — nothing to publish"
    if _CONTROL_SENTINEL_RE.search(post):
        return "post contains control sentinels — refusing to publish raw gate text"
    if len(post) > max_chars:
        return f"post is {len(post)} chars (max {max_chars})"
    for url in media_urls:
        if not _https_ok(url):
            return f"media url is not a clean https url: {url.strip()[:60]!r}"
    return None
