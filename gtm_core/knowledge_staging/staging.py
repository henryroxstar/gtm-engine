"""stage / list_staged / diff and TOML provenance stamping.

Split from knowledge_staging.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import difflib
import tomllib
from datetime import date
from pathlib import Path

from .. import commercial
from ..errors import ValidationError
from .paths import (
    _ALLOWED_SUFFIXES,
    _TOML_PROVENANCE_PREFIX,
    _atomic_write_text,
    _refuse_breaking_write,
    _safe_topic_relpath,
    live_path,
    resolve_product_topic,
    staged_path,
    staging_dir,
)

__all__ = [
    "stage",
    "list_staged",
    "diff",
    "diff_all",
    "_require_parsable_toml",
    "_require_valid_pricing",
    "_stamp_toml_provenance",
]


def stage(
    content_root: Path,
    profile: str,
    topic: str,
    candidate_text: str,
    *,
    product: str | None = None,
    profiles_root: Path | None = None,
) -> Path:
    """Write a refreshed candidate to the profile's staging area. Returns the staged path."""
    if profiles_root is None and (product is not None or topic.startswith("products/")):
        # before resolve_product_topic, which would fall back to the process-default root
        raise ValueError(f"{topic}: a products/ write needs an explicit profiles_root")
    eff = resolve_product_topic(profile, topic, product, profiles_root=profiles_root)
    _refuse_breaking_write(profile, eff, profiles_root)
    if commercial.is_pricing_topic(eff):
        _require_valid_pricing(candidate_text, eff)
    target = staging_dir(content_root, profile) / _safe_topic_relpath(eff)
    _atomic_write_text(target, candidate_text, encoding="utf-8")
    return target


def list_staged(
    content_root: Path,
    profile: str,
    *,
    product: str | None = None,
    profiles_root: Path | None = None,
) -> list[str]:
    """Topic relpaths currently staged for ``profile`` (optionally confined to ``product``), sorted."""
    prod_prefix: str | None = None
    if product is not None:
        eff = resolve_product_topic(profile, "PRODUCT.md", product, profiles_root=profiles_root)
        prod_prefix = eff.rsplit("/", 1)[0] + "/"
    root = staging_dir(content_root, profile)
    if not root.is_dir():
        return []
    out = []
    for suffix in _ALLOWED_SUFFIXES:
        for path in root.rglob(f"*{suffix}"):
            rel_parts = path.relative_to(root).parts
            if any(part.startswith(".") for part in rel_parts):
                continue
            rel = path.relative_to(root).as_posix()
            item = rel[: -len(suffix)] if suffix == ".md" else rel
            if prod_prefix is None or item.startswith(prod_prefix):
                out.append(item)
    return sorted(out)


def diff_all(
    profiles_root: Path,
    content_root: Path,
    profile: str,
    *,
    product: str | None = None,
) -> dict[str, str]:
    """Unified diffs for every staged candidate under ``profile`` (optionally confined to ``product``)."""
    staged = list_staged(content_root, profile, product=product, profiles_root=profiles_root)
    return {
        topic: diff(profiles_root, content_root, profile, topic, product=None) for topic in staged
    }


def diff(
    profiles_root: Path,
    content_root: Path,
    profile: str,
    topic: str,
    *,
    product: str | None = None,
) -> str:
    """Unified diff of the live knowledge file vs the staged candidate ('' if identical)."""
    eff = resolve_product_topic(profile, topic, product, profiles_root=profiles_root)
    live = live_path(profiles_root, profile, eff)
    staged = staged_path(content_root, profile, eff)
    if not staged.is_file():
        raise FileNotFoundError(f"no staged candidate for {profile}/{eff}")
    live_text = live.read_text(encoding="utf-8") if live.is_file() else ""
    staged_text = staged.read_text(encoding="utf-8")
    return "".join(
        difflib.unified_diff(
            live_text.splitlines(keepends=True),
            staged_text.splitlines(keepends=True),
            fromfile=f"live/{eff}",
            tofile=f"staged/{eff}",
        )
    )


def _require_parsable_toml(text: str, topic: str) -> None:
    """The ``.toml`` promote gate: refuse a candidate that cannot safely replace a live file.

    ``promote`` is the only writer of ``profiles/``, so a malformed rubric promoted over a working
    one does not degrade gracefully — the next ``load_rubric`` raises and the prospecting pipeline
    stops. An EMPTY parse is refused for the same reason: a zero-byte or comment-only file is
    *valid* TOML, so a bare parse would wave through the one candidate that silently blanks the
    targeting file it replaces."""
    try:
        parsed = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"staged candidate for {topic!r} is not valid TOML: {exc}") from exc
    if not parsed:
        raise ValueError(
            f"staged candidate for {topic!r} parses as empty TOML "
            "(no keys) — refusing to blank the live file"
        )


def _require_valid_pricing(text: str, topic: str) -> None:
    """The pricing-pack gate, run at stage AND at promote: refuse a pack in a shape
    :mod:`gtm_core.commercial` would misread or crash on (bare-string open questions, an unquoted
    ``as_of``, a tier with no price). Refusing at stage tells the run that wrote it while it can
    still fix the draft; refusing at promote keeps a hand-placed staged file out of ``profiles/``."""
    _require_parsable_toml(text, topic)
    problems = commercial.pricing_problems(tomllib.loads(text))
    if problems:
        raise ValidationError(
            f"staged candidate for {topic!r} is not a valid pricing pack: " + "; ".join(problems)
        )


def _stamp_toml_provenance(text: str, *, today: date, source: str | None) -> str:
    """Prepend the ``.toml`` analogue of the ``refreshed:`` frontmatter re-stamp.

    ``km.upsert_frontmatter`` writes YAML frontmatter, which is not valid TOML — so a ``.toml``
    promote records the same two facts as a comment header instead. It is an UPSERT, like its
    frontmatter counterpart: a header from an earlier promote is replaced, never accumulated."""
    body = text.lstrip("\n")
    while body.startswith(_TOML_PROVENANCE_PREFIX):
        _, _, body = body.partition("\n")
    header = f"{_TOML_PROVENANCE_PREFIX} {today.isoformat()}"
    if source:
        header += f"  source: {source}"
    return f"{header}\n{body}"
