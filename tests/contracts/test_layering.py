"""Import-layering contract (E-0.4): enforce the package dependency direction the repo's
module-contracts table documents — stdlib-``ast`` only, no import-linter dependency
(backed by ``gtm_core.ast_graph.build_graph``).

Scans first-party source roots only: agent, gtm_core, backend, cockpit, mcp_server, and the two
MCP server directories ``mcp_servers`` and ``voice_mcp`` (added 2026-11-06; both import only
``gtm_core`` or nothing first-party). ``plugin/`` is excluded — it's a distribution bundle with vendored copies (e.g.
``plugin/lib/gtm_core/resolve_knowledge.py``), not a real import edge. ``telegram/``
is excluded — it is a README-only directory, not an importable package.

This scan intentionally counts imports under ``if TYPE_CHECKING:`` (they are still
``ast.ImportFrom`` nodes) — a type-only reference is still a layering edge worth
forbidding, which is exactly the gtm_core→agent edge this test was written to catch.
"""

from __future__ import annotations

from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

SOURCE_ROOTS = ("agent", "gtm_core", "backend", "cockpit", "mcp_server", "voice_mcp")

# Edges allowed FROM src package TO dst package (src != dst). Anything not listed here
# is a layering violation.
ALLOWED_EDGES = {
    ("agent", "gtm_core"),
    ("cockpit", "agent"),
    ("cockpit", "gtm_core"),
    ("backend", "gtm_core"),
    ("backend", "agent"),
    ("mcp_server", "gtm_core"),
    ("mcp_server", "backend"),
}


def find_violations(root: Path = REPO, source_roots=SOURCE_ROOTS, allowed=ALLOWED_EDGES):
    """Return a list of ``"src_module:lineno -> dst_package"`` strings for forbidden edges."""
    import sys

    if str(REPO) not in sys.path:
        sys.path.insert(0, str(REPO))
    from gtm_core.ast_graph import build_graph

    violations = []
    g = build_graph(root, source_roots=source_roots)
    for mod, target, lineno in g.imports:
        pkg = mod.split(".", 1)[0]
        dst_pkg = target.split(".", 1)[0]
        if dst_pkg == pkg or dst_pkg not in source_roots:
            continue
        if (pkg, dst_pkg) not in allowed:
            violations.append(f"{mod}:{lineno} -> {dst_pkg}")
    return violations


def tarjan_scc(adj: dict[str, set[str]]) -> list[list[str]]:
    """Return strongly connected components with size >= 2 using Tarjan's algorithm."""
    index = 0
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    sccs: list[list[str]] = []

    def strongconnect(v: str):
        nonlocal index
        indices[v] = index
        lowlink[v] = index
        index += 1
        stack.append(v)
        on_stack.add(v)

        for w in adj.get(v, ()):
            if w not in indices:
                strongconnect(w)
                lowlink[v] = min(lowlink[v], lowlink[w])
            elif w in on_stack:
                lowlink[v] = min(lowlink[v], indices[w])

        if lowlink[v] == indices[v]:
            scc = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                scc.append(w)
                if w == v:
                    break
            if len(scc) >= 2 or (v in adj.get(v, ())):
                sccs.append(scc)

    for node in sorted(adj):
        if node not in indices:
            strongconnect(node)
    return sccs


def find_cycle_path(scc_nodes: set[str], adj: dict[str, set[str]]) -> list[str]:
    """Find a simple cycle within an SCC."""
    start = sorted(scc_nodes)[0]
    path = []

    def dfs(curr: str, target: str) -> bool:
        path.append(curr)
        for neighbor in sorted(adj.get(curr, ())):
            if neighbor not in scc_nodes:
                continue
            if neighbor == target and len(path) > 1:
                path.append(neighbor)
                return True
            if neighbor not in path:
                if dfs(neighbor, target):
                    return True
        path.pop()
        return False

    if dfs(start, start):
        return path
    # Fallback to returning sorted nodes
    return sorted(scc_nodes) + [sorted(scc_nodes)[0]]


