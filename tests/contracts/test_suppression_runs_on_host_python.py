"""T53 (PRD-075 A1-R13.2) & LW-T1h (PRD-091): the opt-out merge runs with bare Python >= 3.11.

``scripts/prospects-sync.sh`` runs ``python3 -m gtm_core.suppression merge`` on a host that has no
``uv`` and no virtualenv, accepting Python >= 3.11. Rather than maintaining a hand-written list of
host modules, this contract computes the AST import closure of ``gtm_core.suppression`` (plus
``gtm_core.append_only`` during Cut B1 before ``suppression`` imports it in Cut B2) and checks
that every module in the closure uses only stdlib / ``gtm_core`` imports and parses under Python 3.11.
"""

from __future__ import annotations

import ast
import importlib.util
import io
import sys
import tokenize
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STDLIB = set(sys.stdlib_module_names)


def _is_type_checking_guard(test: ast.expr) -> bool:
    return (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
        isinstance(test, ast.Attribute)
        and test.attr == "TYPE_CHECKING"
        and isinstance(test.value, ast.Name)
        and test.value.id == "typing"
    )


def _iter_module_scope_nodes(node: ast.AST):
    """Yield AST nodes executed at module import time (skipping defs and ``if TYPE_CHECKING:``)."""
    yield node
    if isinstance(node, ast.If) and _is_type_checking_guard(node.test):
        for child in node.orelse:
            yield from _iter_module_scope_nodes(child)
        return
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        yield from _iter_module_scope_nodes(child)


def _resolve_module_path(root: Path, mod_name: str) -> Path | None:
    parts = mod_name.split(".")
    py_path = root.joinpath(*parts).with_suffix(".py")
    if py_path.is_file():
        return py_path
    init_path = root.joinpath(*parts, "__init__.py")
    if init_path.is_file():
        return init_path
    return None


