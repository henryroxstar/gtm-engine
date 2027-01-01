"""AST + behavioral gate: audit/ledger write failures are never swallowed silently (PRD-113 M-R6 / T-M7).

Every ``except`` handler wrapping ``on_deny``, ``append_history``, ``append_denial``, or
``append_cost`` must either re-raise or call ``audit_write_failed(exc, where)`` (which logs at
ERROR with traceback and calls ``capture_exception``). Pre-existing handlers that were already
loud (``log.exception`` / ``record_meter_failure`` / ``warning`` / CLI ``print``) are held on a
frozen, dated allowlist verified to still emit a loud call — no ``pass``, bare ``return``, or
``logger.debug`` is permitted anywhere.
"""

from __future__ import annotations

import ast
import asyncio
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parents[2]
ROOTS = ("agent", "gtm_core", "backend", "mcp_server", "cockpit")
AUDIT_CALLS = frozenset({"on_deny", "append_history", "append_denial", "append_cost"})
LOUD_HELPER = "audit_write_failed"

# Frozen, dated allowlist of pre-existing handlers outside M-R6 that already logged loudly
# before PRD-113. Each entry is STILL verified to call a loud reporter (never pass/return/debug).
# Do not add new entries: new handlers must re-raise or call ``audit_write_failed``.
_PREEXISTING_LOUD_CALLS = frozenset({"exception", "warning", "record_meter_failure", "print"})
_PREEXISTING_LOUD_HANDLERS: dict[tuple[str, str], str] = {
    ("agent/dnc_ledger_repair.py", "record_failure"): "2026-12-10 pre-existing log.exception",
    (
        "agent/email_dispatch.py",
        "dispatch_approved_enrollment",
    ): "2026-12-10 pre-existing log.exception",
    ("agent/enroll_adapter.py", "_audit"): "2026-12-10 pre-existing log.exception",
    (
        "agent/mcp/apollo/server/metering.py",
        "_meter",
    ): "2026-12-10 pre-existing record_meter_failure",
    ("agent/mcp/rocketreach/server.py", "_meter"): "2026-12-10 pre-existing record_meter_failure",
    ("agent/optout_batch.py", "note_deferred"): "2026-12-10 pre-existing log.warning",
    (
        "agent/publish_dispatch.py",
        "dispatch_approved_publish",
    ): "2026-12-10 pre-existing log.exception",
    ("agent/publish_dispatch.py", "_audit_failure"): "2026-12-10 pre-existing log.exception",
    (
        "agent/session/runtime.py",
        "AgentSession._close_query",
    ): "2026-12-10 pre-existing log.exception",
    ("backend/callers/audit.py", "record_refusal"): "2026-12-10 pre-existing log.warning",
    (
        "backend/routers/profile_knowledge.py",
        "_log_promoted",
    ): "2026-12-10 pre-existing log.exception",
    ("backend/services/company_delete_audit.py", "_log"): "2026-12-10 pre-existing log.exception",
    ("cockpit/gates.py", "GateHandlers._do_reply"): "2026-12-10 pre-existing log.exception",
    ("gtm_core/icp_check/cli.py", "_record_history"): "2026-12-10 pre-existing CLI print",
    ("gtm_core/material_intake.py", "_record_classified"): "2026-12-10 pre-existing CLI print",
    (
        "gtm_core/signal_events/providers.py",
        "TheirStackAccelerator._record_cost",
    ): "2026-12-10 pre-existing log.warning",
}


def _call_names(node: ast.AST) -> set[str]:
    names: set[str] = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Call):
            if isinstance(child.func, ast.Name):
                names.add(child.func.id)
            elif isinstance(child.func, ast.Attribute):
                names.add(child.func.attr)
    return names


def _direct_body_calls(stmts: list[ast.stmt]) -> set[str]:
    """Collect audit calls in a try body, descending into nested control flow."""
    names: set[str] = set()
    for stmt in stmts:
        names |= _call_names(stmt)
    return names