def find_intra_package_cycles(
    root: Path = REPO,
    target_packages: tuple[str, ...] = (
        "gtm_core.screen_ui",
        "gtm_core.video_lint",
        "gtm_core.email_campaign_dashboard",
    ),
) -> list[str]:
    """Find circular imports within specified subpackages."""
    import sys

    if str(REPO) not in sys.path:
        sys.path.insert(0, str(REPO))
    from gtm_core.ast_graph import build_graph

    g = build_graph(root, source_roots=("gtm_core",))
    known_modules = {m["module"] for m in g.modules}
    cycle_reports = []

    for target_pkg in target_packages:
        pkg_modules = {
            m for m in known_modules if m == target_pkg or m.startswith(f"{target_pkg}.")
        }
        if not pkg_modules:
            continue

        # Every scope (the locks count lazy edges too), but not a constant `import_module`
        # call: counting one would turn the email_campaign_dashboard lock red on a cycle its
        # `__getattr__` holds apart on purpose (PRD-088 §10.2 O9).
        adj: dict[str, set[str]] = {m: set() for m in pkg_modules}
        for e in g.edges:
            if e.src in pkg_modules and e.dst in pkg_modules and e.via != "import_module":
                adj[e.src].add(e.dst)

        sccs = tarjan_scc(adj)
        for scc in sccs:
            cycle = find_cycle_path(set(scc), adj)
            cycle_reports.append(f"Cycle detected in {target_pkg}: {' -> '.join(cycle)}")

    return cycle_reports


def _module_name(rel: str) -> str:
    parts = list(Path(rel).with_suffix("").parts)
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def _module_path(root: Path, module: str) -> str:
    base = root / module.replace(".", "/")
    path = base / "__init__.py" if (base / "__init__.py").exists() else base.with_suffix(".py")
    return path.relative_to(root).as_posix()


def module_level_cycles(root: Path = REPO, source_roots=SOURCE_ROOTS) -> list[list]:
    """PRD-088 RT-R2.2: for each strongly connected component of the graph over edges that run
    at import time (``scope == "module"``, every kind), the shortest cycle through it, as a list
    of ``ImportEdge`` hops. A module-level cycle can crash a cold import of whichever module
    loads first, so there is no allowlist."""
    import sys
    from collections import deque

    if str(REPO) not in sys.path:
        sys.path.insert(0, str(REPO))
    from gtm_core.ast_graph import build_graph

    g = build_graph(root, source_roots=source_roots)
    first: dict[tuple[str, str], object] = {}
    adj: dict[str, set[str]] = {}
    for e in sorted(g.edges, key=lambda e: (e.src, e.dst, e.lineno)):
        if e.scope == "module":
            first.setdefault((e.src, e.dst), e)
            adj.setdefault(e.src, set()).add(e.dst)
    cycles = []
    for scc in tarjan_scc(adj):
        members = set(scc)
        best: list[str] = []
        for start in sorted(members):  # BFS back to `start`; keep the shortest, then smallest
            prev: dict[str, str] = {}
            queue = deque([start])
            while queue and start not in prev:
                node = queue.popleft()
                for nxt in sorted(adj.get(node, ())):
                    if nxt in members and nxt not in prev:
                        prev[nxt] = node
                        queue.append(nxt)
            path = [start]
            while path[-1] != start or len(path) == 1:
                path.append(prev[path[-1]])
            path.reverse()
            if not best or len(path) < len(best):
                best = path
        cycles.append([first[(a, b)] for a, b in zip(best, best[1:])])
    return sorted(cycles, key=lambda c: (c[0].src, c[0].dst))


