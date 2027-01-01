from __future__ import annotations

import ast
import importlib.util
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

# Dirs never scanned. `content` is runtime tenant state / PII — never ingest it. `.worktrees`
# holds full duplicate checkouts (git worktrees) — walking them duplicates every internal
# name, which collapses INHERITS/CALLS resolution (both require a name to be globally unique).
# `tmp` holds ephemeral scratch scripts and should never be part of the package graph.
EXCLUDE_DIRS = {
    ".git",
    ".hg",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    "dist",
    "build",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    "content",
    ".worktrees",
    "tmp",
}


def is_excluded(path: Path, root: Path) -> bool:
    parts = path.relative_to(root).parts
    return any(p in EXCLUDE_DIRS or p.endswith(".egg-info") for p in parts)


def module_name(path: Path, root: Path) -> str:
    parts = list(path.relative_to(root).with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts) or path.stem


class ImportEdge(NamedTuple):
    """One import, with WHEN it runs and HOW it was written (PRD-088 RT-R2).

    ``scope``: ``"module"`` runs when the module is imported (class bodies, ``try``/``with`` and
    module-level ``if`` bodies included); ``"function"`` runs when a function is called;
    ``"type_checking"`` never runs (the body of ``if TYPE_CHECKING:``; its ``else:`` is runtime).
    ``via``: ``"import"`` (``import a.b``), ``"from_base"`` (the ``a`` of ``from a import n``),
    ``"from_name"`` (``a.n`` when ``n`` is a submodule), ``"implicit_parent"`` (a package whose
    ``__init__`` Python runs first) or ``"import_module"`` (a constant ``import_module`` call, to
    its target and to each parent package it runs first, so the PRD-071 locks can leave it out).
    """

    src: str
    dst: str
    lineno: int
    scope: str
    via: str


@dataclass
class Graph:
    modules: list = field(default_factory=list)
    classes: list = field(default_factory=list)
    functions: list = field(default_factory=list)
    imports: list = field(default_factory=list)  # (src_module, dst_target_dotted, lineno)
    inherits: list = field(default_factory=list)  # (class_qname, base_simple_name)
    calls: list = field(default_factory=list)  # (caller_qname, callee_simple_name)
    edges: list = field(default_factory=list)  # ImportEdge, internal only after build_graph


