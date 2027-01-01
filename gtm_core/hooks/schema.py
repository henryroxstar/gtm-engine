"""Hook bank schema — the dataclasses that mirror one ``hooks.toml`` row and the whole bank.

Split from hooks.py (PRD-101 PI-R4.1 Batch 6.9); code moved verbatim.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

__all__ = [
    "OpeningBeat",
    "HistoryEvent",
    "Hook",
    "BannedConfig",
    "HookBank",
    "_utc_now_iso",
    "_str_list",
]


@dataclass
class OpeningBeat:
    """One format-specific execution of a hook.

    ``pattern_id`` is optional and names the X post structure this beat uses (see
    `gtm_core.tweet_patterns` — a `single`/`thread` closed vocabulary, distinct from
    `hook_score.py`'s unrelated "pattern" scoring component). Beat-level, not hook-level: a
    hook's `single` and `thread` executions are different shapes and may use different
    structures.
    """

    format: str
    variant: str = "A"
    text: str | None = None
    video: str | None = None
    image: str | None = None
    pattern_id: str | None = None

    @classmethod
    def from_raw(cls, raw: dict) -> OpeningBeat:
        return cls(
            format=str(raw.get("format", "")),
            variant=str(raw.get("variant", "A")),
            text=raw.get("text"),
            video=raw.get("video"),
            image=raw.get("image"),
            pattern_id=raw.get("pattern_id"),
        )

    def to_raw(self) -> dict:
        out: dict[str, Any] = {"format": self.format, "variant": self.variant}
        if self.text is not None:
            out["text"] = self.text
        if self.video is not None:
            out["video"] = self.video
        if self.image is not None:
            out["image"] = self.image
        if self.pattern_id is not None:
            out["pattern_id"] = self.pattern_id
        return out


@dataclass
class HistoryEvent:
    """Append-only promotion/demotion record for a hook."""

    event: str  # "promoted", "demoted", "revived", "candidate_added"
    at: str
    evidence: str

    @classmethod
    def from_raw(cls, raw: dict) -> HistoryEvent:
        return cls(
            event=str(raw.get("event", "")),
            at=str(raw.get("at", _utc_now_iso())),
            evidence=str(raw.get("evidence", "")),
        )

    def to_raw(self) -> dict:
        return {"event": self.event, "at": self.at, "evidence": self.evidence}


@dataclass
class Hook:
    """Schema for one hook row in `hooks.toml`.

    `id` is stable forever. `status` is one of: candidate, test, proven, banned.
    """

    id: str
    angle: str
    payoff_promise: str
    proof_required: list[str] = field(default_factory=list)
    formats: list[str] = field(default_factory=list)
    tone: str | None = None
    max_impressions: int = 0
    fatigue_window_days: int = 30
    created_at: str = field(default_factory=lambda: _utc_now_iso()[:10])
    status: str = "test"
    opening_beats: list[OpeningBeat] = field(default_factory=list)
    history: list[HistoryEvent] = field(default_factory=list)
    source_signal: str | None = None
    pillar: str | None = None
    goal: str | None = None

    @classmethod
    def from_raw(cls, raw: dict) -> Hook:
        return cls(
            id=str(raw.get("id", "")),
            angle=str(raw.get("angle", "")),
            payoff_promise=str(raw.get("payoff_promise", "")),
            proof_required=_str_list(raw.get("proof_required")),
            formats=_str_list(raw.get("formats")),
            tone=raw.get("tone"),
            max_impressions=int(raw.get("max_impressions", 0) or 0),
            fatigue_window_days=int(raw.get("fatigue_window_days", 30) or 30),
            created_at=str(raw.get("created_at", _utc_now_iso()[:10])),
            status=str(raw.get("status", "test")),
            opening_beats=[OpeningBeat.from_raw(b) for b in raw.get("opening_beats") or []],
            history=[HistoryEvent.from_raw(h) for h in raw.get("history") or []],
            source_signal=raw.get("source_signal"),
            pillar=raw.get("pillar"),
            goal=raw.get("goal"),
        )

    def to_raw(self) -> dict:
        out: dict[str, Any] = {
            "id": self.id,
            "angle": self.angle,
            "payoff_promise": self.payoff_promise,
        }
        if self.proof_required:
            out["proof_required"] = self.proof_required
        if self.formats:
            out["formats"] = self.formats
        if self.tone is not None:
            out["tone"] = self.tone
        if self.max_impressions:
            out["max_impressions"] = self.max_impressions
        if self.fatigue_window_days != 30:
            out["fatigue_window_days"] = self.fatigue_window_days
        if self.created_at:
            out["created_at"] = self.created_at
        if self.status != "test":
            out["status"] = self.status
        if self.opening_beats:
            out["opening_beats"] = [b.to_raw() for b in self.opening_beats]
        if self.history:
            out["history"] = [h.to_raw() for h in self.history]
        if self.source_signal is not None:
            out["source_signal"] = self.source_signal
        if self.pillar is not None:
            out["pillar"] = self.pillar
        if self.goal is not None:
            out["goal"] = self.goal
        return out


@dataclass
class BannedConfig:
    """Tenant-declared banned stems/angles enforced by hooks_lint."""

    stems: list[str] = field(default_factory=list)
    angles: list[str] = field(default_factory=list)

    @classmethod
    def from_raw(cls, raw: dict | None) -> BannedConfig:
        if not raw:
            return cls()
        return cls(stems=_str_list(raw.get("stems")), angles=_str_list(raw.get("angles")))

    def to_raw(self) -> dict:
        out: dict[str, Any] = {}
        if self.stems:
            out["stems"] = self.stems
        if self.angles:
            out["angles"] = self.angles
        return out


@dataclass
class HookBank:
    """The full in-memory representation of `hooks.toml`."""

    hooks: list[Hook]
    banned: BannedConfig = field(default_factory=BannedConfig)
    authoritative: str = "hooks.toml"  # "hooks.toml" | "hook-matrix.md"
    migrated_from_sha: str | None = None

    def by_id(self, hook_id: str) -> Hook | None:
        for h in self.hooks:
            if h.id == hook_id:
                return h
        return None


def _utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _str_list(value: Any) -> list[str]:
    if not value:
        return []
    if isinstance(value, list):
        return [str(v) for v in value]
    if isinstance(value, str):
        return [value]
    return []