def _changed_last(cycle: list, root: Path) -> list:
    """The cycle rotated to start at the hop git says changed last (uncommitted or untracked, else
    the newest commit time): the line that closed it. Outside git, or on a tie, the order stays."""
    import subprocess

    def when(e) -> float:
        cmd = ["git", "blame", "--porcelain", "-L", f"{e.lineno},{e.lineno}", "--", _module_path(root, e.src)]  # fmt: skip
        run = subprocess.run(cmd, cwd=root, capture_output=True, text=True)
        if run.returncode or run.stdout.startswith("0" * 40):  # untracked, or not committed yet
            return float("inf")
        return float(run.stdout.split("\ncommitter-time ", 1)[1].split()[0])

    if subprocess.run(["git", "rev-parse"], cwd=root, capture_output=True).returncode:
        return cycle
    times = [when(e) for e in cycle]
    return cycle[times.index(max(times)) :] + cycle[: times.index(max(times))]


def cycle_message(cycle: list, root: Path = REPO) -> str:
    """The PRD-088 §6 zero-rule message: the file:line of the hop that closed the cycle leads,
    every other hop follows with its own file:line, then why and the fix."""

    def where(e) -> str:
        rel, dst = _module_path(root, e.src), _module_path(root, e.dst)
        lines = (root / rel).read_text(encoding="utf-8").splitlines()
        runs = f" (runs {dst})" if dst.endswith("/__init__.py") else ""
        return f"{rel}:{e.lineno} {lines[e.lineno - 1].strip()}{runs}"

    cycle = _changed_last(cycle, root)
    chain = " -> ".join([cycle[0].src, *(e.dst for e in cycle)])
    rest = "; ".join(where(e) for e in cycle[1:])
    return (
        f"{where(cycle[0])} closes a module-level import cycle: {chain} ({rest}). A cold import "
        'of whichever loads first can crash ("partially initialized module"). Fix: move one of '
        "these imports into the function that uses it, or move the shared name to a module that "
        "imports neither. There is no allowlist for this check."
    )


def _guard_message(kind: str, where: str) -> str:
    return (
        f"the import graph found no {kind} edge in {where}. If that was removed on purpose, update "
        "the guard in tests/contracts/test_layering.py; otherwise gtm_core/ast_graph.py stopped "
        "seeing it."
    )


def find_tach_ignores(root: Path = REPO, source_roots=SOURCE_ROOTS) -> list[str]:
    """Return ``"path:lineno"`` for every ``# tach-ignore`` suppression in the runtime roots."""
    found = []
    for name in source_roots:
        for path in sorted((root / name).rglob("*.py")):
            for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if "# tach-ignore" in line:
                    found.append(f"{path.relative_to(root).as_posix()}:{lineno}")
    return found


def test_no_tach_ignore_suppressions_remain():
    """PRD-101 PI-R4.2: the services -> routers debt is paid — the shared helpers live in
    backend/services, so no runtime file may carry a ``# tach-ignore`` suppression. tach check
    --exact enforces the boundaries; this holds the zero-suppression state so a new site cannot
    quietly reappear as ignored debt."""
    offenders = find_tach_ignores()
    assert offenders == [], (
        "tach-ignore suppressions found (the services -> routers debt was retired by PI-R4.2):\n"
        + "\n".join(offenders)
        + "\nMove the shared helper into backend/services instead of suppressing the edge."
    )


def test_checker_self_test_detects_tach_ignore(tmp_path):
    """Prove the suppression scan fires — don't just trust it passes on real code by luck."""
    (tmp_path / "backend").mkdir()
    (tmp_path / "backend" / "svc.py").write_text(
        "from backend.routers import helper  # tach-ignore\n"
    )
    assert find_tach_ignores(root=tmp_path, source_roots=("backend",)) == ["backend/svc.py:1"]


def test_no_intra_package_import_cycles():
    cycles = find_intra_package_cycles()
    assert cycles == [], (
        "Circular barrel imports detected in gtm_core subpackages:\n"
        + "\n".join(cycles)
        + "\nFix: Import leaf types directly from submodules instead of package __init__.py."
    )


