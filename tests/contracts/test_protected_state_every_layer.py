"""OP-T6b, OP-T6d, OP-T6f, OP-T6g (PRD-089 OP-R6 Cut 1a): callback/hook parity contract tests."""

from __future__ import annotations

import ast
import asyncio
import inspect
from pathlib import Path
from unittest.mock import patch

import pytest

pytest.importorskip("claude_agent_sdk")

from agent import permissions  # noqa: E402
from agent.config import Config  # noqa: E402
from agent.path_confinement import Confinement  # noqa: E402
from agent.pipeline_executor import _permission_kw  # noqa: E402
from agent.protected_state import protected_write_refusal  # noqa: E402
from agent.session import build_agent_options  # noqa: E402
from gtm_core.capture_manifest import CaptureGate, CaptureManifest  # noqa: E402
from tests.agent.protected_state_cases import build_shared_cases  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
SEARCH_ROOTS = ("agent", "backend", "cockpit", "gtm_core", "scripts")
APPROVED_FACTORIES = frozenset({"make_headless_can_use_tool", "make_cockpit_can_use_tool"})


def _op_verdict_hook(opts):
    for m in opts.hooks.get("PreToolUse", []):
        for fn in m.hooks:
            if getattr(fn, "__module__", "") == "agent.operator_verdict":
                return fn
    return None


def _run_hook(hook, tool_name: str, tool_input: dict) -> str:
    out = asyncio.run(hook({"tool_name": tool_name, "tool_input": tool_input}, "t1", None))
    spec = out.get("hookSpecificOutput") or {}
    return "deny" if spec.get("permissionDecision") == "deny" else "{}"


def _run_cb(cb, tool_name: str, tool_input: dict) -> str:
    res = asyncio.run(cb(tool_name, tool_input, None))
    return "deny" if getattr(res, "behavior", None) == "deny" else "allow"


# ── AST & factory parity helpers (used by both OP-T6f and OP-T6g) ───────────


def verify_factory_classify_inputs(source: str, factory_names: set[str]) -> list[str]:
    """Verify every factory calling ``classify_tool`` exposes matching ``classify_kw`` keys in AST."""
    tree = ast.parse(source)
    errors: list[str] = []
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef) or node.name not in factory_names:
            continue
        classify_kw_sets: list[set[str]] = []
        exposed_keys: set[str] | None = None
        for sub in ast.walk(node):
            if (
                isinstance(sub, ast.Call)
                and isinstance(sub.func, ast.Name)
                and sub.func.id == "classify_tool"
            ):
                classify_kw_sets.append({kw.arg for kw in sub.keywords if kw.arg is not None})
            if (
                isinstance(sub, ast.Assign)
                and len(sub.targets) == 1
                and isinstance(sub.targets[0], ast.Attribute)
                and sub.targets[0].attr == "classify_kw"
                and isinstance(sub.value, ast.Dict)
            ):
                exposed_keys = {
                    k.value
                    for k in sub.value.keys
                    if isinstance(k, ast.Constant) and isinstance(k.value, str)
                }
        if not classify_kw_sets:
            errors.append(f"{node.name}: never calls classify_tool")
            continue
        if exposed_keys is None:
            errors.append(f"{node.name}: does not set .classify_kw = {{...}}")
            continue
        for call_keys in classify_kw_sets:
            if call_keys != exposed_keys:
                errors.append(
                    f"{node.name}: classify_tool keys {sorted(call_keys)} != classify_kw {sorted(exposed_keys)}"
                )
    return errors


def _root_call_name(expr: ast.AST) -> str | None:
    if isinstance(expr, ast.Name):
        return expr.id
    if isinstance(expr, ast.Attribute):
        return expr.attr
    return None


def _iter_scope_nodes(node: ast.AST):
    """Yield AST nodes within ``node``'s scope without descending into nested defs/classes."""
    for child in ast.iter_child_nodes(node):
        yield child
        if not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            yield from _iter_scope_nodes(child)


def _assignment_safe(val: ast.AST, file_path: Path) -> bool:
    if isinstance(val, ast.Constant) and val.value is None:
        return True
    if isinstance(val, ast.Call):
        name = _root_call_name(val.func)
        if name in APPROVED_FACTORIES or name == "_permission_kw":
            return True
        return (
            file_path.as_posix().endswith("agent/session/store.py")
            and isinstance(val.func, ast.Attribute)
            and val.func.attr == "_can_use_tool_factory"
        )
    if isinstance(val, ast.IfExp):
        return _assignment_safe(val.body, file_path) and _assignment_safe(val.orelse, file_path)
    return False


