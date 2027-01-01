"""Interface-contract extraction and stub carving for gated skills.

Split from gating.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import re
import shutil
from collections.abc import Sequence
from pathlib import Path

from ..skills import codegen
from ..skills.base import GTMSkill
from .entitlement import _skills_by_name, stub_list
from .graphs import _graph_refs_for_skill
from .policy import GatingPolicyError

__all__ = [
    "_INTERFACE_HEADING_RE",
    "_NEXT_HEADING_RE",
    "extract_interface_contract",
    "strip_interface_contract",
    "render_stub_body",
    "_DOC_REF",
    "_public_doc_refs",
    "stub_carve",
]


_INTERFACE_HEADING_RE = re.compile(
    r"^(##\s+(?:Interface(?:\s+Contract)?|Contract)\b.*?)$", re.MULTILINE | re.IGNORECASE
)

_NEXT_HEADING_RE = re.compile(r"^#{1,2}\s+", re.MULTILINE)


def extract_interface_contract(text: str) -> str:
    """Extract the interface contract section from a skill's body text if present."""
    m = _INTERFACE_HEADING_RE.search(text)
    if not m:
        return ""
    start = m.end()
    rest = text[start:]
    next_heading = _NEXT_HEADING_RE.search(rest)
    if next_heading:
        return rest[: next_heading.start()].strip()
    return rest.strip()


def strip_interface_contract(text: str) -> str:
    """Strip the interface contract section from a skill's body text so only the
    withheld implementation remains for leak checking."""
    m = _INTERFACE_HEADING_RE.search(text)
    if not m:
        return text
    start = m.start()
    rest = text[m.end() :]
    next_heading = _NEXT_HEADING_RE.search(rest)
    if next_heading:
        return text[:start] + rest[next_heading.start() :]
    return text[:start]


def render_stub_body(
    skill: GTMSkill,
    graph_refs: list[str],
    contract: str = "",
    referenced_docs: Sequence[str] = (),
) -> str:
    lines = [
        "This capability is part of the hosted GTM Engine and is not included in this copy.",
        "",
        'Tell the user in one plain sentence: "Video and visual rendering are part of the hosted',
        "product, so I can't do this step here.\" Then stop. Do not improvise a replacement and do not fall back to",
        "another skill (an improvised substitute would spend budget on something the pack does not specify).",
        "",
        f"Its declared interface is above (`{skill.name}`, tier `{skill.capability_tier.value}`).",
    ]
    if graph_refs:
        joined = ", ".join(f"`{r}`" for r in graph_refs)
        lines.append(f"Pack graph node(s) that invoke it: {joined}.")
    lines += ["", "See `docs/SKILLS.md` for the full skill roster."]
    if referenced_docs:
        joined = ", ".join(f"`{d}`" for d in referenced_docs)
        lines.append(f"Docs it draws on that ship in this distribution: {joined}.")
    if contract.strip():
        lines += ["", "## Interface Contract", "", contract.strip()]
    return "\n".join(lines).rstrip("\n") + "\n\n" + codegen.OPERATOR_CLOSE_BLOCK


#: Any docs/*.md-shaped path — mirrors tests/lint/carve_surface_check.py's DOC_REF, kept
#: separate rather than imported since gtm_core must not depend on the tests/ tree.
_DOC_REF = re.compile(r"docs/[A-Za-z0-9/_.-]+\.md")


def _public_doc_refs(skill_dir: Path, carved_root: Path) -> list[str]:
    """``docs/*.md`` paths cited anywhere in a private skill's withheld files that also
    ship publicly (already carved under ``carved_root/docs``). The doc's own presence in
    the public tree means citing its filename leaks nothing new — this only lets a stub
    say which shipped doc its (withheld) recipe draws on, e.g. for
    ``tests/test_direct_response_patterns.py``'s cross-skill citation check."""
    found: list[str] = []
    seen: set[str] = set()
    for p in sorted(skill_dir.rglob("*")):
        if not p.is_file():
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for m in _DOC_REF.finditer(text):
            doc = m.group(0)
            if doc in seen:
                continue
            seen.add(doc)
            if (carved_root / doc).is_file():
                found.append(doc)
    return sorted(found)


def stub_carve(carved_root: Path) -> list[str]:
    """Replace every ``oss = "private"`` skill's directory under ``<carved_root>/plugin/
    skills/`` with a stub containing only a generated ``SKILL.md`` (frontmatter intact,
    body replaced) — the manifest that keeps ``gtm_core/skills/<name>.py`` unchanged.

    Wipes the WHOLE skill directory first (not just ``body_template.md``): a
    ``references/`` folder of prompt recipes is exactly as much the asset as the body
    itself, and this way a future file added to a private skill's folder is excluded
    automatically rather than needing this function updated to know about it.

    Raises :class:`GatingPolicyError` if a private skill has no manifest or no carved
    directory — both mean the carve is broken, not that the skill can be silently
    skipped.
    """
    carved_root = Path(carved_root)
    plugin_root = carved_root / "plugin"
    packs_root = carved_root / "packs"
    by_name = _skills_by_name()
    stubbed: list[str] = []
    for name in sorted(stub_list()):
        skill = by_name.get(name)
        if skill is None:
            raise GatingPolicyError(
                "unknown_skill",
                f"gating.toml resolves {name!r} as private but no manifest is registered",
            )
        skill_dir = plugin_root / "skills" / name
        if not skill_dir.is_dir():
            raise GatingPolicyError(
                "missing_skill_dir",
                f"private skill {name!r} has no carved directory at {skill_dir}",
            )
        contract = ""
        body_template_path = skill_dir / "body_template.md"
        if body_template_path.is_file():
            try:
                contract = extract_interface_contract(
                    body_template_path.read_text(encoding="utf-8")
                )
            except OSError:
                contract = ""
        referenced_docs = _public_doc_refs(skill_dir, carved_root)
        body = render_stub_body(
            skill,
            _graph_refs_for_skill(name, packs_root),
            contract=contract,
            referenced_docs=referenced_docs,
        )
        shutil.rmtree(skill_dir)
        skill_dir.mkdir(parents=True)
        # render_frontmatter() only (not codegen.render()): deliberately never emit a
        # fallback_note into a stub even though none of today's private skills set one —
        # the private axis must fail closed on future skills too.
        (skill_dir / "SKILL.md").write_text(
            codegen.render_frontmatter(skill) + body, encoding="utf-8"
        )
        stubbed.append(name)
    return stubbed
