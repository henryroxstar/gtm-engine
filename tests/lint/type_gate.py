#!/usr/bin/env python3
"""Type gate: fail on an unresolved import or undefined name; hold every other type error at
a committed baseline so only a NEW one fails (PRD-080 BL-R10 part 2, decision P-2, T10 (c)).

Why two legs. An import that does not resolve or a name that is not defined is a bug the
first call will hit in production, and both are cheap to prove with a static pass — so they
are a hard failure with no baseline. Everything else pyright reports in `basic` mode is real
but numerous: 1,521 errors in 358 files at the first measurement (2026-11-15). A zero-error
gate with no baseline would block every push until all of them are fixed, which is the one
shape of gate nobody finishes (§R18). So the rest is a ratchet: the committed baseline
(tests/lint/type_baseline.json) records what the tree has, a count above it fails, a count
below it passes with a hint to shrink the file.

How an error is keyed. ``(file, rule, message)`` with whitespace collapsed and NO line number:
editing a file above an old error moves its line and must not count as a new error, or every
touch to a file with history would pay for the file's history. The baseline is a multiset
(a count per key), so the same message a second time in the same file IS new. File paths are
repo-relative with forward slashes, so a laptop and the Linux runner agree on every key.

What the baseline may name. It ships in the public cut (tests/ is carved, scripts/oss-export.sh
§2) while a file whose NAME carries a tenant token is withheld from that cut (the
``test_<tenant>_*.py`` rsync excludes; the RELEASE de-brand lint fails on the token anywhere in
tests/). So the baseline leg sets such files aside — their errors are neither recorded nor
counted — and the written file never names a tenant. The hard leg still covers them: a hit
prints to the console, which ships nowhere. The tokens come from the lint's own single source,
tests/linter/safe_share_denylist.txt (``GTM_SAFE_SHARE_DENYLIST_FILE`` overrides, as there);
where that file is absent, the public cut, nothing is withheld.

Regenerating. ``--write-baseline`` rewrites the file from the current report (sorted, one key
per line with its count), after a batch of fixes or when the shrink hint appears. A baseline
may only GROW with a dated reason in the commit message — the hard leg never enters it, so no
regeneration can accept an unresolved import. Warnings count for neither leg.

Usage:
    python tests/lint/type_gate.py                       # run basedpyright, judge the tree
    python tests/lint/type_gate.py --write-baseline      # regenerate the baseline
    python tests/lint/type_gate.py --pyright-json FILE   # judge a saved `pyright --outputjson`

basedpyright reads its scope from [tool.pyright] in pyproject.toml. Exit 0 clean, 1 on a finding,
2 when no report could be produced. Stdlib only, like its siblings in this directory.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASELINE_REL = "tests/lint/type_baseline.json"

#: The hard leg. Only these two: an attribute or call mismatch is a type disagreement the
#: baseline holds; a module that does not resolve or a name that is not defined is a
#: ModuleNotFoundError/NameError waiting for a caller. (A missing NAME inside a module that does
#: resolve is pyright's ``reportAttributeAccessIssue``, which the baseline leg holds — the tree has
#: legitimate dynamic re-exports that trip it.) A hard rule counts at ANY severity: the pyproject
#: could demote either rule to a warning in one line, and that line must not silence the gate.
HARD_RULES = frozenset({"reportMissingImports", "reportUndefinedVariable"})
#: Packages graduated to zero-baseline enforcement. PRD-100 HC-R4.2 started with a Wave-1
#: subset (voice_mcp/, mcp_server/, backend/auth.py, backend/oauth_core.py, backend/vault.py,
#: agent/model_key_relay.py); PRD-101 PI-R4.3 (2026-11-24) expanded it to all six runtime
#: packages once the baseline reached zero. Any error-severity diagnostic in these paths fails
#: the hard leg outright and can never be written to ``type_baseline.json``.
ZERO_BASELINE_PREFIXES: tuple[str, ...] = (
    "gtm_core/",
    "agent/",
    "backend/",
    "mcp_server/",
    "cockpit/",
    "voice_mcp/",
)
KEY_SEP = " | "
#: Where the de-brand lint reads its tenant tokens (`token:` and `rtoken:` lines); see the module
#: docstring, "What the baseline may name".
DENYLIST_REL = "tests/linter/safe_share_denylist.txt"
_PATH_COMPONENTS = re.compile(r"[/_.\-]+")
_IMPORT_MSG_RE = re.compile(r'Import "([^"]+)" could not be resolved')
_UNKNOWN_SYM_RE = re.compile(r'"([^"]+)" is unknown import symbol')
#: Optional SaaS infrastructure dependencies stripped from the OSS cut's pyproject.toml.
CARVE_OPTIONAL_INFRA = frozenset({"redis", "sentry_sdk"})
#: Private top-level trees withheld from the OSS cut.
CARVE_PRIVATE_ROOTS = frozenset({"backend", "mcp_server", "voice_mcp", "scripts"})


def is_carved_tree(root: Path = ROOT) -> bool:
    """True in the public OSS cut (where scripts/oss-export.sh is absent)."""
    return not (root / "scripts" / "oss-export.sh").is_file()


def _load_carve_withheld_prefixes(root: Path = ROOT) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """(exact_or_pkg_prefixes, wildcard_prefixes) derived from gtm_core/gating.toml.

    Fail-closed: returns empty tuples if gating.toml is absent or unreadable.
    """
    gating_path = root / "gtm_core" / "gating.toml"
    if not gating_path.is_file():
        return (), ()
    try:
        data = tomllib.loads(gating_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return (), ()
    carve = data.get("carve") or {}
    raw_entries = [
        *(carve.get("exclude_mechanics") or ()),
        *(carve.get("exclude_tests") or ()),
    ]
    exact_or_pkg: list[str] = [*CARVE_OPTIONAL_INFRA, *CARVE_PRIVATE_ROOTS]
    wildcards: list[str] = []
    for entry in raw_entries:
        if not isinstance(entry, str):
            continue
        norm = entry.rstrip("/")
        if norm.endswith(".py"):
            norm = norm[:-3]
        elif "." in Path(norm).name:
            continue
        dotted = norm.replace("/", ".")
        if dotted.endswith("*"):
            wildcards.append(dotted[:-1])
        else:
            exact_or_pkg.append(dotted)
    return tuple(exact_or_pkg), tuple(wildcards)


def _matches_withheld(
    target: str, exact_or_pkg: tuple[str, ...], wildcards: tuple[str, ...]
) -> bool:
    if any(target == p or target.startswith(p + ".") for p in exact_or_pkg):
        return True
    return any(target.startswith(w) for w in wildcards)


def _resolve_import_target(relpath: str, raw_target: str) -> str:
    """Resolve a pyright relative import string (e.g. '..video_lint.model') against ``relpath``."""
    if not raw_target.startswith("."):
        return raw_target
    dots = len(raw_target) - len(raw_target.lstrip("."))
    tail = raw_target[dots:]
    mod_path = relpath[:-3] if relpath.endswith(".py") else relpath
    parts = mod_path.split("/")
    pkg = parts[:-1]  # package containing this module (works for both foo.py and __init__.py)
    up = dots - 1
    if up > len(pkg):
        return raw_target
    base = pkg[: len(pkg) - up]
    return ".".join([*base, *([tail] if tail else [])])


_Parents = dict[ast.AST, tuple[ast.AST, str]]
_AstCache = dict[Path, tuple[ast.AST, _Parents] | None]


def _is_runtime_guarded_node(node: ast.AST, parents: _Parents) -> bool:
    """True iff ``node`` sits directly in the ``body`` of ``try/except (ImportError|ModuleNotFoundError)``
    (with no intervening def/class scope) or the ``body`` of ``if TYPE_CHECKING:``."""
    guarded_exc = {"ImportError", "ModuleNotFoundError"}
    curr, crossed_scope = node, False
    while curr in parents:
        parent, field = parents[curr]
        if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            crossed_scope = True
        elif isinstance(parent, ast.Try) and field == "body" and not crossed_scope:
            for h in parent.handlers:
                if h.type is None:
                    continue
                elts = h.type.elts if isinstance(h.type, ast.Tuple) else [h.type]
                if any(isinstance(e, ast.Name) and e.id in guarded_exc for e in elts):
                    return True
        elif isinstance(parent, ast.If) and field == "body":
            t = parent.test
            if (isinstance(t, ast.Name) and t.id == "TYPE_CHECKING") or (
                isinstance(t, ast.Attribute) and t.attr == "TYPE_CHECKING"
            ):
                return True
        curr = parent
    return False


def _guarded_import_at_line(
    source_path: Path, line_no: int, cache: _AstCache
) -> tuple[bool, ast.ImportFrom | None]:
    """Return ``(is_guarded_import, import_from_node)`` for ``line_no`` in ``source_path``."""
    if source_path not in cache:
        try:
            tree = ast.parse(source_path.read_text(encoding="utf-8"), filename=str(source_path))
        except (OSError, SyntaxError):
            cache[source_path] = None
        else:
            parents: _Parents = {}
            for parent in ast.walk(tree):
                for field, value in ast.iter_fields(parent):
                    for item in value if isinstance(value, list) else [value]:
                        if isinstance(item, ast.AST):
                            parents[item] = (parent, field)
            cache[source_path] = (tree, parents)
    entry = cache[source_path]
    if entry is None:
        return False, None
    tree, parents = entry
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            end = getattr(node, "end_lineno", node.lineno) or node.lineno
            if node.lineno <= line_no <= end and _is_runtime_guarded_node(node, parents):
                return True, node if isinstance(node, ast.ImportFrom) else None
    return False, None


def _is_carved_withheld_import_diag(
    diag: dict,
    *,
    root: Path,
    exact_or_pkg: tuple[str, ...],
    wildcards: tuple[str, ...],
    ast_cache: _AstCache,
) -> bool:
    """True iff ``diag`` is a guarded import of a declared withheld module in a carved cut."""
    rule, msg = diag.get("rule"), _normalize(diag.get("message", ""))
    rel = _relative(diag["file"], root=root)
    source_path = Path(diag["file"])
    source_path = source_path if source_path.is_absolute() else root / rel
    line_no = _line(diag)
    if rule == "reportMissingImports":
        m = _IMPORT_MSG_RE.search(msg)
        if not m or not _matches_withheld(
            _resolve_import_target(rel, m.group(1)), exact_or_pkg, wildcards
        ):
            return False
        return _guarded_import_at_line(source_path, line_no, ast_cache)[0]
    if rule == "reportAttributeAccessIssue":
        m = _UNKNOWN_SYM_RE.search(msg)
        if not m:
            return False
        guarded, imp = _guarded_import_at_line(source_path, line_no, ast_cache)
        if not guarded or imp is None:
            return False
        raw_mod = ("." * imp.level) + (imp.module or "")
        base = _resolve_import_target(rel, raw_mod) if raw_mod else ""
        return _matches_withheld(
            f"{base}.{m.group(1)}" if base else m.group(1), exact_or_pkg, wildcards
        )
    return False


def withheld_tokens() -> list[str]:
    """The lint's `token:`/`rtoken:` values, lower-cased; empty when the denylist is absent."""
    path = Path(os.environ.get("GTM_SAFE_SHARE_DENYLIST_FILE") or ROOT / DENYLIST_REL)
    if not path.is_file():
        return []
    tokens: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        prefix, sep, value = line.partition(":")
        if sep and prefix.strip() in ("token", "rtoken") and value.strip():
            tokens.append(value.strip().lower())
    return tokens


