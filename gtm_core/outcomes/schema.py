"""Outcome vocabularies: attempt/reply/meeting/optout/impression and content-engagement names.

Split from outcomes.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import re

__all__ = [
    "_FINISH_MANIFEST_NAME_RE",
    "ATTEMPT_OUTCOMES",
    "REPLY_OUTCOMES",
    "MEETING_OUTCOMES",
    "OPTOUT_OUTCOMES",
    "IMPRESSION_OUTCOMES",
    "CONTENT_ENGAGEMENT_OUTCOMES",
    "CONTENT_CLICK_OUTCOMES",
    "RATE_OUTCOME_NAMES",
    "CONTENT_SAVE_OUTCOMES",
    "CONTENT_SHARE_COMMENT_OUTCOMES",
    "CONTENT_PROFILE_VISIT_OUTCOMES",
]


#: A real finish manifest's name only — excludes ``finish-spec-<ratio>.json`` (the saved-spec
#: sidecar), which the old bare ``finish-*.json`` glob also matched and fed to ``load_finish``,
#: raising an uncaught TypeError on a dict that isn't a FinishManifest.
_FINISH_MANIFEST_NAME_RE = re.compile(r"^finish-\d+x\d+\.json$")

#: Outcome buckets used to derive rates. Everything else is still counted, just not rate-bearing.
ATTEMPT_OUTCOMES = frozenset({"sent", "send", "delivered", "enrolled", "contacted"})

REPLY_OUTCOMES = frozenset({"reply", "replied", "positive_reply", "response"})

MEETING_OUTCOMES = frozenset({"meeting", "meeting_booked", "demo", "opportunity"})

#: Never a reply. Written by the reply ingest from ``isUnsubscribed`` so the ledger, not only
#: history.jsonl, knows who said stop; ``summarize`` counts it, rates never include it.
OPTOUT_OUTCOMES = frozenset({"opt_out", "unsubscribe"})

# --- content-performance buckets --------------------------------------------------------------
# Published content has a different denominator than outreach: an outreach row is rate-bearing
# against ``sent``, a content row against ``impressions``. Adding these lets the SAME ledger and the
# SAME tag correlation in ``gtm_core.gtm_distill`` serve both, instead of standing up a parallel
# content ledger. Sales rows are untouched — a row only joins a bucket whose outcome name it uses.
#
# ⚠️ **Only ever append COUNTS, never a pre-computed rate.** ``summarize`` sums ``value`` across
# rows, so a row like ``{"outcome": "engagement_rate", "value": 3.2}`` would sum percentages into
# nonsense. Providers that hand back a ready-made rate (Buffer's ``engagementRate``, for one) should
# have it DROPPED at ingest — append the underlying impressions/reactions/comments counts and let
# ``_finalize`` derive the rate here, so one definition holds across every provider.

#: The content denominator. "How many times it was shown" — impressions, views, plays.
IMPRESSION_OUTCOMES = frozenset({"impression", "impressions", "view", "views", "play", "plays"})

#: Content engagement numerator. Deliberately broad: platforms name the same act differently, and a
#: name absent here is still counted in ``counts`` — just not rate-bearing.
CONTENT_ENGAGEMENT_OUTCOMES = frozenset(
    {
        "reaction",
        "reactions",
        "like",
        "likes",
        "comment",
        "comments",
        "repost",
        "reposts",
        "share",
        "shares",
        "retweet",
        "save",
        "saves",
        "bookmark",
        "bookmarks",
        "engagement",
        "engagements",
    }
)

#: Follow-through numerator — the action past the scroll.
CONTENT_CLICK_OUTCOMES = frozenset(
    {"click", "clicks", "link_click", "profile_visit", "follow", "follows"}
)

#: Names ``summarize``/``_finalize`` derive and write into a bucket's OWN output
#: (``reply_rate``, ``meeting_rate``, ``engagement_rate``, ``click_rate``). Appending a
#: row using one of these names — or anything ending ``_rate`` — collides with that
#: derived key and, because ``summarize`` sums ``value``, corrupts it into a nonsense
#: total (percentages summed as if they were counts). ``append_outcome`` refuses
#: these; the fix is always "append the underlying count instead."
RATE_OUTCOME_NAMES = frozenset(
    {
        "reply_rate",
        "meeting_rate",
        "engagement_rate",
        "click_rate",
        "save_rate",
        "profile_visit_rate",
        "share_comment_rate",
    }
)

# Funnel numerators (PRD-077 R6). Each gates its own rate on PRESENCE in a bucket's ``counts``:
# a platform that never reports the metric (LinkedIn/Buffer) leaves the rate ``None``, not 0.0.
CONTENT_SAVE_OUTCOMES = frozenset({"save", "saves", "bookmark", "bookmarks"})

CONTENT_SHARE_COMMENT_OUTCOMES = frozenset(
    {"share", "shares", "repost", "reposts", "retweet", "comment", "comments"}
)

#: Own set, not CONTENT_CLICK_OUTCOMES: a click-only post must leave profile_visit_rate None.
CONTENT_PROFILE_VISIT_OUTCOMES = frozenset({"profile_visit", "profile_visits"})
