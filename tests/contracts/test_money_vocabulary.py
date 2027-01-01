"""Money vocabulary & float-cast contract (PRD-113 M-R1, M-R2, M-R3, M-R7 / T-M1..T-M3, T-M8).

Enforces one home (``gtm_core/metering/money.py``) for the credits-per-USD rate and token-cost
conversions, bans ad-hoc ``* 1000`` / ``/ 1000`` money math in Python and unreleased SQL
migrations, pins conversion equivalence via Hypothesis, and ratchets ``float(<money>)`` casts in
``backend/`` to an explicit, reasoned display-boundary allowlist.

Ships in the OSS carve: private paths (``backend/``, ``mcp_server/``, ``backend/schema/``) are
guarded by existence checks so the carved suite passes cleanly.
"""

from __future__ import annotations

import ast
import json
import re
import subprocess  # nosec B404 — fixed read-only git ls-tree call
from decimal import Decimal
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from gtm_core.metering.money import (
    CREDITS_PER_USD,
    USD_QUANT,
    credits_to_usd,
    token_cost_usd,
    usd_for_ledger,
    usd_to_credits,
)

REPO = Path(__file__).resolve().parents[2]
PY_ROOTS = ("agent", "gtm_core", "backend", "mcp_server", "cockpit")
MONEY_MOD = "gtm_core/metering/money.py"

_CREDITS_PER_USD_RE = re.compile(r"CREDITS_PER_USD")
_MONEY_OPERAND_RE = re.compile(r"credit|usd|cost|price|rate_?per|per_1k|token", re.IGNORECASE)
_FLOAT_MONEY_RE = re.compile(r"balance|credit|cost_usd|amount", re.IGNORECASE)
_DUAL_READ_V2_RE = re.compile(
    r"COALESCE\(\s*[a-zA-Z0-9_.]*_usd_v2\s*,\s*[a-zA-Z0-9_.]*_usd\s*\)",
    re.IGNORECASE,
)
_SQL_MONEY_LITERAL_RE = re.compile(
    r"(?:credit|usd|cost_usd|balance_credits|balance_usd|amount_usd|estimated_usd)[^\n;]{0,80}"
    r"[*/]\s*1000(?:\.0+)?\b"
    r"|\b1000(?:\.0+)?\s*[*/][^\n;]{0,80}"
    r"(?:credit|usd|cost_usd|balance_credits|balance_usd|amount_usd|estimated_usd)",
    re.IGNORECASE,
)

# Frozen, dated allowlist for non-money ``* 1000`` / ``/ 1000`` hits (none needed today).
NON_MONEY_1000_ALLOWLIST: dict[tuple[str, str], str] = {}

# Frozen, dated display-boundary allowlist for ``float(<money-name>)`` casts in ``backend/``
# (PRD-113 M-R7 / T-M8). Three of the original 11 casts were removed in Track M
# (entitlement.py:109, entitlement.py:111, wallet_reversal.py:248); the 8 below sit at JSON/log
# display boundaries or on a non-money rate-limiter token bucket.
FLOAT_MONEY_ALLOWLIST: dict[tuple[str, str], str] = {
    ("backend/routers/api_keys.py", "verify_api_key"): (
        "2026-12-10 display boundary: ApiKeyVerifyResponse JSON float field (balance_usd)"
    ),
    ("backend/routers/ledger.py", "get_costs"): (
        "2026-12-10 display boundary: JSON response row cost_usd (pre-quantized to 6 dp)"
    ),
    ("backend/services/account_export.py", "_payload"): (
        "2026-12-10 display boundary: GDPR JSON export total_cost_usd (pre-quantized to 6 dp)"
    ),
    ("backend/services/runs/budget.py", "wallet_facts"): (
        "2026-12-10 display boundary: WalletFacts status float (pre-quantized to 4 dp)"
    ),
    ("backend/services/runs/budget.py", "floor_sentence"): (
        "2026-12-10 display boundary: human-readable 402 floor message formatting"
    ),
    ("backend/services/runs/charge_reconcile.py", "shortfall"): (
        "2026-12-10 display boundary: alert log formatting ($%.4f) edge"
    ),
    ("backend/services/runs/queries.py", "fetch_run_detail"): (
        "2026-12-10 display boundary: run JSON response charged_credits field"
    ),
    ("backend/services/sequencer_limiter.py", "PgRateLimiter._take_shared"): (
        "2026-12-10 non-money: token-bucket rate limiter token balance (requests/sec)"
    ),
}

