"""The capabilities a pack step's skill asks preflight for, and whether the step loads a provider for each.

Preflight is told which MCP servers the step loads and reports a capability none of them provides as "not
loaded in this step (used later)", never as missing (client issue #415). That is right for a connector a LATER
step uses and wrong for one THIS step needs: a step whose servers were narrowed so that it no longer loads the
contact provider would pass preflight instead of stopping. So the needs a skill declares
(``gtm_core.preflight --need ...`` in its ``SKILL.md``) are checked against the step's ``mcp_servers`` here, once,
for both the shipped packs (tests/contracts) and a tenant override that narrows a step (``tenant.py``).

A capability with the free ``web`` floor is always satisfiable and is not checked.
"""

from __future__ import annotations

import re
from pathlib import Path

from gtm_core.preflight import CAPABILITIES

_PLUGIN_SKILLS = Path(__file__).resolve().parents[2] / "plugin" / "skills"
_NEED = re.compile(r"gtm_core\.preflight\b[^`]*?--need\s+([a-z_,]+)", re.S)


def skill_needs(skill: str | None, skills_root: Path | None = None) -> set[str]:
    """The capabilities ``skill`` passes to ``gtm_core.preflight --need``; empty when it names none."""
    if not skill:
        return set()
    root = skills_root or _PLUGIN_SKILLS
    skill_dir = root / skill
    candidates = [skill_dir / "SKILL.md", skill_dir / "body_template.md"]
    refs_dir = skill_dir / "references"
    if refs_dir.is_dir():
        candidates.extend(sorted(p for p in refs_dir.rglob("*.md") if p.is_file()))
    found_needs: set[str] = set()
    for body in candidates:
        if body.is_file():
            text = body.read_text(encoding="utf-8")
            found_needs.update(n for found in _NEED.findall(text) for n in found.split(",") if n)
    return found_needs


def providers(capability: str) -> set[str]:
    """Every server that can provide ``capability`` (``a+b`` entries mean both are used)."""
    return {p for spec in CAPABILITIES[capability]["providers"] for p in spec.split("+")}


def unmet_needs(skill: str | None, mcp_servers: tuple[str, ...] | None) -> dict[str, list[str]]:
    """Capability -> its providers, for each need ``skill`` has that ``mcp_servers`` loads none of.

    ``mcp_servers is None`` means the step is not narrowed (it loads the pack default), so nothing is unmet.
    """
    if mcp_servers is None:
        return {}
    loaded = set(mcp_servers)
    unmet: dict[str, list[str]] = {}
    for need in sorted(skill_needs(skill)):
        if need not in CAPABILITIES:
            continue
        wanted = providers(need)
        if "web" not in wanted and not wanted & loaded:
            unmet[need] = sorted(wanted)
    return unmet
