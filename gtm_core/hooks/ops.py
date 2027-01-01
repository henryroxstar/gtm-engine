"""Hook library operations — listing, promotion/demotion, candidates, fatigue, and authority.

Split from hooks.py (PRD-101 PI-R4.1 Batch 6.9); code moved verbatim.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from .. import outcomes as oc
from ..paths import resolve_profiles_root
from .schema import HistoryEvent, Hook, HookBank, _utc_now_iso
from .store import hooks_toml_path, load_hooks, save_hooks

__all__ = [
    "list_hooks",
    "_outcome_uses_hook",
    "promote_hook",
    "demote_hook",
    "add_candidate",
    "_latest_revive_ts",
    "is_fatigued",
    "revive_hook",
    "promote_hooks_toml",
]


def list_hooks(
    bank: HookBank,
    *,
    format: str | None = None,
    pillar: str | None = None,
    goal: str | None = None,
    status: str | None = None,
    include_candidates: bool = False,
) -> list[Hook]:
    """Return hooks matching all provided filters.

    By default candidates are excluded from rotation; pass
    `include_candidates=True` to see them.
    """
    out: list[Hook] = []
    for h in bank.hooks:
        if status is not None and h.status != status:
            continue
        if not include_candidates and h.status == "candidate":
            continue
        if format is not None and format not in h.formats:
            continue
        if pillar is not None and h.pillar != pillar:
            continue
        if goal is not None and h.goal != goal:
            continue
        out.append(h)
    out.sort(key=lambda h: h.id)
    return out


def _outcome_uses_hook(content_root: Path, profile: str, hook_id: str) -> bool:
    """True if any outcome row tags this hook — the immutability guard trigger."""
    rows = oc.read_outcomes(content_root, profile)
    tag = f"hook:{hook_id}"
    for row in rows:
        tags = row.get("tags") or []
        if isinstance(tags, list) and tag in tags:
            return True
    return False


def promote_hook(
    profiles_root: Path,
    content_root: Path,
    profile: str,
    hook_id: str,
    evidence: str,
    *,
    product: str | None = None,
) -> Hook:
    """Promote a hook to `proven` (or `test` from `candidate`) with append-only history."""
    bank = load_hooks(profiles_root, profile, product=product, content_root=content_root)
    hook = bank.by_id(hook_id)
    if hook is None:
        raise ValueError(f"hook {hook_id!r} not found")
    if hook.status == "proven":
        raise ValueError(f"hook {hook_id!r} is already proven")

    hook.status = "proven"
    hook.history.append(
        HistoryEvent(
            event="promoted",
            at=_utc_now_iso(),
            evidence=evidence,
        )
    )
    save_hooks(profiles_root, profile, bank, product=product)
    return hook


def demote_hook(
    profiles_root: Path,
    content_root: Path,
    profile: str,
    hook_id: str,
    evidence: str,
    *,
    product: str | None = None,
) -> Hook:
    """Demote a hook to `test` with append-only history. Refuses to mutate a `hook_id`
    that already has outcome rows referencing it.
    """
    bank = load_hooks(profiles_root, profile, product=product, content_root=content_root)
    hook = bank.by_id(hook_id)
    if hook is None:
        raise ValueError(f"hook {hook_id!r} not found")
    if _outcome_uses_hook(content_root, profile, hook_id):
        raise ValueError(
            f"hook {hook_id!r} has outcome rows — its id is immutable; "
            "retire it instead of changing its status"
        )
    if hook.status == "test":
        raise ValueError(f"hook {hook_id!r} is already test")

    hook.status = "test"
    hook.history.append(
        HistoryEvent(
            event="demoted",
            at=_utc_now_iso(),
            evidence=evidence,
        )
    )
    save_hooks(profiles_root, profile, bank, product=product)
    return hook


def add_candidate(
    profiles_root: Path,
    profile: str,
    hook: Hook,
    *,
    product: str | None = None,
    content_root: Path | None = None,
) -> Path:
    """Append a new `candidate` hook to the bank.

    Candidates never enter rotation until promoted to `test`.
    """
    bank = load_hooks(profiles_root, profile, product=product, content_root=content_root)
    if bank.by_id(hook.id):
        raise ValueError(f"hook {hook.id!r} already exists")
    hook.status = "candidate"
    hook.history.append(
        HistoryEvent(
            event="candidate_added",
            at=_utc_now_iso(),
            evidence=hook.source_signal or "radar candidate",
        )
    )
    bank.hooks.append(hook)
    return save_hooks(profiles_root, profile, bank, product=product)


def _latest_revive_ts(hook: Hook) -> float | None:
    """Return the most recent `revived` history timestamp as seconds since epoch, if any."""
    latest: float | None = None
    for event in hook.history:
        if event.event != "revived":
            continue
        try:
            ts = datetime.strptime(event.at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp()
        except ValueError:
            continue
        if latest is None or ts > latest:
            latest = ts
    return latest


def is_fatigued(
    content_root: Path,
    profile: str,
    hook_id: str,
    bank: HookBank | None = None,
    *,
    now: datetime | None = None,
) -> bool:
    """True if impressions for `hook_id` in `outcomes.jsonl` exceed `max_impressions`
    inside the fatigue window.

    A ``revived`` history event resets the window from its timestamp, so an operator
    can explicitly re-allow a fatigued hook without mutating immutable outcome rows.
    """
    if bank is None:
        bank = load_hooks(resolve_profiles_root(), profile, content_root=content_root)
    hook = bank.by_id(hook_id)
    if hook is None or hook.max_impressions <= 0:
        return False

    now = now or datetime.now(UTC)
    revive_ts = _latest_revive_ts(hook)
    window_start = max(
        now.timestamp() - hook.fatigue_window_days * 86400,
        revive_ts or 0.0,
    )
    rows = oc.read_outcomes(content_root, profile)
    impressions = 0.0
    for row in rows:
        tags = row.get("tags") or []
        if not isinstance(tags, list) or f"hook:{hook_id}" not in tags:
            continue
        outcome = str(row.get("outcome", "")).strip().lower()
        if outcome not in oc.IMPRESSION_OUTCOMES:
            continue
        ts = row.get("ts", "")
        if not isinstance(ts, str):
            continue
        try:
            row_ts = datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp()
        except ValueError:
            continue
        if row_ts >= window_start:
            impressions += float(row.get("value", 1) or 0)

    return impressions >= hook.max_impressions


def revive_hook(
    profiles_root: Path,
    content_root: Path,
    profile: str,
    hook_id: str,
    evidence: str,
    *,
    product: str | None = None,
) -> Hook:
    """Revive a fatigued hook by appending a ``revived`` history event.

    The event resets the fatigue window from its timestamp; impressions before the
    latest revive are no longer counted toward fatigue. The hook's configured
    ``max_impressions`` and ``fatigue_window_days`` are preserved.
    """
    bank = load_hooks(profiles_root, profile, product=product, content_root=content_root)
    hook = bank.by_id(hook_id)
    if hook is None:
        raise ValueError(f"hook {hook_id!r} not found")

    hook.history.append(
        HistoryEvent(
            event="revived",
            at=_utc_now_iso(),
            evidence=evidence,
        )
    )
    save_hooks(profiles_root, profile, bank, product=product)
    return hook


def promote_hooks_toml(
    profiles_root: Path,
    profile: str,
    *,
    product: str | None = None,
) -> Path:
    """Make `hooks.toml` authoritative after operator review.

    Validates schema and flips the authoritative flag. Does NOT overwrite
    `hook-matrix.md`; that remains generated output.
    """
    from .. import hooks_lint

    toml_path = hooks_toml_path(profiles_root, profile, product=product)
    if not toml_path.is_file():
        raise FileNotFoundError(f"no hooks.toml for profile {profile!r}")

    bank = load_hooks(profiles_root, profile, product=product)
    errors = hooks_lint.lint_bank(bank)
    if errors:
        raise ValueError("hooks.toml validation failed:\n" + "\n".join(f"  - {e}" for e in errors))

    bank.authoritative = "hooks.toml"
    save_hooks(profiles_root, profile, bank, product=product)
    return toml_path
