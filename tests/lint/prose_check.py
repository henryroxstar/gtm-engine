#!/usr/bin/env python3
"""Ratchet on the EXPLANATION, not only the line count — the second half of the §R10 gate.

`complexity_check.py` made file growth a recorded decision. That created a cheaper way to pay
for new code than raising a ceiling: delete the comment that explains why the code is shaped
the way it is. The file still fits, the diff still reads as a net improvement, and the
rationale for a runtime invariant is gone. The incident that made this worth a gate is
recorded once, in docs/RULES.md §R10; what matters here is its shape: the largest losses were
DOCSTRINGS, invisible to a comment-line grep.

So this gate measures prose the way the losses actually happen:

  * prose is comment text AND every docstring, counted in WORDS — a reflow that rewraps the
    same sentences is not a loss, and a `#:` block compressed into one line is;
  * it fires only on the payment shape: code lines UP while prose words DOWN. Deleting a
    function with its docstring shrinks both and is an ordinary edit; adding code and prose
    together is the normal case; neither is a finding;
  * the escape hatch is a dated entry in `prose_shrink_allowlist.txt` ADDED in the same
    change (compared against the committed list, exactly as the ceiling raise is). Prose
    genuinely goes stale — a paragraph describing a flag that no longer exists SHOULD go. The
    gate only insists that it was a decision someone dated and signed, not a budget trick.

An entry is spent when it is written: it sanctions the shrink in the change that adds it and
is inert history afterwards. The list never goes stale and never needs pruning, which is why
there is no cleanup rule here and no counterpart to `check_stale_entries`.

Usage:
    python tests/lint/prose_check.py --base REF [paths...]

Exit 0 clean, 1 on a finding. No `--base` is a declared no-op: without a baseline there is no
"before" to compare, and a hook that invents one would fire on half the tree. Stdlib only — it
runs in pre-commit before any sync.
"""

from __future__ import annotations

import argparse
import ast
import importlib.util
import re
import subprocess
import sys
import tokenize
from io import StringIO
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ALLOWLIST_REL = "tests/lint/prose_shrink_allowlist.txt"
ALLOWLIST = Path(__file__).resolve().parent / "prose_shrink_allowlist.txt"

# The governed surface, the dated-note format and the ref check are the ratchet's, not ours:
# one home per fact (§R13). Loaded by path because both files are scripts, not a package.
_spec = importlib.util.spec_from_file_location(
    "complexity_check", Path(__file__).resolve().parent / "complexity_check.py"
)
assert _spec and _spec.loader
cc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cc)

# `<path>` or `<path>  # <note>`. The note carries the date; an entry without one is refused.
ENTRY_RE = re.compile(r"^(?P<path>\S+)(?:\s+#\s*(?P<note>.*?))?\s*$")

Finding = tuple[str, str, str]


# --- measuring prose ---------------------------------------------------------------------- #


def _docstring_spans(tree: ast.AST) -> set[int]:
    """Line numbers occupied by docstrings. They are prose that merely parses as a statement,
    so they count on the prose side of the ledger and not as code."""
    lines: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        body = getattr(node, "body", None)
        if not body:
            continue
        first = body[0]
        if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
            if isinstance(first.value.value, str):
                lines.update(range(first.lineno, (first.end_lineno or first.lineno) + 1))
    return lines


def _comment_words(src: str) -> int:
    """Words in `#` comments, via tokenize — a `#` inside a string literal is not a comment,
    which is the first thing a grep gets wrong. `#:` and `#` lead the same prose."""
    total = 0
    try:
        for tok in tokenize.generate_tokens(StringIO(src).readline):
            if tok.type == tokenize.COMMENT:
                total += len(tok.string.lstrip("#").lstrip(":").split())
    except (tokenize.TokenError, IndentationError, SyntaxError):
        for line in src.splitlines():
            stripped = line.strip()
            if stripped.startswith("#"):
                total += len(stripped.lstrip("#").lstrip(":").split())
    return total


