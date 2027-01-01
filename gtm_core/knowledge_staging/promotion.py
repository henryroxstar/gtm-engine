"""promote — move a staged topic (or atomic batch) to its live knowledge path.

Split from knowledge_staging.py (PRD-101 PI-R4.1 Batch 6.10a); batch promotion and generated-banner
handling added in PRD-111.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path, PurePosixPath

from .. import commercial
from .. import knowledge_meta as km
from ..errors import ValidationError
from ..messaging import regenerate as messaging_regenerate
from .paths import (
    _atomic_write_text,
    _refuse_breaking_write,
    _safe_topic_relpath,
    live_path,
    resolve_product_topic,
    staged_path,
)
from .snapshot import _require_valid_css, _require_valid_txt, _stamp_txt_provenance, snapshot_topic
from .staging import (
    _require_parsable_toml,
    _require_valid_pricing,
    _stamp_toml_provenance,
    list_staged,
)

__all__ = [
    "PromoteBatchResult",
    "promote",
    "promote_all",
]

_DEPENDENCY_ORDER: dict[str, int] = {
    "role-vocabulary.toml": 0,
    "premise-vocab.toml": 1,
    "claims.toml": 2,
    "proof.toml": 3,
    "angles.toml": 4,
}


@dataclass(frozen=True)
class PromoteBatchResult:
    """Outcome of :func:`promote_all`: ordered promoted paths plus any matrix regeneration results."""

    promoted: tuple[tuple[str, Path], ...] = field(default_factory=tuple)
    hook_matrix: dict[str, str] = field(default_factory=dict)


def _prepare_stamped(
    topic: str,
    rel: Path,
    text: str,
    *,
    today: date,
    source: str | None,
) -> str:
    if rel.suffix == ".toml":
        if commercial.is_pricing_topic(rel.as_posix()):
            _require_valid_pricing(text, topic)  # parses too
        else:
            _require_parsable_toml(text, topic)
        return _stamp_toml_provenance(text, today=today, source=source)
    if rel.suffix == ".txt":
        _require_valid_txt(text, topic)
        return _stamp_txt_provenance(text, today=today, source=source)
    if rel.suffix == ".css":
        _require_valid_css(text, topic)
        return text
    if km._generated_banner(rel.as_posix(), text):
        return text
    existing, _ = km.parse_frontmatter(text)
    updates: dict[str, str | None] = {"refreshed": today.isoformat()}
    if source is not None:
        updates["source"] = source
    elif not existing.get("source"):
        updates["source"] = "manual"
    if not existing.get("review"):
        updates["review"] = km.default_review(rel.as_posix())
    return km.upsert_frontmatter(text, updates)


def _topic_sort_key(topic: str) -> tuple[str, int, str]:
    parts = PurePosixPath(topic).parts
    if len(parts) >= 3 and parts[0] == "products":
        scope = f"products/{parts[1]}"
        name = parts[-1]
    else:
        scope = ""
        name = parts[-1] if parts else topic
    return (scope, _DEPENDENCY_ORDER.get(name, 50), topic)


def promote(
    profiles_root: Path,
    content_root: Path,
    profile: str,
    topic: str,
    *,
    today: date,
    source: str | None = None,
    remove_staged: bool = True,
    now: datetime | None = None,
    product: str | None = None,
) -> Path:
    """Promote a staged candidate into the live corpus — the operator gate."""
    topic = resolve_product_topic(profile, topic, product, profiles_root=profiles_root)
    _refuse_breaking_write(profile, topic, profiles_root)
    rel = _safe_topic_relpath(topic)
    staged = staged_path(content_root, profile, topic)
    if staged.is_symlink():
        raise ValidationError(f"refusing symlink in knowledge-staging: {staged}")
    if not staged.is_file():
        raise FileNotFoundError(f"no staged candidate for {profile}/{topic}")
    text = staged.read_text(encoding="utf-8")
    stamped = _prepare_stamped(topic, rel, text, today=today, source=source)
    target = live_path(profiles_root, profile, topic)
    snapshot_topic(profiles_root, content_root, profile, topic, now=now)
    _atomic_write_text(target, stamped, encoding="utf-8")
    if remove_staged:
        staged.unlink(missing_ok=True)
    return target


def _write_batch_with_rollback(
    prepared: list[tuple[str, Path, Path, str]],
    backups: list[tuple[Path, str | None]],
) -> None:
    written_count = 0
    completed = False
    try:
        for _eff, _staged, target, stamped in prepared:
            _atomic_write_text(target, stamped, encoding="utf-8")
            written_count += 1
        completed = True
    finally:
        # Roll back on any failure; the original exception propagates unchanged.
        if not completed:
            for target, prev_text in reversed(backups[:written_count]):
                if prev_text is None:
                    target.unlink(missing_ok=True)
                else:
                    _atomic_write_text(target, prev_text, encoding="utf-8")


def _trigger_batch_matrices(
    profile: str,
    prepared: list[tuple[str, Path, Path, str]],
    *,
    profiles_root: Path,
    content_root: Path,
) -> dict[str, str]:
    matrix_results: dict[str, str] = {}
    last_trigger_by_scope: dict[str, str] = {}
    for eff, _staged, _target, _stamped in prepared:
        scope = messaging_regenerate._feeds_matrix(eff)
        if scope is not None:
            last_trigger_by_scope[scope] = eff
    for scope, trigger_topic in last_trigger_by_scope.items():
        status = messaging_regenerate.after_promote(
            profile, trigger_topic, profiles_root=profiles_root, content_root=content_root
        )
        if status is not None:
            matrix_results[scope or "company"] = status
    return matrix_results


def promote_all(
    profiles_root: Path,
    content_root: Path,
    profile: str,
    *,
    today: date,
    topics: list[str] | None = None,
    source: str | None = None,
    remove_staged: bool = True,
    now: datetime | None = None,
    product: str | None = None,
) -> PromoteBatchResult:
    """Atomically validate, snapshot, and promote multiple (or all) staged topics in dependency order.

    Validates every staged candidate before modifying any live file and rolls back every written
    target from its pre-batch snapshot if any write fails. Triggers ``after_promote`` once per
    affected matrix scope after staged files are cleared.
    """
    from gtm_core.locks import profile_lock

    with profile_lock(content_root, profile):
        raw_topics = (
            list(topics)
            if topics is not None
            else list_staged(content_root, profile, product=product, profiles_root=profiles_root)
        )
        if not raw_topics:
            return PromoteBatchResult()

        seen_rels: set[Path] = set()
        resolved_unique: list[str] = []
        for t in raw_topics:
            eff = resolve_product_topic(profile, t, product, profiles_root=profiles_root)
            rel = _safe_topic_relpath(eff)
            if rel in seen_rels:
                continue
            seen_rels.add(rel)
            resolved_unique.append(eff)
        ordered = sorted(resolved_unique, key=_topic_sort_key)

        prepared: list[tuple[str, Path, Path, str]] = []
        for eff in ordered:
            _refuse_breaking_write(profile, eff, profiles_root)
            rel = _safe_topic_relpath(eff)
            staged = staged_path(content_root, profile, eff)
            if staged.is_symlink():
                raise ValidationError(f"refusing symlink in knowledge-staging: {staged}")
            if not staged.is_file():
                raise FileNotFoundError(f"no staged candidate for {profile}/{eff}")
            stamped = _prepare_stamped(
                eff, rel, staged.read_text(encoding="utf-8"), today=today, source=source
            )
            prepared.append((eff, staged, live_path(profiles_root, profile, eff), stamped))

        backups: list[tuple[Path, str | None]] = []
        for eff, _staged, target, _stamped in prepared:
            snapshot_topic(profiles_root, content_root, profile, eff, now=now)
            backups.append(
                (target, target.read_text(encoding="utf-8") if target.is_file() else None)
            )

        _write_batch_with_rollback(prepared, backups)
        if remove_staged:
            for _eff, staged, _target, _stamped in prepared:
                staged.unlink(missing_ok=True)

        matrix_results = _trigger_batch_matrices(
            profile, prepared, profiles_root=profiles_root, content_root=content_root
        )
        return PromoteBatchResult(
            promoted=tuple((eff, target) for eff, _s, target, _st in prepared),
            hook_matrix=matrix_results,
        )