# Frozen per-file ceiling for V099/V100 precision dual reads ``COALESCE(*_usd_v2, *_usd)``
# (PRD-113 Track P / M-R3 ratchet, 2026-12-11; emptied 2026-12-13 by Track P release A). Every reader
# names ``*_usd_v2`` alone, so the legacy columns can be dropped once this release runs in
# production. The count may only go down, and it is at zero: a new dual read fails.
DUAL_READ_V2_CEILINGS: dict[str, int] = {}


def _names_in(node: ast.AST) -> list[str]:
    out: list[str] = []
    for child in ast.walk(node):
        if isinstance(child, ast.Name):
            out.append(child.id)
        elif isinstance(child, ast.Attribute):
            out.append(child.attr)
        elif isinstance(child, ast.Constant) and isinstance(child.value, str):
            out.append(child.value)
    return out


class _MoneyVisitor(ast.NodeVisitor):
    def __init__(self, rel: str) -> None:
        self.rel = rel
        self.stack: list[str] = []
        self.violations: list[str] = []

    def _qual(self) -> str:
        return ".".join(self.stack) or "<module>"

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self.stack.append(node.name)
        self.generic_visit(node)
        self.stack.pop()

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self.stack.append(node.name)
        self.generic_visit(node)
        self.stack.pop()

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.stack.append(node.name)
        self.generic_visit(node)
        self.stack.pop()

    def visit_Assign(self, node: ast.Assign) -> None:
        for target in node.targets:
            for name in _names_in(target):
                if _CREDITS_PER_USD_RE.search(name):
                    self.violations.append(
                        f"{self.rel}:{node.lineno} assigns {name!r} outside {MONEY_MOD}"
                    )
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        for name in _names_in(node.target):
            if _CREDITS_PER_USD_RE.search(name):
                self.violations.append(
                    f"{self.rel}:{node.lineno} assigns {name!r} outside {MONEY_MOD}"
                )
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        in_decimal_scope = self.rel.startswith(("backend/", "gtm_core/metering/"))
        if (
            in_decimal_scope
            and isinstance(node.func, ast.Name)
            and node.func.id == "Decimal"
            and len(node.args) == 1
            and isinstance(node.args[0], ast.Constant)
            and node.args[0].value in (1000, "1000", "1000.0")
        ):
            self.violations.append(
                f"{self.rel}:{node.lineno} constructs Decimal({node.args[0].value!r}) outside {MONEY_MOD}"
            )
        self.generic_visit(node)

    def visit_BinOp(self, node: ast.BinOp) -> None:
        if isinstance(node.op, (ast.Mult, ast.Div)):
            for side, other in ((node.left, node.right), (node.right, node.left)):
                if isinstance(side, ast.Constant) and side.value in (1000, 1000.0):
                    names = _names_in(other)
                    if any(_MONEY_OPERAND_RE.search(n) for n in names):
                        key = (self.rel, self._qual())
                        if key not in NON_MONEY_1000_ALLOWLIST:
                            self.violations.append(
                                f"{self.rel}:{node.lineno} ({self._qual()}) ad-hoc * or / 1000 on money operand"
                            )
                        break
        self.generic_visit(node)


class _FloatMoneyVisitor(ast.NodeVisitor):
    def __init__(self, rel: str) -> None:
        self.rel = rel
        self.stack: list[str] = []
        self.hits: list[tuple[str, str, int]] = []

    def _qual(self) -> str:
        return ".".join(self.stack) or "<module>"

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self.stack.append(node.name)
        self.generic_visit(node)
        self.stack.pop()

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self.stack.append(node.name)
        self.generic_visit(node)
        self.stack.pop()

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.stack.append(node.name)
        self.generic_visit(node)
        self.stack.pop()

    def visit_Call(self, node: ast.Call) -> None:
        if (
            isinstance(node.func, ast.Name)
            and node.func.id == "float"
            and node.args
            and any(_FLOAT_MONEY_RE.search(n) for n in _names_in(node.args[0]))
        ):
            self.hits.append((self.rel, self._qual(), node.lineno))
        self.generic_visit(node)


