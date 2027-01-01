"""agent.readiness — the pack-activation readiness check (PRD §5, the "second brain" gap).

Diffs a pack's ``PackInputs`` (settings + knowledge, §5's two-class inputs) against a
profile's two stores — ``PROFILE.md`` (settings, by key) and ``knowledge/`` (corpus, by
topic via ``resolve_knowledge_file``, product-first) — and returns a traffic-light
report so an operator activating a pack knows exactly what's missing and why, instead of
the pack silently running on empty/stale context.

Lives in ``agent/`` (not ``gtm_core/``, despite the PRD's illustrative path) because it
needs ``agent.profiles.read_profile_field`` for settings — and ``gtm_core`` must never
import ``agent`` (tests/contracts/test_layering.py enforces this). The knowledge half
(``resolve_knowledge_file``) is a legal ``agent -> gtm_core`` import either way.

Freshness prefers the authoritative per-file ``refreshed:`` frontmatter stamp (the human's
last-verified date, ``gtm_core.knowledge_meta`` — Phase 1 of the knowledge-lifecycle PRD),
falling back to filesystem mtime for files that predate the metadata. Semantic/embedding
retrieval remains deliberately deferred until the messy knowledge tail demands it.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

from gtm_core import knowledge_meta
from gtm_core.field_labels import PROVIDER_NAMES, copy_for
from gtm_core.packs.loader import PackInputs
from gtm_core.paths import resolve_knowledge_file
from gtm_core.prospects_backlog import rubric_usable

from .profiles import profile_dir, read_profile_field

GREEN = "green"
YELLOW = "yellow"
RED = "red"

PROVIDER_DISPLAY_NAMES = PROVIDER_NAMES

#: The one knowledge topic whose CONTENT is checked as well as its presence (see ``rubric_usable``).
_RUBRIC_TOPIC = "icp-scoring.toml"

#: Freshness policies with a bounded window. "evergreen" (not listed here) never stales.
_FRESHNESS_WINDOW_DAYS = {"90d": 90}


def _topic_name(topic: str) -> str:
    """The topic in a person's words; the raw name only for a topic nobody has described."""
    return copy_for("knowledge", topic).get("label", topic)


def _knowledge_age_days(path: Path, now: float) -> float:
    """Age of a knowledge file in days — prefers the ``refreshed:`` frontmatter stamp (a human's
    last-verified date), falling back to filesystem mtime for files that predate the metadata."""
    stamp = knowledge_meta.refreshed_date(path)
    if stamp is not None:
        return (now - time.mktime(stamp.timetuple())) / 86400
    return (now - path.stat().st_mtime) / 86400


@dataclass(frozen=True)
class ReadinessItem:
    """One settings key, knowledge topic, context input, or integration readiness verdict."""

    kind: str  # "setting" | "knowledge" | "context" | "integration"
    name: str  # settings key, knowledge topic, or provider name
    status: str  # GREEN | YELLOW | RED
    required: bool
    detail: str = ""


@dataclass(frozen=True)
class ReadinessReport:
    items: tuple[ReadinessItem, ...]

    @property
    def blocked(self) -> bool:
        """True if any REQUIRED input is missing — pack activation must refuse to run."""
        return any(i.status == RED and i.required for i in self.items)

    @property
    def degraded(self) -> bool:
        """True if anything is stale or an optional input is missing — runs, but flagged."""
        return any(i.status in (YELLOW, RED) for i in self.items)


