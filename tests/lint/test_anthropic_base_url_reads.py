"""``ANTHROPIC_BASE_URL`` is never read with an ``os.getenv`` default (issue #1032).

Compose passes the variable through as ``""`` when unset, so a default never applies and the
request goes to a URL with no host. Use :func:`gtm_core.models.anthropic_base_url`.
"""

from __future__ import annotations

import ast
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ROOTS = ("agent", "gtm_core", "backend", "cockpit", "mcp_server", "voice_mcp")


def _reads_with_default(source: str) -> list[int]:
    return [
        node.lineno
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in {"get", "getenv"}
        and len(node.args) == 2
        and isinstance(node.args[0], ast.Constant)
        and node.args[0].value == "ANTHROPIC_BASE_URL"
    ]


def test_no_default_argument_reads_of_the_base_url() -> None:
    found = [
        f"{path.relative_to(REPO)}:{line}"
        for root in ROOTS
        for path in sorted((REPO / root).rglob("*.py"))
        for line in _reads_with_default(path.read_text(encoding="utf-8"))
    ]
    assert not found, f"use gtm_core.models.anthropic_base_url instead: {found}"
    # Positive control: the pattern this exists for is seen.
    assert _reads_with_default('import os\nos.getenv("ANTHROPIC_BASE_URL", "x")\n') == [2]
