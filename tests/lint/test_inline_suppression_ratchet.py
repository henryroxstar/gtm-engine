"""Inline type-suppression ratchet: ignores and Any cannot grow (PRD-101 PI-R0.1, ST-5).

A zero type baseline (PI-R4.3) is only half the lock: the other half is that the tree cannot
buy its way back to green by silencing the checker. This ratchet freezes the three shapes of
inline suppression across the six runtime packages at their measured 2026-11-24 counts; each
ceiling may only SHRINK, like the HC-R0.1/HC-R0.3 anti-accretion ratchets.

Counting method (precise and stable):

* ``# type: ignore`` / ``# pyright: ignore`` — tokenize COMMENT tokens whose body (after the
  leading ``#`` and whitespace) STARTS with the directive, the exact form pyright honours.
  Prose that merely mentions the strings mid-comment, and string literals, never count.
* ``Any`` — every AST reference (``Name`` ``Any`` or ``Attribute`` ``.Any``): ``: Any`` and
  ``-> Any`` annotations, ``[Any]`` generic arguments, type aliases and ``cast(Any, ...)``.
  Comments and strings are excluded by construction; ``from typing import Any`` binds an
  alias, not a reference, so imports do not count.

The scan tolerates absent packages (the OSS carve withholds backend/, mcp_server/ and
voice_mcp/), and a smaller tree only lowers the counts — the same shape as the env-read
ratchet beside this file, so it ships in the public cut without a carve exclusion.
"""

from __future__ import annotations

import ast
import io
import re
import tokenize
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ROOTS = ("agent", "gtm_core", "backend", "cockpit", "mcp_server", "voice_mcp")

# 2026-11-24 PI-R0.1 ST-5 baseline: 77 type:ignore + 0 pyright:ignore + 1855 Any.
# Measured across the six runtime packages (excluding __pycache__). Each ceiling may only
# stay flat or shrink; lower it in the same commit that removes suppressions.
# Tightened 1867 -> 1855 (PRD-101 C-2): the split packages' pool/conn seams were typed with the
# structural gtm_core.db_protocols (admission/rows, provision helpers/api/agent_setup,
# session/store) and a mermaid Fragment TypedDict replaced two bare dict generics, removing 16
# propagated ``Any``. The pre-PRD Any baseline was 1782; the residual +73 is honest
# ``dict[str, Any]`` JSON-container typing in the split signatures, removable only with
# per-shape TypedDicts (the same debt that gates C-3 strict widening).
MAX_SUPPRESSIONS: dict[str, int] = {
    "type_ignore": 77,
    "pyright_ignore": 0,
    "any": 1855,
}

_TYPE_IGNORE = re.compile(r"^type:\s*ignore\b")
_PYRIGHT_IGNORE = re.compile(r"^pyright:\s*ignore\b")


def _is_any_ref(node: ast.AST) -> bool:
    return (isinstance(node, ast.Name) and node.id == "Any") or (
        isinstance(node, ast.Attribute) and node.attr == "Any"
    )


def scan_suppressions(repo: Path = REPO, roots: tuple[str, ...] = ROOTS) -> dict[str, int]:
    counts = dict.fromkeys(MAX_SUPPRESSIONS, 0)
    for root in roots:
        root_path = repo / root
        if not root_path.exists():
            continue
        for path in sorted(root_path.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            src = path.read_text(encoding="utf-8")
            for tok in tokenize.generate_tokens(io.StringIO(src).readline):
                if tok.type == tokenize.COMMENT:
                    body = tok.string[1:].strip()
                    if _TYPE_IGNORE.match(body):
                        counts["type_ignore"] += 1
                    elif _PYRIGHT_IGNORE.match(body):
                        counts["pyright_ignore"] += 1
            for node in ast.walk(ast.parse(src, filename=str(path))):
                if _is_any_ref(node):
                    counts["any"] += 1
    return counts


def test_inline_suppressions_do_not_exceed_ceiling() -> None:
    """ST-5: inline ignores and Any across the runtime packages cannot exceed the frozen
    ceilings — a zero type baseline must not be bought back with suppressions."""
    actual = scan_suppressions()
    over = [
        f"{kind}: {actual[kind]} > {cap}"
        for kind, cap in MAX_SUPPRESSIONS.items()
        if actual[kind] > cap
    ]
    assert not over, (
        "Inline type suppressions grew past the ST-5 ceiling (fix the type, do not silence "
        "the checker; shrink the ceiling when suppressions are removed):\n" + "\n".join(over)
    )


def test_planted_suppressions_are_detected(tmp_path: Path) -> None:
    """Negative self-test: a synthetic file with a new ignore of each kind and new ``: Any``,
    ``-> Any`` and ``[Any]`` usages is counted."""
    pkg = tmp_path / "backend"
    pkg.mkdir()
    (pkg / "planted.py").write_text(
        "from typing import Any\n"
        "def f(x: Any) -> Any:  # type: ignore[no-any-return]\n"
        "    return x  # pyright: ignore[reportUnknownVariableType]\n"
        "d: dict[str, Any] = {}\n",
        encoding="utf-8",
    )
    assert scan_suppressions(repo=tmp_path, roots=("backend",)) == {
        "type_ignore": 1,
        "pyright_ignore": 1,
        "any": 3,
    }


def test_prose_mentions_and_string_literals_are_not_counted(tmp_path: Path) -> None:
    """Only real directives and AST references count: a comment that merely mentions the
    strings mid-sentence, and a string literal containing them, are not suppressions."""
    pkg = tmp_path / "backend"
    pkg.mkdir()
    (pkg / "prose.py").write_text(
        "# never add type: ignore here\n"
        "# we ban pyright: ignore comments\n"
        'NOTE = "use # type: ignore sparingly"\n'
        "def g() -> int:\n"
        "    return 1\n",
        encoding="utf-8",
    )
    assert scan_suppressions(repo=tmp_path, roots=("backend",)) == {
        "type_ignore": 0,
        "pyright_ignore": 0,
        "any": 0,
    }