def test_no_layering_violations():
    violations = find_violations()
    assert violations == [], (
        "Forbidden cross-package imports found (see the module-contracts table):\n"
        + "\n".join(violations)
    )


def test_checker_self_test_detects_synthetic_violation(tmp_path):
    """Prove the checker actually fires — don't just trust it passes on real code by luck."""
    (tmp_path / "gtm_core").mkdir()
    (tmp_path / "gtm_core" / "__init__.py").write_text("")
    (tmp_path / "gtm_core" / "bad.py").write_text(
        "from agent.config import Config  # forbidden: gtm_core -> agent\n"
    )
    (tmp_path / "agent").mkdir()
    (tmp_path / "agent" / "__init__.py").write_text("")
    (tmp_path / "agent" / "config.py").write_text("")

    violations = find_violations(root=tmp_path, source_roots=("agent", "gtm_core"))
    assert any(v.startswith("gtm_core.bad:") and v.endswith("-> agent") for v in violations)


def test_checker_self_test_allows_permitted_edge(tmp_path):
    (tmp_path / "agent").mkdir()
    (tmp_path / "agent" / "__init__.py").write_text("")
    (tmp_path / "agent" / "uses_core.py").write_text("import gtm_core.models\n")
    (tmp_path / "gtm_core").mkdir()
    (tmp_path / "gtm_core" / "__init__.py").write_text("")
    (tmp_path / "gtm_core" / "models.py").write_text("")

    violations = find_violations(root=tmp_path, source_roots=("agent", "gtm_core"))
    assert violations == []


def test_checker_self_test_detects_synthetic_intra_package_cycle(tmp_path):
    """Prove the intra-package cycle detector actually fires on synthetic circular imports."""
    pkg_dir = tmp_path / "gtm_core" / "sample_subpkg"
    pkg_dir.mkdir(parents=True)
    (tmp_path / "gtm_core" / "__init__.py").write_text("")
    (pkg_dir / "__init__.py").write_text("")
    (pkg_dir / "a.py").write_text("from .b import b_fn\n")
    (pkg_dir / "b.py").write_text("from .c import c_fn\n")
    (pkg_dir / "c.py").write_text("from .a import a_fn\n")

    cycles = find_intra_package_cycles(root=tmp_path, target_packages=("gtm_core.sample_subpkg",))
    assert len(cycles) >= 1
    assert "Cycle detected in gtm_core.sample_subpkg:" in cycles[0]
    assert "a -> " in cycles[0] or "gtm_core.sample_subpkg.a" in cycles[0]


# --- PRD-088 RT-R2.2 / RT-R2.3: module-level cycles stay at zero ------------------------------
# Fixtures that need Python's own import system live under `fxpkg` in tmp_path and are judged
# by a cold import in a fresh interpreter; `gtm_core.sample` fixtures are static only.


def _write_tree(root: Path, files: dict[str, str]) -> None:
    for rel, src in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(src, encoding="utf-8")
        for parent in path.relative_to(root).parents:
            if parent != Path(".") and not (root / parent / "__init__.py").exists():
                (root / parent / "__init__.py").write_text("", encoding="utf-8")


def _cold(root: Path, code: str):
    import subprocess
    import sys

    return subprocess.run(
        [sys.executable, "-c", code], cwd=root, capture_output=True, text=True, timeout=60
    )