def check_readiness(
    profiles_root: Path,
    profile: str,
    inputs: PackInputs,
    *,
    product: str | None = None,
    now: float | None = None,
    context: dict[str, str] | None = None,
    configured_integrations: ConfiguredIntegrations = None,
) -> ReadinessReport:
    """Diff ``inputs`` against ``profile``'s PROFILE.md + knowledge/ corpus.

    Raises ``ValueError`` (via :func:`agent.profiles.profile_dir`) if ``profile`` doesn't
    exist — activating a pack for an unknown profile is a caller error, not a readiness
    gap. ``now`` is injectable (epoch seconds) for deterministic freshness tests;
    defaults to :func:`time.time`.
    """
    now = time.time() if now is None else now
    pdir = profile_dir(profiles_root, profile)
    profile_md = pdir / "PROFILE.md"
    text = profile_md.read_text(encoding="utf-8") if profile_md.is_file() else ""

    items: list[ReadinessItem] = []

    for s in inputs.settings:
        value = read_profile_field(text, s.key) if text else None
        if value:
            items.append(ReadinessItem("setting", s.key, GREEN, s.required))
        else:
            items.append(
                ReadinessItem(
                    "setting",
                    s.key,
                    RED,
                    s.required,
                    detail=(
                        "You'll be asked for this when you start."
                        if s.source == "ask"
                        else "This is missing from your company details."
                    ),
                )
            )

    for k in inputs.knowledge:
        # A topic that already names its extension ("icp-scoring.toml") resolves as written; a bare one is a .md.
        filename = k.topic if Path(k.topic).suffix else f"{k.topic}.md"
        path = resolve_knowledge_file(profiles_root, profile, filename, product=product)
        if k.topic == _RUBRIC_TOPIC and (reason := rubric_usable(path)):
            # Present is not enough: a rubric that cannot rank is the same as none (PRD 2026-10-30 R1).
            items.append(ReadinessItem("knowledge", k.topic, RED, k.required, detail=reason))
            continue
        if not path.is_file():
            items.append(
                ReadinessItem(
                    "knowledge",
                    k.topic,
                    RED,
                    k.required,
                    detail=f"{_topic_name(k.topic)}: not added yet",
                )
            )
            continue

        window_days = _FRESHNESS_WINDOW_DAYS.get(k.freshness)
        if window_days is None:  # "evergreen" — presence is enough
            items.append(ReadinessItem("knowledge", k.topic, GREEN, k.required))
            continue

        age_days = _knowledge_age_days(path, now)
        if age_days > window_days:
            items.append(
                ReadinessItem(
                    "knowledge",
                    k.topic,
                    YELLOW,
                    k.required,
                    detail=(
                        f"{_topic_name(k.topic)}: last checked {age_days:.0f} days ago, "
                        f"check it every {window_days} days"
                    ),
                )
            )
        else:
            items.append(ReadinessItem("knowledge", k.topic, GREEN, k.required))

    for c in getattr(inputs, "context", ()):
        val = (context.get(c.name) or "").strip() if context else None
        if val:
            items.append(ReadinessItem("context", c.name, GREEN, c.required))
        elif c.required:
            items.append(
                ReadinessItem(
                    "context",
                    c.name,
                    RED,
                    c.required,
                    detail=f"{copy_for('context', c.name).get('label', c.name)}: not added yet",
                )
            )
        else:
            items.append(ReadinessItem("context", c.name, GREEN, c.required))

    items.extend(_evaluate_integrations(inputs, configured_integrations))
    return ReadinessReport(items=tuple(items))


ConfiguredIntegrations = set[str] | dict[str, str] | None


def _evaluate_integrations(
    inputs: PackInputs,
    configured_integrations: ConfiguredIntegrations,
) -> list[ReadinessItem]:
    if isinstance(configured_integrations, dict):
        active_integrations = {
            k for k, v in configured_integrations.items() if v not in ("unreadable", "unavailable")
        }
        unreadable_integrations = {
            k for k, v in configured_integrations.items() if v == "unreadable"
        }
        unavailable_integrations = {
            k for k, v in configured_integrations.items() if v == "unavailable"
        }
    else:
        active_integrations = set(configured_integrations or ())
        unreadable_integrations = set()
        unavailable_integrations = set()

    items: list[ReadinessItem] = []
    for i in getattr(inputs, "integrations", ()):
        display = PROVIDER_DISPLAY_NAMES.get(i.provider, i.provider.capitalize())
        if i.provider in active_integrations:
            items.append(ReadinessItem("integration", i.provider, GREEN, i.required))
        elif i.provider in unreadable_integrations:
            items.append(
                ReadinessItem(
                    "integration",
                    i.provider,
                    RED,
                    i.required,
                    detail=f"{display} API key is corrupted or unreadable — re-connect it in Settings > Integrations",
                )
            )
        elif i.provider in unavailable_integrations:
            items.append(
                ReadinessItem(
                    "integration",
                    i.provider,
                    RED,
                    i.required,
                    detail=f"{display} API key is temporarily unavailable on our side — no action needed; we have been alerted",
                )
            )
        elif i.required:
            items.append(
                ReadinessItem(
                    "integration",
                    i.provider,
                    RED,
                    True,
                    detail=f"{display} API key is not configured — add it in Settings > Integrations",
                )
            )
        else:
            items.append(
                ReadinessItem(
                    "integration",
                    i.provider,
                    YELLOW,
                    False,
                    detail=f"Optional: {display} API key is not configured",
                )
            )
    return items
