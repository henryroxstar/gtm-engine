"""Leaked-content detection: private stub lines appearing in the public corpus.

Split from gating.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

from pathlib import Path

from .entitlement import stub_list
from .stubs import strip_interface_contract

__all__ = [
    "_MIN_LEAK_LINE_LEN",
    "_content_files",
    "_collect_lines",
    "find_leaked_content",
]


_MIN_LEAK_LINE_LEN = 40


def _content_files(skill_dir: Path) -> list[Path]:
    """Every file under a skill's plugin directory except ``SKILL.md`` — the
    generated/shared frontmatter+body is never the withheld asset; the withheld asset
    is whatever else is there (``body_template.md``, ``references/*``, ...)."""
    if not skill_dir.is_dir():
        return []
    return [p for p in skill_dir.rglob("*") if p.is_file() and p.name != "SKILL.md"]


def _collect_lines(paths: list[Path], min_len: int = _MIN_LEAK_LINE_LEN) -> set[str]:
    lines: set[str] = set()
    for p in paths:
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if p.name == "body_template.md":
            text = strip_interface_contract(text)
        for raw in text.splitlines():
            line = raw.strip()
            if len(line) >= min_len:
                lines.add(line)
    return lines


def find_leaked_content(carved_root: Path, plugin_source_root: Path | None = None) -> list[str]:
    """Verified backstop for :func:`stub_carve`: confirm none of a private skill's
    WITHHELD source content (never its ``SKILL.md`` interface, which is meant to ship)
    reached ``carved_root``.

    "Distinguishing" content only — a line is checked ONLY if it does not also appear
    in some PUBLIC skill's own (legitimately-shipped) files. Prompt authoring in this
    repo shares a lot of boilerplate prose across the whole skill library ("Resolve the
    active profile...", standard read-only warnings, ...); a plain substring/line sweep
    over that boilerplate produces false positives on every public skill that happens
    to share a sentence with a private one. Set-difference against the public corpus is
    what makes this check precise rather than merely loud.
    """
    # The repo root is one level further up than in the pre-split gating.py (PI-R4.1
    # Batch 6.10a: this submodule sits inside the gating/ package directory).
    plugin_source_root = plugin_source_root or (
        Path(__file__).resolve().parent.parent.parent / "plugin"
    )
    skills_root = plugin_source_root / "skills"
    private = stub_list()
    public_lines: set[str] = set()
    private_lines: set[str] = set()
    if skills_root.is_dir():
        for skill_dir in sorted(skills_root.iterdir()):
            if not skill_dir.is_dir():
                continue
            lines = _collect_lines(_content_files(skill_dir))
            if skill_dir.name in private:
                private_lines |= lines
            else:
                public_lines |= lines
    distinguishing = private_lines - public_lines
    if not distinguishing:
        return []

    hits: list[str] = []
    carved_root = Path(carved_root)
    for p in carved_root.rglob("*"):
        if not p.is_file() or ".git" in p.parts:
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for raw in text.splitlines():
            line = raw.strip()
            if line in distinguishing:
                hits.append(f"{p}: {line[:160]}")
    return hits