_B_IMPORTS_A = "from fxpkg.sample.a import A\nB = 2\n"
CRASHING_SHAPES = {
    "relative barrel": (
        {"fxpkg/sample/__init__.py": "from .a import f\nG = 1\n",
         "fxpkg/sample/a.py": "from . import G\n\n\ndef f():\n    return G\n"},
        "fxpkg.sample.a",
    ),
    "absolute from-import of a name bound later": (
        {"fxpkg/sample/a.py": "from fxpkg.sample.b import B\nA = 1\n", "fxpkg/sample/b.py": _B_IMPORTS_A},
        "fxpkg.sample.a",
    ),
    "class body": (
        {"fxpkg/sample/a.py": "class K:\n    from fxpkg.sample.b import B\n\n\nA = 1\n",
         "fxpkg/sample/b.py": _B_IMPORTS_A},
        "fxpkg.sample.a",
    ),
    "else of TYPE_CHECKING": (
        {"fxpkg/sample/a.py": "from typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n    pass\n"
                              "else:\n    from fxpkg.sample.b import B\nA = 1\n",
         "fxpkg/sample/b.py": _B_IMPORTS_A},
        "fxpkg.sample.a",
    ),
    "implicit parent package": (
        {"fxpkg/x.py": "import fxpkg.sample.b\n\nY = 1\n",
         "fxpkg/sample/__init__.py": "from fxpkg.x import Y\n", "fxpkg/sample/b.py": ""},
        "fxpkg.x",
    ),
    "constant import_module through a parent package": (
        {"fxpkg/x.py": 'import importlib\n\nimportlib.import_module("fxpkg.sample.b")\nY = 1\n',
         "fxpkg/sample/__init__.py": "from fxpkg.x import Y\n", "fxpkg/sample/b.py": "B = 2\n"},
        "fxpkg.x",
    ),
}  # fmt: skip
SILENT_TRY_SHAPE = {
    "fxpkg/sample/a.py": "try:\n    from fxpkg.sample.b import Y\nexcept ImportError:\n    Y = None\nA = 1\n",
    "fxpkg/sample/b.py": "from fxpkg.sample.a import A\n\nY = 1\n",
}  # fmt: skip
LAZY_SHAPES = {
    "function body": {
        "fxpkg/sample/a.py": "def f():\n    from fxpkg.sample.b import B\n    return B\n\n\nA = 1\n",
        "fxpkg/sample/b.py": _B_IMPORTS_A,
    },
    "TYPE_CHECKING body": {
        "fxpkg/sample/a.py": "from typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n"
                             "    from fxpkg.sample.b import B\nA = 1\n",
        "fxpkg/sample/b.py": _B_IMPORTS_A,
    },
    "submodule from inside its own package": {
        "fxpkg/sample/__init__.py": "from . import b\nfrom .a import A\n",
        "fxpkg/sample/a.py": "from fxpkg.sample import b\n\nA = b.B\n",
        "fxpkg/sample/b.py": "B = 2\n",
    },
}  # fmt: skip


def _hop_locations(root: Path, cycle) -> list[str]:
    return [f"{_module_path(root, e.src)}:{e.lineno}" for e in cycle]


@pytest.mark.parametrize("shape", [*sorted(CRASHING_SHAPES), "module-level try"])
def test_a_module_level_cycle_is_found(tmp_path, shape):
    """RT-T2c: every module-level shape is reported with each hop's file:line, and the oracle
    agrees: a cold import crashes ("partially initialized"), or, for the ``try`` shape, binds the
    fallback silently while the other module defines the name."""
    files, entry = CRASHING_SHAPES.get(shape, (SILENT_TRY_SHAPE, "fxpkg.sample.b"))
    _write_tree(tmp_path, files)
    cycles = module_level_cycles(root=tmp_path, source_roots=("fxpkg",))
    assert len(cycles) == 1, cycles
    message = cycle_message(cycles[0], root=tmp_path)
    for location in _hop_locations(tmp_path, cycles[0]):
        assert location in message
    assert "closes a module-level import cycle" in message
    assert "move one of these imports" in message
    assert "There is no allowlist for this check." in message
    assert not any(word in message for word in ("ceiling", "500", "split"))
    if "parent package" in shape:  # the hop into a package names the __init__ that runs
        assert "(runs fxpkg/sample/__init__.py)" in message, message
    if shape == "module-level try":
        run = _cold(tmp_path, "import fxpkg.sample.b as b, fxpkg.sample.a as a; print(a.Y, b.Y)")
        assert (run.returncode, run.stdout.split()) == (0, ["None", "1"]), run.stderr
    else:
        run = _cold(tmp_path, f"import {entry}")
        assert run.returncode != 0 and "partially initialized" in run.stderr, run.stderr


