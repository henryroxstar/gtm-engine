"""The bottom-of-file re-export idiom is only safe if the sibling never imports the parent at top.

`render_engines` re-exports from `render_engines_audit` on its last line; `render_manifest` does
the same from `render_manifest_pool`. Both siblings originally imported the parent at module top —
a cycle that crashes whenever the SIBLING is imported first, proved in review with a cold
`import gtm_core.render_manifest_pool`. It survived every in-tree caller only because each happened
to load the parent first. Each pair is imported cold, in both orders, in a FRESH interpreter,
because an in-process check is poisoned by whatever pytest has already loaded.

The pairs are DISCOVERED, not listed. A hand-kept list missed the next one: `agent.cockpit_state`
re-exports `agent.cockpit_pending`, which imported the parent's helpers at top, so a cold
`import agent.cockpit_pending` crashed (arch audit 2026-10-28) while this file stayed green.
"""

from __future__ import annotations

import ast
import subprocess
import sys
from functools import cache
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
PACKAGES = ("gtm_core", "agent", "backend", "cockpit", "mcp_server")


def _discover_pairs() -> list[tuple[str, str, str]]:
    """Every ``(parent, sibling, first re-exported name)`` where a module-level ``from … import``
    of an in-repo module comes AFTER the parent's first def/class — the bottom-of-file idiom."""
    pairs: dict[tuple[str, str], str] = {}
    for pkg in PACKAGES:
        for path in sorted((REPO / pkg).rglob("*.py")):
            parts = list(path.relative_to(REPO).with_suffix("").parts)
            if path.name == "__init__.py":
                # PI-R4.1 Batch 6.10a: after a split, the bottom-of-file re-export idiom
                # lives in the package barrel. Discover it there too: a same-name re-export
                # of a module OUTSIDE the package (the sibling), e.g. render_manifest's
                # barrel re-exporting render_manifest_pool.validate_draft_pool.
                parts = parts[:-1]
                pkg_name = ".".join(parts)
                for node in ast.parse(path.read_text(encoding="utf-8")).body:
                    if not (isinstance(node, ast.ImportFrom) and node.level and node.module):
                        continue
                    if not all(a.asname == a.name for a in node.names):
                        continue
                    base = parts[: len(parts) - (node.level - 1)] if node.level > 1 else parts
                    sibling = ".".join([*base, *node.module.split(".")])
                    if sibling.split(".")[0] in PACKAGES and not sibling.startswith(pkg_name + "."):
                        pairs.setdefault((pkg_name, sibling), node.names[0].name)
                continue
            src = path.read_text(encoding="utf-8")
            if "from " not in src:
                continue
            seen_def = False
            for node in ast.parse(src).body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    seen_def = True
                    continue
                if not (seen_def and isinstance(node, ast.ImportFrom)):
                    continue
                if node.level:
                    base = parts[: -node.level]
                    sibling = ".".join(base + ([node.module] if node.module else []))
                else:
                    sibling = node.module or ""
                if sibling.split(".")[0] in PACKAGES:
                    pairs.setdefault((".".join(parts), sibling), node.names[0].name)
    return [(p, s, n) for (p, s), n in sorted(pairs.items())]


PAIRS = _discover_pairs()


@cache
def _cold(code: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=120, cwd=REPO
    )


@cache
def _probe_pair(parent: str, sibling: str, name: str) -> subprocess.CompletedProcess[str]:
    return _cold(
        f"import {sibling}; print('sibling-ok'); from {parent} import {name}; print('reexport-ok')"
    )


def test_discovery_finds_the_pairs_this_contract_was_written_for():
    """If the scan breaks and finds nothing, every test below would pass on an empty list."""
    found = {(p, s) for p, s, _ in PAIRS}
    assert ("gtm_core.render_manifest", "gtm_core.render_manifest_pool") in found
    assert ("gtm_core.render_engines", "gtm_core.render_engines_audit") in found
    assert ("agent.cockpit_state", "agent.cockpit_pending") in found


@pytest.mark.parametrize(("parent", "sibling", "_n"), PAIRS, ids=[s for _, s, _ in PAIRS])
def test_the_sibling_imports_cold_on_its_own(parent, sibling, _n):
    """The order that used to crash."""
    r = _probe_pair(parent, sibling, _n)
    assert "sibling-ok" in r.stdout.splitlines(), (
        f"cold `import {sibling}` failed:\n{r.stderr[-800:]}"
    )


@pytest.mark.parametrize(("parent", "sibling", "_n"), PAIRS, ids=[p for p, _, _ in PAIRS])
def test_the_parent_imports_cold_on_its_own(parent, sibling, _n):
    """The order that always worked — the positive control."""
    r = _cold(f"import {parent}")
    assert r.returncode == 0, f"cold `import {parent}` failed:\n{r.stderr[-800:]}"


@pytest.mark.parametrize(("parent", "sibling", "name"), PAIRS, ids=[s for _, s, _ in PAIRS])
def test_the_parents_re_export_still_resolves_after_a_cold_sibling_import(parent, sibling, name):
    """Making the sibling lazy must not break the parent's public surface."""
    r = _probe_pair(parent, sibling, name)
    assert r.returncode == 0 and "reexport-ok" in r.stdout.splitlines(), r.stderr[-800:]
