"""The publish-block parser and the content/approval hash bindings.

Split from publish.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import re

from gtm_core.publish_hash import approval_hash as _approval_hash
from gtm_core.publish_hash import content_hash as _content_hash

from .settings import _CONTROL_SENTINEL_RE, PublishDraft

__all__ = [
    "_POST_RE",
    "_MEDIA_RE",
    "_SCHEDULE_RE",
    "_IDENTITY_RE",
    "_PUBLISH_GATE",
    "parse_publish_block",
    "content_hash",
    "approval_hash",
]


_POST_RE = re.compile(r"⟦POST⟧(.*?)⟦/POST⟧", re.DOTALL)

_MEDIA_RE = re.compile(r"⟦MEDIA⟧(.*?)⟦/MEDIA⟧", re.DOTALL)

_SCHEDULE_RE = re.compile(r"⟦SCHEDULE⟧(.*?)⟦/SCHEDULE⟧", re.DOTALL)

_IDENTITY_RE = re.compile(r"⟦IDENTITY⟧(.*?)⟦/IDENTITY⟧", re.DOTALL)

_PUBLISH_GATE = "⟦GATE:publish⟧"


def parse_publish_block(raw: str) -> PublishDraft | None:
    """Extract a publish draft from a skill turn, or ``None`` if absent/malformed.

    The skill ends its turn with::

        ⟦GATE:publish⟧
        ⟦POST⟧
        <exact post text>
        ⟦/POST⟧
        ⟦MEDIA⟧            (optional)
        https://…
        ⟦/MEDIA⟧
        ⟦SCHEDULE⟧2026-08-20T09:00:00Z⟦/SCHEDULE⟧   (optional)
        ⟦IDENTITY⟧soul,voice⟦/IDENTITY⟧              (optional)

    Only the FIRST of each block is honored, and any nested control sentinels inside
    the post are stripped — so scraped/model text cannot forge a second gate or
    smuggle a destination. The destination is not representable here at all; there is
    no field for it. ``⟦SCHEDULE⟧`` carries a **time and nothing else**: it moves
    *when*, never *where*, and a post with one still goes through the identical
    operator gate — scheduling is publishing with a delay, not a lighter action.
    ``⟦IDENTITY⟧`` is a comma-separated list naming which render-identity handles are
    behind this asset — absent means "none", not "unknown". Unrecognised tokens are
    RETAINED, not dropped: a token this code does not know still means *some* identity
    was used, so keeping it makes ``validate_disclosure`` fail closed. Dropping them
    would let an unknown token read as "no identity" and silently retire the Art. 50
    duty. (An earlier version of this docstring claimed they were dropped; they are
    not — see tests/injection/test_second_span_field_promotion.py.)
    """
    if _PUBLISH_GATE not in raw:
        return None
    m = _POST_RE.search(raw)
    if not m:
        return None
    post = _CONTROL_SENTINEL_RE.sub("", m.group(1)).strip()
    if not post:
        return None

    # Search every OTHER block only OUTSIDE the chosen POST span — never inside it.
    # Without this, a forged, well-formed ⟦MEDIA⟧/⟦SCHEDULE⟧/⟦IDENTITY⟧ block quoted
    # INSIDE the post text (which the post-stripping above only removes the visible
    # sentinel fragments of) would still be found by a plain `raw` search and treated
    # as genuine — attaching a media URL, a send time, or an identity claim the
    # operator never saw in the reviewed post text. Excising the POST span first
    # closes that gap for every field at once, not just the one this comment sits on.
    #
    # Excise EVERY ⟦POST⟧ span, not only the chosen one. Removing just `m` left a
    # second span's contents inside `outside_post`, so a forged marker quoted in a
    # trailing ⟦POST⟧ block was still promoted to a real field — and, appearing
    # earlier in the remaining text than a genuine trailing marker, it won the
    # `.search`. An empty ⟦IDENTITY⟧ that way zeroed `identity_used`, and
    # `validate_disclosure` clears unconditionally on an empty tuple, so the
    # Art. 50 duty vanished for a post that did use a trained identity.
    outside_post = _POST_RE.sub("", raw)

    media: list[str] = []
    mm = _MEDIA_RE.search(outside_post)
    if mm:
        for line in mm.group(1).splitlines():
            url = _CONTROL_SENTINEL_RE.sub("", line).strip()
            if url:
                media.append(url)

    scheduled_at: str | None = None
    ms = _SCHEDULE_RE.search(outside_post)
    if ms:
        scheduled_at = _CONTROL_SENTINEL_RE.sub("", ms.group(1)).strip() or None

    identity_used: tuple[str, ...] = ()
    im = _IDENTITY_RE.search(outside_post)
    if im:
        raw_values = _CONTROL_SENTINEL_RE.sub("", im.group(1)).split(",")
        # dict.fromkeys dedupes while preserving first-seen order — ⟦IDENTITY⟧soul,soul⟧
        # should read the same as ⟦IDENTITY⟧soul⟧ to anything that counts/enumerates it.
        identity_used = tuple(dict.fromkeys(v for v in (val.strip() for val in raw_values) if v))

    return PublishDraft(
        post=post, media_urls=tuple(media), scheduled_at=scheduled_at, identity_used=identity_used
    )


# content_hash is the idempotency key over a publish's exact bytes. Its canonical
# definition lives in gtm_core (the shared engine layer) so the manual-publish
# recorder (gtm_core.ledger_cli) computes the SAME hash without importing agent.
# Re-exported here so agent.publish.content_hash is unchanged for existing callers.
content_hash = _content_hash

approval_hash = _approval_hash
