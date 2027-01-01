"""PRD-093 Phase D: shrink-only body_template.md line-count ratchet (<= 450 lines)."""

from __future__ import annotations

from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
MAX_BODY_LINES = 450

# Shrink-only >450-line ceilings for grandfathered skills (PRD-093 Phase D, 2026-11-22).
_GRANDFATHERED_LINE_BUDGETS: dict[str, int] = {
    "build-deck": 730,
    "market-intelligence": 708,
    "email-quality": 662,
    "market-harvest": 575,
    "case-study": 575,
    "video-storyboard": 562,
    "video-avatar": 522,
    "video-finish": 512,
    "video-router": 468,
}


def load_body_line_allowlist(allowlist_path: Path | None = None) -> dict[str, int]:
    """Load shrink-only per-skill >450-line ceilings."""
    if allowlist_path is None:
        return dict(_GRANDFATHERED_LINE_BUDGETS)
    if not allowlist_path.is_file():
        raise ValueError(f"body line budget allowlist missing: {allowlist_path}")
    out: dict[str, int] = {}
    for lineno, raw in enumerate(allowlist_path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 3)
        if len(parts) < 4 or not parts[1].isdigit():
            raise ValueError(
                f"{allowlist_path.name}:{lineno}: expected '<skill> <max_lines> <YYYY-MM-DD> <reason>'"
            )
        out[parts[0]] = int(parts[1])
    return out


def scan_body_line_budget(
    repo: Path,
    *,
    allowlist_path: Path | None = None,
    max_lines: int = MAX_BODY_LINES,
) -> list[str]:
    """Enforce <= 450 lines (or shrink-only allowlist ceiling) on every body_template.md."""
    try:
        ratchet = load_body_line_allowlist(allowlist_path)
    except (OSError, ValueError) as exc:
        return [f"  {exc}"]

    skills_dir = repo / "plugin" / "skills"
    bodies = sorted(skills_dir.glob("*/body_template.md"))
    if not bodies:
        return ["  no body_template.md files found under plugin/skills/"]

    findings: list[str] = []
    for body in bodies:
        name = body.parent.name
        n = len(body.read_text(encoding="utf-8").splitlines())
        cap = ratchet.get(name, max_lines)
        if n > cap:
            findings.append(
                f"  plugin/skills/{name}/body_template.md: {n} lines (budget {cap}; "
                "split into references/*.md or trim)"
            )
    return findings


def test_live_body_line_budget_passes():
    assert scan_body_line_budget(REPO) == []


def test_split_prd093_skills_are_under_450_lines():
    for name in ("email-sequence", "video-script", "prospect", "video-render", "solution-design"):
        body = REPO / "plugin" / "skills" / name / "body_template.md"
        if not body.is_file():
            continue  # private stub in OSS carve
        n = len(body.read_text(encoding="utf-8").splitlines())
        assert n <= MAX_BODY_LINES, f"{name}/body_template.md is {n} lines (> {MAX_BODY_LINES})"


def test_body_line_budget_catches_unlisted_bloat_and_ratchet_growth(tmp_path: Path):
    skills_dir = tmp_path / "plugin" / "skills"
    (skills_dir / "new-skill").mkdir(parents=True)
    (skills_dir / "grandfathered").mkdir(parents=True)
    allow = tmp_path / "allow.txt"
    allow.write_text("grandfathered 500 2026-11-22 legacy\n", encoding="utf-8")

    (skills_dir / "new-skill" / "body_template.md").write_text(
        "\n".join(["line"] * 451) + "\n", encoding="utf-8"
    )
    (skills_dir / "grandfathered" / "body_template.md").write_text(
        "\n".join(["line"] * 500) + "\n", encoding="utf-8"
    )
    findings = scan_body_line_budget(tmp_path, allowlist_path=allow)
    assert any("new-skill" in f and "451" in f for f in findings)

    # Grandfathered skill growing past its ceiling must fail
    (skills_dir / "new-skill" / "body_template.md").write_text("ok\n", encoding="utf-8")
    (skills_dir / "grandfathered" / "body_template.md").write_text(
        "\n".join(["line"] * 501) + "\n", encoding="utf-8"
    )
    findings = scan_body_line_budget(tmp_path, allowlist_path=allow)
    assert any("grandfathered" in f and "501" in f for f in findings)