def docstring_words(src: str) -> dict[str, int]:
    """`{qualified name: word count}` for every docstring, `<module>` for the module's own.

    Keyed by name rather than summed so a finding can say WHICH explanation shrank: the
    single most useful line in the report, because the author usually remembers the sentence
    once they are told where it was.
    """
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return {}
    out: dict[str, int] = {}
    doc = ast.get_docstring(tree)
    if doc:
        out["<module>"] = len(doc.split())

    def walk(node: ast.AST, prefix: str) -> None:
        for child in getattr(node, "body", []):
            if isinstance(child, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
                name = f"{prefix}{child.name}"
                doc = ast.get_docstring(child)
                if doc:
                    out[name] = len(doc.split())
                walk(child, f"{name}.")

    walk(tree, "")
    return out


def prose_words(src: str) -> int:
    """Comment words plus docstring words — the whole explanatory budget of a file."""
    return _comment_words(src) + sum(docstring_words(src).values())


def code_lines(src: str) -> int:
    """Physical lines carrying code. Blank lines, comment-only lines and docstring lines are
    not code; `x = 1  # why` is one code line that also carries prose."""
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return sum(1 for ln in src.splitlines() if ln.strip() and not ln.strip().startswith("#"))
    docs = _docstring_spans(tree)
    skip = {
        tokenize.COMMENT,
        tokenize.NL,
        tokenize.NEWLINE,
        tokenize.INDENT,
        tokenize.DEDENT,
        tokenize.ENDMARKER,
        tokenize.ENCODING,
    }
    seen: set[int] = set()
    try:
        for tok in tokenize.generate_tokens(StringIO(src).readline):
            if tok.type in skip:
                continue
            seen.update(range(tok.start[0], tok.end[0] + 1))
    except (tokenize.TokenError, IndentationError):
        return sum(1 for ln in src.splitlines() if ln.strip() and not ln.strip().startswith("#"))
    return len(seen - docs)


def paid_with_prose(base_src: str, new_src: str) -> tuple[int, int] | None:
    """`(code line delta, prose word delta)` when code grew while prose shrank, else `None`."""
    dcode = code_lines(new_src) - code_lines(base_src)
    dprose = prose_words(new_src) - prose_words(base_src)
    if dcode > 0 and dprose < 0:
        return dcode, dprose
    return None


def worst_loss(base_src: str, new_src: str) -> str | None:
    """The single biggest shrunk-or-deleted docstring, named, for the report."""
    before, after = docstring_words(base_src), docstring_words(new_src)
    losses = [(after.get(name, 0) - words, name) for name, words in before.items()]
    losses = [(delta, name) for delta, name in losses if delta < 0]
    if not losses:
        return None
    delta, name = min(losses)
    gone = " (removed)" if name not in after else ""
    return f"{name} docstring {delta:+d} words{gone}"


# --- the sanction ------------------------------------------------------------------------- #


def parse_allowlist(text: str) -> list[tuple[str, str, str]]:
    """`[(path, note, raw line)]`. Comment-only and blank lines are the file's own header."""
    out: list[tuple[str, str, str]] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = ENTRY_RE.match(line)
        if m:
            out.append((m["path"], (m["note"] or "").strip(), line))
    return out


def sanction(rel: str, base_allowlist: str, new_allowlist: str) -> str | None:
    """`None` when this change dated and signed the shrink; otherwise what is missing.

    "Added in this change" is the whole control. An entry already on the base sanctioned the
    shrink it was written for and nothing since, so a path listed last month does not quietly
    license a new deletion today — the same reason the ceiling guard diffs against the
    committed allowlist instead of trusting the working copy.
    """
    committed = {raw for _, _, raw in parse_allowlist(base_allowlist)}
    added = [(p, note) for p, note, raw in parse_allowlist(new_allowlist) if raw not in committed]
    mine = [note for p, note in added if p == rel]
    if not mine:
        return (
            f"add a dated entry to {ALLOWLIST_REL} in this change if the prose is genuinely"
            f" stale:  {rel}  # YYYY-MM-DD <why the deleted text is no longer true>"
        )
    if not any(cc.DATED_RE.match(note) for note in mine):
        return (
            f"the new {rel} entry in {ALLOWLIST_REL} is not dated — the format is"
            "  <path>  # YYYY-MM-DD <why>"
        )
    return None


def check(
    sources: dict[str, tuple[str, str]], base_allowlist: str, new_allowlist: str
) -> list[Finding]:
    """One finding per file that bought code with prose and did not say why."""
    findings: list[Finding] = []
    for rel in sorted(sources):
        base_src, new_src = sources[rel]
        hit = paid_with_prose(base_src, new_src)
        if hit is None:
            continue
        why = sanction(rel, base_allowlist, new_allowlist)
        if why is None:
            continue
        dcode, dprose = hit
        worst = worst_loss(base_src, new_src)
        detail = f"; biggest: {worst}" if worst else ""
        findings.append(
            (
                rel,
                f"code {dcode:+d} lines, comment+docstring prose {dprose:+d} words{detail}",
                "restore the deleted explanation and raise the §R10 ceiling with a dated"
                f" reason instead — or {why}",
            )
        )
    return findings


# --- git plumbing ------------------------------------------------------------------------- #


def _git(*args: str) -> tuple[int, str]:
    try:
        proc = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=False)
    except OSError:
        return 1, ""
    return proc.returncode, proc.stdout


