"""``run_summary`` reads the named product's own run state (product-choice-per-run, S2).

``run_state_json`` already keeps one resume point per product: the default product the legacy
``run_state.json``, a second product ``run_state.<slug>.json``. ``run_summary`` called it with no
product, so on a company with two products its summary was always the default product's, whichever
product the operator asked about. It now takes ``--product`` and refuses an unnamed run on a
multi-product company rather than summarising the wrong product's run.
"""

from __future__ import annotations

import contextlib
import io
import json
import shutil
from pathlib import Path

import pytest

from gtm_core import run_scope, run_summary
from gtm_core.prospect_paths import prospects_dir, run_state_json
from gtm_core.run_state import RunState, save_run_state

REPO = Path(__file__).resolve().parents[2]
FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "product_readers" / "one_product"
_COSTS = (
    '{"ts": "2026-09-01T00:00:00Z", "source": "vibe", "cost_usd": 1.5}\n'
    '{"ts": "2026-09-01T00:05:00Z", "source": "rocketreach", "cost_usd": 3.0}\n'
)


@pytest.fixture
def env(one_product_profiles, tmp_path, monkeypatch):
    content = tmp_path / "content"
    monkeypatch.setenv("GTM_PROFILES_ROOT", str(one_product_profiles))
    monkeypatch.setenv("GTM_CONTENT_ROOT", str(content))
    return content


def _state(run_id: str, *, error: str | None = None) -> RunState:
    state = RunState.new(profile="realshape", run_id=run_id)
    state.start_stage("init")
    state.complete_stage("init", metrics={"accounts_discovered": 7 if error is None else 3})
    if error:
        state.start_stage("discovery")
        state.fail_stage("discovery", error)
    return state


def _two_products(env) -> None:
    """alpha (the default) has its own state file; so does beta (a second product)."""
    save_run_state(_state("run-alpha"), run_state_json("realshape", env))
    save_run_state(_state("run-beta", error="beta only"), run_state_json("realshape", env, "beta"))


def _run_cli(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = run_summary.main(argv)
    return code, out.getvalue(), err.getvalue()


def test_run_summary_reads_the_products_own_run_state(env):
    _two_products(env)

    summary = run_summary.build_run_summary("realshape", content_root=env, product="beta")

    assert summary.run_id == "run-beta"
    assert summary.errors == ["discovery: beta only"]
    assert summary.accounts_discovered == 3

    code, out, _ = _run_cli(["--profile", "realshape", "--product", "beta"])
    assert code == 0
    assert json.loads(out)["run_id"] == "run-beta"


def test_run_summary_refuses_unnamed_on_multi_product(env):
    _two_products(env)

    with pytest.raises(run_scope.ProductRequired):
        run_summary.build_run_summary("realshape", content_root=env)

    code, out, err = _run_cli(["--profile", "realshape"])
    assert code == 2
    assert out == ""
    assert "--product" in err  # the teaching message says how to choose


def test_default_product_keeps_the_legacy_run_state_file(env):
    _two_products(env)

    summary = run_summary.build_run_summary("realshape", content_root=env, product="alpha")

    assert summary.run_id == "run-alpha"
    assert run_state_json("realshape", env).name == "run_state.json"
    assert not (prospects_dir("realshape", env) / "run_state.alpha.json").exists()


def test_one_product_output_is_byte_identical(tmp_path, monkeypatch, one_product_profiles):
    """The golden was captured from the code BEFORE ``--product`` existed; a one-product profile
    must keep printing exactly those bytes. ``--product`` itself adds nothing to this output. Three
    fields were added later by the run-summary honesty work (#415) and are pinned here as additions,
    not as a product change: ``counts_source`` (whose counts these are), ``cost_scope`` (this run's
    rows, or the profile's whole spend when no row names a run) and ``cost_includes_model``."""
    root = tmp_path / "content"
    shutil.copytree(FIXTURE / "content_root", root)
    (root / "oneprod" / "costs.jsonl").write_text(_COSTS, encoding="utf-8")
    monkeypatch.setenv("GTM_CONTENT_ROOT", str(root))
    monkeypatch.setenv("GTM_PROFILES_ROOT", str(one_product_profiles))

    code, out, _ = _run_cli(["--profile", "oneprod"])

    assert code == 0
    assert out == (FIXTURE / "golden_run_summary.json").read_text(encoding="utf-8")


def test_save_writes_the_summary_file_the_prospect_step_declares_for_any_product(env):
    """The prospecting graph declares ``prospects/run_summary.json`` as an output of its ``prospect``
    step and tells the brain to run ``run_summary --product <slug> --save``; the step fails
    ``outputs_missing`` if that file was not written this turn. So ``--save`` writes that one file
    for every product (the run API reads it, matching on the run id) — a per-product file name would
    fail every second-product run after the paid step."""
    import time
    from types import SimpleNamespace

    from agent.pipeline_executor import _outputs_missing
    from gtm_core.packs.loader import load_pack_graph

    graph = load_pack_graph(REPO / "packs" / "prospecting" / "graphs" / "prospect-outreach.toml")
    declared = next(n.outputs for n in graph.nodes if n.id == "prospect")
    assert "prospects/run_summary.json" in declared  # the premise: it is what the step must leave

    _two_products(env)
    start = time.time()
    assert _run_cli(["--profile", "realshape", "--product", "beta", "--save"])[0] == 0
    prospects = prospects_dir("realshape", env)
    assert json.loads((prospects / "run_summary.json").read_text())["run_id"] == "run-beta"
    assert not list(prospects.glob("run_summary.*.json")), "no per-product summary file"

    # the real contract check the executor applies after the step, with the real declared outputs
    # (latest.json is written by the step's other command; stand it in so only the summary is judged)
    (prospects / "latest.json").write_text("{}", encoding="utf-8")
    cfg = SimpleNamespace(content_root=env)
    assert _outputs_missing(cfg, "realshape", declared, "done", start) is None


def test_the_default_product_still_saves_to_the_same_file(env):
    _two_products(env)
    assert _run_cli(["--profile", "realshape", "--product", "alpha", "--save"])[0] == 0
    saved = json.loads((prospects_dir("realshape", env) / "run_summary.json").read_text())
    assert saved["run_id"] == "run-alpha"
