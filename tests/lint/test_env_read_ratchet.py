"""AST ratchet: direct os.getenv / os.environ reads outside gtm_core/settings.py (PRD-096 ST-T9)."""

from __future__ import annotations

import ast
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ROOTS = ("agent", "gtm_core", "backend", "cockpit", "mcp_server", "voice_mcp")

# Per-package ceilings for direct os.getenv / os.environ.get / os.environ[...] reads
# outside gtm_core/settings.py. May only stay flat or shrink.
MAX_ENV_READS: dict[str, int] = {
    "agent": 139,
    "gtm_core": 170,
    "backend": 133,
    "cockpit": 30,
    "mcp_server": 35,
    "voice_mcp": 10,
}


def _is_env_read(node: ast.AST) -> bool:
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        if (
            node.func.attr == "getenv"
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "os"
        ):
            return True
        if (
            node.func.attr == "get"
            and isinstance(node.func.value, ast.Attribute)
            and node.func.value.attr == "environ"
            and isinstance(node.func.value.value, ast.Name)
            and node.func.value.value.id == "os"
        ):
            return True
    if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Attribute):
        if (
            node.value.attr == "environ"
            and isinstance(node.value.value, ast.Name)
            and node.value.value.id == "os"
            and isinstance(node.ctx, ast.Load)
        ):
            return True
    return False


def scan_env_reads(repo: Path = REPO, roots: tuple[str, ...] = ROOTS) -> dict[str, int]:
    counts = dict.fromkeys(roots, 0)
    for root in roots:
        root_path = repo / root
        if not root_path.exists():
            continue
        for path in sorted(root_path.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            rel = path.relative_to(repo).as_posix()
            if rel == "gtm_core/settings.py":
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
            for node in ast.walk(tree):
                if _is_env_read(node):
                    counts[root] += 1
    return counts


def test_env_reads_do_not_exceed_allowlist(tmp_path: Path) -> None:
    """ST-T9: direct env reads outside gtm_core/settings.py cannot exceed ceilings (+ positive control)."""
    actual = scan_env_reads()
    over = [
        f"{pkg}: {actual[pkg]} > {cap}" for pkg, cap in MAX_ENV_READS.items() if actual[pkg] > cap
    ]
    assert not over, (
        "Direct os.getenv/os.environ reads exceeded ceiling (route through gtm_core.settings):\n"
        + "\n".join(over)
    )

    # Positive control: a planted read in tmp_path is detected.
    pkg = tmp_path / "backend"
    pkg.mkdir()
    (pkg / "planted.py").write_text(
        'import os\nVAL = os.getenv("GTM_FICTIONAL_VAR")\n', encoding="utf-8"
    )
    planted = scan_env_reads(repo=tmp_path, roots=("backend",))
    assert planted["backend"] == 1