def scan_python_money_rules(repo: Path = REPO, roots: tuple[str, ...] = PY_ROOTS) -> list[str]:
    violations: list[str] = []
    for root in roots:
        base = repo / root
        if not base.exists():
            continue
        for path in sorted(base.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            rel = path.relative_to(repo).as_posix()
            if rel == MONEY_MOD:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
            visitor = _MoneyVisitor(rel)
            visitor.visit(tree)
            violations.extend(visitor.violations)
    return violations


def scan_backend_float_casts(
    repo: Path = REPO,
    allowlist: dict[tuple[str, str], str] = FLOAT_MONEY_ALLOWLIST,
) -> tuple[list[str], set[tuple[str, str]]]:
    backend_dir = repo / "backend"
    if not backend_dir.exists():
        return [], set()
    violations: list[str] = []
    seen_keys: set[tuple[str, str]] = set()
    for path in sorted(backend_dir.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        rel = path.relative_to(repo).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
        visitor = _FloatMoneyVisitor(rel)
        visitor.visit(tree)
        for hit_rel, qual, lineno in visitor.hits:
            key = (hit_rel, qual)
            seen_keys.add(key)
            if key not in allowlist:
                violations.append(f"{hit_rel}:{lineno} ({qual}) unallowlisted float() on money")
    return violations, seen_keys


def _docstring_node_ids(tree: ast.AST) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            if (
                node.body
                and isinstance(node.body[0], ast.Expr)
                and isinstance(node.body[0].value, ast.Constant)
                and isinstance(node.body[0].value.value, str)
            ):
                ids.add(id(node.body[0].value))
    return ids


def scan_dual_read_v2(
    repo: Path = REPO,
    roots: tuple[str, ...] = PY_ROOTS,
    ceilings: dict[str, int] = DUAL_READ_V2_CEILINGS,
) -> tuple[list[str], list[str]]:
    """Count non-docstring SQL ``COALESCE(*_usd_v2, *_usd)`` dual reads against ``ceilings``.

    Returns ``(growth_violations, shrink_reminders)`` so the count can never increase and any
    reduction must lower the ceiling in lockstep.
    """
    counts: dict[str, int] = {}
    for root in roots:
        base = repo / root
        if not base.exists():
            continue
        for path in sorted(base.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            rel = path.relative_to(repo).as_posix()
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
            docs = _docstring_node_ids(tree)
            file_count = 0
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Constant)
                    and isinstance(node.value, str)
                    and id(node) not in docs
                ):
                    file_count += len(_DUAL_READ_V2_RE.findall(node.value))
            if file_count:
                counts[rel] = file_count

    growth: list[str] = []
    for rel, actual in sorted(counts.items()):
        allowed = ceilings.get(rel, 0)
        if actual > allowed:
            growth.append(
                f"{rel}: {actual} COALESCE(*_usd_v2, *_usd) dual reads exceed ceiling {allowed}"
            )

    shrink: list[str] = []
    for rel, allowed in sorted(ceilings.items()):
        if not (repo / rel).exists():
            continue
        actual = counts.get(rel, 0)
        if actual < allowed:
            shrink.append(
                f"{rel}: actual={actual} < ceiling={allowed} — lower DUAL_READ_V2_CEILINGS[{rel!r}]"
            )
    return growth, shrink


def scan_unreleased_sql_money(schema_dir: Path, released_names: set[str]) -> list[str]:
    if not schema_dir.exists():
        return []
    violations: list[str] = []
    for path in sorted(schema_dir.glob("V*.sql")):
        if path.name in released_names:
            continue
        text = path.read_text(encoding="utf-8")
        # Strip SQL line comments so prose explaining the migration does not trigger.
        code_lines = [line.split("--", 1)[0] for line in text.splitlines()]
        code = "\n".join(code_lines)
        for match in _SQL_MONEY_LITERAL_RE.finditer(code):
            violations.append(
                f"{path.name}: ad-hoc 1000 literal in SQL: {match.group(0).strip()!r}"
            )
    return violations


def _released_schema_files() -> set[str] | None:
    if not (REPO / "backend" / "schema").exists() or not (REPO / ".git").exists():
        return None
    proc = subprocess.run(
        ["git", "ls-tree", "--name-only", "origin/main", "backend/schema/"],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return None
    return {Path(line.strip()).name for line in proc.stdout.splitlines() if line.strip()}


def test_t_m1_money_vocabulary_python_rules() -> None:
    """T-M1: single CREDITS_PER_USD home and no ad-hoc * or / 1000 money math."""
    violations = scan_python_money_rules()
    assert not violations, "Money vocabulary violations:\n  " + "\n  ".join(violations)


def test_t_m1_unreleased_sql_has_no_1000_money_literal() -> None:
    """T-M1: unreleased migrations must call credits_per_usd(), never * 1000 / / 1000."""
    released = _released_schema_files()
    if released is None:
        pytest.skip("backend/schema or origin/main ref not present in carved/shallow checkout")
    violations = scan_unreleased_sql_money(REPO / "backend" / "schema", released)
    assert not violations, "Unreleased SQL 1000-literal violations:\n  " + "\n  ".join(violations)


@pytest.mark.parametrize(
    ("case", "rel", "snippet"),
    [
        (
            "wallet_router_const",
            "backend/routers/wallet.py",
            "_CREDITS_PER_USD = Decimal('1000')\n",
        ),
        (
            "wallet_topup_const",
            "backend/services/wallet_topup.py",
            "_CREDITS_PER_USD = Decimal('1000')\n",
        ),
        (
            "wallet_reversal_const",
            "backend/services/wallet_reversal.py",
            "_CREDITS_PER_USD = Decimal(1000)\n",
        ),
        (
            "entitlement_div",
            "backend/routers/entitlement.py",
            "def f(credits_val):\n    return credits_val / 1000.0\n",
        ),
        (
            "reversal_div",
            "backend/services/wallet_reversal.py",
            "def f(reversed_credits):\n    return reversed_credits / 1000.0\n",
        ),
        (
            "signup_grant_div",
            "backend/services/signup_grant.py",
            "def f(credits):\n    return credits / 1000.0\n",
        ),
    ],
)
def test_t_m1_discrimination_python_sites(
    tmp_path: Path, case: str, rel: str, snippet: str
) -> None:
    """T-M1 discrimination: re-introducing any of the 6 removed sites fails the scanner."""
    target = tmp_path / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(snippet, encoding="utf-8")
    violations = scan_python_money_rules(repo=tmp_path, roots=("backend",))
    assert violations, f"expected violation for re-introduced {case}"


def test_t_m1_discrimination_unreleased_sql(tmp_path: Path) -> None:
    """T-M1 discrimination: an unreleased .sql file with * 1000.0 beside cost_usd fails."""
    schema_dir = tmp_path / "backend" / "schema"
    schema_dir.mkdir(parents=True)
    (schema_dir / "V999__bad_money.sql").write_text(
        "SELECT SUM(cost_usd) * 1000.0 AS credits FROM cost_records;\n", encoding="utf-8"
    )
    violations = scan_unreleased_sql_money(schema_dir, released_names=set())
    assert len(violations) == 1


@settings(max_examples=300, deadline=None)
@given(
    usd=st.decimals(
        min_value=Decimal("0"),
        max_value=Decimal("1000000"),
        places=6,
        allow_nan=False,
        allow_infinity=False,
    )
)
def test_t_m2_usd_credits_round_trip(usd: Decimal) -> None:
    """T-M2: credits_to_usd(usd_to_credits(x)) round-trips at the 6 dp USD quantum."""
    round_tripped = credits_to_usd(usd_to_credits(usd))
    assert abs(round_tripped - usd) <= USD_QUANT


@settings(max_examples=300, deadline=None)
@given(
    credits=st.decimals(
        min_value=Decimal("0"),
        max_value=Decimal("1000000000"),
        places=4,
        allow_nan=False,
        allow_infinity=False,
    )
)
def test_t_m2_old_vs_new_conversion_within_one_cent(credits: Decimal) -> None:
    """T-M2: new exact Decimal credits_to_usd agrees with legacy float / 1000.0 to the cent."""
    old_float = float(credits) / 1000.0
    new_dec = credits_to_usd(credits)
    assert abs(Decimal(str(old_float)) - new_dec) < Decimal("0.01")
    assert CREDITS_PER_USD == Decimal("1000")


def test_t_m3_token_cost_usd_matches_float_and_golden_ledger() -> None:
    """T-M3: token_cost_usd agrees with legacy float within 1e-6 across 10,000 inputs & golden JSON."""
    rates = [(0.003, 0.015), (0.0008, 0.004), (0.00027, 0.0011)]
    for idx in range(10_000):
        in_tok = (idx * 37) % 250_000
        out_tok = (idx * 19) % 50_000
        in_r, out_r = rates[idx % len(rates)]
        dec_cost = token_cost_usd(in_tok, out_tok, in_per_1k=in_r, out_per_1k=out_r)
        old_cost = in_tok / 1000.0 * in_r + out_tok / 1000.0 * out_r
        assert abs(float(dec_cost) - old_cost) <= 1e-6

    golden_cases = [
        (0, 0, 0.003, 0.015, 0.0),
        (1000, 500, 0.003, 0.015, 0.0105),
        (1234, 567, 0.0008, 0.004, 0.003255),
        (5000, 2000, 0.00027, 0.0011, 0.00355),
    ]
    for in_tok, out_tok, in_r, out_r, expected in golden_cases:
        ledger_val = usd_for_ledger(
            token_cost_usd(in_tok, out_tok, in_per_1k=in_r, out_per_1k=out_r)
        )
        assert json.dumps({"cost_usd": ledger_val}) == json.dumps({"cost_usd": expected})


def test_t_m8_backend_float_casts_on_money_ratchet(tmp_path: Path) -> None:
    """T-M8: only allowlisted display-boundary float() casts on money exist in backend/."""
    if not (REPO / "backend").exists():
        pytest.skip("backend/ not present in OSS carve")
    violations, seen = scan_backend_float_casts()
    assert not violations, "Unallowlisted float() cast on money in backend/:\n  " + "\n  ".join(
        violations
    )
    stale = sorted(set(FLOAT_MONEY_ALLOWLIST) - seen)
    assert not stale, f"Stale entries in FLOAT_MONEY_ALLOWLIST (remove them): {stale}"

    # Discrimination: a planted float(balance_credits) in backend/ fails.
    planted = tmp_path / "backend" / "planted_money.py"
    planted.parent.mkdir(parents=True)
    planted.write_text(
        "def f(balance_credits):\n    return float(balance_credits)\n", encoding="utf-8"
    )
    planted_violations, _ = scan_backend_float_casts(repo=tmp_path, allowlist={})
    assert len(planted_violations) == 1


def test_t_p_dual_read_v2_ratchet(tmp_path: Path) -> None:
    """Track P / M-R3 ratchet: V099/V100 COALESCE(*_usd_v2, *_usd) dual reads may only go down."""
    growth, shrink = scan_dual_read_v2()
    assert not growth, "V099/V100 dual-read count grew:\n  " + "\n  ".join(growth)
    assert not shrink, "Dual reads removed — tighten DUAL_READ_V2_CEILINGS:\n  " + "\n  ".join(
        shrink
    )

    # Discrimination: a planted dual read in an unlisted file fails the ratchet.
    planted = tmp_path / "gtm_core" / "planted_dual_read.py"
    planted.parent.mkdir(parents=True)
    planted.write_text(
        'SQL = "SELECT COALESCE(cost_usd_v2, cost_usd) FROM cost_records"\n',
        encoding="utf-8",
    )
    planted_growth, _ = scan_dual_read_v2(repo=tmp_path, roots=("gtm_core",), ceilings={})
    assert len(planted_growth) == 1


@pytest.mark.private_tree  # reads backend/schema/, which the cut withholds
def test_latest_unpaid_terminal_runs_reads_no_legacy_money_column() -> None:
    """The ratchet above scans Python strings only; this is the one SQL reader of the legacy columns."""
    definitions: list[tuple[int, str]] = []
    for path in (REPO / "backend" / "schema").glob("V*.sql"):
        code = "\n".join(
            line.split("--", 1)[0] for line in path.read_text(encoding="utf-8").splitlines()
        )
        found = re.search(
            r"CREATE (?:OR REPLACE )?FUNCTION unpaid_terminal_runs\b.*?\$\$(.*?)\$\$",
            code,
            re.DOTALL,
        )
        version = re.match(r"V(\d+)", path.name)
        if found and version:
            definitions.append((int(version.group(1)), found.group(1)))
    body = max(definitions)[1]
    assert "cost_usd_v2" in body
    assert not re.search(r"\bcost_usd\b", body), "unpaid_terminal_runs reads a legacy column"
