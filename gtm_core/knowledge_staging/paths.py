"""Staging/live/snapshot path resolution, topic safety and the atomic-write guards.

Split from knowledge_staging.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path

from .. import knowledge_meta as km
from .. import run_scope
from ..paths import _safe_segment, resolve_profiles_root

__all__ = [
    "_STAGING_DIRNAME",
    "_ALLOWED_SUFFIXES",
    "_ALLOWED_TXT_TOPIC_NAMES",
    "_ALLOWED_CSS_TOPIC_RELPATHS",
    "_TOML_PROVENANCE_PREFIX",
    "_TXT_PROVENANCE_PREFIX",
    "_safe_topic_relpath",
    "resolve_product_topic",
    "staging_dir",
    "staged_path",
    "live_path",
    "_atomic_write_text",
    "_refuse_breaking_write",
    "_utc_stamp",
]


_STAGING_DIRNAME = "knowledge-staging"

#: Extensions a staged topic may carry. **Closed on purpose**: ``.md`` is the prose corpus,
#: ``.toml`` the machine-readable targeting files, ``.txt`` for specific line-oriented knowledge
#: lists (gift-artifacts.txt, voice-bans.txt, etc.), and ``.css`` strictly for ``brand/tokens.css``.
#: A topic carrying any OTHER extension is REFUSED.
_ALLOWED_SUFFIXES = frozenset({".md", ".toml", ".txt", ".css"})

#: Filenames permitted when the topic carries the ``.txt`` extension.
#: Arbitrary .txt files are refused to prevent unmanaged files landing in profiles/.
_ALLOWED_TXT_TOPIC_NAMES = frozenset(
    {
        "gift-artifacts.txt",
        "voice-bans.txt",
        "outreach-case-studies.txt",
        "outreach-banned-stems.txt",
        "shared-phrases.txt",
    }
)

#: Relative paths permitted when the topic carries the ``.css`` extension.
_ALLOWED_CSS_TOPIC_RELPATHS = frozenset({"brand/tokens.css"})

#: Prefix of the provenance comment a ``.toml`` or ``.txt`` promote stamps.
_TOML_PROVENANCE_PREFIX = "# refreshed:"

_TXT_PROVENANCE_PREFIX = "# refreshed:"


def _safe_topic_relpath(topic: str) -> Path:
    """A staged topic path, guarded against traversal (mirrors paths._safe_segment per segment).
    ``topic`` may be a subdir path like ``guidance/01-nist`` but never absolute, ``..`` or NUL.

    A topic with no extension defaults to ``.md``; one carrying an allowed extension keeps it; any
    other extension raises rather than being silently renamed (``_ALLOWED_SUFFIXES``)."""
    suffix = Path(topic).suffix
    if not suffix:
        rel = f"{topic}.md"
    elif suffix in _ALLOWED_SUFFIXES:
        if suffix == ".txt" and Path(topic).name not in _ALLOWED_TXT_TOPIC_NAMES:
            raise ValueError(
                f"unsupported .txt topic filename {Path(topic).name!r} in {topic!r} "
                f"(allowed .txt filenames: {', '.join(sorted(_ALLOWED_TXT_TOPIC_NAMES))})"
            )
        rel = topic
    else:
        raise ValueError(
            f"unsupported topic extension {suffix!r} in {topic!r} "
            f"(allowed: {', '.join(sorted(_ALLOWED_SUFFIXES))})"
        )
    parts = Path(rel).parts
    for seg in parts:
        if seg in ("", ".", "..") or "\x00" in seg or seg.startswith("/"):
            raise ValueError(f"unsafe topic: {topic!r}")
    if Path(rel).is_absolute():
        raise ValueError(f"unsafe topic: {topic!r}")
    norm_rel = Path(*parts)
    if suffix == ".css" and norm_rel.as_posix() not in _ALLOWED_CSS_TOPIC_RELPATHS:
        raise ValueError(
            f"unsupported .css topic {topic!r} "
            f"(allowed .css topics: {', '.join(sorted(_ALLOWED_CSS_TOPIC_RELPATHS))})"
        )
    return norm_rel


def resolve_product_topic(
    profile: str,
    topic: str,
    product: str | None,
    *,
    profiles_root: Path | None = None,
) -> str:
    """Resolve ``topic`` into ``products/<slug>/<rel>`` when ``product`` is set."""
    if product is None:
        return topic
    p_root = profiles_root if profiles_root is not None else resolve_profiles_root()
    facts = run_scope._load_facts(profile, p_root)
    is_default = False
    if facts.products:
        prod_slug = run_scope._match(facts, product)
        is_default = prod_slug == facts.default
    else:
        prod_slug = _safe_segment(product, "product")
    prefix = f"products/{prod_slug}/"
    if topic.startswith("products/"):
        if not topic.startswith(prefix):
            raise ValueError(
                f"topic {topic!r} does not belong to product {prod_slug!r} (expected {prefix}...)"
            )
        rel_topic = topic[len(prefix) :]
    else:
        rel_topic = topic
    rel_path = _safe_topic_relpath(rel_topic)
    if is_default and rel_path.as_posix() != "PRODUCT.md":
        raise run_scope.ScopeError(
            "product-is-default",
            f"{profile}: {prod_slug!r} is the default product (company-wide path); omit --product for company-wide topics or name a non-default product to stage under products/<slug>/",
        )
    if rel_path.name in run_scope.TENANT_WIDE or rel_path.name in (
        "company.md",
        "brand-notes.md",
        "icp.md",
    ):
        raise run_scope.ScopeError(
            "product-overrides-tenant-fact",
            f"{profile}: {rel_path.name} is a company-wide file (TENANT_WIDE) and may not be staged under {prefix}",
        )
    return (
        f"{prefix}{rel_path.as_posix()}"
        if rel_path.as_posix() == "PRODUCT.md"
        else f"{prefix}{rel_topic}"
    )


def staging_dir(content_root: Path, profile: str) -> Path:
    return content_root / profile / _STAGING_DIRNAME


def staged_path(
    content_root: Path,
    profile: str,
    topic: str,
    *,
    product: str | None = None,
    profiles_root: Path | None = None,
) -> Path:
    eff = resolve_product_topic(profile, topic, product, profiles_root=profiles_root)
    return staging_dir(content_root, profile) / _safe_topic_relpath(eff)


def live_path(
    profiles_root: Path,
    profile: str,
    topic: str,
    *,
    product: str | None = None,
) -> Path:
    """The live file a topic promotes onto (under ``knowledge/`` or ``products/<slug>/``)."""
    eff = resolve_product_topic(profile, topic, product, profiles_root=profiles_root)
    rel = _safe_topic_relpath(eff)
    for sub, prefix in km.MANAGED_ROOTS:
        if prefix and rel.parts[0] == prefix.rstrip("/"):
            return profiles_root / profile / sub / Path(*rel.parts[1:])
    return profiles_root / profile / "knowledge" / rel


def _atomic_write_text(path: Path, text: str, encoding: str = "utf-8") -> None:
    """Write text to path atomically via a sibling temp file and os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.parent / f".{path.name}.tmp.{_utc_stamp()}"
    try:
        tmp_path.write_text(text, encoding=encoding)
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def _refuse_breaking_write(profile: str, effective_topic: str, profiles_root: Path | None) -> None:
    """A write the next run would refuse is refused now (issue #412). No fallback root for a
    products/ topic: guessing the process default would read another tenant's PROFILE.md."""
    rel = _safe_topic_relpath(effective_topic)
    if rel.parts[0] != "products":
        return
    if profiles_root is None:
        raise ValueError(f"{effective_topic}: a products/ write needs an explicit profiles_root")
    refusal = run_scope.write_refusal(profile, rel.as_posix(), profiles_root=profiles_root)
    if refusal is not None:
        raise refusal


def _utc_stamp(now: datetime | None = None) -> str:
    # microsecond resolution so back-to-back snapshots never collide on filename
    return (now or datetime.now(UTC)).strftime("%Y%m%dT%H%M%S-%fZ")
