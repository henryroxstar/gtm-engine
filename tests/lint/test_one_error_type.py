"""Ratchet lint: one typed error hierarchy (gtm_core.errors.GtmError) (PRD-095 ER-R5).

Freezes the existing per-file ``raise HTTPException`` counts and non-GtmError
``class ...(Exception)`` definitions so no new ad-hoc HTTPException or custom
Exception hierarchy can be introduced. Ceilings may only shrink.
"""

from __future__ import annotations

import ast
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ROOTS = ("agent", "gtm_core", "cockpit")

# Frozen per-file counts of `raise HTTPException(...)`. May only shrink.
ALLOWED_HTTP_EXCEPTIONS: dict[str, int] = {}

# Frozen custom `class X(Exception)` definitions outside gtm_core/errors.py.
ALLOWED_EXCEPTION_CLASSES: frozenset[tuple[str, str]] = frozenset(
    {
        ("agent/cassette.py", "CassetteMismatchError"),
        ("agent/cassette.py", "CassetteMissingTurnError"),
        ("agent/ledger_guard.py", "TooMany"),
        ("agent/mcp/sequencer/adapters/smartlead_common.py", "Refuse"),
        ("agent/mcp/syften/server.py", "_SyftenError"),
        ("gtm_core/account_folder.py", "AmbiguousFolder"),
        ("gtm_core/confine.py", "ConfinementError"),
        ("gtm_core/design_render.py", "RenderError"),
        ("gtm_core/email_tool_set.py", "EmailToolError"),
        ("gtm_core/erasure_files.py", "NotCovered"),
        ("gtm_core/film/motion_transfer.py", "MotionRoutingError"),
        ("gtm_core/load_preconditions.py", "CellsUnreadable"),
        ("gtm_core/load_preconditions.py", "HistoryUnreadable"),
        ("gtm_core/outreach_strict.py", "StrictInputError"),
        ("gtm_core/page_inputs_guard.py", "RefusedWrite"),
        ("gtm_core/preview_card.py", "PreviewError"),
        ("gtm_core/product_choice.py", "ProductRefusal"),
        ("gtm_core/screen_ui/build.py", "BuildError"),
        ("gtm_core/sequencer_stats_read.py", "PayloadError"),
        ("gtm_core/spend_protection.py", "SpendCeilingExceeded"),
        ("gtm_core/ssrf_guard.py", "SSRFProhibitedError"),
        ("gtm_core/ssrf_guard.py", "SSRFRedirectLimitError"),
        ("gtm_core/ssrf_guard.py", "SSRFResponseTooLargeError"),
    }
)