def test_the_cycle_message_leads_with_the_line_that_closed_it(tmp_path):
    """RT-T2e copy (audit F3): the hop git says changed last leads, here the uncommitted line."""
    import subprocess

    repo = tmp_path / "repo"
    git = ["git", "-c", "user.name=fixture", "-c", "user.email=fixture", "-c", "core.hooksPath=/dev/null",
           "-c", "commit.gpgsign=false"]  # fmt: skip
    _write_tree(repo, {"fxpkg/sample/a.py": "from fxpkg.sample.b import B\nA = 1\n", "fxpkg/sample/b.py": "B = 2\n"})  # fmt: skip
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "fixture"]):
        subprocess.run([*git, *args], cwd=repo, check=True, capture_output=True)
    (repo / "fxpkg/sample/b.py").write_text(_B_IMPORTS_A, encoding="utf-8")  # the change
    (cycle,) = module_level_cycles(root=repo, source_roots=("fxpkg",))
    message = cycle_message(cycle, root=repo)
    assert message.startswith("fxpkg/sample/b.py:1 from fxpkg.sample.a import A closes"), message
    assert "fxpkg/sample/a.py:1 from fxpkg.sample.b import B" in message, message


@pytest.mark.parametrize("shape", sorted(LAZY_SHAPES))
def test_a_lazy_cycle_is_not_a_module_level_cycle(tmp_path, shape):
    """RT-T2d: a function-body, TYPE_CHECKING or submodule-only import is not a module-level
    cycle. Oracle: every fixture module imports cold, in every order."""
    from itertools import permutations

    files = LAZY_SHAPES[shape]
    _write_tree(tmp_path, files)
    assert module_level_cycles(root=tmp_path, source_roots=("fxpkg",)) == []
    mods = sorted(_module_name(rel) for rel in files)
    for order in permutations(mods):
        run = _cold(tmp_path, "; ".join(f"import {m}" for m in order))
        assert run.returncode == 0, (order, run.stderr)


def test_no_module_level_import_cycles():
    """RT-T2e: no module-level import cycle in the six source roots. No allowlist."""
    cycles = module_level_cycles()
    assert cycles == [], "\n\n".join(cycle_message(c) for c in cycles)


def test_the_import_graph_sees_every_edge_kind():
    """RT-T2e guard: the model still sees modules in every non-empty root and every edge kind
    the zero rule depends on. It asserts nothing about how many cycles or edges there are."""
    from gtm_core.ast_graph import build_graph

    g = build_graph(REPO, source_roots=SOURCE_ROOTS)
    roots_with_modules = {m["module"].split(".")[0] for m in g.modules}
    for root in SOURCE_ROOTS:
        if any((REPO / root).rglob("*.py")):
            assert root in roots_with_modules, _guard_message("module", root)
    scopes = {e.scope for e in g.edges}
    vias = {e.via for e in g.edges}
    for kind in ("function", "type_checking"):
        assert kind in scopes, _guard_message(f'scope="{kind}"', ", ".join(SOURCE_ROOTS))
    for kind in ("implicit_parent", "from_name"):
        assert kind in vias, _guard_message(f'via="{kind}"', ", ".join(SOURCE_ROOTS))


def test_the_prd071_locks_can_see_a_relative_barrel(tmp_path):
    """RT-T2f: the PRD-071 lock reports a cycle that runs through a package's own __init__."""
    _write_tree(
        tmp_path,
        {"gtm_core/sample/__init__.py": "from .a import f\nG = 1\n", "gtm_core/sample/a.py": "from . import G\n"},
    )  # fmt: skip
    cycles = find_intra_package_cycles(root=tmp_path, target_packages=("gtm_core.sample",))
    assert len(cycles) == 1 and "gtm_core.sample.a" in cycles[0], cycles