def names_a_tenant(relpath: str, tokens: list[str]) -> bool:
    """The lint's matching rule, applied to a path: a token of three characters or fewer is a
    substring of ordinary words, so it matches a whole path component (between `/`, `_`, `-`
    or `.`) only; a longer token matches as a substring."""
    low = relpath.lower()
    components = set(_PATH_COMPONENTS.split(low))
    return any((tok in components) if len(tok) <= 3 else (tok in low) for tok in tokens)


#: The checker binary. basedpyright is pyright plus extra rules, with the same `--outputjson`
#: shape and the same [tool.pyright] config, so nothing below depends on which one runs.
CHECKER = "basedpyright"


def _pyright_command() -> list[str]:
    """The checker this venv pins, found the way `uv run` exposes it, with a plain `uv run`
    fallback for a shell where the venv is not on PATH."""
    sibling = Path(sys.executable).parent / CHECKER
    if sibling.exists():
        return [str(sibling)]
    on_path = shutil.which(CHECKER)
    if on_path:
        return [on_path]
    return ["uv", "run", CHECKER]


def run_pyright() -> dict | None:
    """One `pyright --outputjson` over the configured scope; the parsed report, or None."""
    env = dict(os.environ, PYRIGHT_PYTHON_IGNORE_WARNINGS="1")
    proc = subprocess.run(
        [*_pyright_command(), "--outputjson"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    # pyright exits 1 whenever it has errors, so the exit code says nothing about whether a
    # report exists; the JSON object on stdout does.
    start = proc.stdout.find("{")
    if start < 0:
        sys.stdout.write(proc.stdout)
        sys.stderr.write(proc.stderr)
        return None
    try:
        return json.loads(proc.stdout[start:])
    except json.JSONDecodeError:
        sys.stderr.write(proc.stderr)
        return None


def load_report(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _relative(file: str, *, root: Path = ROOT) -> str:
    p = Path(file)
    if p.is_absolute():
        try:
            p = p.relative_to(root)
        except ValueError:
            pass
    return p.as_posix()


def _normalize(message: str) -> str:
    return " ".join(message.split())


def key_of(diag: dict) -> str:
    rule = diag.get("rule") or "(no rule)"
    return KEY_SEP.join((_relative(diag["file"]), rule, _normalize(diag["message"])))


def _line(diag: dict) -> int:
    return int(diag["range"]["start"]["line"]) + 1


def _describe(diag: dict) -> str:
    rule = diag.get("rule") or "(no rule)"
    return f"{_relative(diag['file'])}:{_line(diag)} {rule} {_normalize(diag['message'])}"


def is_zero_baseline(relpath: str) -> bool:
    """True when ``relpath`` is governed by ``ZERO_BASELINE_PREFIXES`` (zero baseline entries permitted)."""
    return any(relpath == p or relpath.startswith(p) for p in ZERO_BASELINE_PREFIXES)


def split_legs(
    report: dict, *, carved: bool | None = None, root: Path = ROOT
) -> tuple[list[dict], list[dict], int]:
    """(hard-leg hits, baseline-leg errors, errors set aside in withheld files);
    other warnings count for neither leg."""
    diags = report.get("generalDiagnostics", [])
    tokens = withheld_tokens()
    if carved is None:
        carved = is_carved_tree(root)
    if carved:
        exact_or_pkg, wildcards = _load_carve_withheld_prefixes(root)
        ast_cache: dict[Path, tuple[ast.AST, dict[ast.AST, tuple[ast.AST, str]]] | None] = {}
        diags = [
            d
            for d in diags
            if not _is_carved_withheld_import_diag(
                d,
                root=root,
                exact_or_pkg=exact_or_pkg,
                wildcards=wildcards,
                ast_cache=ast_cache,
            )
        ]
    hard = [
        d
        for d in diags
        if d.get("rule") in HARD_RULES
        or (d.get("severity") == "error" and is_zero_baseline(_relative(d["file"], root=root)))
    ]
    errors = [
        d
        for d in diags
        if d.get("rule") not in HARD_RULES
        and d.get("severity") == "error"
        and not is_zero_baseline(_relative(d["file"], root=root))
    ]
    rest = [d for d in errors if not names_a_tenant(_relative(d["file"], root=root), tokens)]
    return hard, rest, len(errors) - len(rest)


def read_baseline(path: Path) -> Counter | None:
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    return Counter({k: int(v) for k, v in data["entries"].items()})


def write_baseline(path: Path, counts: Counter) -> None:
    body = {
        "_about": (
            "Type-error baseline for tests/lint/type_gate.py: one key per "
            "'file | rule | message' with its count, no line numbers. Regenerate with "
            "`uv run python tests/lint/type_gate.py --write-baseline`; it may only grow with a "
            "dated reason in the commit message."
        ),
        "entries": {k: counts[k] for k in sorted(counts)},
    }
    path.write_text(json.dumps(body, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def judge_baseline_leg(rest: list[dict], baseline: Counter) -> tuple[list[str], int, int]:
    """(lines describing NEW errors, count of new errors, how much the baseline can shrink)."""
    current = Counter(key_of(d) for d in rest)
    new_lines: list[str] = []
    new_count = 0
    for key, count in sorted(current.items()):
        allowed = baseline.get(key, 0)
        if count > allowed:
            new_count += count - allowed
            hits = [d for d in rest if key_of(d) == key]
            for d in hits:
                new_lines.append(_describe(d))
            if allowed:
                new_lines.append(f"    ({count} on the tree, baseline allows {allowed})")
    shrink = sum(max(0, n - current.get(key, 0)) for key, n in baseline.items())
    return new_lines, new_count, shrink


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--pyright-json", type=Path, help="judge a saved `pyright --outputjson` report")
    ap.add_argument("--baseline", type=Path, default=ROOT / BASELINE_REL)
    ap.add_argument("--write-baseline", action="store_true", help="regenerate the baseline file")
    args = ap.parse_args(argv)

    report = load_report(args.pyright_json) if args.pyright_json else run_pyright()
    if report is None:
        print("type gate: pyright produced no JSON report", file=sys.stderr)
        return 2

    hard, rest, withheld = split_legs(report)
    files = len({d["file"] for d in rest})

    if args.write_baseline:
        write_baseline(args.baseline, Counter(key_of(d) for d in rest))
        print(f"type gate: wrote {args.baseline} ({len(rest)} errors in {files} files)")

    rc = 0
    if hard:
        print(
            f"type gate: HARD LEG — {len(hard)} unbaselinable error(s) "
            "(unresolved import, undefined name, or zero-baseline module):"
        )
        for d in hard:
            print(f"  {_describe(d)}")
        print("  These are never baselined: fix the type error, import, or name in code.")
        rc = 1

    if args.write_baseline:
        return rc

    baseline = read_baseline(args.baseline)
    if baseline is None:
        print(f"type gate: no baseline at {args.baseline}; run --write-baseline to create it")
        return 1

    new_lines, new_count, shrink = judge_baseline_leg(rest, baseline)
    if new_count:
        print(f"type gate: BASELINE LEG — {new_count} new type error(s) not in {BASELINE_REL}:")
        for line in new_lines:
            print(f"  {line}")
        if hard:
            print(
                "  Fix all hard-leg and baseline-leg errors (--write-baseline blocked while hard-leg hits exist)."
            )
        else:
            print(
                "  Fix it, or if it is a deliberate carry, regenerate with --write-baseline and give"
                " the dated reason in the commit message (the baseline only grows with one)."
            )
        rc = 1

    aside = f", {withheld} in withheld file(s) not tracked" if withheld else ""
    print(
        f"type gate: hard leg {len(hard)} hit(s); baseline leg {len(rest)} error(s) in {files}"
        f" file(s), {new_count} new, baseline {sum(baseline.values())}{aside}"
    )
    if shrink and not hard:
        print(f"type gate: baseline can shrink by {shrink}: run --write-baseline")
    return rc


if __name__ == "__main__":
    sys.exit(main())
