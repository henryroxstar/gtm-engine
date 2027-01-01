"""Topic deletion guards (seed-once / draft-generated) and delete.

Split from knowledge_staging.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

from pathlib import Path

from .. import run_scope
from ..locks import profile_lock
from ..paths import _safe_segment
from ..product_manifest import PRODUCT_REQUIRED
from .paths import _safe_topic_relpath, live_path, resolve_product_topic
from .snapshot import snapshot_topic

__all__ = [
    "KNOWLEDGE_SEED_ONCE",
    "KNOWLEDGE_DRAFT_GENERATED",
    "TopicNotDeletable",
    "_folded",
    "_refuse_undeletable",
    "delete",
]


# --- delete (PRD-075 A1-R17) ---------------------------------------------------------------------

#: Written once at onboarding for the founder to fill in; a card save never rewrites them and a delete
#: never removes them. Relative to ``knowledge/``. ``tests/unit/test_knowledge_delete.py`` holds this
#: equal to ``agent.onboard.render.SEED_ONCE_FILES``.
KNOWLEDGE_SEED_ONCE = frozenset({"case-studies.md", "audience-psychology.md", "competitors.toml"})

#: The files the cards generate from the draft (relative to ``knowledge/``): every run reads them and
#: the next card save would find them missing. The same test holds this list to what the renderer and
#: the card sections write.
KNOWLEDGE_DRAFT_GENERATED = frozenset(
    {
        "company.md",
        "voice.md",
        "voice-bans.txt",
        "icp-personas.md",
        "icp-scoring.toml",
        "buyer-journey.md",
        "competitors.md",
        "pillars.md",
        "brand-notes.md",
        "brand/tokens.css",
        "gift-artifacts.txt",
        "product.md",
        "market-scan-config.md",
        "BRAND.toml",
    }
)


class TopicNotDeletable(run_scope.ScopeError):
    """A delete refused: ``topic-required`` (runs need the file) or ``topic-seed-once`` (written once,
    edited and never deleted). ``subject`` is the product's display name, or None for a company file,
    so a caller can say whose file it is."""

    def __init__(self, code: str, message: str, subject: str | None = None) -> None:
        super().__init__(code, message)
        self.subject = subject


def _folded(names: frozenset[str]) -> frozenset[str]:
    return frozenset(n.casefold() for n in names)


def _refuse_undeletable(profile: str, rel: Path, profiles_root: Path) -> None:
    """Every comparison is case-blind: on a case-insensitive filesystem (an operator laptop)
    ``ANGLES.TOML`` reaches ``angles.toml``, so an exact-case test is a spelling from the deletion."""
    parts = tuple(p.casefold() for p in rel.parts)
    required = _folded(PRODUCT_REQUIRED)
    if parts[0] == "products":
        if len(parts) != 3:
            return
        facts = run_scope._load_facts(profile, profiles_root)
        slug = next((p.slug for p in facts.products if p.slug.casefold() == parts[1]), None)
        if slug is None:
            return  # a folder nobody listed refuses every run: its files must be removable
        needed = parts[2] in required and slug != facts.default
        if needed or parts[2] == "product.md":
            name = run_scope._display(facts, slug)
            raise TopicNotDeletable(
                "topic-required", f"{name} needs {rel.parts[2]} to run.", subject=name
            )
        return
    topic = "/".join(parts)
    if topic in _folded(KNOWLEDGE_SEED_ONCE):
        raise TopicNotDeletable(
            "topic-seed-once", f"{rel.as_posix()} can be edited but not deleted."
        )
    if topic in _folded(KNOWLEDGE_DRAFT_GENERATED):
        raise TopicNotDeletable("topic-required", f"The company needs {rel.as_posix()} to run.")
    if topic in required:  # the default product reads its required files from knowledge/
        facts = run_scope._load_facts(profile, profiles_root)
        if facts.default:
            name = run_scope._display(facts, facts.default)
            raise TopicNotDeletable(
                "topic-required", f"{name} needs {rel.as_posix()} to run.", subject=name
            )


def delete(
    profiles_root: Path,
    content_root: Path,
    profile: str,
    topic: str,
    *,
    product: str | None = None,
    wait: bool = True,
) -> Path:
    """Remove ONE live topic file, after snapshotting it. Returns the path removed.

    Refuses (``TopicNotDeletable``) any product's required files and ``PRODUCT.md``, the files
    the cards generate, and the seed-once files; a missing file is ``FileNotFoundError`` and a link or
    an unsafe topic is ``ValueError``. Runs inside the company lock; ``wait=False`` raises
    :class:`~gtm_core.locks.LockBusy` instead of waiting for a running pipeline.
    """
    topic = resolve_product_topic(profile, topic, product, profiles_root=profiles_root)
    rel = _safe_topic_relpath(topic)
    with profile_lock(content_root, _safe_segment(profile, "profile"), blocking=wait):
        target = live_path(profiles_root, profile, topic)
        if target.is_symlink():
            raise ValueError(f"{topic!r} is a link, which this will not delete")
        if not target.is_file():
            raise FileNotFoundError(f"no live file for {profile}/{topic}")
        _refuse_undeletable(profile, rel, profiles_root)
        snapshot_topic(profiles_root, content_root, profile, topic)
        target.unlink()
    return target
