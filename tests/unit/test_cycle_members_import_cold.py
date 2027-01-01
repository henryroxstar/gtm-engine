"""Every module that sits in an import cycle imports cold, in a fresh interpreter (PRD-088 RT-R2.5).

This is the oracle for the zero rule in ``tests/contracts/test_layering.py``: that rule judges
cycles with ``gtm_core.ast_graph``'s model of when an import runs; this file asks Python itself.
The members are DISCOVERED from the graph over every edge (lazy ones included), never listed, and
each is imported in its own interpreter, because an in-process import is poisoned by whatever
pytest has already loaded. Only Python's own circular-import text fails the test: an import that
fails for another reason (a missing optional dependency, a service it needs) is another test's
business, and is printed as a note. ``__main__`` modules are left out: importing one runs a CLI.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from gtm_core.ast_graph import build_graph
from tests.contracts.test_layering import SOURCE_ROOTS, tarjan_scc

REPO = Path(__file__).resolve().parents[2]
CIRCULAR = re.compile(r"partially initialized module|most likely due to a circular import")
FRAME = re.compile(r'File "([^"]+)", line (\d+)')


def cycles(root: Path, source_roots=SOURCE_ROOTS) -> list[list[str]]:
    """Each strongly connected component over ALL edges, sorted, ``__main__`` modules excluded."""
    adj: dict[str, set[str]] = {}
    for e in build_graph(root, source_roots=source_roots).edges:
        adj.setdefault(e.src, set()).add(e.dst)
    return [sorted(m for m in scc if m.rpartition(".")[2] != "__main__") for scc in tarjan_scc(adj)]


def cycle_members(root: Path, source_roots=SOURCE_ROOTS) -> list[str]:
    """Every module in a strongly connected component over ALL edges, ``__main__`` excluded."""
    return sorted({m for scc in cycles(root, source_roots) for m in scc})


def _chain(root: Path, stderr: str) -> str:
    """Python's own import chain, from the traceback: each frame inside ``root`` as file:line."""
    top = root.resolve()
    hops = [(Path(f).resolve(), n) for f, n in FRAME.findall(stderr) if Path(f).is_absolute()]
    return " -> ".join(
        f"{p.relative_to(top).as_posix()}:{n}" for p, n in hops if p.is_relative_to(top)
    )


def _import_cold(root: Path, module: str) -> tuple[str, int, str]:
    try:
        run = subprocess.run(
            [sys.executable, "-c", f"import {module}"],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=120,
        )
    except subprocess.TimeoutExpired:
        return module, -1, "timed out after 120 s"
    return module, run.returncode, run.stderr


def sweep(root: Path, source_roots=SOURCE_ROOTS) -> tuple[list[str], list[str], list[str]]:
    """Import every cycle member cold. Returns ``(members, failures, notes)``: a failure is a
    circular-import crash; a note is any other failed import."""
    cycle_of = {m: scc for scc in cycles(root, source_roots) for m in scc}
    members = sorted(cycle_of)
    workers = min(8, os.cpu_count() or 2)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(lambda m: _import_cold(root, m), members))
    failures, notes = [], []
    for module, code, stderr in results:
        if code == 0:
            continue
        last = (stderr.strip().splitlines() or ["(no output)"])[-1]
        if CIRCULAR.search(stderr):
            failures.append(
                f"{module}: a cold import in a fresh interpreter fails: {last}. Python's import "
                f"chain: {_chain(root, stderr) or '(no frame inside the tree)'}; it is in a cycle "
                f"with {', '.join(cycle_of[module])}. Fix: move one import on that chain into the "
                "function that uses it (and do not call that function at import), or move the "
                "shared name to a module that imports neither."
            )
        else:
            notes.append(f"{module}: not a circular import, left to its own tests: {last}")
    return members, failures, notes


def test_every_cycle_member_imports_cold(capsys):
    """RT-T2h: every module in any cycle imports cold. Prints the count and the wall time."""
    started = time.monotonic()
    members, failures, notes = sweep(REPO)
    with capsys.disabled():
        print(
            f"\ncold-import sweep: {len(members)} cycle members in "
            f"{time.monotonic() - started:.1f} s ({len(notes)} non-circular notes)"
        )
        for note in notes:
            print(f"  note: {note}")
        if not members:
            print("  no module sits in a cycle: nothing to sweep")
    assert failures == [], "\n".join(failures)


_BARREL_CRASH = {
    "fxpkg/__init__.py": "",
    "fxpkg/sample/__init__.py": "from .a import f\nG = 1\n",
    "fxpkg/sample/a.py": "from . import G\n\n\ndef f():\n    return G\n",
}
_LAZY_AND_BROKEN = {
    "fxpkg/__init__.py": "",
    "fxpkg/sample/__init__.py": "",
    "fxpkg/sample/a.py": (
        "def f():\n    from fxpkg.sample.b import B\n    from fxpkg.sample.c import C\n"
        "    return B, C\n\n\nA = 1\n"
    ),
    "fxpkg/sample/b.py": "from fxpkg.sample.a import A\nB = 2\n",
    # In a cycle, and fails to import for a reason that is not the cycle: a note, never a failure.
    "fxpkg/sample/c.py": "from fxpkg.sample.a import A\n\nraise RuntimeError('needs a service')\n",
}


