"""C7 — the operator CLI names a product for a per-product pack, exactly as admission does.

``python -m agent --pack P --variant V [--product SLUG]`` resolves the product with
``gtm_core.product_choice.resolve_product`` against this checkout's profiles root, refuses before the
first node, and feeds ``run_prompt_line`` into every node prompt. Companies and products are
fictional (``acme`` / ``core`` / ``gadget``). Harness idioms as tests/agent/test_main_pack.py.
"""

from __future__ import annotations

import asyncio
import contextlib

import pytest

pytest.importorskip("agent.pipeline", reason="agent.pipeline not built yet")

from agent.__main__ import _pack_gate_decision, _run_pack, main  # noqa: E402
from agent.pipeline import OK, StageOutcome  # noqa: E402
from gtm_core import product_choice  # noqa: E402
from gtm_core.packs.loader import load_pack_graph  # noqa: E402

PROFILE = "acme"
PACK, VARIANT = "prospecting", "prospect-outreach"
SOURCES = [
    "claims.toml",
    "proof.toml",
    "premise-vocab.toml",
    "angles.toml",
    "web-sweep.toml",
    "hook-matrix.md",
]

_HEAD = "# Acme Corp\n\n```yaml\ndefault_product: core\nproducts:\n  - slug: core\n    name: Acme Core\n"
ONE = _HEAD + "```\n"
TWO = _HEAD + "  - slug: gadget\n    name: Acme Gadget\n```\n"


@pytest.fixture
def harness(monkeypatch):
    """Record what the executor factory was given and which nodes ran; never touch a real SDK."""
    seen: dict = {"graphs": [], "ran": []}

    def _make_executor_from_pack(cfg, profile, pack_graph, **kwargs):
        seen["graphs"].append(pack_graph)
        seen.setdefault("kwargs", []).append(kwargs)

        async def _executor(stage: str, manifest: dict) -> StageOutcome:
            seen["ran"].append(stage)
            return StageOutcome(status=OK, outputs=(stage,))

        return _executor

    monkeypatch.setattr("agent.packs.make_executor_from_pack", _make_executor_from_pack)

    @contextlib.contextmanager
    def _noop_lock(content_root, profile, *, blocking=True):
        yield content_root

    monkeypatch.setattr("agent.pipeline.profile_lock", _noop_lock)
    monkeypatch.setattr("agent.main_cli.runner.profile_lock", _noop_lock)
    return seen


def _company(cfg, profile_md: str, *, second_ready: bool):
    """Activate prospecting + marketing for ``acme`` in the isolated profiles root."""
    pdir = cfg.profiles_root / PROFILE
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / "PROFILE.md").write_text(profile_md, encoding="utf-8")
    (pdir / "packs.toml").write_text('active = ["prospecting", "marketing"]\n')
    if second_ready:
        folder = pdir / "products" / "gadget"
        folder.mkdir(parents=True)
        for name in SOURCES:
            (folder / name).write_text('name = "x"\n', encoding="utf-8")
    return cfg


def _prompts(graph) -> list[str]:
    return [n.prompt for n in graph.nodes]


def _original_prompts(pack: str, variant: str, cfg) -> list[str]:
    return _prompts(load_pack_graph(cfg.repo_root / "packs" / pack / "graphs" / f"{variant}.toml"))


def _run(cfg, **kwargs) -> int:
    return asyncio.run(
        _run_pack(cfg, PROFILE, kwargs.pop("pack", PACK), kwargs.pop("variant", VARIANT), **kwargs)
    )


def test_cli_pack_run_refuses_a_multi_product_profile_without_product(
    cfg_isolated, harness, capsys
):
    cfg = _company(cfg_isolated, TWO, second_ready=True)
    assert _run(cfg, run_id="r-none") == 1
    err = capsys.readouterr().err
    assert "product_required" in err
    assert "Choose which product this run is for." in err
    assert "--product core" in err and "--product gadget" in err  # the options it could have taken
    # Refused BEFORE the first node: no executor was even built, no stage ran.
    assert harness["graphs"] == [] and harness["ran"] == []


def test_cli_pack_run_with_product_feeds_the_same_prompt_line(cfg_isolated, harness):
    cfg = _company(cfg_isolated, TWO, second_ready=True)
    assert _run(cfg, run_id="r-gadget", product="gadget") == 0
    choice = product_choice.resolve_product(
        PROFILE, "gadget", requires="ready", profiles_root=cfg.profiles_root
    )
    line = product_choice.run_prompt_line(choice)
    assert "pass `--product gadget`" in line  # the sentence under test is the real one
    originals = _original_prompts(PACK, VARIANT, cfg)
    (graph,) = harness["graphs"]
    got = _prompts(graph)
    assert len(got) == len(originals) > 1
    for original, prompt in zip(originals, got, strict=True):
        assert prompt == original + "\n\n" + line  # additive: the node's own prompt is untouched
    assert harness["ran"], "the run must proceed once the product resolves"