def _rel(arg: str) -> str:
    path = Path(arg)
    if not path.is_absolute():
        return path.as_posix()
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return path.as_posix()


def in_scope(rel: str) -> bool:
    """The ratchet's own scope, asked in repo-relative terms (git hands us relative paths)."""
    return cc.in_scope(cc.ROOT / rel)


def changed(base: str, paths: list[str]) -> list[str]:
    """Governed files this change touches. Explicit paths win — pre-commit passes the staged
    set, which is narrower and faster than asking git twice."""
    if paths:
        return sorted({r for r in (_rel(p) for p in paths) if in_scope(r)})
    code, out = _git("diff", "--name-only", "--diff-filter=ACMRT", "--end-of-options", base, "--")
    if code != 0:
        return []
    return sorted({r for r in out.split() if in_scope(r)})


def show(ref: str, rel: str) -> str:
    """The file as committed at `ref`; empty when it did not exist there (a new file cannot
    have lost prose, and an empty baseline makes that fall out of the arithmetic)."""
    code, out = _git("show", "--end-of-options", f"{ref}:{rel}")
    return out if code == 0 else ""


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="prose_check", description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("paths", nargs="*", help="files to check (default: everything --base changed)")
    ap.add_argument("--base", metavar="REF", help="the baseline to compare prose against")
    args = ap.parse_args(argv)

    if not args.base:
        print("note: no --base given; the prose guard needs a baseline and was skipped")
        return 0
    if cc.ref_resolves(args.base, ROOT) is False:
        print(f"✗ prose guard (§R10): --base {args.base!r} does not resolve to a commit")
        return 1

    sources = {}
    for rel in changed(args.base, args.paths):
        path = ROOT / rel
        if not path.is_file():  # deleted in this change; nothing to compare against
            continue
        sources[rel] = (show(args.base, rel), path.read_text(encoding="utf-8"))

    new_allowlist = ALLOWLIST.read_text(encoding="utf-8") if ALLOWLIST.is_file() else ""
    findings = check(sources, show(args.base, ALLOWLIST_REL), new_allowlist)
    if not findings:
        return 0

    print(f"\n✗ prose guard (§R10): {len(findings)} file(s) paid for code with explanation\n")
    for where, what, fix in findings:
        print(f"  {where}: {what}")
        print(f"      {fix}")
    print(f"\n  Rule: docs/RULES.md §R10. Allowlist: {ALLOWLIST_REL}.")
    return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main(sys.argv[1:]))