def _plant(root: Path, files: dict[str, str]) -> None:
    for rel, src in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(src, encoding="utf-8")


def test_the_sweep_finds_a_planted_barrel_crash(tmp_path):
    """RT-T2i: the positive control. A relative-barrel crash is found, quoting Python's own line;
    a lazy cycle, even one with a member that fails for another reason, is not."""
    crash, lazy = tmp_path / "crash", tmp_path / "lazy"
    _plant(crash, _BARREL_CRASH)
    _plant(lazy, _LAZY_AND_BROKEN)

    members, failures, _notes = sweep(crash, source_roots=("fxpkg",))
    assert "fxpkg.sample.a" in members
    found = [f for f in failures if f.startswith("fxpkg.sample.a: ")]
    assert found and "partially initialized module" in found[0], failures

    members, failures, notes = sweep(lazy, source_roots=("fxpkg",))
    assert {"fxpkg.sample.a", "fxpkg.sample.b", "fxpkg.sample.c"} <= set(members)
    assert failures == []
    assert [n for n in notes if n.startswith("fxpkg.sample.c: ")], notes


_IMPORT_MODULE_PARENT = {
    "fxpkg/__init__.py": "",
    "fxpkg/x.py": 'import importlib\n\nimportlib.import_module("fxpkg.sample.b")\nY = 1\n',
    "fxpkg/sample/__init__.py": "from fxpkg.x import Y\n",
    "fxpkg/sample/b.py": "B = 2\n",
}


def test_the_sweep_finds_a_crash_through_an_import_module_parent(tmp_path):
    """RT-T2i (audit F2): a module-level ``import_module("fxpkg.sample.b")`` runs
    ``fxpkg/sample/__init__.py`` first; when that imports the caller back, a cold import crashes,
    and the sweep must have the caller among its members to see it."""
    _plant(tmp_path, _IMPORT_MODULE_PARENT)
    members, failures, _notes = sweep(tmp_path, source_roots=("fxpkg",))
    assert {"fxpkg.x", "fxpkg.sample"} <= set(members), members
    assert [f for f in failures if f.startswith("fxpkg.x: ")], failures


_CALLED_AT_IMPORT = {
    "fxpkg/__init__.py": "",
    "fxpkg/sample/__init__.py": "",
    "fxpkg/sample/a.py": (
        "def load():\n    from fxpkg.sample.b import B\n    return B\n\n\nVALUE = load()\nA = 1\n"
    ),
    "fxpkg/sample/b.py": "from fxpkg.sample.a import A\nB = 2\n",
}


def test_a_sweep_failure_names_the_chain_and_the_fix_itself(tmp_path):
    """RT-T2h copy (audit F4): a function import called at import time is a crash the zero rule
    cannot see, so the sweep's own message names the module, Python's import chain as file:line
    hops, the modules in its cycle and the fix, and never sends the reader to the zero rule."""
    from tests.contracts.test_layering import module_level_cycles

    _plant(tmp_path, _CALLED_AT_IMPORT)
    assert module_level_cycles(root=tmp_path, source_roots=("fxpkg",)) == []  # blind here
    _members, failures, _notes = sweep(tmp_path, source_roots=("fxpkg",))
    (message,) = [f for f in failures if f.startswith("fxpkg.sample.a: ")]
    chain = "fxpkg/sample/a.py:6 -> fxpkg/sample/a.py:2 -> fxpkg/sample/b.py:1"
    assert f"import chain: {chain}" in message, message
    assert "in a cycle with fxpkg.sample.a, fxpkg.sample.b" in message, message
    assert "Fix: move one import on that chain into" in message, message
    assert "test_no_module_level_import_cycles" not in message, message


_MAIN_IN_A_CYCLE = {
    "fxpkg/__init__.py": "",
    "fxpkg/a.py": "def main():\n    from fxpkg.__main__ import run\n    return run\n",
    "fxpkg/__main__.py": (
        "from fxpkg.a import main\n\n\ndef run():\n    return main\n\n\nraise SystemExit('the CLI ran')\n"
    ),
}


def test_a_main_module_in_a_cycle_is_never_imported(tmp_path):
    """RT-T2h (audit F11): importing a ``__main__`` module runs its command line, so the sweep
    leaves one out even when it sits in a cycle; the rest of that cycle is still swept."""
    _plant(tmp_path, _MAIN_IN_A_CYCLE)
    members, failures, notes = sweep(tmp_path, source_roots=("fxpkg",))
    assert members == ["fxpkg.a"]
    assert (failures, notes) == ([], [])