def test_cli_pack_run_on_a_one_product_profile_is_unchanged(cfg_isolated, harness):
    cfg = _company(cfg_isolated, ONE, second_ready=False)
    assert _run(cfg, run_id="r-one") == 0
    (graph,) = harness["graphs"]
    assert _prompts(graph) == _original_prompts(PACK, VARIANT, cfg)  # byte-identical prompts
    assert harness["ran"]


def test_cli_refuses_an_unknown_product_before_the_first_node(cfg_isolated, harness, capsys):
    cfg = _company(cfg_isolated, TWO, second_ready=True)
    assert _run(cfg, run_id="r-bad", product="gizmo") == 1
    err = capsys.readouterr().err
    assert "product_unknown" in err
    assert harness["graphs"] == [] and harness["ran"] == []


def test_cli_non_scope_pack_ignores_product(cfg_isolated, harness):
    cfg = _company(cfg_isolated, TWO, second_ready=True)
    # `marketing` declares no `scope`, so a product it never asked for (even a bogus one) is not read.
    rc = _run(cfg, pack="marketing", variant="linkedin-post", run_id="r-mkt", product="gizmo")
    assert rc == 0
    (graph,) = harness["graphs"]
    assert _prompts(graph) == _original_prompts("marketing", "linkedin-post", cfg)


def test_a_gate_approval_resolves_the_product_before_promoting_anything(
    cfg_isolated, harness, capsys
):
    """The nodes below a gate run on approval, so they need the product too: refused up front."""
    cfg = _company(cfg_isolated, TWO, second_ready=True)
    rc = asyncio.run(_pack_gate_decision(cfg, PROFILE, PACK, VARIANT, "r-g", "approve"))
    err = capsys.readouterr().err
    assert rc == 1 and "product_required" in err and "no manifest" not in err
    assert "your edit" not in err


def test_a_gate_approval_refused_for_its_product_says_the_edit_was_not_stored(
    cfg_isolated, harness, capsys
):
    cfg = _company(cfg_isolated, TWO, second_ready=True)
    rc = asyncio.run(
        _pack_gate_decision(cfg, PROFILE, PACK, VARIANT, "r-g", "approve", edited_content="{}")
    )
    err = capsys.readouterr().err
    assert rc == 1 and "product_required" in err
    assert "your edit was not stored; pass the file again" in err


def test_a_gate_rejection_needs_no_product(cfg_isolated, harness, capsys):
    cfg = _company(cfg_isolated, TWO, second_ready=True)
    rc = asyncio.run(_pack_gate_decision(cfg, PROFILE, PACK, VARIANT, "r-g", "reject"))
    err = capsys.readouterr().err
    assert "product_required" not in err and "no manifest" in err  # got past the product step
    assert rc == 1


def test_product_flag_without_a_pack_is_a_usage_error(monkeypatch):
    monkeypatch.setattr("agent.__main__.profiles.profile_dir", lambda root, name: root / name)
    with pytest.raises(SystemExit) as exc:
        main(["--profile", PROFILE, "--product", "gadget", "hello"])
    assert exc.value.code == 2


def test_the_executor_is_built_with_the_runs_resolved_product(cfg_isolated, harness):
    """A stage-only pack pins its staging to the run's product through the executor; without it every
    stage call is denied (fail-closed) and a CLI-started build run can stage nothing."""
    cfg = _company(cfg_isolated, TWO, second_ready=True)
    assert _run(cfg, run_id="r-pin", product="gadget") == 0
    (kwargs,) = harness["kwargs"]
    assert kwargs.get("product") == "gadget"


def test_a_pack_that_takes_no_product_gets_none(cfg_isolated, harness):
    cfg = _company(cfg_isolated, TWO, second_ready=True)
    assert (
        _run(cfg, pack="marketing", variant="linkedin-post", run_id="r-mkt", product="gadget") == 0
    )
    (kwargs,) = harness["kwargs"]
    assert kwargs.get("product") is None


def test_a_gate_approval_builds_the_executor_with_the_product_too(cfg_isolated, harness):
    import inspect

    # PI-R4.1 Batch 6.10a: the CLI body moved to agent/main_cli/; both executor builds
    # live in pack.py now.
    src = inspect.getsource(__import__("agent.main_cli.pack", fromlist=["x"]))
    assert src.count("make_executor_from_pack(cfg, profile, pack_graph, product=") == 2