def ast_import_closure(root: Path, *entry_modules: str) -> list[str]:
    """Compute the repo-relative ``gtm_core`` module import closure via AST (module-scope imports)."""
    seen: dict[str, Path] = {}
    queue = list(entry_modules)
    while queue:
        mod = queue.pop(0)
        if mod in seen:
            continue
        path = _resolve_module_path(root, mod)
        if path is None:
            continue
        seen[mod] = path
        # Implicit ancestor packages run before the submodule.
        parts = mod.split(".")
        for i in range(1, len(parts)):
            parent = ".".join(parts[:i])
            if parent not in seen:
                queue.append(parent)
        pkg = mod if path.name == "__init__.py" else mod.rpartition(".")[0]
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in _iter_module_scope_nodes(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "gtm_core" or alias.name.startswith("gtm_core."):
                        queue.append(alias.name)
            elif isinstance(node, ast.ImportFrom):
                try:
                    base = importlib.util.resolve_name("." * node.level + (node.module or ""), pkg)
                except (ImportError, ValueError):
                    continue
                if not (base == "gtm_core" or base.startswith("gtm_core.")):
                    continue
                queue.append(base)
                for alias in node.names:
                    candidate = f"{base}.{alias.name}"
                    if _resolve_module_path(root, candidate) is not None:
                        queue.append(candidate)
    return sorted({p.relative_to(root).as_posix() for p in seen.values()})


def third_party_imports(source: str) -> list[str]:
    """Top-level imported modules that are neither standard library nor the package itself."""
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names = [a.name.split(".")[0] for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names = [node.module.split(".")[0]]
        else:
            continue
        found += [n for n in names if n not in STDLIB and n != "gtm_core"]
    return found


def _pep701_errors(src: str, filename: str) -> list[SyntaxError]:
    """Detect f-string expression constructs valid only from Python 3.12+ (PEP 701).

    CPython 3.13's ``ast.parse(..., feature_version=(3, 11))`` still accepts PEP 701 f-strings
    (quote reuse or backslashes inside ``{...}``), so we check f-string tokens explicitly.
    """
    errors: list[SyntaxError] = []
    quotes: list[str] = []
    depths: list[int] = []
    try:
        tokens = tokenize.generate_tokens(io.StringIO(src).readline)
        for tok in tokens:
            if tok.type == tokenize.FSTRING_START:
                quote = tok.string.lstrip("fFrR")
                quotes.append(quote)
                depths.append(0)
            elif tok.type == tokenize.FSTRING_END:
                if quotes:
                    quotes.pop()
                    depths.pop()
            elif quotes:
                if tok.type == tokenize.OP and tok.string == "{":
                    depths[-1] += 1
                elif tok.type == tokenize.OP and tok.string == "}":
                    depths[-1] = max(0, depths[-1] - 1)
                else:
                    for quote, depth in zip(quotes, depths, strict=True):
                        if depth > 0 and (quote in tok.string or "\\" in tok.string):
                            errors.append(
                                SyntaxError(
                                    "PEP 701 f-string syntax requires Python >= 3.12",
                                    (filename, tok.start[0], tok.start[1] + 1, tok.line),
                                )
                            )
                            break
    except tokenize.TokenError as exc:
        errors.append(SyntaxError(str(exc), (filename, 1, 1, "")))
    return errors


def py311_syntax_errors(root: Path, rel_paths: list[str]) -> list[tuple[str, SyntaxError]]:
    errors: list[tuple[str, SyntaxError]] = []
    for rel in rel_paths:
        src = (root / rel).read_text(encoding="utf-8")
        try:
            ast.parse(src, filename=rel, feature_version=(3, 11))
        except SyntaxError as exc:
            errors.append((rel, exc))
            continue
        for pep_exc in _pep701_errors(src, rel):
            errors.append((rel, pep_exc))
    return errors


def test_host_closure_imports_only_stdlib_and_parses_as_python_311():
    """LW-T1h (PRD-091): computed closure holds append_only/ledger_lock/ledger_reads and is 3.11-clean."""
    supp_closure = ast_import_closure(ROOT, "gtm_core.suppression")
    append_closure = ast_import_closure(ROOT, "gtm_core.append_only")
    assert {
        "gtm_core/append_only.py",
        "gtm_core/ledger_lock.py",
        "gtm_core/ledger_reads.py",
    } <= set(append_closure)

    host_modules = sorted(set(supp_closure) | set(append_closure))
    assert "gtm_core/suppression/__init__.py" in host_modules
    assert "gtm_core/fsio.py" in host_modules
    assert "gtm_core/keyed_hash.py" in host_modules

    for rel in host_modules:
        src = (ROOT / rel).read_text(encoding="utf-8")
        assert third_party_imports(src) == [], (rel, third_party_imports(src))

    errors = py311_syntax_errors(ROOT, host_modules)
    assert errors == [], [(rel, str(exc)) for rel, exc in errors]


def test_control_the_detector_sees_a_third_party_import():
    assert third_party_imports("import csv\nimport yaml\nfrom pydantic import BaseModel\n") == [
        "yaml",
        "pydantic",
    ]


def test_control_closure_flags_pep701_syntax_and_transitive_third_party_import(tmp_path):
    """LW-T1h planted control: a closure module with PEP 701 quote reuse fails Python 3.11 parse."""
    pkg = tmp_path / "gtm_core"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "suppression.py").write_text("from .helper import render\n", encoding="utf-8")
    (pkg / "helper.py").write_text(
        'import yaml\ndef render(d: dict[str, str]) -> str:\n    return f"{d["k"]}"\n',
        encoding="utf-8",
    )

    closure = ast_import_closure(tmp_path, "gtm_core.suppression")
    assert "gtm_core/helper.py" in closure
    assert third_party_imports(
        (tmp_path / "gtm_core" / "helper.py").read_text(encoding="utf-8")
    ) == ["yaml"]
    errors = py311_syntax_errors(tmp_path, closure)
    assert len(errors) == 1
    assert errors[0][0] == "gtm_core/helper.py"


def test_it_actually_starts_with_no_site_packages():
    """The independent oracle: ``-S`` drops site-packages, as on the host. ``--help`` imports the
    module and builds the parser, which is every module-level import ``merge`` depends on."""
    import os
    import subprocess

    env = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(ROOT)}
    out = subprocess.run(
        [sys.executable, "-S", "-B", "-m", "gtm_core.suppression", "--help"],
        cwd="/",
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert out.returncode == 0, out.stderr
