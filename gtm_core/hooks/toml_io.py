"""Hand-rolled TOML rendering/parsing for the hook bank (stdlib-only: tomllib reads, this writes).

Split from hooks.py (PRD-101 PI-R4.1 Batch 6.9); code moved verbatim.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

from .schema import HookBank

__all__ = ["_toml_escape", "_render_toml", "toml_inline_list", "_read_toml"]


def _toml_escape(value: str) -> str:
    """Basic TOML string escaping for quoted values."""
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _render_beats(beats) -> list[str]:
    lines = ["", "# Format-specific opening-beat variants"]
    for beat in beats:
        lines.append("[[hook.opening_beats]]")
        lines.append(f'format = "{_toml_escape(beat.format)}"')
        lines.append(f'variant = "{_toml_escape(beat.variant)}"')
        if beat.text is not None:
            lines.append(f'text = "{_toml_escape(beat.text)}"')
        if beat.video is not None:
            lines.append(f'video = "{_toml_escape(beat.video)}"')
        if beat.image is not None:
            lines.append(f'image = "{_toml_escape(beat.image)}"')
        if beat.pattern_id is not None:
            lines.append(f'pattern_id = "{_toml_escape(beat.pattern_id)}"')
        lines.append("")
    return lines


def _render_history(history) -> list[str]:
    lines = ["", "# Append-only promotion/demotion history"]
    for ev in history:
        lines.append("[[hook.history]]")
        lines.append(f'event = "{_toml_escape(ev.event)}"')
        lines.append(f'at = "{_toml_escape(ev.at)}"')
        lines.append(f'evidence = "{_toml_escape(ev.evidence)}"')
        lines.append("")
    return lines


def _render_hook(hook) -> list[str]:
    lines: list[str] = []
    lines.append("[[hook]]")
    lines.append(f'id = "{_toml_escape(hook.id)}"')
    lines.append(f'angle = "{_toml_escape(hook.angle)}"')
    lines.append(f'payoff_promise = "{_toml_escape(hook.payoff_promise)}"')
    if hook.proof_required:
        lines.append(f"proof_required = {toml_inline_list(hook.proof_required)}")
    if hook.formats:
        lines.append(f"formats = {toml_inline_list(hook.formats)}")
    if hook.tone is not None:
        lines.append(f'tone = "{_toml_escape(hook.tone)}"')
    if hook.max_impressions:
        lines.append(f"max_impressions = {hook.max_impressions}")
    if hook.fatigue_window_days != 30:
        lines.append(f"fatigue_window_days = {hook.fatigue_window_days}")
    if hook.created_at:
        lines.append(f'created_at = "{_toml_escape(hook.created_at)}"')
    if hook.status != "test":
        lines.append(f'status = "{_toml_escape(hook.status)}"')
    if hook.source_signal is not None:
        lines.append(f'source_signal = "{_toml_escape(hook.source_signal)}"')
    if hook.pillar is not None:
        lines.append(f'pillar = "{_toml_escape(hook.pillar)}"')
    if hook.goal is not None:
        lines.append(f'goal = "{_toml_escape(hook.goal)}"')

    if hook.opening_beats:
        lines.extend(_render_beats(hook.opening_beats))

    if hook.history:
        lines.extend(_render_history(hook.history))
    lines.append("")
    return lines


def _render_toml(bank: HookBank) -> str:
    """Hand-rolled TOML writer so gtm_core stays stdlib-only.

    tomllib reads; this writes. Output is deterministic and minimal.
    """
    lines: list[str] = [
        "# Hook bank — generated or hand-edited. This file is the authoritative hook library.",
        f"# authoritative_source: {bank.authoritative}",
    ]
    if bank.migrated_from_sha:
        lines.append(f"# migrated_from_sha: {bank.migrated_from_sha}")
    lines.append("")

    banned = bank.banned.to_raw()
    if banned:
        lines.append("[banned]")
        for key in ("stems", "angles"):
            if key in banned:
                lines.append(f"{key} = {toml_inline_list(banned[key])}")
        lines.append("")

    for hook in bank.hooks:
        lines.extend(_render_hook(hook))

    return "\n".join(lines) + "\n"


def toml_inline_list(items: list[str]) -> str:
    if not items:
        return "[]"
    return "[" + ", ".join(f'"{_toml_escape(i)}"' for i in items) + "]"


def _read_toml(path: Path) -> dict:
    with path.open("rb") as fh:
        return tomllib.load(fh)