def _expr_is_approved_callback(
    expr: ast.AST,
    file_path: Path,
    prior_assigns: list[ast.AST],
    safe_vars: set[str],
    param_names: set[str],
) -> bool:
    if isinstance(expr, ast.Constant) and expr.value is None:
        return True
    if isinstance(expr, ast.Call):
        return _assignment_safe(expr, file_path)
    if isinstance(expr, ast.IfExp):
        return _expr_is_approved_callback(
            expr.body, file_path, prior_assigns, safe_vars, param_names
        ) and _expr_is_approved_callback(
            expr.orelse, file_path, prior_assigns, safe_vars, param_names
        )
    if isinstance(expr, ast.Name):
        if expr.id in safe_vars:
            return True
        if (
            file_path.as_posix().endswith(("agent/spec_regen.py", "agent/session/options.py"))
            and expr.id in param_names
            and not prior_assigns
        ):
            return True
        return bool(prior_assigns) and all(
            _assignment_safe(val, file_path) for val in prior_assigns
        )
    if isinstance(expr, ast.Attribute) and file_path.as_posix().endswith(
        "agent/session/runtime.py"
    ):
        return expr.attr == "_can_use_tool"
    return False


def _collect_scope_bindings(
    scope: ast.AST,
) -> tuple[dict[str, list[tuple[int, ast.AST]]], list[tuple[int, str]]]:
    """Collect variable assignments and ``<var>.base_policy = True`` markers in one scope."""
    assigns_by_var: dict[str, list[tuple[int, ast.AST]]] = {}
    markers: list[tuple[int, str]] = []
    for sub in _iter_scope_nodes(scope):
        if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
            assigns_by_var.setdefault(sub.name, []).append((sub.lineno, sub))
        elif isinstance(sub, ast.Assign):
            for tgt in sub.targets:
                if isinstance(tgt, ast.Name):
                    assigns_by_var.setdefault(tgt.id, []).append((sub.lineno, sub.value))
                elif (
                    isinstance(tgt, ast.Attribute)
                    and tgt.attr == "base_policy"
                    and isinstance(tgt.value, ast.Name)
                    and isinstance(sub.value, ast.Constant)
                    and sub.value.value is True
                ):
                    markers.append((sub.lineno, tgt.value.id))
        elif (
            isinstance(sub, ast.AnnAssign)
            and sub.value is not None
            and isinstance(sub.target, ast.Name)
        ):
            assigns_by_var.setdefault(sub.target.id, []).append((sub.lineno, sub.value))
    return assigns_by_var, markers


def _unwrap_target_call(call: ast.Call) -> tuple[str | None, list[ast.expr], list[ast.keyword]]:
    target = _root_call_name(call.func)
    if target == "to_thread" and call.args:
        inner = _root_call_name(call.args[0])
        if inner in ("build_agent_options", "AgentSession", "SessionStore"):
            return inner, list(call.args[1:]), call.keywords
    return target, call.args, call.keywords


def _validate_starred_kw(
    kw_val: ast.AST,
    call_lineno: int,
    file_path: Path,
    assigns_by_var: dict[str, list[tuple[int, ast.AST]]],
    markers: list[tuple[int, str]],
    param_names: set[str],
) -> list[str]:
    candidates = (
        [kw_val]
        if not isinstance(kw_val, ast.Name)
        else [v for ln, v in assigns_by_var.get(kw_val.id, []) if ln < call_lineno]
    )
    if not candidates:
        return [f"unverified **{ast.dump(kw_val)}"]
    errs: list[str] = []
    for cand in candidates:
        if isinstance(cand, ast.Call) and _root_call_name(cand.func) == "_permission_kw":
            continue
        if isinstance(cand, ast.Dict):
            for k_node, v_node in zip(cand.keys, cand.values, strict=False):
                if isinstance(k_node, ast.Constant) and k_node.value == "can_use_tool":
                    prior = (
                        [v for ln, v in assigns_by_var.get(v_node.id, []) if ln < call_lineno]
                        if isinstance(v_node, ast.Name)
                        else []
                    )
                    safe_vars = {name for ln, name in markers if ln < call_lineno}
                    if not _expr_is_approved_callback(
                        v_node, file_path, prior, safe_vars, param_names
                    ):
                        errs.append("unapproved can_use_tool inside **kwargs dict")
            continue
        errs.append(f"unverified **kwargs value {type(cand).__name__}")
    return errs


