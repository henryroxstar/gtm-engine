"""Input-section parsers extracted from ``gtm_core/packs/loader.py`` (PRD-102 §R10)."""

from __future__ import annotations

from collections.abc import Callable
from difflib import get_close_matches
from pathlib import Path

from gtm_core.packs.input_limits import TEXT_KINDS
from gtm_core.paths import _safe_segment


def _max_length(
    key: object, raw_s: dict[str, object], error_cls: Callable[[str, str], ValueError]
) -> int:
    """The setting's limit in characters: its own ``max_length``, else its ``text`` kind's (``line``)."""
    for name in raw_s.keys() - {"key", "source", "required", "variants", "text", "max_length"}:
        meant = get_close_matches(name, ("text", "max_length"), n=1, cutoff=0.8)
        if meant:  # ignored, it would leave the default limit in place with nobody told
            raise error_cls("misspelt_length_option", f"settings.{key}: {name!r}, use {meant[0]!r}")
    kind = raw_s.get("text", "line")
    if not isinstance(kind, str) or kind not in TEXT_KINDS:
        raise error_cls(
            "unknown_text_kind", f"settings.{key}: text={kind!r} not in {sorted(TEXT_KINDS)}"
        )
    own = raw_s.get("max_length")
    if own is None:
        return TEXT_KINDS[kind]
    if not isinstance(own, int) or isinstance(own, bool) or own <= 0:
        raise error_cls(
            "invalid_max_length",
            f"settings.{key}: max_length={own!r} must be a positive integer",
        )
    return own


def parse_settings_section(
    path: Path,
    raw_entries: list[dict[str, object]],
    *,
    valid_sources: frozenset[str],
    setting_cls: type,
    error_cls: type[ValueError],
) -> tuple[object, ...]:
    """Parse and validate ``[[settings]]`` entries from a pack ``inputs.toml``."""
    settings: list[object] = []
    for raw_s in raw_entries:
        key = raw_s.get("key")
        source = raw_s.get("source")
        if not key:
            raise error_cls("missing_key", f"{path}: a settings entry has no 'key'")
        if source not in valid_sources:
            raise error_cls(
                "unknown_source",
                f"settings.{key}: source={source!r} not in {sorted(valid_sources)}",
            )
        s_v = raw_s.get("variants")
        s_variants = tuple(str(v) for v in s_v) if isinstance(s_v, list) else ()
        settings.append(
            setting_cls(
                key=key,
                source=source,
                required=bool(raw_s.get("required", False)),
                variants=s_variants,
                max_length=_max_length(key, raw_s, error_cls),
            )
        )
    return tuple(settings)


def parse_knowledge_section(
    path: Path,
    raw_entries: list[dict[str, object]],
    *,
    valid_freshness: frozenset[str],
    knowledge_cls: type,
    error_cls: type[ValueError],
) -> tuple[object, ...]:
    """Parse and validate ``[[knowledge]]`` entries from a pack ``inputs.toml``."""
    knowledge: list[object] = []
    for raw_k in raw_entries:
        topic = raw_k.get("topic")
        freshness = raw_k.get("freshness", "evergreen")
        if not topic:
            raise error_cls("missing_topic", f"{path}: a knowledge entry has no 'topic'")
        if freshness not in valid_freshness:
            raise error_cls(
                "unknown_freshness",
                f"knowledge.{topic}: freshness={freshness!r} not in {sorted(valid_freshness)}",
            )
        k_v = raw_k.get("variants")
        k_variants = tuple(str(v) for v in k_v) if isinstance(k_v, list) else ()
        knowledge.append(
            knowledge_cls(
                topic=topic,
                required=bool(raw_k.get("required", False)),
                freshness=freshness,
                variants=k_variants,
            )
        )
    return tuple(knowledge)


def parse_context_section(
    path: Path,
    raw_entries: list[dict[str, object]],
    *,
    read_variants: Callable[[Path, str, object], tuple[str, ...]],
    context_cls: type,
    error_cls: type[ValueError],
) -> tuple[object, ...]:
    """Parse and validate ``[[context]]`` entries from a pack ``inputs.toml``."""
    context: list[object] = []
    for raw_c in raw_entries:
        name = raw_c.get("name")
        if not isinstance(name, str) or not name:
            raise error_cls("missing_context_name", f"{path}: a context entry has no 'name'")
        try:
            _safe_segment(name, "context name")
        except ValueError as exc:
            raise error_cls("invalid_context_name", f"{path}: {exc}") from exc
        max_bytes = raw_c.get("max_bytes")
        if max_bytes is not None and (not isinstance(max_bytes, int) or max_bytes <= 0):
            raise error_cls(
                "invalid_max_bytes",
                f"context.{name}: max_bytes={max_bytes!r} must be a positive integer",
            )
        context.append(
            context_cls(
                name=name,
                required=bool(raw_c.get("required", False)),
                max_bytes=max_bytes,
                variants=read_variants(path, name, raw_c.get("variants")),
            )
        )
    return tuple(context)


def parse_integrations_section(
    path: Path,
    raw_entries: list[dict[str, object]],
    *,
    valid_providers: frozenset[str],
    integration_cls: type,
    error_cls: type[ValueError],
) -> tuple[object, ...]:
    """Parse and validate ``[[integrations]]`` entries from a pack ``inputs.toml``."""
    integrations: list[object] = []
    for raw_i in raw_entries:
        provider = raw_i.get("provider")
        if not provider:
            raise error_cls("missing_provider", f"{path}: an integrations entry has no 'provider'")
        if provider not in valid_providers:
            raise error_cls(
                "unknown_provider",
                f"integrations.{provider}: provider={provider!r} not in {sorted(valid_providers)}",
            )
        integrations.append(
            integration_cls(provider=provider, required=bool(raw_i.get("required", True)))
        )
    return tuple(integrations)
