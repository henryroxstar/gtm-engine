"""Content linter — the per-platform structural passes (LinkedIn, X, Instagram, Facebook).

Rules from docs/{linkedin,x,facebook,instagram}-optimization.md + spec §13. ERROR blocks
review (CLI exits 1); WARN is advisory.
"""

from __future__ import annotations

from .common import (
    FB_BODY_MAX,
    FB_HASHTAG_MAX,
    FB_SEE_MORE,
    HASHTAG_RE,
    IG_CAROUSEL_MAX,
    IG_CAROUSEL_MIN,
    IG_REEL_MAX_S,
    IG_REEL_MIN_S,
    LI_BODY_MAX,
    LI_BODY_MIN,
    LI_CAROUSEL_MAX,
    LI_CAROUSEL_MIN,
    LI_HASHTAG_MAX,
    LI_HOOK_MAX,
    LI_HOOK_TARGET,
    URL_RE,
    X_THREAD_MAX,
    X_THREAD_MIN,
    X_TWEET_MAX,
    Violation,
)


def _hashtags(asset: dict) -> list[str]:
    if asset.get("hashtags") is not None:
        return list(asset["hashtags"])
    text = " ".join(str(asset.get(k, "")) for k in ("body", "caption"))
    return HASHTAG_RE.findall(text)


def _has_url(text: str | None) -> bool:
    return bool(URL_RE.search(text or ""))


def lint_linkedin(asset: dict) -> list[Violation]:
    v: list[Violation] = []
    hook = asset.get("hook", "") or ""
    if len(hook) > LI_HOOK_MAX:
        v.append(Violation("error", "li.hook", f"hook is {len(hook)} chars (>{LI_HOOK_MAX})"))
    elif len(hook) > LI_HOOK_TARGET:
        v.append(
            Violation(
                "warn",
                "li.hook",
                f"hook is {len(hook)} chars (>{LI_HOOK_TARGET} target) — shorter hooks measure "
                "better; tighten it if the meaning survives",
            )
        )
    body = asset.get("body", "") or ""
    if _has_url(body):
        v.append(
            Violation(
                "error",
                "li.body_url",
                "no outbound links in the post body (kills reach ~50-60%; put it in a comment)",
            )
        )
    ht = _hashtags(asset)
    if len(ht) > LI_HASHTAG_MAX:
        v.append(
            Violation(
                "error", "li.hashtags", f"{len(ht)} hashtags (>{LI_HASHTAG_MAX}; 0-2 in 2026)"
            )
        )
    if body and not (LI_BODY_MIN <= len(body) <= LI_BODY_MAX):
        v.append(
            Violation(
                "warn", "li.body_len", f"body {len(body)} chars outside {LI_BODY_MIN}-{LI_BODY_MAX}"
            )
        )
    if asset.get("format") == "carousel":
        n = len(asset.get("slides", []) or [])
        if not (LI_CAROUSEL_MIN <= n <= LI_CAROUSEL_MAX):
            v.append(
                Violation(
                    "error",
                    "li.carousel_slides",
                    f"{n} slides outside {LI_CAROUSEL_MIN}-{LI_CAROUSEL_MAX}",
                )
            )
    if asset.get("format") in ("infographic", "infographic-handwritten"):
        if not (asset.get("key_points") or []):
            v.append(
                Violation(
                    "warn",
                    "li.infographic_key_points",
                    "key_points missing or empty — visual brief needs at least one data point or insight",
                )
            )
    return v


def lint_x(asset: dict) -> list[Violation]:
    v: list[Violation] = []
    fmt = asset.get("format", "thread")
    tweets = asset.get("tweets") or ([asset["body"]] if asset.get("body") else [])
    if not tweets:
        return [Violation("error", "x.empty", "no tweets/body")]
    for i, t in enumerate(tweets):
        if len(t) > X_TWEET_MAX:
            v.append(
                Violation(
                    "error", "x.tweet_len", f"tweet {i + 1} is {len(t)} chars (>{X_TWEET_MAX})"
                )
            )
    if fmt == "thread":
        if _has_url(tweets[0]):
            v.append(
                Violation(
                    "error",
                    "x.first_link",
                    "tweet 1/ must stand alone — no link (put the link in a reply)",
                )
            )
        if not (X_THREAD_MIN <= len(tweets) <= X_THREAD_MAX):
            v.append(
                Violation(
                    "warn",
                    "x.thread_len",
                    f"{len(tweets)} tweets outside {X_THREAD_MIN}-{X_THREAD_MAX}",
                )
            )
    return v


def lint_instagram(asset: dict) -> list[Violation]:
    v: list[Violation] = []
    fmt = asset.get("format", "reel")
    if not (asset.get("caption", "") or "").strip():
        v.append(Violation("error", "ig.caption", "caption required (drives SEO/discovery)"))
    if fmt == "reel":
        d = asset.get("duration_s")
        if d is None or not (IG_REEL_MIN_S <= d <= IG_REEL_MAX_S):
            v.append(
                Violation(
                    "error",
                    "ig.reel_dur",
                    f"reel duration {d}s outside {IG_REEL_MIN_S}-{IG_REEL_MAX_S}s",
                )
            )
    if fmt == "carousel":
        n = len(asset.get("slides", []) or [])
        if not (IG_CAROUSEL_MIN <= n <= IG_CAROUSEL_MAX):
            v.append(
                Violation(
                    "error",
                    "ig.carousel_slides",
                    f"{n} slides outside {IG_CAROUSEL_MIN}-{IG_CAROUSEL_MAX}",
                )
            )
    return v


def lint_facebook(asset: dict) -> list[Violation]:
    v: list[Violation] = []
    body = asset.get("body", "") or ""
    if not body.strip():
        v.append(Violation("error", "fb.body", "body required"))
    if _has_url(body):
        v.append(
            Violation(
                "error",
                "fb.body_url",
                "no outbound links in the body — put the link in the first comment",
            )
        )
    first_line = (asset.get("hook", "") or "") or (body.splitlines()[0] if body else "")
    if len(first_line) > FB_SEE_MORE:
        v.append(
            Violation(
                "warn",
                "fb.hook",
                f"first line {len(first_line)} chars spills past the {FB_SEE_MORE}-char 'see more' fold",
            )
        )
    if body and len(body) > FB_BODY_MAX:
        v.append(
            Violation(
                "warn",
                "fb.body_len",
                f"body {len(body)} chars — Facebook favors short; say it in half",
            )
        )
    ht = _hashtags(asset)
    if len(ht) > FB_HASHTAG_MAX:
        v.append(
            Violation(
                "warn",
                "fb.hashtags",
                f"{len(ht)} hashtags (>{FB_HASHTAG_MAX}; hashtags are weak on Facebook)",
            )
        )
    return v


def _asset_text(asset: dict) -> str:
    """Assemble the human-readable copy of an asset for the prose-quality pass (excludes `tone`)."""
    parts: list[str] = []
    for k in ("hook", "body", "caption"):
        val = asset.get(k)
        if isinstance(val, str):
            parts.append(val)
    for k in ("tweets", "slides", "key_points"):
        val = asset.get(k)
        if isinstance(val, list):
            parts.extend(str(x) for x in val)
    return "\n".join(p for p in parts if p)