def verify_call_site_callbacks(files_and_sources: list[tuple[Path, str]]) -> list[str]:
    """AST check across module + function scopes for ``build_agent_options``/``AgentSession``/``SessionStore``."""
    violations: list[str] = []
    for path, source in files_and_sources:
        tree = ast.parse(source)
        method_bodies: dict[str, ast.AST] = {
            node.name: node
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        scopes = [
            node
            for node in ast.walk(tree)
            if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef))
        ]
        for scope in scopes:
            param_names = (
                {a.arg for a in scope.args.posonlyargs + scope.args.args + scope.args.kwonlyargs}
                if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef))
                else set()
            )
            assigns_by_var, markers = _collect_scope_bindings(scope)
            for call in _iter_scope_nodes(scope):
                if not isinstance(call, ast.Call):
                    continue
                target, pos_args, call_kws = _unwrap_target_call(call)
                if target == "SessionStore":
                    fac_kw = next((k for k in call_kws if k.arg == "can_use_tool_factory"), None)
                    fac_expr = (
                        fac_kw.value
                        if fac_kw is not None
                        else (pos_args[1] if len(pos_args) >= 2 else None)
                    )
                    if fac_expr is not None and not (
                        isinstance(fac_expr, ast.Constant) and fac_expr.value is None
                    ):
                        fn_name = _root_call_name(fac_expr)
                        fn_def = method_bodies.get(fn_name or "")
                        if fn_name in APPROVED_FACTORIES:
                            continue
                        if fn_def is not None and any(
                            isinstance(s, ast.Call)
                            and _root_call_name(s.func) in APPROVED_FACTORIES
                            for s in ast.walk(fn_def)
                        ):
                            continue
                        violations.append(
                            f"{path}:{call.lineno}: SessionStore(can_use_tool_factory=...) must return an approved factory"
                        )
                    continue
                if target not in ("build_agent_options", "AgentSession"):
                    continue
                safe_vars = {name for ln, name in markers if ln < call.lineno}
                for kw in call_kws:
                    if kw.arg is None:
                        for reason in _validate_starred_kw(
                            kw.value, call.lineno, path, assigns_by_var, markers, param_names
                        ):
                            violations.append(f"{path}:{call.lineno}: {target}({reason})")
                cb_kw = next((k for k in call_kws if k.arg == "can_use_tool"), None)
                cb_expr = (
                    cb_kw.value
                    if cb_kw is not None
                    else (pos_args[2] if target == "AgentSession" and len(pos_args) >= 3 else None)
                )
                if cb_expr is None:
                    continue
                prior = (
                    [v for ln, v in assigns_by_var.get(cb_expr.id, []) if ln < call.lineno]
                    if isinstance(cb_expr, ast.Name)
                    else []
                )
                if not _expr_is_approved_callback(cb_expr, path, prior, safe_vars, param_names):
                    violations.append(
                        f"{path}:{call.lineno}: {target}(can_use_tool=...) must pass a permissions "
                        "factory callback or base_policy=True callback"
                    )
    return violations


