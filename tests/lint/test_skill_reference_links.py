"""PRD-093 GM-R4: every relative `references/` link in a skill resolves inside that skill.

Complements `tests/skills/test_skill_references_are_cited.py` (which proves every file under
`references/` is named by its skill). This checks the reverse direction: every relative
markdown link pointing into `references/` (or between files in `references/`) must resolve
to a real file inside the same skill directory, with zero `..` traversal or absolute paths.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SKILLS_ROOT = REPO / "plugin" / "skills"

_MD_LINK_RE = re.compile(r"\[[^\]]+\]\(([^)#\s]+)(?:#[^)]*)?\)")


_GRANDFATHERED_CROSS_SKILL = frozenset({"product-partner-brief", "video-script"})


def _skill_markdown_docs(skill_dir: Path) -> tuple[list[Path], Path | None]:
    docs: list[Path] = []
    for fname in ("body_template.md", "SKILL.md"):
        f = skill_dir / fname
        if f.is_file():
            docs.append(f)
    refs_dir = skill_dir / "references"
    if not refs_dir.is_dir():
        return docs, None
    docs.extend(sorted(p for p in refs_dir.rglob("*.md") if p.is_file()))
    return docs, refs_dir.resolve()


def _is_reference_target(target: str, *, in_refs: bool) -> bool:
    if target.startswith(("http://", "https://", "mailto:", "file://", "#")):
        return False
    if "/docs/" in target or target.startswith("docs/") or target.endswith("/SKILL.md"):
        return False
    return "references/" in target or (in_refs and target.endswith(".md"))


def _validate_link(
    target: str,
    *,
    doc: Path,
    skills_root: Path,
    root_resolved: Path,
    skill_root: Path,
    allow_cross_skill: bool,
    in_refs: bool,
) -> str | None:
    if not _is_reference_target(target, in_refs=in_refs):
        return None
    rel_doc = doc.relative_to(skills_root)
    if target.startswith("/"):
        return f"{rel_doc}: disallowed absolute link {target!r}"
    resolved = (doc.parent / target).resolve()
    try:
        resolved.relative_to(root_resolved)
    except ValueError:
        return f"{rel_doc}: link {target!r} escapes skills root"
    if not allow_cross_skill:
        if ".." in Path(target).parts:
            return f"{rel_doc}: disallowed '..' traversal {target!r}"
        try:
            resolved.relative_to(skill_root)
        except ValueError:
            return f"{rel_doc}: link {target!r} escapes skill dir"
    return None if resolved.is_file() else f"{rel_doc}: broken reference link {target!r}"


def find_broken_reference_links(skills_root: Path = SKILLS_ROOT) -> list[str]:
    if not skills_root.is_dir():
        return [f"skills root missing: {skills_root}"]
    errors: list[str] = []
    root_resolved = skills_root.resolve()

    for skill_dir in sorted(p for p in skills_root.iterdir() if p.is_dir()):
        skill_root = skill_dir.resolve()
        allow_cross_skill = skill_dir.name in _GRANDFATHERED_CROSS_SKILL
        docs, refs_resolved = _skill_markdown_docs(skill_dir)
        for doc in docs:
            text = doc.read_text(encoding="utf-8")
            in_refs = refs_resolved is not None and refs_resolved in doc.resolve().parents
            for m in _MD_LINK_RE.finditer(text):
                err = _validate_link(
                    m.group(1),
                    doc=doc,
                    skills_root=skills_root,
                    root_resolved=root_resolved,
                    skill_root=skill_root,
                    allow_cross_skill=allow_cross_skill,
                    in_refs=in_refs,
                )
                if err is not None:
                    errors.append(err)
    return errors


def test_all_skill_reference_links_resolve_locally():
    assert find_broken_reference_links() == []


def test_negative_controls_catch_traversal_and_missing_targets(tmp_path):
    skill = tmp_path / "demo-skill"
    (skill / "references").mkdir(parents=True)
    (skill / "references" / "ok.md").write_text("# ok\n", encoding="utf-8")
    (tmp_path / "other").mkdir()
    (tmp_path / "other" / "secret.md").write_text("# nope\n", encoding="utf-8")

    (skill / "body_template.md").write_text(
        "[Good](references/ok.md)\n"
        "[Missing](references/missing.md)\n"
        "[Escape](../other/references/secret.md)\n",
        encoding="utf-8",
    )
    errs = find_broken_reference_links(tmp_path)
    assert any("missing.md" in e for e in errs)
    assert any("../other/references/secret.md" in e for e in errs)
    assert not any("ok.md" in e for e in errs)


def test_progressive_disclosure_line_ceilings_and_ref_corpus_negative(tmp_path):
    from tests.lint import test_skill_command_corpus as corpus_lint

    governed = (
        "seo-audit",
        "seo-competitor-analysis",
        "seo-keyword-research",
        "seo-keyword-clustering",
        "ai-search-visibility",
        "web-copywriting",
        "page-cro",
        "comparison-pages",
        "product-launch",
        "growth-teardown",
        "offer-design",
        "creator-partnerships",
    )
    for name in governed:
        sdir = SKILLS_ROOT / name
        body_lines = len((sdir / "body_template.md").read_text(encoding="utf-8").splitlines())
        assert body_lines <= 220, f"{name}: body_template.md is {body_lines} lines (> 220)"
        total = body_lines + sum(
            len(p.read_text(encoding="utf-8").splitlines())
            for p in (sdir / "references").glob("*.md")
        )
        assert total <= 900, f"{name}: combined lines {total} (> 900)"

    from agent.permissions import classify_tool

    ref_dir = tmp_path / "demo" / "references"
    ref_dir.mkdir(parents=True)
    bad_ref = ref_dir / "foo.md"
    bad_ref.write_text("```bash\nrm -rf /tmp/something\n```\n", encoding="utf-8")
    blocks = list(corpus_lint._shell_blocks(bad_ref.read_text(encoding="utf-8")))
    assert blocks
    assert classify_tool("Bash", {"command": blocks[0][1]}) != "allow"