class Collector(ast.NodeVisitor):
    """Walks one module's AST, appending nodes/edges to the shared Graph."""

    def __init__(
        self, mod: str, graph: Graph, is_package: bool = False, known: set[str] | None = None
    ) -> None:
        self.mod = mod
        self.g = graph
        self.package = mod if is_package else mod.rpartition(".")[0]
        self.known = known or set()  # module names; with none, no imported name is a submodule
        self.scope: list[str] = []  # nested class/def names → qname path
        self.class_stack: list[str] = []  # qnames of enclosing classes
        self.func_stack: list[str] = []  # qnames of enclosing functions (CALLS source)
        self.type_checking_depth = 0  # > 0 inside the body of `if TYPE_CHECKING:`

    def qname(self, name: str) -> str:
        return f"{self.mod}:{'.'.join(self.scope + [name])}"

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        q = self.qname(node.name)
        self.g.classes.append(
            {"qname": q, "name": node.name, "module": self.mod, "lineno": node.lineno}
        )
        for base in node.bases:
            name = self._simple_name(base)
            if name:
                self.g.inherits.append((q, name))
        self.scope.append(node.name)
        self.class_stack.append(q)
        for child in node.body:
            self.visit(child)
        self.class_stack.pop()
        self.scope.pop()

    def _function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        q = self.qname(node.name)
        self.g.functions.append(
            {
                "qname": q,
                "name": node.name,
                "module": self.mod,
                "lineno": node.lineno,
                "is_method": bool(self.class_stack),
                "class_qname": self.class_stack[-1] if self.class_stack else None,
            }
        )
        self.scope.append(node.name)
        self.func_stack.append(q)
        for child in node.body:
            self.visit(child)
        self.func_stack.pop()
        self.scope.pop()

    visit_FunctionDef = _function
    visit_AsyncFunctionDef = _function

    def visit_If(self, node: ast.If) -> None:
        test = node.test
        is_tc = (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
            isinstance(test, ast.Attribute)
            and test.attr == "TYPE_CHECKING"
            and isinstance(test.value, ast.Name)
            and test.value.id == "typing"
        )
        if not is_tc:
            self.generic_visit(node)
            return
        self.visit(test)
        self.type_checking_depth += 1
        for child in node.body:
            self.visit(child)
        self.type_checking_depth -= 1
        for child in node.orelse:  # the `else:` of `if TYPE_CHECKING:` runs at import
            self.visit(child)

    def _scope(self) -> str:
        if self.type_checking_depth:
            return "type_checking"
        return "function" if self.func_stack else "module"

    def _edge(self, dst: str, lineno: int, via: str) -> None:
        self.g.edges.append(ImportEdge(self.mod, dst, lineno, self._scope(), via))

    def _parents(self, target: str, lineno: int, via: str = "implicit_parent") -> None:
        """Python runs every ancestor package's ``__init__`` first, except one it has already
        started: the importer itself or a package that contains it."""
        parts = target.split(".")
        for i in range(1, len(parts)):
            parent = ".".join(parts[:i])
            if not (self.mod == parent or self.mod.startswith(f"{parent}.")):
                self._edge(parent, lineno, via)

    def visit_Call(self, node: ast.Call) -> None:
        callee = self._simple_name(node.func)
        if callee and self.func_stack:
            self.g.calls.append((self.func_stack[-1], callee))
        if (
            callee == "import_module"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            try:
                target = importlib.util.resolve_name(node.args[0].value, self.package)
            except (ImportError, ValueError):
                target = ""
            if target:
                self._edge(target, node.lineno, "import_module")
                self._parents(target, node.lineno, "import_module")
        self.generic_visit(node)

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.g.imports.append((self.mod, alias.name, node.lineno))
            self._edge(alias.name, node.lineno, "import")
            self._parents(alias.name, node.lineno)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        # Relative imports resolve exactly as Python resolves them; one beyond the top package
        # is an ImportError at run time, so it records nothing.
        try:
            base = importlib.util.resolve_name("." * node.level + (node.module or ""), self.package)
        except (ImportError, ValueError):
            return
        if not base:
            return
        self.g.imports.append((self.mod, base, node.lineno))
        names = [alias.name for alias in node.names]
        for name in names:  # `from pkg import sub` may name a submodule
            self.g.imports.append((self.mod, f"{base}.{name}", node.lineno))
            if f"{base}.{name}" in self.known:
                self._edge(f"{base}.{name}", node.lineno, "from_name")
        inside = self.mod == base or self.mod.startswith(f"{base}.")
        if not (inside and all(f"{base}.{n}" in self.known for n in names)):
            self._edge(base, node.lineno, "from_base")
        self._parents(base, node.lineno)

    @staticmethod
    def _simple_name(node) -> str | None:
        if isinstance(node, ast.Name):
            return node.id
        if isinstance(node, ast.Attribute):
            return node.attr
        return None


def build_graph(root: Path, source_roots: tuple[str, ...] | list[str] | None = None) -> Graph:
    g = Graph()
    if source_roots is not None:
        paths = []
        for pkg in source_roots:
            pkg_dir = root / pkg
            if pkg_dir.is_dir():
                paths.extend(pkg_dir.rglob("*.py"))
    else:
        paths = root.rglob("*.py")

    paths = sorted(p for p in paths if not is_excluded(p, root))
    known = {module_name(p, root) for p in paths}
    for path in paths:
        mod = module_name(path, root)
        try:
            src = path.read_text(encoding="utf-8")
            tree = ast.parse(src, filename=str(path))
        except (SyntaxError, UnicodeDecodeError) as exc:
            print(f"  skip {path.relative_to(root)}: {exc}", file=sys.stderr)
            continue
        g.modules.append(
            {
                "path": str(path.relative_to(root)),
                "module": mod,
                "package": mod.split(".")[0],
                "lines": src.count("\n") + 1,
            }
        )
        Collector(mod, g, is_package=path.name == "__init__.py", known=known).visit(tree)
    g.edges = [e for e in g.edges if e.dst in known and e.dst != e.src]
    return g


def resolve(g: Graph):
    """Filter raw edges down to precise, internal-only relationships."""
    module_names = {m["module"] for m in g.modules}
    internal_imports = {(s, d) for s, d, _lineno in g.imports if d in module_names and d != s}

    def unique(rows):
        by_name: dict[str, set] = defaultdict(set)
        for r in rows:
            by_name[r["name"]].add(r["qname"])
        return {n: next(iter(q)) for n, q in by_name.items() if len(q) == 1}

    uniq_cls, uniq_fn = unique(g.classes), unique(g.functions)
    inherits = {(cq, uniq_cls[b]) for cq, b in g.inherits if b in uniq_cls and uniq_cls[b] != cq}
    calls = {(cq, uniq_fn[c]) for cq, c in g.calls if c in uniq_fn and uniq_fn[c] != cq}
    return sorted(internal_imports), sorted(inherits), sorted(calls)
