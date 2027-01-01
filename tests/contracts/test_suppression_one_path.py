"""T27 (PRD-075 A1-R13.1): one path to the opt-out ledger, on every copy.

Until 2026-11 the API, ``dnc_add`` and ``dnc_adapter`` wrote ``prospects/.pool/suppression.csv`` while
every gate read ``prospects/sequences/.pool/suppression.csv`` (``prospect_paths.suppression_ledger``),
so an opt-out could be recorded and never enforced. Every module reaches the ledger through
``gtm_core.prospect_paths``; this holds the line.
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCANNED = ("agent", "backend", "gtm_core", "mcp_server", "cockpit")
OWNER = "gtm_core/prospect_paths.py"


def _chain(node: ast.AST) -> list[str]:
    """The string segments of ``a / "x" / "y"``, in order (non-string segments become ``?``)."""
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        right = node.right.value if isinstance(node.right, ast.Constant) else "?"
        return [*_chain(node.left), str(right)]
    return ["?"]


def hand_built_ledger_paths(source: str) -> list[int]:
    """Line numbers where a path is built by hand and ends in ``suppression.csv`` under a ``.pool`` or
    ``prospects`` folder. The canonical spelling (``prospects/sequences/.pool``) is only ever produced by
    ``prospect_paths``, so building it by hand is flagged too (the two scripts did, unseen, until 2026-11)."""
    hits: list[int] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            parts = _chain(node)
            if parts[-1:] == ["suppression.csv"] and (
                parts[-3:-1] == ["prospects", ".pool"]
                or parts[-2:-1] == ["prospects"]
                or parts[-2:-1]
                == [".pool"]  # also `prospects/sequences/.pool`, the canonical spelling
            ):
                hits.append(node.lineno)
    return hits


def test_no_module_builds_the_ledger_path_by_hand():
    offenders = []
    for pkg in (*SCANNED, "scripts"):
        for path in (ROOT / pkg).rglob("*.py"):
            rel = path.relative_to(ROOT).as_posix()
            if rel == OWNER or "/tests/" in rel:
                continue
            offenders += [f"{rel}:{n}" for n in hand_built_ledger_paths(path.read_text("utf-8"))]
    assert offenders == [], offenders


WRITER = "gtm_core/suppression/"
_LEDGER_FUNCS = {"suppression_ledger", "workspace_suppression_ledger"}
_WRITE_METHODS = {"write_text", "write_bytes", "unlink", "rename", "replace", "touch"}
_WRITE_FUNCS = {"atomic_write_csv", "atomic_write_text", "atomic_write_bytes", "snapshot_file"}


def _is_ledger_call(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call):
        return False
    f = node.func
    name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""
    return name in _LEDGER_FUNCS


def _write_mode(call: ast.Call, mode_pos: int) -> bool:
    mode = call.args[mode_pos] if len(call.args) > mode_pos else None
    for kw in call.keywords:
        if kw.arg == "mode":
            mode = kw.value
    return (
        isinstance(mode, ast.Constant)
        and isinstance(mode.value, str)
        and bool(set(mode.value) & set("awx+"))
    )


def ledger_writes_outside_record(source: str) -> list[int]:
    """Line numbers where code other than ``gtm_core.suppression`` writes the opt-out ledger itself.

    PRD-075 A1-R13.3: ``record()`` is the one writer (precedence, lock, raises on failure). Caught
    here: importing or calling the old ``append`` wrapper, and any write-mode open, ``write_*``,
    rename/unlink or ``fsio`` atomic write on a value that came from ``suppression_ledger()``
    (directly, or through a local name bound to it)."""
    tree = ast.parse(source)
    bound: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and _is_ledger_call(node.value):
            bound |= {t.id for t in node.targets if isinstance(t, ast.Name)}

    def ledgerish(n: ast.AST) -> bool:
        return _is_ledger_call(n) or (isinstance(n, ast.Name) and n.id in bound)

    hits: list[int] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or "").endswith("suppression"):
            if any(a.name == "append" for a in node.names):
                hits.append(node.lineno)
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        if isinstance(f, ast.Attribute):
            if (
                f.attr == "append"
                and isinstance(f.value, ast.Name)
                and f.value.id in {"suppression", "_supp"}
            ):
                hits.append(node.lineno)
            elif ledgerish(f.value) and (
                f.attr in _WRITE_METHODS or (f.attr == "open" and _write_mode(node, 0))
            ):
                hits.append(node.lineno)
            elif f.attr in _WRITE_FUNCS and node.args and ledgerish(node.args[0]):
                hits.append(node.lineno)
        elif isinstance(f, ast.Name):
            if f.id == "open" and node.args and ledgerish(node.args[0]) and _write_mode(node, 1):
                hits.append(node.lineno)
            elif f.id in _WRITE_FUNCS and node.args and ledgerish(node.args[0]):
                hits.append(node.lineno)
    return sorted(set(hits))


def test_only_record_writes_the_ledger():
    offenders = []
    for pkg in (*SCANNED, "scripts"):
        for path in (ROOT / pkg).rglob("*.py"):
            rel = path.relative_to(ROOT).as_posix()
            if rel.startswith(WRITER) or "/tests/" in rel:
                continue  # the writer module is held to the stricter check below
            offenders += [
                f"{rel}:{n}" for n in ledger_writes_outside_record(path.read_text("utf-8"))
            ]
    assert offenders == [], offenders


def test_the_append_wrapper_is_gone():
    from gtm_core import suppression

    assert not hasattr(suppression, "append"), (
        "record() is the one writer; the append wrapper hid that"
    )


def test_control_the_writer_detector_sees_each_bypass_and_not_a_read():
    planted = (
        "from gtm_core.suppression import Suppression, append\n"  # 1
        "p = suppression_ledger(profile, root)\n"
        "with p.open('a') as fh: pass\n"  # 3
        "with open(p, 'w') as fh: pass\n"  # 4
        "p.write_text('x')\n"  # 5
        "atomic_write_csv(p, header, rows)\n"  # 6
        "suppression.append(p, rows)\n"  # 7
        "suppression_ledger(profile, root).unlink()\n"  # 8
    )
    assert ledger_writes_outside_record(planted) == [1, 3, 4, 5, 6, 7, 8]
    reads = (
        "p = suppression_ledger(profile, root)\n"
        "with p.open(newline='', encoding='utf-8') as fh: pass\n"
        "with open(p, encoding='utf-8') as fh: pass\n"
        "suppression.record(p, rows)\n"
        "other = Path('x')\n"
        "other.write_text('ok')\n"
    )
    assert ledger_writes_outside_record(reads) == []


def test_control_the_detector_sees_both_wrong_spellings_and_not_the_canonical_helper():
    wrong = (
        'p = root / profile / "prospects" / ".pool" / "suppression.csv"\n'
        'q = root / profile / "prospects" / "suppression.csv"\n'
    )
    assert hand_built_ledger_paths(wrong) == [1, 2]
    assert hand_built_ledger_paths("p = suppression_ledger(profile, root)\n") == []


#: The functions of ``gtm_core/suppression.py`` that may write a file, each with its reason. ``record`` is
#: the one writer of the ledger rows: it reaches the disk only through ``_append_rows`` and
#: ``_rewrite_with_upgrades`` (inside ``ledger_lock``). The rest write something that is not a ledger row
#: appended for a person: a lock file, a derived cache column, a backfill under the lock with a snapshot
#: first, the removal of an old spelling once its rows are proven held, a snapshot, and the DNC cache.
#: A new entry here is a reviewed decision (PRD-075 A1-R13.3).
WRITER_FUNCTIONS = {
    "ledger_lock": "the lock file, never a ledger",
    "_append_rows": "record(): appends fresh rows under the lock",
    "_rewrite_with_upgrades": "record(): the atomic rewrite when a reason is upgraded",
    "apply": "re-derives the `suppression` cache columns on a build output",
    "_migrate": "person-key backfill under ledger_lock, snapshot first",
    "_private_snapshot": "owner-only snapshot before a destructive step",
    "_fold_one": "deletes an old spelling once every row is proven held",
    "fold": "renames an old spelling aside; writes the fold marker",
    "write_dnc_cache": "the provider DNC cache (merged, never replaced), not a ledger; the CLI "
    "verb, agent.dnc_sync and the refresh when a hosted run is claimed all write through it",
    # 2026-12-25: a company with no sequencer connected has no provider list to read. Holds no person.
    "sync_no_sequencer_marker": "the dated, entry-free no-sequencer state of the DNC cache, under "
    "ledger_lock; a cache that holds an entry or cannot be read is left as it is",
    # D8 (PRD-081 GE-R3, 081-OD-6 b, 2026-11-15): appends no person; it removes one erased person's
    # readable rows and holds the hashed kept row, under ledger_lock, in one atomic rewrite.
    "erase_from_ledger": "an erasure: the person's readable rows out, one hashed kept row in, "
    "under ledger_lock, atomically",
}
_ALL_WRITE_FUNCS = _WRITE_FUNCS | {"atomic_write_json"}


def _is_write_call(node: ast.Call) -> bool:
    f = node.func
    if isinstance(f, ast.Attribute):
        if (
            f.attr == "replace"
        ):  # os.replace(a, b) and Path.replace(b) write; str.replace(a, b) does not
            return (isinstance(f.value, ast.Name) and f.value.id == "os") or len(node.args) == 1
        return (
            f.attr in _WRITE_METHODS
            or f.attr in _ALL_WRITE_FUNCS
            or (f.attr == "open" and _write_mode(node, 0))
        )
    return isinstance(f, ast.Name) and (
        f.id in _ALL_WRITE_FUNCS or (f.id == "open" and _write_mode(node, 1))
    )


def writes_by_function(source: str) -> dict[str, list[int]]:
    """``{enclosing function: line numbers}`` of every call in ``source`` that writes, renames or removes a
    file (write-mode ``open``, ``write_*``, ``unlink``/``replace``/``rename``, the ``fsio`` atomic writers)."""
    out: dict[str, list[int]] = {}

    def visit(node: ast.AST, func: str) -> None:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            func = node.name
        if isinstance(node, ast.Call) and _is_write_call(node):
            out.setdefault(func or "<module>", []).append(node.lineno)
        for child in ast.iter_child_nodes(node):
            visit(child, func)

    visit(ast.parse(source), "")
    return out


def test_the_writer_module_writes_only_from_its_known_functions():
    """``gtm_core/suppression.py`` used to be skipped by the sole-appender check, so a second append path
    inside it would have gone unseen. Every function there that touches the disk is named above."""
    found: dict[str, list[int]] = {}
    for path in sorted((ROOT / "gtm_core" / "suppression").glob("*.py")):
        for fn, lines in writes_by_function(path.read_text("utf-8")).items():
            found.setdefault(fn, []).extend(lines)
    unknown = {fn: lines for fn, lines in found.items() if fn not in WRITER_FUNCTIONS}
    assert unknown == {}, f"{WRITER} writes from a function not on the reviewed list: {unknown}"


def test_control_the_writer_module_check_sees_a_second_append_path_and_not_record():
    planted = (
        "def _append_rows(path, rows):\n"  # allowed name: record()'s own append
        "    with path.open('a') as fh: pass\n"
        "def sneaky(path, rows):\n"  # a second appender
        "    with open(path, 'a') as fh: pass\n"
        "def also_sneaky(path):\n"
        "    path.write_text('x')\n"
        "    atomic_write_csv(path, [], [])\n"
        "def reader(path):\n"
        "    with path.open(newline='') as fh: return fh.read()\n"
    )
    found = writes_by_function(planted)
    assert set(found) == {"_append_rows", "sneaky", "also_sneaky"}
    assert {fn for fn in found if fn not in WRITER_FUNCTIONS} == {"sneaky", "also_sneaky"}
