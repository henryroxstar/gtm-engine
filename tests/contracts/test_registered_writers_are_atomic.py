"""A1-R19 / T38 — the four registered profile writers write atomically.

``hooks.save_hooks``, ``funnel.record_actuals``, ``voc.registry.apply`` and
``knowledge_meta.seed_file`` each rewrote a live profile file in place with
``Path.write_text``: a crash between the truncate and the last byte leaves a
half-written ``hooks.toml`` / ``funnel-yields.toml`` / ``competitors.toml`` where a
whole one used to be. ``fsio.atomic_write_*`` is the one home for the
tmp-file-then-``os.replace`` guarantee, so these modules must reach their files
only through it.

The static half is an AST walk: every file write in a registered module goes through
``fsio.atomic_write_*``, and each named writer function does so itself. It carries a
planted control (§R12): a module with one atomic and one bare write must fail, so the
check cannot go green by matching nothing.
"""

from __future__ import annotations

import ast
import os
from pathlib import Path
from typing import TypeGuard

import pytest

from gtm_core import hooks

REPO = Path(__file__).resolve().parents[2]

# module path -> the registered writer functions that must call fsio.atomic_write_* themselves
WRITERS: dict[str, tuple[str, ...]] = {
    # Batch 6.9: hooks.py became a package; both writers moved verbatim into store.py.
    "gtm_core/hooks/store.py": ("save_hooks", "migrate_from_matrix"),
    "gtm_core/funnel.py": ("record_actuals",),
    "gtm_core/voc/registry.py": ("apply",),
    "gtm_core/knowledge_meta.py": ("seed_file",),
}

_BARE_METHODS = {"write_text", "write_bytes"}
_WRITE_MODE_CHARS = set("wax+")


def _is_atomic_call(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    if isinstance(func, ast.Attribute):
        return (
            isinstance(func.value, ast.Name)
            and func.value.id == "fsio"
            and func.attr.startswith("atomic_write_")
        )
    return isinstance(func, ast.Name) and func.id.startswith("atomic_write_")


def _mode_of(call: ast.Call, positional_index: int) -> str | None:
    for kw in call.keywords:
        if kw.arg == "mode" and isinstance(kw.value, ast.Constant):
            return str(kw.value.value)
    if len(call.args) > positional_index:
        arg = call.args[positional_index]
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            return arg.value
    return None


def _is_bare_write(node: ast.AST) -> TypeGuard[ast.Call]:
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    if isinstance(func, ast.Attribute):
        if func.attr in _BARE_METHODS:
            return True
        if func.attr == "open":  # Path.open(mode, ...)
            mode = _mode_of(node, 0)
            return mode is not None and bool(_WRITE_MODE_CHARS & set(mode))
    if isinstance(func, ast.Name) and func.id == "open":  # open(path, mode, ...)
        mode = _mode_of(node, 1)
        return mode is not None and bool(_WRITE_MODE_CHARS & set(mode))
    return False


def bare_writes(tree: ast.AST) -> list[int]:
    return sorted(n.lineno for n in ast.walk(tree) if _is_bare_write(n))


def functions_missing_atomic(tree: ast.AST, names: tuple[str, ...]) -> list[str]:
    """Named writers that are absent, or hold no ``fsio.atomic_write_*`` call."""
    found: dict[str, bool] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name in names:
            found[node.name] = found.get(node.name, False) or any(
                _is_atomic_call(n) for n in ast.walk(node)
            )
    return [name for name in names if not found.get(name, False)]


def violations(source: str, names: tuple[str, ...]) -> list[str]:
    tree = ast.parse(source)
    out = [f"bare file write at line {ln}" for ln in bare_writes(tree)]
    out += [
        f"{name}() does not call fsio.atomic_write_*"
        for name in functions_missing_atomic(tree, names)
    ]
    return out


_PLANTED = """
from gtm_core import fsio

def save(path, text):
    fsio.atomic_write_text(path, text)

def leak(path, text):
    path.write_text(text, encoding="utf-8")
"""


def test_planted_control_one_atomic_one_bare_write_fails():
    assert violations(_PLANTED, ("save",)) == ["bare file write at line 8"]


def test_planted_control_bare_open_and_path_open_are_caught():
    src = 'def f(p):\n    open(p, "w").close()\n    p.open("a").close()\n    open(p).close()\n'
    assert bare_writes(ast.parse(src)) == [2, 3]


def test_planted_control_named_writer_without_atomic_call_fails():
    assert violations("def save(p, t):\n    return None\n", ("save",)) == [
        "save() does not call fsio.atomic_write_*"
    ]


#: Writers the public cut withholds ([carve].exclude_mechanics in gtm_core/gating.toml).
_WITHHELD = {"gtm_core/voc/registry.py"}


@pytest.mark.parametrize(
    "rel",
    [
        pytest.param(rel, marks=[pytest.mark.private_tree] if rel in _WITHHELD else [])
        for rel in sorted(WRITERS)
    ],
)
def test_registered_writer_module_writes_only_through_fsio(rel):
    source = (REPO / rel).read_text(encoding="utf-8")
    assert violations(source, WRITERS[rel]) == []
    # `fsio` must be the real module, not a local look-alike the walk would also accept.
    imports_fsio = any(
        isinstance(n, ast.ImportFrom)
        and n.level >= 1
        and any(a.name == "fsio" and a.asname is None for a in n.names)
        for n in ast.walk(ast.parse(source))
    )
    assert imports_fsio, f"{rel} must `from . import fsio`"


def test_save_hooks_keeps_old_file_when_replace_fails(tmp_path, monkeypatch):
    profiles = tmp_path / "profiles"
    knowledge = profiles / "acme" / "knowledge"
    knowledge.mkdir(parents=True)
    old = "# old bank\n"
    target = knowledge / "hooks.toml"
    target.write_text(old, encoding="utf-8")

    def boom(src, dst):
        raise OSError("replace failed mid-write")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError, match="replace failed"):
        hooks.save_hooks(profiles, "acme", hooks.HookBank(hooks=[]))

    assert target.read_text(encoding="utf-8") == old
    assert [p.name for p in knowledge.iterdir()] == ["hooks.toml"], "no tmp file left behind"
