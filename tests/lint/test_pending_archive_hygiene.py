import re
import subprocess
from pathlib import Path


def test_pending_md_sections_not_fully_closed():
    """
    Enforces the archiving rules for PENDING.md:
    1. Fully closed sections must be archived.
    2. Sections marked as (CLOSED) or (✅ complete) must be archived.
    3. Large epics with many completed items should have their narrative archived and follow-ups extracted.
    """
    repo_root = Path(__file__).parent.parent.parent
    pending_path = repo_root / "PENDING.md"

    if not pending_path.exists():
        return

    content = pending_path.read_text()

    # Split by ## or ###
    parts = re.split(r"^(#{2,3}\s+.*)", content, flags=re.MULTILINE)

    violations = []

    for i in range(1, len(parts), 2):
        header = parts[i].strip()
        body = parts[i + 1] if i + 1 < len(parts) else ""

        # Skip already archived stubs
        if "> **Archived" in body or "> **Closed" in body and len(body.splitlines()) < 20:
            if not ("[ ]" in body or "[x]" in body):
                continue

        open_count = body.count("[ ]")
        closed_count = body.count("[x]")
        lines = len(body.splitlines())

        # 1. Explicitly closed in header
        if re.search(r"\(CLOSED|\(✅ complete", header, re.IGNORECASE):
            violations.append(f"{header} (Header marked closed but not properly archived)")
            continue

        # 2. All checkboxes closed
        if closed_count > 0 and open_count == 0:
            violations.append(f"{header} (All tasks closed, needs archiving)")
            continue

        # 3. Extract Follow-ups Rule: Large sections that are mostly done
        if lines > 150 and closed_count > open_count:
            violations.append(
                f"{header} (Epic is {lines} lines with {closed_count} closed tasks. Extract the {open_count} follow-ups and archive the narrative)"
            )
            continue

    assert not violations, (
        "Found sections in PENDING.md that violate archiving rules.\n"
        "Rule: 'Extract Follow-ups Rule: When a major initiative is shipped, do not leave its narrative here just because minor follow-ups remain. Extract the open checkboxes and archive the completed epic.'\n\n"
        "Sections to fix:\n" + "\n".join(f"- {v}" for v in violations)
    )


# ── inbound citations follow a section out ─────────────────────────────────────────────────────
# Archiving a section (the rule above) used to leave every living pointer to it dangling: the
# backend deploy workflow's header cited a section archived on 2026-11-01 and still said
# production did not exist, though it had since 2026-09-19. A quoted section name after a
# mention of the backlog file is a checkable claim, so whoever archives a section learns in the
# same change which living files still point at it.

#: A quoted name after the backlog file, in prose, a code comment or a wrapped `#:` comment.
CITE = re.compile(r'PENDING\.md[`\])]*,?[#(§:]*\s[\s#(§:]*"([^"]{3,120})"')
#: Point-in-time folders and dated files may cite a section as it stood on their date.
DATED_DIRS = {"prds", "test-plans", "plans", "research", "audits", "archive"}
DATED_NAME = re.compile(r"^\d{4}-\d{2}-\d{2}")
SCANNED = {".md", ".py", ".sh", ".yml", ".yaml", ".toml", ".txt"}


def _norm(text: str) -> str:
    """One line, single spaces, with `#`/`#:` comment continuations joined."""
    return " ".join(re.sub(r"\n\s*#:?", " ", text).split())


def _living(rel: str) -> bool:
    p = Path(rel)
    return (
        p.suffix in SCANNED
        and p.parts[0] != "profiles"
        and rel != "PENDING.md"
        and not DATED_DIRS.intersection(p.parts[:-1])
        and not DATED_NAME.match(p.name)
    )


def dangling_pending_citations(repo: Path, files: list[str]) -> list[str]:
    """`file:line: "name"` for each quoted section name the backlog no longer contains."""
    pending = _norm((repo / "PENDING.md").read_text(encoding="utf-8"))
    out = []
    for rel in filter(_living, files):
        try:
            text = (repo / rel).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for m in CITE.finditer(text):
            name = _norm(m.group(1))
            if name not in pending:
                line = text.count("\n", 0, m.start()) + 1
                out.append(f'{rel}:{line}: "{name}"')
    return out


def test_living_files_cite_only_pending_sections_that_exist():
    repo_root = Path(__file__).parent.parent.parent
    if not (repo_root / "PENDING.md").exists():
        return
    try:
        listed = subprocess.run(
            ["git", "-C", str(repo_root), "ls-files"], capture_output=True, text=True, check=True
        )
    except (OSError, subprocess.CalledProcessError):
        return
    found = dangling_pending_citations(repo_root, listed.stdout.splitlines())
    assert not found, (
        "Living files cite backlog sections that are no longer there (archived or renamed):\n"
        + "\n".join(f"- {f}" for f in found)
        + "\nPoint each at the live section that now holds the work, or say the item was"
        " archived and when. Dated design notes are exempt."
    )


def test_a_citation_of_an_archived_section_is_reported(tmp_path):
    backlog = "PENDING.md"
    (tmp_path / backlog).write_text("# Backlog\n\n## Live section\n- [ ] item\n", encoding="utf-8")
    (tmp_path / "notes").mkdir()
    (tmp_path / "notes" / "guide.md").write_text(
        f'Owned by `{backlog}` ("Live section"); see {backlog} "Gone section".\n',
        encoding="utf-8",
    )
    (tmp_path / "tool.py").write_text(
        f'# held by {backlog}\n# "Live\n# section"\n', encoding="utf-8"
    )
    (tmp_path / "notes" / "prds").mkdir()
    (tmp_path / "notes" / "prds" / "note.md").write_text(
        f'{backlog} "Gone section"\n', encoding="utf-8"
    )
    files = ["notes/guide.md", "tool.py", "notes/prds/note.md", backlog]
    assert dangling_pending_citations(tmp_path, files) == ['notes/guide.md:1: "Gone section"']