class _AuditHandlerScanner(ast.NodeVisitor):
    def __init__(self, rel: str, *, allow_preexisting: bool = True) -> None:
        self.rel = rel
        self.allow_preexisting = allow_preexisting
        self.stack: list[str] = []
        self.violations: list[str] = []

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

    def visit_Try(self, node: ast.Try) -> None:
        wrapped = _direct_body_calls(node.body) & AUDIT_CALLS
        if wrapped:
            qual = ".".join(self.stack) or "<module>"
            for handler in node.handlers:
                has_raise = any(isinstance(n, ast.Raise) for n in ast.walk(handler))
                calls = _call_names(handler)
                if has_raise or LOUD_HELPER in calls:
                    continue
                if (
                    self.allow_preexisting
                    and (self.rel, qual) in _PREEXISTING_LOUD_HANDLERS
                    and bool(calls & _PREEXISTING_LOUD_CALLS)
                ):
                    continue
                self.violations.append(
                    f"{self.rel}:{handler.lineno} ({qual}) wraps {sorted(wrapped)} "
                    f"without re-raising or calling {LOUD_HELPER}() (calls={sorted(calls)})"
                )
        self.generic_visit(node)


def scan_audit_handlers(
    repo: Path = REPO,
    roots: tuple[str, ...] = ROOTS,
    *,
    allow_preexisting: bool = True,
) -> list[str]:
    violations: list[str] = []
    for root in roots:
        base = repo / root
        if not base.exists():
            continue
        for path in sorted(base.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            rel = path.relative_to(repo).as_posix()
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
            scanner = _AuditHandlerScanner(rel, allow_preexisting=allow_preexisting)
            scanner.visit(tree)
            violations.extend(scanner.violations)
    return violations


def test_audit_write_handlers_are_loud() -> None:
    """M-R6 / T-M7: every handler around on_deny/append_history/append_denial/append_cost is loud."""
    violations = scan_audit_handlers()
    assert not violations, (
        "Silent or debug-only audit-write exception handler(s) found "
        "(call gtm_core.observability.audit_write_failed(exc, where) or re-raise):\n  "
        + "\n  ".join(violations)
    )


@pytest.mark.parametrize(
    ("name", "snippet"),
    [
        (
            "denial_log_debug",
            "def f():\n"
            "    try:\n"
            "        led.append_denial(row)\n"
            "    except OSError:\n"
            "        logger.debug('failed')\n",
        ),
        (
            "gate_error_pass",
            "def f():\n"
            "    try:\n"
            "        on_deny(tool, payload, 'deny')\n"
            "    except Exception:\n"
            "        pass\n",
        ),
        (
            "gate_cockpit_pass",
            "def f():\n"
            "    try:\n"
            "        on_deny(tool, payload, decision)\n"
            "    except Exception:\n"
            "        pass\n",
        ),
        (
            "ladder_pass",
            "def f():\n"
            "    try:\n"
            "        on_deny(tool, payload, decision)\n"
            "    except Exception:\n"
            "        pass\n",
        ),
        (
            "dispatch_intents_pass",
            "def f():\n"
            "    try:\n"
            "        self._led.append_history(row)\n"
            "    except Exception:\n"
            "        pass\n",
        ),
        (
            "worker_meter_return",
            "def f():\n"
            "    try:\n"
            "        led.append_cost(row)\n"
            "    except Exception:\n"
            "        return\n",
        ),
    ],
)
def test_audit_scanner_catches_silent_and_debug_handlers(
    tmp_path: Path, name: str, snippet: str
) -> None:
    """T-M7 discrimination: restoring any handler to pass, return, or DEBUG turns the lint red."""
    pkg = tmp_path / "agent"
    pkg.mkdir()
    (pkg / f"{name}.py").write_text(snippet, encoding="utf-8")
    violations = scan_audit_handlers(repo=tmp_path, roots=("agent",), allow_preexisting=False)
    assert len(violations) == 1, f"expected 1 violation for {name}, got {violations}"


def test_t_m7_denial_log_full_disk_is_loud_and_preserves_decision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """T-M7: OSError at Ledgers.append_denial keeps the deny decision, logs ERROR, and calls Sentry."""
    from claude_agent_sdk import PermissionResultDeny

    import gtm_core.observability as obs
    from agent.denial_log import make_denial_sink
    from agent.permissions.gate import make_headless_can_use_tool
    from gtm_core.ledgers import Ledgers

    captured: list[BaseException] = []
    monkeypatch.setattr(obs, "capture_exception", lambda exc: captured.append(exc) or True)

    def _full_disk(self: object, record: dict[str, object]) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(Ledgers, "append_denial", _full_disk)

    cfg = SimpleNamespace(content_root=tmp_path)
    sink = make_denial_sink(cfg, "acme-example", "pipeline")
    cb = make_headless_can_use_tool(on_deny=sink)

    async def _invoke() -> object:
        return await cb("Bash", {"command": "rm -rf /"}, {})

    with caplog.at_level(logging.ERROR):
        result = asyncio.run(_invoke())

    assert isinstance(result, PermissionResultDeny)
    assert any(
        isinstance(exc, OSError) and "No space left on device" in str(exc) for exc in captured
    ), f"expected capture_exception(OSError), got {captured}"
    assert any(rec.levelno >= logging.ERROR and rec.exc_info for rec in caplog.records), (
        f"expected ERROR log with traceback, got {[(r.levelname, r.getMessage()) for r in caplog.records]}"
    )


def test_t_m7_four_outer_sites_report_runtime_state_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """T-M7: RuntimeStateUnavailable at each of the 4 outer M-R6 sites logs ERROR + capture_exception."""
    from claude_agent_sdk import PermissionResultDeny

    import gtm_core.observability as obs
    from agent.permissions.gate import denied_after_error_message, make_cockpit_can_use_tool
    from agent.permissions.ladder import DenialLadder, deny_with_ladder
    from gtm_core.dispatch_intents import FileIntentStore
    from gtm_core.ledgers import Ledgers
    from gtm_core.runtime_state import RuntimeStateUnavailable

    def _boom_on_deny(tool: str, payload: dict[str, object], decision: str) -> None:
        raise RuntimeStateUnavailable("single-store outage")

    # 1. agent/permissions/gate.py: denied_after_error_message
    captured: list[BaseException] = []
    monkeypatch.setattr(obs, "capture_exception", lambda exc: captured.append(exc) or True)
    caplog.clear()
    with caplog.at_level(logging.ERROR):
        msg = denied_after_error_message(
            _boom_on_deny, "Bash", {"command": "curl https://x.example"}
        )
    assert "DENIED" in msg
    assert any(isinstance(exc, RuntimeStateUnavailable) for exc in captured), "site 1 missed Sentry"
    assert any(rec.levelno >= logging.ERROR and rec.exc_info for rec in caplog.records), (
        "site 1 missed log.exception"
    )

    # 2. agent/permissions/gate.py: make_cockpit_can_use_tool
    captured.clear()
    caplog.clear()

    async def _noop_notify(tool: str, payload: dict[str, object], hard: bool) -> None:
        return None

    async def _invoke_cockpit() -> object:
        return await cockpit_cb("Bash", {"command": "rm -rf /"}, {})

    cockpit_cb = make_cockpit_can_use_tool(_noop_notify, on_deny=_boom_on_deny)
    with caplog.at_level(logging.ERROR):
        res = asyncio.run(_invoke_cockpit())
    assert isinstance(res, PermissionResultDeny)
    assert any(isinstance(exc, RuntimeStateUnavailable) for exc in captured), "site 2 missed Sentry"
    assert any(rec.levelno >= logging.ERROR and rec.exc_info for rec in caplog.records), (
        "site 2 missed log.exception"
    )

    # 3. agent/permissions/ladder.py: deny_with_ladder
    captured.clear()
    caplog.clear()
    with caplog.at_level(logging.ERROR):
        ladder_msg = deny_with_ladder(
            DenialLadder(),
            _boom_on_deny,
            "Bash",
            {"command": "rm -rf /"},
            "deny",
        )
    assert ladder_msg
    assert any(isinstance(exc, RuntimeStateUnavailable) for exc in captured), "site 3 missed Sentry"
    assert any(rec.levelno >= logging.ERROR and rec.exc_info for rec in caplog.records), (
        "site 3 missed log.exception"
    )

    # 4. gtm_core/dispatch_intents.py: FileIntentStore.resolve
    captured.clear()
    caplog.clear()
    led = Ledgers(SimpleNamespace(content_root=tmp_path), "acme-example")
    store = FileIntentStore(led)
    claim = asyncio.run(store.claim("seq-1", ["alex@acme.example"], tool="enroll"))
    assert claim.ok and claim.batch_id is not None

    def _boom_history(record: dict[str, object]) -> None:
        raise RuntimeStateUnavailable("single-store outage")

    monkeypatch.setattr(led, "append_history", _boom_history)
    with caplog.at_level(logging.ERROR):
        outcome = asyncio.run(store.resolve(claim.batch_id, "not_sent", actor="cli"))
    assert outcome == {"sent": 0, "released": 1}
    assert any(isinstance(exc, RuntimeStateUnavailable) for exc in captured), "site 4 missed Sentry"
    assert any(rec.levelno >= logging.ERROR and rec.exc_info for rec in caplog.records), (
        "site 4 missed log.exception"
    )