def verify_factory_runtime_forwarding(
    factory_fn, kwargs: dict[str, object], *, expected_forwarded: dict[str, object] | None = None
) -> list[str]:
    """Verify at runtime that ``cb(**kwargs).classify_kw`` matches what reaches ``classify_tool``."""
    errors: list[str] = []
    cb = factory_fn(**kwargs)
    exposed = getattr(cb, "classify_kw", None)
    if not isinstance(exposed, dict):
        return [f"{factory_fn.__name__}: returned callback missing dict classify_kw"]
    seen_calls: list[dict[str, object]] = []
    # The factories live in agent.permissions.gate and call classify_tool through that
    # module's own binding; a caller may also read the package-root re-export live. Spy on
    # both usage sites — each call path hits exactly one.
    from agent.permissions import gate as _gate

    orig_classify = _gate.classify_tool

    def _spy(tool_name, tool_input, **call_kw):
        seen_calls.append(dict(call_kw))
        return orig_classify(tool_name, tool_input)

    with (
        patch.object(_gate, "classify_tool", _spy),
        patch.object(permissions, "classify_tool", _spy),
    ):
        asyncio.run(cb("Bash", {"command": "git status"}, None))
    if not seen_calls:
        return [f"{factory_fn.__name__}: callback never invoked permissions.classify_tool"]
    actual = seen_calls[0]
    exp = exposed if expected_forwarded is None else expected_forwarded
    for k in sorted(set(exp) | set(actual)):
        if k not in actual:
            errors.append(
                f"{factory_fn.__name__}: classify_kw[{k!r}] not forwarded to classify_tool"
            )
        elif k not in exposed:
            errors.append(f"{factory_fn.__name__}: forwarded {k!r} missing from classify_kw")
        elif actual[k] is not exposed[k]:
            errors.append(f"{factory_fn.__name__}: forwarded value for {k!r} != classify_kw[{k!r}]")
    if expected_forwarded is not None:
        for k, v in expected_forwarded.items():
            if exposed.get(k) is not v:
                errors.append(f"{factory_fn.__name__}: classify_kw[{k!r}] hid caller input value")
    return errors


# ── OP-T6b ───────────────────────────────────────────────────────────────────


