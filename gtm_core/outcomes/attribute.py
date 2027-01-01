"""Content attribution: manifest hashing, predictor bands, attribution and unattributed rows.

Split from outcomes.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

from ..paths import _safe_segment
from .ledger import _utc_now_iso, append_outcome, read_outcomes
from .schema import _FINISH_MANIFEST_NAME_RE

__all__ = [
    "_sha256_file",
    "_resolve",
    "_predictor_band",
    "_story_format",
    "_caption_attribution",
    "attribute",
    "unattributed",
]


# --- video-finish attribution (PRD 2026-08-15 §5, A4/F5) ----------------------------------
# render_manifest.py writes what the finishing pipeline produced; nothing turned that into an
# outcomes row until now, so §7 criterion #3 ("every published asset has a ref row") and #1
# ("the would-post binary is recorded") stayed at zero no matter how many assets shipped.
# ``asset_sha256`` (the file's own content hash, computed here — not stored by the manifest
# writer) is the join key: it survives a rename, unlike a path.


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def _resolve(raw: str, *, repo_root: Path) -> Path:
    p = Path(raw)
    return p if p.is_absolute() else (repo_root / p)


def _predictor_band(score_path: Path) -> tuple[str | None, dict]:
    """Best-effort read of video-score's score.json ``recommended`` block. There is no writer
    or schema for this file (it is model-emitted) — treat it as optional and absent-tolerant
    rather than assuming any key exists beyond ``band``."""
    try:
        data = json.loads(score_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None, {}
    recommended = data.get("recommended")
    if not isinstance(recommended, dict):
        return None, {}
    band = recommended.get("band")
    if not isinstance(band, str) or not band:
        return None, {}
    extra = {
        k: v
        for k, v in recommended.items()
        if k not in ("band", "band_note") and isinstance(v, (str, int, float, bool))
    }
    return band, extra


def _story_format(score_path: Path) -> bool | None:
    """``score.json``'s TOP-LEVEL ``story_format``, or ``None`` when it says nothing.

    Deliberately not read from the ``recommended`` block: :func:`_predictor_band` sweeps every
    scalar there into ``meta["predictor"]``, so a ``story_format`` placed inside it would land in
    meta — which the correlator cannot query — and only when a ``band`` happened to be present.

    ``None`` is the third state and it is load-bearing: a piece scored before this field existed
    is UNKNOWN, not "not a story". The caller writes no tag at all for it.
    """
    try:
        data = json.loads(score_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    value = data.get("story_format")
    return value if isinstance(value, bool) else None


def _caption_attribution(
    score_path: Path,
) -> tuple[str | None, str | None, float | None]:
    """``score.json``'s TOP-LEVEL caption craft fields (K8), or ``None`` when absent."""
    try:
        data = json.loads(score_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None, None, None
    if not isinstance(data, dict):
        return None, None, None
    mode = data.get("caption_mode")
    voice = data.get("caption_voice")
    share = data.get("describe_share")
    caption_mode = str(mode).strip() if isinstance(mode, str) and mode.strip() else None
    caption_voice = str(voice).strip() if isinstance(voice, str) and voice.strip() else None
    describe_share = (
        float(share) if isinstance(share, (int, float)) and not isinstance(share, bool) else None
    )
    return caption_mode, caption_voice, describe_share


def _enrich_from_score(score_path: Path | None, tag_list: list[str], meta: dict) -> None:
    if score_path is not None and score_path.is_file():
        band, extra = _predictor_band(score_path)
        if band:
            tag_list.append(f"predictor_band:{band}")
            if extra:
                meta["predictor"] = extra
        story = _story_format(score_path)
        if story is not None:
            # A TAG, not a meta key: only tags are queryable by the correlator, and the whole
            # point of this field is that a later report can split share rate on it.
            tag_list.append(f"story_format:{'true' if story else 'false'}")
        caption_mode, caption_voice, describe_share = _caption_attribution(score_path)
        if caption_mode is not None:
            tag_list.append(f"caption_mode:{caption_mode}")
        if caption_voice is not None:
            tag_list.append(f"caption_voice:{caption_voice}")
        if describe_share is not None:
            tag_list.append(f"describe_share:{describe_share}")


def attribute(
    content_root: Path,
    profile: str,
    *,
    finish_path: Path,
    render_path: Path | None = None,
    channel: str = "linkedin",
    ref: str | None = None,
    would_post: bool | None = None,
    tags: list[str] | tuple[str, ...] = (),
    score_path: Path | None = None,
    repo_root: Path | None = None,
    now: str | None = None,
) -> dict:
    """Append one ``outcome:"published"`` row from a finished video asset.

    Reads ``finish-<ratio>.json`` (:mod:`gtm_core.render_manifest`) for the finished path,
    plan id, and stage census; optionally ``render-<ratio>.json`` for ``identity_used``,
    provider, cost, and duration; optionally ``score.json`` for the predictor band. Refuses to
    append a second ``published`` row for the same ``asset_sha256`` — a re-run of the same
    finish must not silently double-count.
    """
    from ..render_manifest import load_finish, load_render

    root = repo_root if repo_root is not None else Path.cwd()
    fm = load_finish(finish_path)
    meta: dict = {"plan_id": fm.plan_id, "census": dict(fm.census), "stages": list(fm.stages)}

    asset_sha256 = None
    if fm.executed:
        candidate = _resolve(fm.asset_path, repo_root=root)
        if candidate.is_file():
            asset_sha256 = _sha256_file(candidate)
            meta["asset_sha256"] = asset_sha256

    if render_path is not None:
        rm = load_render(render_path)
        meta["identity_used"] = list(rm.identity_used)
        meta["cost_credits"] = rm.cost_credits
        meta["duration_s"] = rm.duration_s
        if rm.provider:
            meta["provider"] = rm.provider

    if would_post is not None:
        meta["would_post"] = bool(would_post)

    tag_list = list(tags)
    _enrich_from_score(score_path, tag_list, meta)

    if asset_sha256 is not None:
        for row in read_outcomes(content_root, profile):
            if (
                row.get("outcome") == "published"
                and (row.get("meta") or {}).get("asset_sha256") == asset_sha256
            ):
                raise ValueError(
                    f"asset {asset_sha256[:12]}… is already attributed "
                    f"(ref={row.get('ref')!r}) — refusing a duplicate published row"
                )

    record: dict = {"channel": channel, "outcome": "published", "value": 1, "tags": tag_list}
    if ref:
        record["ref"] = ref
    record["meta"] = meta
    append_outcome(content_root, profile, record, now=now)
    return record


def unattributed(
    content_root: Path,
    profile: str,
    *,
    days: int | None = 14,
    repo_root: Path | None = None,
    now: str | None = None,
) -> list[dict]:
    """Every ``finish-*.json`` under ``content/<profile>/video/`` with no matching
    ``outcome:"published"`` row (joined on ``asset_sha256``) — the gap list for the daily
    cadence to print (B3). ``days=None`` disables the recency filter (used by tests; the CLI
    default of 14 keeps this from re-surfacing assets abandoned long ago)."""
    from ..render_manifest import load_finish

    root = repo_root if repo_root is not None else Path.cwd()
    video_root = content_root / _safe_segment(profile, "profile") / "video"
    if not video_root.is_dir():
        return []

    cutoff_ts = None
    if days is not None:
        now_dt = datetime.strptime(now or _utc_now_iso(), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        cutoff_ts = now_dt.timestamp() - days * 86400

    attributed = {
        (row.get("meta") or {}).get("asset_sha256")
        for row in read_outcomes(content_root, profile)
        if row.get("outcome") == "published" and (row.get("meta") or {}).get("asset_sha256")
    }

    gaps = []
    for finish_path in sorted(video_root.glob("*/finish-*.json")):
        if not _FINISH_MANIFEST_NAME_RE.match(finish_path.name):
            continue
        if cutoff_ts is not None and finish_path.stat().st_mtime < cutoff_ts:
            continue
        try:
            fm = load_finish(finish_path)
        except (OSError, json.JSONDecodeError):
            # A file that vanished mid-glob or a truncated/corrupt write — genuinely unreadable,
            # not this profile's problem to surface as a gap. A TypeError (a manifest whose shape
            # doesn't match FinishManifest) is NOT caught here on purpose: that means the
            # producer wrote something render_manifest.load_finish() cannot parse, which is a
            # real bug that must surface loudly — silently skipping it here previously reported
            # "nothing unattributed" for an asset whose manifest was actually unreadable.
            continue
        if not fm.executed:
            continue
        candidate = _resolve(fm.asset_path, repo_root=root)
        if not candidate.is_file():
            continue
        asset_sha256 = _sha256_file(candidate)
        if asset_sha256 in attributed:
            continue
        gaps.append(
            {
                "slug": finish_path.parent.name,
                "ratio": fm.ratio,
                "finish_path": str(finish_path),
                "asset_sha256": asset_sha256,
            }
        )
    return gaps
