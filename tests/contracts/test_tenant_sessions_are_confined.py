"""HS-T33 (PRD-086 HS-R9 item 3, HS-R5 item 1): every place a pack run or an agent session starts is
confined, or is on a closed, reviewed operator-only list.

The oracle is the source tree, read by ``ast``. A call of one of the session- or run-starting names
under ``agent/``, ``backend/`` or ``mcp_server/`` must either pass a confinement derived from a
``Confinement`` (``confine=``, ``hosted_workspace=``, ``hosted_verdict=``) or sit in a file on
:data:`OPERATOR_ONLY`, with the reason it may run unconfined. A new call site fails until it is confined
or listed. The signal lane is held tighter: nothing under ``backend/`` or ``mcp_server/`` may call
``signal_dispatch.dispatch`` or ``optout_sweep.run`` without ``run_pack=``, or import ``agent.__main__``
(whose ``_run_pack`` builds an unconfined session in the caller's own process).
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
ROOTS = ("agent", "backend", "mcp_server")

#: Names whose call starts an agent session or a pack run.
SESSION_STARTERS = frozenset(
    {
        "build_agent_options",
        "AgentSession",
        "make_executor_from_pack",
        "PipelineRunner",
        "_run_pack",
    }
)
CONFINING_KWARGS = frozenset({"confine", "hosted_workspace", "hosted_verdict"})

#: Closed and reviewed (PRD-086 HS-R9 item 3). Each file may start a session or a pack run with no
#: workspace confinement, and says why.
OPERATOR_ONLY: dict[str, str] = {
    # PI-R4.1 Batch 6.10a: agent/__main__.py's CLI body became agent/main_cli/; the session
    # and pack-run starts moved into these submodules (same operator-CLI exemption).
    "agent/main_cli/cli.py": "the operator CLI; TI-R12 refuses a one-shot in a tenant workspace",
    "agent/main_cli/pack.py": "the operator CLI; TI-R12 refuses a one-shot in a tenant workspace",
    "agent/main_cli/pipeline.py": "the operator CLI; TI-R12 refuses a one-shot in a tenant workspace",
    "agent/main_cli/runner.py": "the operator CLI; TI-R12 refuses a one-shot in a tenant workspace",
    "agent/spec_regen.py": "the operator's spec regeneration (a Confinement with no workspace id)",
    "agent/mcp/judge/server.py": "the operator's email judge server; it scores drafts and starts no pack",
    "agent/source_capture.py": "the operator's source-capture CLI over an internal graph",
    "backend/session/session.py": (
        "warm sessions: confined to their workspace, but built with no HostedVerdict, because a "
        "hosted workspace refuses prompt runs at admission and at the claim (BL-R15)"
    ),
    "agent/session/runtime.py": (
        "the cockpit's session manager (Telegram) on the operator's single-tenant config; "
        "AgentSession.connect itself passes hosted_workspace= through"
    ),
    "agent/session/store.py": (
        "the cockpit's per-chat session registry; _new_session builds AgentSession on the "
        "operator's single-tenant config"
    ),
    "agent/signal_dispatch.py": (
        "_run_pack_for and the timer CLI: the VPS lane, used only when no run_pack is given; "
        "the backend always passes one (checked below)"
    ),
    "agent/optout_sweep.py": "the VPS timer CLI (main); _dispatch_signals passes run_pack= through",
}


def _py_files(root: str):
    yield from sorted((REPO / root).rglob("*.py"))


def _callee(node: ast.Call) -> str | None:
    """The called name, seeing through ``asyncio.to_thread(fn, ...)``."""
    func = node.func
    name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
    if name == "to_thread" and node.args and isinstance(node.args[0], ast.Name):
        return node.args[0].id
    return name


def _functions(tree: ast.AST):
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            yield node


def _calls(scope: ast.AST):
    for node in ast.walk(scope):
        if isinstance(node, ast.Call) and (name := _callee(node)):
            yield name, node


def _kwargs(call: ast.Call) -> set[str]:
    return {k.arg for k in call.keywords if k.arg}


def _unconfined_sites() -> list[str]:
    """``path:line name`` for every session or run start that is neither confined nor listed."""
    bad: set[str] = set()
    for root in ROOTS:
        for path in _py_files(root):
            rel = path.relative_to(REPO).as_posix()
            if rel in OPERATOR_ONLY:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for fn in _functions(tree):
                calls = list(_calls(fn))
                confined_here = any(
                    n == "make_executor_from_pack" and "confine" in _kwargs(c) for n, c in calls
                )
                for name, call in calls:
                    if name not in SESSION_STARTERS:
                        continue
                    if name == "PipelineRunner" and confined_here:
                        continue  # the executor handed to this runner carries the confinement
                    if not (_kwargs(call) & CONFINING_KWARGS):
                        bad.add(f"{rel}:{call.lineno} {name}")
    return sorted(bad)


def test_every_session_or_pack_run_start_is_confined_or_operator_only():
    assert _unconfined_sites() == [], (
        "a session or pack run starts with no workspace confinement; confine it (confine=, "
        "hosted_workspace=, hosted_verdict=) or add the file to OPERATOR_ONLY with its reason"
    )


@pytest.mark.private_tree  # OPERATOR_ONLY names backend/ files, which the cut withholds
def test_the_operator_only_list_names_real_files_each_with_a_reason():
    for rel, why in OPERATOR_ONLY.items():
        assert (REPO / rel).is_file(), rel
        assert len(why.split()) >= 4, rel


def _lane_names(tree: ast.AST) -> set[str]:
    """The local names this module binds to ``signal_dispatch.dispatch`` or ``optout_sweep.run``."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module in (
            "agent.signal_dispatch",
            "agent.optout_sweep",
        ):
            names |= {a.asname or a.name for a in node.names if a.name in ("dispatch", "run")}
    return names