def _iter_runtime_files() -> list[Path]:
    files: list[Path] = []
    for root in ROOTS:
        root_path = REPO / root
        if not root_path.exists():
            continue
        for path in sorted(root_path.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            files.append(path)
    return files


def _is_http_exception_call(node: ast.AST | None) -> bool:
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    if isinstance(func, ast.Name):
        return func.id == "HTTPException"
    if isinstance(func, ast.Attribute):
        return func.attr == "HTTPException"
    return False


def _is_broad_except(handler: ast.ExceptHandler) -> bool:
    if handler.type is None:
        return True
    if isinstance(handler.type, ast.Name):
        return handler.type.id in ("Exception", "BaseException")
    if isinstance(handler.type, ast.Tuple):
        return any(
            isinstance(elt, ast.Name) and elt.id in ("Exception", "BaseException")
            for elt in handler.type.elts
        )
    return False


def _is_value_error_raise(node: ast.Raise) -> bool:
    if isinstance(node.exc, ast.Call) and isinstance(node.exc.func, ast.Name):
        return node.exc.func.id == "ValueError"
    return isinstance(node.exc, ast.Name) and node.exc.id == "ValueError"


MAX_BARE_VALUE_ERROR: dict[str, int] = {
    "agent": 34,
    "gtm_core": 443,
    "cockpit": 0,
}

MAX_BROAD_EXCEPT: dict[str, int] = {
    "agent": 115,  # 2026-12-25 Do Not Contact list read: +4 fail-closed catch-alls (read_provider_dnc, the two enrolment checks, their retry loop), -2 removed from enroll_adapter; each turns any failure into an unreadable list or a refusal, never a pass
    "gtm_core": 159,
    "cockpit": 12,
}


def _scan_package_counts(
    repo: Path = REPO, roots: tuple[str, ...] = ROOTS
) -> tuple[dict[str, int], dict[str, int]]:
    ve_counts = dict.fromkeys(roots, 0)
    be_counts = dict.fromkeys(roots, 0)
    for root in roots:
        root_path = repo / root
        if not root_path.exists():
            continue
        for path in sorted(root_path.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            rel = path.relative_to(repo).as_posix()
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
            for node in ast.walk(tree):
                if isinstance(node, ast.Raise) and _is_value_error_raise(node):
                    ve_counts[root] += 1
                elif isinstance(node, ast.ExceptHandler) and _is_broad_except(node):
                    be_counts[root] += 1
    return ve_counts, be_counts


def _scan(
    repo: Path = REPO, roots: tuple[str, ...] = ROOTS
) -> tuple[dict[str, int], set[tuple[str, str]]]:
    http_counts: dict[str, int] = {}
    exc_classes: set[tuple[str, str]] = set()
    for root in roots:
        root_path = repo / root
        if not root_path.exists():
            continue
        for path in sorted(root_path.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            rel = path.relative_to(repo).as_posix()
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
            count = 0
            for node in ast.walk(tree):
                if isinstance(node, ast.Raise) and _is_http_exception_call(node.exc):
                    count += 1
                elif isinstance(node, ast.ClassDef) and rel != "gtm_core/errors.py":
                    for base in node.bases:
                        if isinstance(base, ast.Name) and base.id == "Exception":
                            exc_classes.add((rel, node.name))
            if count > 0:
                http_counts[rel] = count
    return http_counts, exc_classes


def test_no_new_http_exception_raises() -> None:
    """ER-T12: no new `raise HTTPException(...)` outside the shrinking allowlist."""
    actual, _ = _scan()
    errors: list[str] = []
    for rel, count in sorted(actual.items()):
        cap = ALLOWED_HTTP_EXCEPTIONS.get(rel)
        if cap is None:
            errors.append(f"{rel}: {count} HTTPException raise(s) in unallowlisted module")
        elif count > cap:
            errors.append(f"{rel}: {count} HTTPException raise(s) > ceiling {cap}")
    assert not errors, "Use gtm_core.errors.GtmError instead of HTTPException:\n" + "\n".join(
        errors
    )


def test_no_new_custom_exception_hierarchies() -> None:
    """ER-T12: no new `class X(Exception)` outside gtm_core/errors.py."""
    _, actual_classes = _scan()
    unexpected = sorted(actual_classes - ALLOWED_EXCEPTION_CLASSES)
    assert not unexpected, "Subclass gtm_core.errors.GtmError instead of Exception:\n" + "\n".join(
        f"  {rel}: {name}" for rel, name in unexpected
    )


def test_bare_value_error_and_broad_except_ratchet() -> None:
    """ER-T12: bare ValueError raises and broad except handlers cannot exceed per-package caps."""
    ve, be = _scan_package_counts()
    ve_over = [
        f"{pkg}: {ve[pkg]} > {cap}" for pkg, cap in MAX_BARE_VALUE_ERROR.items() if ve[pkg] > cap
    ]
    be_over = [
        f"{pkg}: {be[pkg]} > {cap}" for pkg, cap in MAX_BROAD_EXCEPT.items() if be[pkg] > cap
    ]
    assert not ve_over, "Bare raise ValueError exceeded ceiling:\n" + "\n".join(ve_over)
    assert not be_over, "Broad except Exception/BaseException exceeded ceiling:\n" + "\n".join(
        be_over
    )


def test_ratchet_and_positive_control(tmp_path: Path) -> None:
    """Positive control: planted HTTPException, ValueError, Exception subclass, and broad except are caught."""
    pkg = tmp_path / "backend"
    pkg.mkdir()
    sample = pkg / "planted.py"
    sample.write_text(
        "class MyCustomErr(Exception):\n"
        "    pass\n\n"
        "def f() -> None:\n"
        "    try:\n"
        "        raise HTTPException(400, 'bad')\n"
        "    except Exception:\n"
        "        raise ValueError('bad')\n",
        encoding="utf-8",
    )
    http_counts, exc_classes = _scan(repo=tmp_path, roots=("backend",))
    ve_counts, be_counts = _scan_package_counts(repo=tmp_path, roots=("backend",))
    assert http_counts == {"backend/planted.py": 1}
    assert ("backend/planted.py", "MyCustomErr") in exc_classes
    assert ve_counts["backend"] == 1
    assert be_counts["backend"] == 1
