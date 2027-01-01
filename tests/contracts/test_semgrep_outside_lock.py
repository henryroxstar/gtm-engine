"""Semgrep runs from its own pinned environments, never from the project lock.

Why this is held: every semgrep release pins ``opentelemetry-api~=1.37.0`` and one exact ``mcp``.
A tool in a project extra shares ONE resolution with the runtime, so semgrep in the ``lint`` extra
held a vulnerable OpenTelemetry in ``uv.lock`` (GHSA-xcq7-p3pf-p88h, GHSA-mf5v-w3w3-f6cg) and would
pin the runtime to it the day a runtime dependency needs OpenTelemetry (``mcp`` 2.x does).
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

HOW = (
    "Semgrep must stay out of pyproject.toml and uv.lock. Run it standalone instead: "
    "`uv run pre-commit run semgrep --all-files`, or `uv run --no-project --with "
    "semgrep==<rev> semgrep scan ...`. The comment on the lint extra in pyproject.toml says why."
)

#: Files that name a semgrep version besides .pre-commit-config.yaml (the source).
PIN_COPIES = (
    ".github/workflows/static-analysis.yml",
    ".claude/commands/main-preflight.md",
)


def test_semgrep_is_not_in_the_project_or_its_lock():
    project = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
    declared = [
        *project["project"]["dependencies"],
        *(r for reqs in project["project"].get("optional-dependencies", {}).values() for r in reqs),
        *(
            r
            for reqs in project.get("dependency-groups", {}).values()
            for r in reqs
            if isinstance(r, str)
        ),
    ]
    in_manifest = [r for r in declared if re.match(r"semgrep\b", r, re.IGNORECASE)]
    assert not in_manifest, f"pyproject.toml declares {in_manifest}. {HOW}"

    lock = tomllib.loads((REPO / "uv.lock").read_text(encoding="utf-8"))
    locked = [f"{p['name']} {p.get('version')}" for p in lock["package"] if p["name"] == "semgrep"]
    assert not locked, (
        f"uv.lock contains {locked}. If pyproject.toml no longer declares it, the lock is stale: "
        f"run `uv lock`. {HOW}"
    )


@pytest.mark.private_tree  # reads .claude/commands, which the public carve does not ship
def test_every_semgrep_pin_equals_the_pre_commit_rev():
    pre_commit = (REPO / ".pre-commit-config.yaml").read_text(encoding="utf-8")
    source = re.search(r"repo: https://github\.com/semgrep/semgrep\n\s+rev: v(\S+)", pre_commit)
    assert source, ".pre-commit-config.yaml no longer pins semgrep/semgrep with `rev: vX.Y.Z`"
    pin = source.group(1)

    for rel in PIN_COPIES:
        text = (REPO / rel).read_text(encoding="utf-8")
        assert "uv run semgrep" not in text, (
            f"{rel} calls `uv run semgrep`. Semgrep is not in the project environment, so that "
            f"runs whatever `semgrep` is on PATH (or nothing), not version {pin}. {HOW}"
        )
        copies = set(re.findall(r"semgrep==([0-9][0-9.]*[0-9])", text))
        assert copies == {pin}, (
            f"{rel} pins semgrep {sorted(copies) or 'nowhere'}; .pre-commit-config.yaml pins {pin}. "
            "Bump every copy in the same commit: .pre-commit-config.yaml (rev), "
            + ", ".join(PIN_COPIES)
            + "."
        )