@pytest.mark.private_tree
def test_each_judge_gives_the_written_verdict(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import importlib.util
    import io
    import json

    guard_spec = importlib.util.spec_from_file_location(
        "protected_state_guard", REPO / ".claude" / "hooks" / "protected_state_guard.py"
    )
    assert guard_spec is not None and guard_spec.loader is not None
    guard_mod = importlib.util.module_from_spec(guard_spec)
    guard_spec.loader.exec_module(guard_mod)

    monkeypatch.setenv("GTM_CONTENT_ROOT", str(tmp_path / "content"))
    (tmp_path / "content" / "tidewater").mkdir(parents=True, exist_ok=True)
    (tmp_path / "profiles" / "tidewater").mkdir(parents=True, exist_ok=True)
    cfg = Config(
        repo_root=REPO,
        plugin_path=REPO / "plugin",
        content_root=tmp_path / "content",
        profiles_root=tmp_path / "profiles",
        default_profile="tidewater",
        per_run_cap_usd=1.0,
    )

    cases = build_shared_cases()
    write_and_settle_labels: set[str] = set()
    cmd_hook_denied: set[str] = set()
    cb_denied: set[str] = set()

    for case in cases:
        # Fresh callbacks per case to stay under loop-guard strike caps
        async def _noop(*_a, **_kw):
            return None

        h_opts = build_agent_options(cfg, "tidewater")
        h_hook = _op_verdict_hook(h_opts)
        assert h_hook is not None

        c_cb = permissions.make_cockpit_can_use_tool(notify=_noop)
        c_opts = build_agent_options(cfg, "tidewater", can_use_tool=c_cb)
        c_hook = _op_verdict_hook(c_opts)
        assert c_hook is not None

        assert _run_cb(h_opts.can_use_tool, case.tool_name, case.tool_input) == case.headless_cb, (
            case.label
        )
        assert _run_cb(c_cb, case.tool_name, case.tool_input) == case.cockpit_cb, case.label
        assert _run_hook(h_hook, case.tool_name, case.tool_input) == case.headless_hook, case.label
        assert _run_hook(c_hook, case.tool_name, case.tool_input) == case.cockpit_hook, case.label
        assert (
            protected_write_refusal(case.tool_name, case.tool_input) is case.command_hook_write
        ), case.label

        monkeypatch.setattr(
            "sys.stdin",
            io.StringIO(json.dumps({"tool_name": case.tool_name, "tool_input": case.tool_input})),
        )
        assert (guard_mod.main() == 2) is case.command_hook_write, case.label

        if case.command_hook_write:
            cmd_hook_denied.add(case.label)
        if case.headless_cb == "deny":
            cb_denied.add(case.label)
        if case.kind is not None:
            write_and_settle_labels.add(case.label)

    # Strict subset relation: write-and-settle <= command hook <= callback denials
    assert write_and_settle_labels <= cmd_hook_denied <= cb_denied


# ── OP-T6d ───────────────────────────────────────────────────────────────────


@pytest.mark.private_tree
def test_a_build_carries_the_hook_exactly_when_it_is_not_a_tenant_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from agent.hosted_verdict import HostedVerdict

    try:
        from tests.agent.test_tenant_transcripts import _tenant_cfg
    except ImportError:
        pytest.skip("tests.agent.test_tenant_transcripts is withheld from the OSS carve")

    (tmp_path / "content" / "tidewater").mkdir(parents=True, exist_ok=True)
    (tmp_path / "profiles" / "tidewater").mkdir(parents=True, exist_ok=True)
    op_cfg = Config(
        repo_root=REPO,
        plugin_path=REPO / "plugin",
        content_root=tmp_path / "content",
        profiles_root=tmp_path / "profiles",
        default_profile="tidewater",
        per_run_cap_usd=1.0,
    )
    outside = tmp_path / "outside"
    outside.mkdir()
    # Both setting_sources=["project"] (in repo_root) and setting_sources=[] (outside) carry hook
    in_opts = build_agent_options(op_cfg, "tidewater", cwd=REPO)
    out_opts = build_agent_options(op_cfg, "tidewater", cwd=outside)
    assert in_opts.setting_sources == ["project"]
    assert out_opts.setting_sources == []
    assert _op_verdict_hook(in_opts) is not None
    assert _op_verdict_hook(out_opts) is not None

    # Tenant configs never carry operator_verdict (both shapes)
    t_cfg = _tenant_cfg(tmp_path / "tenant", monkeypatch)
    tree = Path(t_cfg.content_root).parent
    c = Confinement(
        read_roots=(tree,), write_roots=(tree / "content",), cwd=tree, workspace_id=tree.name
    )
    hv = HostedVerdict(t_cfg, "acme", confine=c)
    assert (
        _op_verdict_hook(
            build_agent_options(t_cfg, "acme", hosted_verdict=hv, hosted_workspace=True, cwd=tree)
        )
        is None
    )
    assert (
        _op_verdict_hook(
            build_agent_options(
                t_cfg,
                "acme",
                can_use_tool=permissions.make_headless_can_use_tool(confine=c),
                hosted_workspace=True,
                cwd=tree,
            )
        )
        is None
    )


# ── OP-T6f ───────────────────────────────────────────────────────────────────


def test_the_hook_judges_with_the_callbacks_own_inputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    # (1) By value: sentinel objects passed to both factories
    s_skills = object()
    s_gate = object()
    s_confine = object()
    s_pack = object()
    s_product = object()
    s_profile = object()
    h_cb = permissions.make_headless_can_use_tool(
        allowed_skills=s_skills,  # type: ignore[arg-type]
        capture_gate=s_gate,
        confine=s_confine,
        pack=s_pack,  # type: ignore[arg-type]
        product=s_product,  # type: ignore[arg-type]
        profile=s_profile,  # type: ignore[arg-type]
    )
    assert h_cb.asks_on_escalate is False
    assert h_cb.classify_kw == {
        "allowed_skills": s_skills,
        "capture_gate": s_gate,
        "confine": s_confine,
        "pack": s_pack,
        "product": s_product,
        "profile": s_profile,
    }
    for key, sentinel in (
        ("allowed_skills", s_skills),
        ("capture_gate", s_gate),
        ("confine", s_confine),
        ("pack", s_pack),
        ("product", s_product),
        ("profile", s_profile),
    ):
        assert h_cb.classify_kw[key] is sentinel

    async def _noop(*_a, **_kw):
        return None

    c_cb = permissions.make_cockpit_can_use_tool(notify=_noop)
    assert c_cb.asks_on_escalate is True
    assert c_cb.classify_kw == {}

    perm_src = (REPO / "agent" / "permissions" / "gate.py").read_text(encoding="utf-8")
    assert verify_factory_classify_inputs(perm_src, set(APPROVED_FACTORIES)) == []
    sentinel_kw = {
        "allowed_skills": s_skills,
        "capture_gate": s_gate,
        "confine": s_confine,
        "pack": s_pack,
        "product": s_product,
        "profile": s_profile,
    }
    assert (
        verify_factory_runtime_forwarding(
            permissions.make_headless_can_use_tool,
            sentinel_kw,
            expected_forwarded=sentinel_kw,
        )
        == []
    )
    assert (
        verify_factory_runtime_forwarding(
            permissions.make_cockpit_can_use_tool,
            {"notify": _noop},
            expected_forwarded={},
        )
        == []
    )

    # (2) Every call site across the repo
    files = [
        (p.relative_to(REPO), p.read_text(encoding="utf-8"))
        for root in SEARCH_ROOTS
        for p in sorted((REPO / root).rglob("*.py"))
    ]
    assert verify_call_site_callbacks(files) == []

    # Verify the pipeline_executor._permission_kw factory uses approved make_headless_can_use_tool
    assert inspect.getsource(_permission_kw).count("make_headless_can_use_tool") == 1

    # (3) Labelled wiring guard: pipeline postures & default callback hook/callback agreement
    monkeypatch.setenv("GTM_CONTENT_ROOT", str(tmp_path / "content"))
    (tmp_path / "content" / "tidewater").mkdir(parents=True, exist_ok=True)
    (tmp_path / "profiles" / "tidewater").mkdir(parents=True, exist_ok=True)
    cfg = Config(
        repo_root=REPO,
        plugin_path=REPO / "plugin",
        content_root=tmp_path / "content",
        profiles_root=tmp_path / "profiles",
        default_profile="tidewater",
        per_run_cap_usd=1.0,
    )
    manifest = CaptureManifest(
        run_id="r-wire",
        profile="tidewater",
        urls=["https://example.com/a"],
        max_age_ms=86_400_000,
        cap=2,
    )
    postures = [
        ("default", {}),
        (
            "pipeline-plain",
            _permission_kw(cfg, "tidewater", None, None, "prospecting", None, None, None),
        ),
        (
            "pipeline-stage-only",
            _permission_kw(cfg, "tidewater", None, None, "product-intake", "widget", None, None),
        ),
        (
            "pipeline-capture",
            _permission_kw(cfg, "tidewater", CaptureGate(manifest), None, None, None, None, None),
        ),
    ]
    discriminating_cases = [
        (
            "Write outside intake",
            "Write",
            {"file_path": "content/tidewater/notes.md", "content": "x"},
        ),
        ("Bash git status", "Bash", {"command": "git status"}),
        (
            "Stage promote",
            "Bash",
            {
                "command": "uv run python -m gtm_core.knowledge_staging promote --profile tidewater --product widget --topic positioning"
            },
        ),
    ]
    sample_cases = [c for c in build_shared_cases() if c.tool_name in ("Bash", "Write")][:12]
    for posture_name, kw in postures:
        for case in sample_cases:
            opts = build_agent_options(cfg, "tidewater", **kw)
            hook = _op_verdict_hook(opts)
            assert hook is not None, posture_name
            h_res = _run_hook(hook, case.tool_name, case.tool_input)
            c_res = _run_cb(opts.can_use_tool, case.tool_name, case.tool_input)
            assert (h_res == "deny") == (c_res == "deny"), (posture_name, case.label)
        for label, tn, ti in discriminating_cases:
            opts = build_agent_options(cfg, "tidewater", **kw)
            hook = _op_verdict_hook(opts)
            assert hook is not None
            h_res = _run_hook(hook, tn, ti)
            c_res = _run_cb(opts.can_use_tool, tn, ti)
            assert (h_res == "deny") == (c_res == "deny"), (posture_name, label)
            if posture_name in ("pipeline-stage-only", "pipeline-capture"):
                assert h_res == "deny" and c_res == "deny", (posture_name, label)
            elif label != "Stage promote":
                assert h_res == "{}" and c_res == "allow", (posture_name, label)


# ── OP-T6g ───────────────────────────────────────────────────────────────────


def test_a_factory_that_hides_an_input_turns_the_contract_red():
    # Fixture 1: factory calls classify_tool(..., pack=pack) but drops "pack" from classify_kw
    bad_factory_src = """
def make_headless_can_use_tool(pack=None):
    def _cb(n, i, c):
        return classify_tool(n, i, pack=pack)
    _cb.classify_kw = {}
    return _cb
"""
    errs1 = verify_factory_classify_inputs(bad_factory_src, {"make_headless_can_use_tool"})
    assert errs1 and "pack" in errs1[0]

    # Fixture 2: factory exposes classify_kw["pack"] with a different sentinel value (caught at runtime)
    s_real = object()
    s_wrong = object()

    def _bad_value_factory(pack=None):
        async def _cb(n, i, c):
            return permissions.classify_tool(n, i, pack=pack)

        _cb.classify_kw = {"pack": s_wrong}
        return _cb

    errs2 = verify_factory_runtime_forwarding(
        _bad_value_factory, {"pack": s_real}, expected_forwarded={"pack": s_real}
    )
    assert errs2 and "pack" in errs2[0]

    # Fixture 3: call sites using plain callback, module top-level, positional 3rd arg, **kwargs, and reassignment
    bad_site_src = """
async def my_custom_cb(n, i, c):
    return None

build_agent_options(None, "tidewater", can_use_tool=my_custom_cb)

def run_bad(cfg):
    return build_agent_options(cfg, "tidewater", can_use_tool=my_custom_cb)

def run_pos(cfg):
    return AgentSession(cfg, "tidewater", my_custom_cb)

def run_kw(cfg):
    kw = {"can_use_tool": my_custom_cb}
    return build_agent_options(cfg, "tidewater", **kw)

def run_reassign(cfg):
    cb = make_headless_can_use_tool()
    cb = my_custom_cb
    return build_agent_options(cfg, "tidewater", can_use_tool=cb)
"""
    site_errs = verify_call_site_callbacks([(Path("fake/caller.py"), bad_site_src)])
    assert len(site_errs) == 5, site_errs


# ── OP-T6c ───────────────────────────────────────────────────────────────────


def _check_allow_rules_covered(settings_data: dict) -> list[str]:
    import re as _re

    write_tools = set(permissions._FILE_WRITE_TOOLS)
    pre_blocks = settings_data.get("hooks", {}).get("PreToolUse", [])
    guarded_matchers = [
        b.get("matcher", "")
        for b in pre_blocks
        if any("protected_state_guard.py" in str(h.get("command", "")) for h in b.get("hooks", []))
    ]
    errors: list[str] = []
    for entry in settings_data.get("permissions", {}).get("allow", []):
        tool = entry.split("(", 1)[0]
        if tool in ("Write", "Edit", "MultiEdit", "NotebookEdit", "Bash", "Monitor"):
            if not any(_re.fullmatch(m, tool) for m in guarded_matchers if m):
                errors.append(f"allow rule {entry!r} not covered by protected_state_guard.py")
    for wt in sorted(write_tools):
        if not any(_re.fullmatch(m, wt) for m in guarded_matchers if m):
            errors.append(f"write tool {wt!r} not covered by protected_state_guard.py matcher")
    return errors


@pytest.mark.private_tree
def test_every_write_capable_allow_rule_is_covered_by_the_guard():
    import json

    settings_data = json.loads((REPO / ".claude" / "settings.json").read_text(encoding="utf-8"))
    errs = _check_allow_rules_covered(settings_data)
    assert not errs, errs

    # Positive control: an extra Bash allow rule with no guard block fails
    bad_settings = {"permissions": {"allow": ["Bash(cp:*)"]}, "hooks": {"PreToolUse": []}}
    bad_errs = _check_allow_rules_covered(bad_settings)
    assert bad_errs and "Bash(cp:*)" in bad_errs[0]


# ── OP-T6h ───────────────────────────────────────────────────────────────────


def _handles_import_error(try_node: ast.Try) -> bool:
    for h in try_node.handlers:
        if h.type is None:
            return True
        if isinstance(h.type, ast.Name) and h.type.id in ("ImportError", "ModuleNotFoundError"):
            return True
        if isinstance(h.type, ast.Tuple) and any(
            isinstance(e, ast.Name) and e.id in ("ImportError", "ModuleNotFoundError")
            for e in h.type.elts
        ):
            return True
    return False


def _imported_first_party_names(hook_src: str) -> list[tuple[str, str, bool]]:
    """Return ``(module, name, in_try_import_error)`` for imports from ``agent`` / ``gtm_core``."""
    tree = ast.parse(hook_src)
    found: list[tuple[str, str, bool]] = []

    def _walk(node: ast.AST, guarded: bool) -> None:
        if isinstance(node, ast.Try):
            in_guard = guarded or _handles_import_error(node)
            for child in node.body:
                _walk(child, in_guard)
            for h in node.handlers:
                for child in h.body:
                    _walk(child, guarded)
            for child in node.orelse + node.finalbody:
                _walk(child, guarded)
            return
        if isinstance(node, ast.ImportFrom) and node.module:
            top = node.module.split(".", 1)[0]
            if top in ("agent", "gtm_core"):
                for alias in node.names:
                    found.append((node.module, alias.name, guarded))
        for child in ast.iter_child_nodes(node):
            _walk(child, guarded)

    _walk(tree, False)
    return found


def _module_exports_on_ref(module: str, ref: str) -> set[str]:
    import subprocess as _sp

    rel = Path(*module.split("."))
    for candidate in (rel.with_suffix(".py"), rel / "__init__.py"):
        res = _sp.run(
            ["git", "show", f"{ref}:{candidate.as_posix()}"],
            cwd=REPO,
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode == 0:
            tree = ast.parse(res.stdout)
            names: set[str] = set()
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    names.add(node.name)
                elif isinstance(node, ast.Assign):
                    for t in node.targets:
                        if isinstance(t, ast.Name):
                            names.add(t.id)
                elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                    names.add(node.target.id)
                elif isinstance(node, ast.ImportFrom):
                    # A package re-exports its submodules' names (`from .mcp import X as X`), and an
                    # importer of the package gets them: since agent.permissions became a package
                    # (PRD-101), every name it re-exports read as "absent" on a main that had it.
                    names.update(a.asname or a.name for a in node.names if a.name != "*")
            return names
    return set()


def _check_hook_imports_against_ref(hook_src: str, ref: str = "origin/main") -> list[str]:
    errors: list[str] = []
    for mod, name, guarded in _imported_first_party_names(hook_src):
        if guarded:
            continue
        exports = _module_exports_on_ref(mod, ref)
        if name not in exports:
            errors.append(f"{mod}.{name} absent on {ref} and not wrapped in ImportError fallback")
    return errors


@pytest.mark.private_tree
def test_a_checkout_hook_imports_only_what_the_previous_image_has():
    import json

    settings_data = json.loads((REPO / ".claude" / "settings.json").read_text(encoding="utf-8"))
    hook_files: set[Path] = set()
    for block in settings_data.get("hooks", {}).get("PreToolUse", []):
        for h in block.get("hooks", []):
            for tok in str(h.get("command", "")).split():
                clean = (
                    tok.strip('"')
                    .replace('"$CLAUDE_PROJECT_DIR"/', "")
                    .replace("$CLAUDE_PROJECT_DIR/", "")
                )
                if clean.startswith(".claude/hooks/") and clean.endswith(".py"):
                    hook_files.add(REPO / clean)
    assert any(p.name == "protected_state_guard.py" for p in hook_files), hook_files
    for hf in sorted(hook_files):
        errs = _check_hook_imports_against_ref(hf.read_text(encoding="utf-8"), "origin/main")
        assert not errs, (hf, errs)

    # Positive control: importing a name absent from origin/main without ImportError fallback fails
    bad_hook = "from agent.protected_state import nonexistent_future_guard_helper\n"
    bad_errs = _check_hook_imports_against_ref(bad_hook, "origin/main")
    assert bad_errs and "nonexistent_future_guard_helper" in bad_errs[0]


# ── OP-T7f ───────────────────────────────────────────────────────────────────


def _find_bare_settle_lines(text: str) -> list[str]:
    import re as _re

    settle_re = _re.compile(
        r"dispatch-intents\b.*(?:\bresolve\b|\bremoved\b|--reconcile\b[^\n]*--record\b)"
    )
    bad: list[str] = []
    for line in text.splitlines():
        if settle_re.search(line) and "person_token run --" not in line:
            bad.append(line.strip())
    return bad


@pytest.mark.private_tree
def test_every_documented_settle_shows_the_token_step():
    for doc_path in sorted((REPO / "docs" / "runbooks").glob("*.md")) + [REPO / "PENDING.md"]:
        bad = _find_bare_settle_lines(doc_path.read_text(encoding="utf-8"))
        assert not bad, (doc_path, bad)

    # Positive control: a fixture runbook with a bare --record fails
    bad_runbook = "python -m gtm_core.ledger_cli dispatch-intents --profile p --reconcile --sequence s --sequencer-export f --record\n"
    assert _find_bare_settle_lines(bad_runbook)