def _imports_agent_main(tree: ast.AST) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "agent.__main__":
            return True
        if isinstance(node, ast.Import) and any(a.name == "agent.__main__" for a in node.names):
            return True
    return False


def _sweep_parameters(tree: ast.AST) -> set[str]:
    """``sweep``: the opt-out poll takes ``optout_sweep.run`` as a parameter of that name."""
    return {
        a.arg
        for fn in _functions(tree)
        for a in fn.args.args + fn.args.kwonlyargs
        if a.arg == "sweep"
    }


def _backend_signal_lane_calls() -> list[str]:
    bad: list[str] = []
    for root in ("backend", "mcp_server"):
        for path in _py_files(root):
            rel = path.relative_to(REPO).as_posix()
            tree = ast.parse(path.read_text(encoding="utf-8"))
            if _imports_agent_main(tree):
                bad.append(f"{rel} imports agent.__main__")
            lane = _lane_names(tree) | _sweep_parameters(tree)
            for name, call in _calls(tree):
                if name in lane and "run_pack" not in _kwargs(call):
                    bad.append(f"{rel}:{call.lineno} {name} without run_pack=")
    return bad


def test_backend_never_runs_the_signal_lane_in_its_own_process():
    assert _backend_signal_lane_calls() == []


def test_the_census_can_fail():
    """Each rule reports a call it must refuse, parsed from text, so a green above is a result."""
    tree = ast.parse("def f(cfg):\n    return build_agent_options(cfg, 'acme', can_use_tool=cb)\n")
    found = [c for fn in _functions(tree) for n, c in _calls(fn) if n in SESSION_STARTERS]
    assert found and not (_kwargs(found[0]) & CONFINING_KWARGS)
    lane = ast.parse("from agent.optout_sweep import run as sweep\nsweep('acme', cfg=c)\n")
    assert _lane_names(lane) == {"sweep"}
    assert all("run_pack" not in _kwargs(c) for n, c in _calls(lane) if n == "sweep")
    assert _imports_agent_main(ast.parse("from agent.__main__ import _run_pack\n"))
