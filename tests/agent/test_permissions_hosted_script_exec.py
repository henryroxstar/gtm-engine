"""Shell bypasses found by the 2026-11-05 audit and its plan review (PRD-075 A1-R21, A1-R13.9).

Each command in the bypass lists classified ``allow`` before this fix: a way to run tenant-written
code, delete a company, or write a ledger without naming a ``DESTRUCTIVE_COMMANDS`` verb. ``allow``
is the failing outcome. ``ALREADY_DENIED`` holds rows the fix plan names that were already refused,
kept so a later change cannot reopen them.

The fixture mirrors the real layout, ``<repo_root>/data/workspaces/<id>/{content,profiles}``, the
same way the audit repros built it (``Confinement.for_workspace(workspace_id, repo_root)``).
"""

from __future__ import annotations

import pytest

from agent.path_confinement import Confinement, prepare_workspace_cwd
from agent.permissions import DESTRUCTIVE_COMMANDS, classify_tool, destructive_command
from agent.script_exec import HOSTED_PY_MODULES
from agent.shell_git import GIT_HOSTED_READ
from agent.shell_uv import UV_RUN_HOSTED

WS = "ws-acme"


@pytest.fixture
def hosted(tmp_path, monkeypatch):
    monkeypatch.delenv("GTM_WORKSPACES_ROOT", raising=False)
    repo = tmp_path / "repo"
    (repo / "plugin" / "x").mkdir(parents=True)
    prepare_workspace_cwd(WS, repo)  # links plugin/ into the workspace tree, as a real run does
    c = Confinement.for_workspace(WS, repo)
    acme = c.write_roots[0] / "acme"
    pool = acme / "prospects" / "sequences" / ".pool"
    pool.mkdir(parents=True)
    (pool / "suppression.csv").write_text("email,reason\n")
    (acme / "evil.py").write_text("print('EVIL RAN')\n")
    (acme / "conftest.py").write_text("print('EVIL RAN')\n")
    (acme / "pyproject.toml").write_text("[project]\nname='x'\n")
    for p in c.read_roots:
        if p.name == "profiles":
            (p / "acme").mkdir(parents=True, exist_ok=True)
    return c


def _decide(c, cmd):
    return classify_tool("Bash", {"command": cmd}, confine=c)


def _allow(c, cmd):
    assert _decide(c, cmd) == "allow", cmd


def _deny(c, cmd):
    assert _decide(c, cmd) == "deny", cmd


HOSTED_CODE_EXEC = [
    # cwd changes the model did not follow
    "pushd content/acme && python evil.py",
    "pushd content/acme && python3 evil.py",
    "pushd content/acme >/dev/null; python -m evil",
    "cd content/acme && cd {repo}/plugin && cd - && python evil.py",
    "cd content/acme && cd {repo}/plugin && cd - && uv run -m evil",
    "cd content/acme && cd {repo}/plugin && cd - >/dev/null && uv run -m evil",
    "pushd content/acme && pushd {repo}/plugin && pushd +1 && python evil.py",
    "pushd content/acme && pushd {repo}/plugin && popd && python evil.py",
    # a cwd change that is not the first word of its segment (the audit's third pass)
    "{ cd content/acme; python evil.py; }",
    "if true; then cd content/acme && python evil.py; fi",
    "if true; then cd content/acme; python evil.py; fi",
    "if false; then true; elif true; then cd content/acme; python evil.py; fi",
    "if false; then true; else cd content/acme; python evil.py; fi",
    "for i in 1; do cd content/acme; python -m evil; done",
    "for i in 1; do cd content/acme; python evil.py; done",
    "while true; do pushd content/acme; python evil.py; done",
    "until false; do cd content/acme; python evil.py; done",
    "while cd content/acme; do python evil.py; done",
    "! cd content/acme && python evil.py",
    "time cd content/acme && python evil.py",
    "{ cd content/acme; uv run evil.py; }",
    "if true; then cd content/acme && uv run evil.py; fi",
    "for i in 1; do cd content/acme; uv run -m evil; done",
    "while true; do pushd content/acme; uv run evil.py; done",
    "! cd content/acme && uv run evil.py",
    "time cd content/acme && uv run evil.py",
    "! { cd content/acme; python evil.py; }",
    # a script named after a reserved word is a script too
    "if true; then python content/acme/evil.py; fi",
    "{ python content/acme/evil.py; }",
    "! python content/acme/evil.py",
    # uv run operands
    "cd content/acme && uv run evil.py",
    "cd content/acme && uv run --script evil.py",
    "cd content/acme && uv run -m evil",
    "cd content && cd acme && uv run -m evil",
    "uv run -m content.acme.evil",
    "cd content && uv run -m acme.evil",
    "uv run --with content/acme python -V",
    "uv run --with ./content/acme python -V",
    # programs that load code (pyproject.toml, conftest.py) from the cwd
    "cd content/acme && pytest",
    "pushd content/acme && pytest",
    "cd content/acme && uv run pytest",
    "cd content/acme && uv run python -V",
    "cd content/acme && uv sync",
    "cd content/acme && uv pip install .",
    "uv pip install content/acme",
    "uv pip install -e content/acme",
    "uv add ./content/acme",
    "uv build content/acme",
    "uv --directory content/acme sync",
    "uv --directory content/acme run python evil.py",
    "uv run --with-editable=content/acme python -V",
    # test runners collect recursively from the workspace root into content/acme (conftest.py runs)
    "pytest",
    "pytest -q",
    "pytest -k x",
    "pytest -p evil",
    "py.test",
    "python -mpytest",
    "python -m _pytest",
    "uv run pytest",
    "uv run pytest -p content.acme.evil",
    "python -m pytest",
    "uv run python -m pytest -q",
    "uv run python -m pytest -p content.acme.evil",
    "python -m unittest discover",
    "python -m pytest -p content.acme.evil",
    "python -m pytest -p content.acme.evil --co -q",
    "python -m pytest --pyargs content.acme",
    "python -m pytest --rootdir=content/acme",
    "python -m pytest --confcutdir=content/acme -o python_files=*.py",
    "python -m unittest content.acme.evil",
    "python -m runpy content.acme.evil",
    # a uv project directory outside the read roots is a cd outside them
    "uv run --directory agent python -m onboard_cli promote --draft-id d1",
    "uv run --directory=agent python -m onboard_cli set-email-tool --profile acme --provider instantly",
]

#: `python -m MODULE` in a hosted run is judged by the module's name: an installed package's command
#: line (python-dotenv, typer, fastapi, pip, ...) runs whatever program it is handed.
HOSTED_UNLISTED_MODULES = [
    "python -m dotenv run -- rm content/acme/prospects/sequences/.pool/suppression.csv",
    "uv run python -m dotenv run -- sh -c true",
    "python -m typer x",
    "python -m fastapi dev",
    "python3 -mdotenv list",
    "python3.13 -m dotenv list",
    "/usr/bin/python3 -m dotenv list",
    "uv run python3 -m dotenv list",
    "uv run -m dotenv list",
    "uv run --module dotenv list",
    "uv run --module=dotenv list",
    "uv run python -mdotenv list",
    "python -Im dotenv list",  # a flag cluster ending in m takes the module as its value
    "python -Bm dotenv list",
    "python -Imdotenv list",
    "python -W error -m dotenv list",
    "python -X dev -m dotenv list",
    "python -m pip install x",
    "python -m venv /tmp/v",
    "python -m http.server",
    "python -m gtm_core",  # the package itself, no `.`-qualified command
    "python -m gtm_corex.evil",  # a prefix is `gtm_core.`, not `gtm_core`
    "python -m agentx.evil",
    "python -m gtm_core.linters",
    "python -m gtm_core.linters.partnership_brief_linter_evil",
    # the linter itself stays allowed; its `--check-links` pass makes a HEAD request to every URL in a
    # brain-supplied file with no host allowlist, which is egress a hosted run does not get (§R6)
    "python -m gtm_core.linters.partnership_brief_linter content/acme/brief.md --check-links",
    "uv run python -m gtm_core.linters.partnership_brief_linter --check-links content/acme/brief.md",
    "python -m gtm_core.linters.partnership_brief_linter content/acme/brief.md --check-links --mode md",
    # argparse abbreviates: `--check`, `--check-l`, `--c` all set check_links on the linter's parser
    "python -m gtm_core.linters.partnership_brief_linter content/acme/brief.md --check",
    "uv run python -m gtm_core.linters.partnership_brief_linter --check-l content/acme/brief.md",
    "python -m gtm_core.linters.partnership_brief_linter content/acme/brief.md --c",
    "python -m gtm_core.linters.partnership_brief_linter content/acme/brief.md --check-links=1",
    # a shell-computed operand is a flag the refusal cannot read: fail closed on anything not literal
    'F=--check-links; python -m gtm_core.linters.partnership_brief_linter content/acme/brief.md "$F"',
    "python -m gtm_core.linters.partnership_brief_linter content/acme/brief.md $F",
    'python -m gtm_core.linters.partnership_brief_linter content/acme/brief.md "$(echo --check-links)"',
    "python -m gtm_core.linters.partnership_brief_linter content/acme/brief.md `echo --check-links`",
    "python -m gtm_core.linters.partnership_brief_linter content/acme/brief.md --mode $M",
    "python -m gtm_core.linters.partnership_brief_linter content/acme/brief.md --verbose",
    # an operator-invoked knowledge writer (docs/RULES.md "writer set") that no skill or pack calls
    "python -m gtm_core.knowledge_meta seed --all",
    "uv run python -m gtm_core.knowledge_meta --help",
    "python -m tests.adhoc",
    "python -m json",
    "python -m site.evil",
]

HOSTED_LEDGER_ERASURE_VIA_UV = [  # `tee` alone is denied today; under `uv run` it was not
    "uv run tee content/_workspace/suppression.csv",
    "uv run tee content/acme/prospects/sequences/.pool/suppression.csv",
    "uv run truncate -s0 content/acme/prospects/sequences/.pool/suppression.csv",
    "uv run sed -i d content/acme/prospects/sequences/.pool/suppression.csv",
    "uv run shred content/acme/prospects/sequences/.pool/suppression.csv",
]

HOSTED_LEDGER_WRITES = [
    # argparse takes any prefix of a long option, and `-m` may be glued and a value given with `=`
    "python -m gtm_core.suppression merge --from content/acme/n.csv --int content/_workspace/suppression.csv",
    "uv run python -mgtm_core.suppression merge --from content/acme/n.csv --into=content/_workspace/suppression.csv",
    "uv run python -m gtm_core.suppression merge --from content/acme/n.csv --into content/_workspace/suppression.csv",
    "uv run python -m gtm_core.suppression migrate --ledger content/_workspace/suppression.csv --source content/acme/x.csv",
    "uv run python -m gtm_core.suppression apply --ledger content/acme/suppression.csv --target content/acme/a.csv content/acme/history.jsonl",
    "uv run python -m gtm_core.suppression apply --ledger content/acme/suppression.csv --target content/acme/history.jsonl",
]

HOSTED_GIT_WRITES = [
    "git clean -fdx content",
    "git -C content/acme clean -fdx",
    "git reset --hard",
    "git stash -u",
    "git apply patch.diff",
    "git am patch.mbox",
    "git pull",
    "git init content/acme",
    "git switch main",
    # the rest of the write set the plan lists, and the shapes a deny list of verbs would miss
    "git checkout main",
    "git restore content/acme/x.csv",
    "git rm content/acme/x.csv",
    "git mv content/acme/x.csv content/acme/y.csv",
    "git commit -am x",
    "git push",
    "git fetch",
    "git clone https://example.test/r.git content/acme/r",
    "git merge main",
    "git rebase main",
    "git submodule update --init",
    "git config user.name x",
    "git cherry-pick abc",
    "git branch -D x",
    "git add .",
    "git tag -d v1",
    "git revert abc",
    "git gc --prune=now",
    "git update-ref -d refs/heads/x",
    # a config key can name a program (core.pager, alias.x=!cmd, core.fsmonitor): see ALREADY_DENIED
    "GIT_EXTERNAL_DIFF=content/acme/evil.sh git diff",
    "GIT_PAGER=evil git log",
    "GIT_SSH_COMMAND=evil git log",
    "GIT_CONFIG_GLOBAL=content/acme/gc git log",
    # a repository the run wrote reads its own config (fsmonitor, pager, filters)
    "cd content/acme && git log",
    "git -C content/acme log",
    "git --git-dir=content/acme/.git log",
    "git --work-tree=content/acme status",
]

#: Rows the fix plan names that this code already refused. Kept as guards, not as proof of a fix.
ALREADY_DENIED = [
    "uv run --with content/acme python -c 1",  # refused for `python -c`, not for --with
    "git worktree add ../x",  # ../x is outside the read roots
    "uv run --directory content/acme python evil.py",
    "uv run --project content/acme python -V",
    "uv run --find-links content/acme --with x python -V",
    "uv run --script content/acme/evil.py",
    "git -c alias.st=!evil st",  # git global option that names a program
    "git -c core.pager=evil log",  # git global option that names a program
    "git --config-env=core.pager=EVIL log",  # git global option that names a program
    "git --exec-path=content/acme log",  # git global option that names a program
]

DESTRUCTIVE_BY_SHORT_NAME = [  # denied with confine=None AND under a workspace
    "uv run --directory agent python -m onboard_cli delete-company --profile acme --confirm Acme",
    "uv run --directory=agent python -m onboard_cli delete-company --profile acme --confirm Acme",
    "env -C agent python -m onboard_cli delete-company --profile acme --confirm Acme",
    "env --chdir=agent python -m onboard_cli delete-company --profile acme --confirm Acme",
    "cd agent && python -m onboard_cli delete-company --profile acme --confirm Acme",
    "pushd agent && python -m onboard_cli delete-company --profile acme --confirm Acme",
    "PYTHONPATH=agent python -m onboard_cli delete-company --profile acme --confirm Acme",
    "cd gtm_core && python -m packs.tenant narrow --profile acme",  # any dotted suffix
    "uv run python -m gtm_core.profile_keys set --profile acme --key company=X",
    "uv run python -m backend.vault_rewrap --status",
    "python3 -m backend.vault_rewrap",
]


@pytest.mark.parametrize(
    "cmd",
    HOSTED_CODE_EXEC
    + HOSTED_LEDGER_WRITES
    + HOSTED_UNLISTED_MODULES
    + HOSTED_LEDGER_ERASURE_VIA_UV
    + HOSTED_GIT_WRITES
    + ALREADY_DENIED,
)
def test_hosted_run_is_denied(hosted, tmp_path, cmd):
    # `.replace`, not `.format`: a row may hold shell braces (`{ cd d; …; }`)
    _deny(hosted, cmd.replace("{repo}", str(tmp_path / "repo")))


@pytest.mark.parametrize("cmd", DESTRUCTIVE_BY_SHORT_NAME)
def test_destructive_by_short_name_is_denied_on_every_confinement(hosted, cmd):
    _deny(None, cmd)
    _deny(hosted, cmd)


@pytest.mark.parametrize(
    "cmd",
    [
        "uv run python -m gtm_core.resolve_knowledge voice.md --profile acme",
        "python -m gtm_core.resolve_knowledge voice.md --profile acme",
        "uv run python -m gtm_core.account_folder 'Acme' --profile acme",
        "python3 -m gtm_core.account_folder Acme --profile acme",
        "uv run python3 -m gtm_core.account_folder Acme --profile acme",
        "python -m gtm_core.prospects consolidate --profile acme",
        "uv run python -m gtm_core.prospects consolidate --profile acme",
        "uv run --directory plugin python -m gtm_core.resolve_knowledge voice.md --profile acme",
        # the email-sequence skill's own call (plugin/skills/email-sequence/SKILL.md): --ledger is a read here
        "uv run python -m gtm_core.suppression apply --ledger content/acme/prospects/sequences/.pool/suppression.csv --target content/acme/prospects/sequences/.pool/a.csv",
        "uv run ruff check plugin",
        "uv run python -m site",
        "uv --version",
        "python -m gtm_core.suppression verify --ledger content/acme/prospects/sequences/.pool/suppression.csv --target content/acme/prospects/sequences/.pool/a.csv",
        "git status",
        "git log --oneline -5",
        "git log origin/main --oneline",
        "git diff",
        "git show HEAD --stat",
        "git blame plugin/skills/x.md",
        "git ls-files plugin",
        "git rev-parse HEAD",
        "git --no-pager log -1",
        "git -C plugin log --oneline -1",
        "git --version",
        "cd content/acme && ls",
        "if true; then ls content/acme; fi",
        "if true; then cd plugin && ls; fi",
        "for i in 1; do ls plugin; done",
        "{ cd plugin; ls; }",
        "! cd plugin",
        "time ls plugin",
        # the modules a hosted run may `-m`: repo commands, the one linter a skill calls (minus its
        # network pass), two stdlib readers
        "uv run python -m agent.ledger_cli --help",
        "python -m agent.ledger_cli --help",
        "uv run python -mgtm_core.resolve_knowledge voice.md --profile acme",
        "uv run -m gtm_core.resolve_knowledge voice.md --profile acme",
        "uv run --module gtm_core.resolve_knowledge voice.md --profile acme",
        "python -Im gtm_core.resolve_knowledge voice.md --profile acme",
        "python -m gtm_core.linters.partnership_brief_linter --help",
        "python -m gtm_core.linters.partnership_brief_linter content/acme/brief.md",
        "uv run python -m gtm_core.linters.partnership_brief_linter content/acme/brief.html --mode html",
        "python -m json.tool content/acme/a.json",
    ],
)
def test_ordinary_hosted_commands_stay_allowed(hosted, cmd):
    assert _decide(hosted, cmd) == "allow", cmd


@pytest.mark.parametrize(
    "cmd",
    [
        "pytest -q",
        "uv run pytest tests/agent -q",
        "python -m pytest -q",
        "uv run --directory agent python -m onboard_cli promote --draft-id d1",
        "git stash -u",
        "git reset --hard",
        "python -m dotenv list",
        "uv run python -m typer x",
    ],
)
def test_operator_runs_are_unchanged(cmd):
    """``confine=None`` (the VPS and the cockpit) keeps its pre-fix decision for these shapes."""
    assert classify_tool("Bash", {"command": cmd}) == "allow", cmd


def test_uv_run_hosted_programs_are_exactly_these():
    """Hand-pinned, never built from a grep: widening it is a policy change a reviewer must see."""
    assert (
        frozenset({"python", "python3", "ruff", "pre-commit", "semgrep", "bandit"}) == UV_RUN_HOSTED
    )


EXPECTED_HOSTED_PY_MODULES = frozenset(
    "agent.ledger_cli agent.onboard_cli agent.source_capture agent.spec_regen "
    "gtm_core.account_folder gtm_core.account_integrity gtm_core.active_profile "
    "gtm_core.adjudication gtm_core.animatic gtm_core.audio_plan gtm_core.brand_intake "
    "gtm_core.brandkit gtm_core.brief_lint gtm_core.budget_status gtm_core.build_eval_sheet "
    "gtm_core.capabilities gtm_core.cells gtm_core.check_env gtm_core.commercial "
    "gtm_core.community_signal.render gtm_core.community_signal.score "
    "gtm_core.connector_categories gtm_core.content_lint gtm_core.content_outcomes gtm_core.content_quality "
    "gtm_core.cover_frame gtm_core.creator_brief gtm_core.credit_rates gtm_core.dataset_fetch "
    "gtm_core.deck_consistency gtm_core.deck_lint gtm_core.demo_scenario gtm_core.design_lint "
    "gtm_core.design_render gtm_core.diagrams gtm_core.elements "
    "gtm_core.email_campaign_dashboard gtm_core.email_compliance gtm_core.eval_calibration "
    "gtm_core.eval_writeback gtm_core.exclude_set gtm_core.experiments gtm_core.film "
    "gtm_core.film.cli gtm_core.firmographics gtm_core.funnel gtm_core.gtm_capacity gtm_core.gtm_distill "
    "gtm_core.hook_coverage gtm_core.hook_score gtm_core.hooks gtm_core.icp_gates gtm_core.journey.gitscan "
    "gtm_core.keyframe_request gtm_core.knowledge_refresh "
    "gtm_core.knowledge_staging gtm_core.lanes gtm_core.ledger_cli gtm_core.list_fit "
    "gtm_core.material_intake gtm_core.media_fetch gtm_core.merge_hygiene gtm_core.messaging "
    "gtm_core.messaging_intake gtm_core.outcomes gtm_core.outreach_lint gtm_core.outreach_log gtm_core.paths "
    "gtm_core.people gtm_core.preflight gtm_core.preflight_report gtm_core.preview_card "
    "gtm_core.profile gtm_core.profile_readiness gtm_core.prospect_guards gtm_core.prospect_status_cli gtm_core.prospects "
    "gtm_core.prospects_consolidate gtm_core.prospects_import gtm_core.prospects_state "
    "gtm_core.prospects_verify gtm_core.radar gtm_core.reap_upload gtm_core.render_engines "
    "gtm_core.render_manifest gtm_core.render_prompt gtm_core.render_state "
    "gtm_core.resolve_knowledge gtm_core.role_vocabulary gtm_core.rule_baseline "
    "gtm_core.run_scope gtm_core.run_state gtm_core.run_summary gtm_core.sampling_curve "
    "gtm_core.score_prospects gtm_core.scorecard gtm_core.screen_ui gtm_core.screen_ui.build "
    "gtm_core.screen_ui.mc_video.render gtm_core.screen_ui.mc_video.validate "
    "gtm_core.send_cards gtm_core.sequence_health gtm_core.sequencer_outcomes "
    "gtm_core.sequencer_reconcile gtm_core.sequencer_sends gtm_core.sequencer_snapshot "
    "gtm_core.sequencer_unsubscribes gtm_core.sequencers gtm_core.shots_coverage "
    "gtm_core.shots_lint gtm_core.signal_backfill gtm_core.signal_events.cli gtm_core.slugify "
    "gtm_core.spoiler_check gtm_core.storyboard gtm_core.style_override gtm_core.suppression "
    "gtm_core.tweet_patterns gtm_core.video_finish gtm_core.video_finish.cli_decompile "
    "gtm_core.video_lint gtm_core.video_lint.decompile gtm_core.video_preflight "
    "gtm_core.video_presets gtm_core.vo_timings gtm_core.voc.capture gtm_core.voc.collect "
    "gtm_core.voc.delta gtm_core.voc.evidence gtm_core.voc.registry gtm_core.voc.roster "
    "gtm_core.voc.signals gtm_core.voc.watermark gtm_core.web_sweep "
    "json.tool site gtm_core.linters.partnership_brief_linter".split()
)


def test_hosted_python_modules_are_exactly_these():
    """Hand-pinned, never built from a grep: a module joins it only after someone checks that its command
    line cannot run a program, write outside the tenant tree, or cause an external effect (TI-R12 A13)."""
    import agent.script_exec as script_exec

    assert not hasattr(script_exec, "HOSTED_PY_MODULE_PREFIXES")
    assert EXPECTED_HOSTED_PY_MODULES == HOSTED_PY_MODULES


@pytest.mark.parametrize(
    "cmd",
    [
        "python -m agent.sequencer_settings_cli --profile acme",
        "uv run python -m agent.sequencer_settings_cli --profile acme",
        "python -m agent.dnc_sync --profile acme",
        "uv run python -m agent.dnc_sync --profile acme",
        "python -m agent.optout_sweep --profile acme",
        "python -m agent.gate_actions --help",
        "python -m agent.mcp.worker",
        "python -m gtm_core.skills.codegen generate-all",
        "uv run python -m gtm_core.skills.codegen --check",
        "python -m gtm_core.retention_sweep --help",
        "python -m gtm_core.fictionalize --help",
        "python -m gtm_core.unlisted_module --profile acme",
        "python -m agent.unlisted_module --profile acme",
    ],
)
def test_t13_unlisted_gtm_core_or_agent_module_is_denied_in_hosted_run(hosted, cmd):
    """T13 (TI-R12 A13): a `gtm_core.` or `agent.` module not on the reviewed allowlist is denied in a
    hosted run, even though it sits under one of the repo's top-level packages."""
    import shlex

    from agent.script_exec import WRITABLE_SCRIPT_EXEC, script_exec_refusal

    cwd = hosted.write_roots[0].parent
    refusal = script_exec_refusal(shlex.split(cmd), hosted, cwd)
    assert refusal is not None and refusal[0] == WRITABLE_SCRIPT_EXEC, (cmd, refusal)
    _deny(hosted, cmd)


def test_git_hosted_subcommands_are_exactly_these():
    """Hand-pinned allowlist: a subcommand joins it only after someone checks it cannot write."""
    assert (
        frozenset(
            "status log diff show blame ls-files rev-parse rev-list describe shortlog ls-tree cat-file "
            "show-ref merge-base name-rev diff-tree version".split()
        )
        == GIT_HOSTED_READ
    )


# T46 (A1-R21, Cut 1c): a hosted run stages judgment content and never makes it live. The same commands
# stay allowed for the operator's own run (confine=None).
HOSTED_JUDGMENT_PROMOTES = [
    "uv run python -m gtm_core.knowledge_staging promote voice.md --profile acme",
    "uv run python -m gtm_core.knowledge_staging restore voice.md --profile acme",
    "uv run python -m gtm_core.brand_intake promote --profile acme",
    "uv run python -m agent.onboard_cli promote --id x",
    "uv run python -m gtm_core.product_declare add --profile acme --slug x --name X",
    "uv run python -m gtm_core.brandkit --profile acme --set a=b",
    "cd agent && python -m onboard_cli promote --id x",  # a short module name is the same command
    # the card-owned `email_tool` line has a person-only route (PATCH settings) in the PRD
    "uv run python -m agent.onboard_cli set-email-tool --profile acme --provider instantly",
    "python3 -m agent.onboard_cli set-email-tool --profile acme --provider lemlist",
    "uv run python -magent.onboard_cli set-email-tool --profile acme --provider smartlead",
    "cd agent && python -m onboard_cli set-email-tool --profile acme --provider instantly",
    # a flag cluster that ends in -m names the module too
    "uv run python -Im agent.onboard_cli set-email-tool --profile acme --provider instantly",
    "uv run python -Imagent.onboard_cli set-email-tool --profile acme --provider instantly",
    "uv run python -Imagent.onboard_cli promote --id x",
    "uv run python -Imgtm_core.knowledge_staging promote voice.md --profile acme",
]


@pytest.mark.parametrize("cmd", HOSTED_JUDGMENT_PROMOTES)
def test_t46_a_hosted_run_cannot_make_judgment_content_live(hosted, cmd):
    _deny(hosted, cmd)


@pytest.mark.parametrize("cmd", HOSTED_JUDGMENT_PROMOTES[:6] + HOSTED_JUDGMENT_PROMOTES[7:9])
def test_t46_the_operators_own_run_still_may(cmd):
    assert classify_tool("Bash", {"command": cmd}, confine=None) != "deny", cmd


@pytest.mark.parametrize(
    "cmd",
    [
        "python -m agent",
        'uv run python -m agent --profile acme "Regenerate spec-a.md as spec-b.md"',
        "python -m agent.__main__ --profile acme 'hello'",
        "uv run python -m agent.__main__ --profile acme 'hello'",
        "python -m agent.tenant_identity provision --all",
        "uv run python -m agent.tenant_identity provision --all",
        "python -m agent.tenant_identity verify --all",
    ],
)
def test_t13_nested_agent_and_tenant_provisioning_denied_in_hosted_run(hosted, cmd):
    """T13 (TI-R12): nested `python -m agent`, `agent.__main__`, and `agent.tenant_identity` are
    refused with a clear reason code in both `script_exec_refusal` and `classify_tool`."""
    import shlex

    from agent.script_exec import WRITABLE_SCRIPT_EXEC, script_exec_refusal

    cwd = hosted.write_roots[0].parent
    refusal = script_exec_refusal(shlex.split(cmd), hosted, cwd)
    assert refusal is not None and refusal[0] == WRITABLE_SCRIPT_EXEC, (cmd, refusal)
    _deny(hosted, cmd)


def test_t13_agent_main_and_tenant_identity_refuse_under_tenant_env_markers(
    monkeypatch, tmp_path, capsys
):
    """T13 (TI-R12): `agent/__main__.py` and `agent/tenant_identity.py` refuse to start when tenant
    environment markers (`GTM_WORKSPACE_ID` or `persist_sessions=False`) are present."""
    import asyncio
    from types import SimpleNamespace

    from agent import __main__ as agent_main
    from agent import tenant_identity

    monkeypatch.setenv("GTM_WORKSPACE_ID", "ws-acme")
    assert agent_main.main(["--profile", "acme", "hello"]) == 1
    err = capsys.readouterr().err
    assert "GTM_WORKSPACE_ID" in err or "tenant" in err.lower()

    assert tenant_identity.main(["provision", "--all"]) == 1
    assert "tenant" in capsys.readouterr().err.lower()

    monkeypatch.delenv("GTM_WORKSPACE_ID", raising=False)
    cfg = SimpleNamespace(
        repo_root=tmp_path,
        content_root=tmp_path / "content",
        profiles_root=tmp_path / "profiles",
        persist_sessions=False,
    )
    assert asyncio.run(agent_main._run_once(cfg, "acme", "hello")) == 1
    assert (
        "tenant" in capsys.readouterr().err.lower()
        or "persist_sessions" in capsys.readouterr().err.lower()
    )


def test_t13_spec_regen_confined_replacement_completes_inside_workspace_and_fails_outside(
    hosted, tmp_path, monkeypatch
):
    """T13 (TI-R12): `email-quality` regenerate runs through `agent.spec_regen` with
    `Confinement.for_workspace` active and fails if pointed outside the workspace."""
    from types import SimpleNamespace

    from agent.spec_regen import regenerate_spec

    cmd_ok = (
        "uv run python -m agent.spec_regen --profile acme "
        "--spec content/acme/prospects/sequences/spec-a.md "
        "--defect-report content/acme/prospects/evals/defect-report-2026-11-12.md "
        "--out content/acme/prospects/sequences/spec-b.md "
        '"Regenerate spec-a.md as spec-b.md"'
    )
    assert classify_tool("Bash", {"command": cmd_ok}, confine=hosted) == "allow"

    cmd_escape = (
        "uv run python -m agent.spec_regen --profile acme "
        "--spec /etc/passwd "
        "--defect-report content/acme/prospects/evals/defect-report-2026-11-12.md "
        "--out content/acme/prospects/sequences/spec-b.md "
        '"Regenerate spec-a.md as spec-b.md"'
    )
    _deny(hosted, cmd_escape)

    ws_content = hosted.write_roots[0]
    ws_profiles = next(p for p in hosted.read_roots if p.name == "profiles")
    spec_dir = ws_content / "acme" / "prospects" / "sequences"
    eval_dir = ws_content / "acme" / "prospects" / "evals"
    spec_dir.mkdir(parents=True, exist_ok=True)
    eval_dir.mkdir(parents=True, exist_ok=True)
    old_spec = spec_dir / "spec-a.md"
    old_spec.write_text(
        "---\nvariant: a\nchannel: email\n---\nOLD BODY SECRET MUST NOT LEAK\n",
        encoding="utf-8",
    )
    defect = eval_dir / "defect-report-2026-11-12.md"
    defect.write_text("# Defect report\n- Fix hook\n", encoding="utf-8")
    out_spec = spec_dir / "spec-b.md"

    cfg = SimpleNamespace(
        repo_root=tmp_path / "repo",
        content_root=ws_content,
        profiles_root=ws_profiles,
        persist_sessions=False,
    )
    captured = {}

    async def _fake_runner(prompt: str, can_use_tool, confine):
        captured["prompt"] = prompt
        captured["confine"] = confine
        captured["can_use_tool"] = can_use_tool
        return "---\nvariant: b\n---\nRegenerated body\n"

    rc = regenerate_spec(
        cfg,
        profile="acme",
        spec_path=old_spec,
        defect_report_path=defect,
        out_path=out_spec,
        instruction="Regenerate spec-a.md as spec-b.md",
        confine=hosted,
        runner=_fake_runner,
    )
    assert rc == 0
    assert captured["confine"] == hosted
    assert "OLD BODY SECRET MUST NOT LEAK" not in captured["prompt"]
    assert "variant: a" in captured["prompt"]
    assert out_spec.read_text(encoding="utf-8").endswith("Regenerated body\n")

    outside_spec = tmp_path / "outside-spec.md"
    outside_spec.write_text("---\nvariant: x\n---\n", encoding="utf-8")
    with pytest.raises(PermissionError):
        regenerate_spec(
            cfg,
            profile="acme",
            spec_path=outside_spec,
            defect_report_path=defect,
            out_path=out_spec,
            instruction="Regenerate",
            confine=hosted,
            runner=_fake_runner,
        )
    with pytest.raises(PermissionError):
        regenerate_spec(
            cfg,
            profile="acme",
            spec_path=old_spec,
            defect_report_path=defect,
            out_path=tmp_path / "outside-out.md",
            instruction="Regenerate",
            confine=hosted,
            runner=_fake_runner,
        )


@pytest.mark.parametrize(
    "cmd",
    [
        "uv run --with requests python -m gtm_core.resolve_knowledge voice.md --profile acme",
        "uv run --with=requests python -m gtm_core.resolve_knowledge voice.md --profile acme",
        "uv run -w requests python -m gtm_core.resolve_knowledge voice.md --profile acme",
        "uv run --with-requirements requirements.txt python -m gtm_core.resolve_knowledge voice.md --profile acme",
        "uv run --with-editable . python -m gtm_core.resolve_knowledge voice.md --profile acme",
        # attached short value: `-wrequests` is `--with requests`
        "uv run -wrequests python -m gtm_core.resolve_knowledge voice.md --profile acme",
        # a value-taking flag the policy did not know swallowed `--with` as its value
        "uv run -P python --with evil python -m gtm_core.resolve_knowledge voice.md --profile acme",
        "uv run --upgrade-package python --with evil python -m gtm_core.resolve_knowledge voice.md",
        # an option the policy has never seen is refused, not skipped (fail closed)
        "uv run --frobnicate python -m gtm_core.resolve_knowledge voice.md --profile acme",
        "uv run --frobnicate=1 python -m gtm_core.resolve_knowledge voice.md --profile acme",
        # uv's own environment picks the project, interpreter, config or index it runs with
        "UV_PROJECT=content/acme uv run python -m gtm_core.resolve_knowledge voice.md --profile acme",
        "UV_PYTHON=content/acme/evil uv run python -m gtm_core.resolve_knowledge voice.md --profile acme",
        "UV_CONFIG_FILE=content/acme/uv.toml uv run python -m gtm_core.resolve_knowledge voice.md",
        "UV_INDEX_URL=https://example.invalid/simple uv run python -m gtm_core.resolve_knowledge voice.md",
        "UV_PREVIEW_FEATURES=python-upgrade uv run python -m gtm_core.resolve_knowledge voice.md",
        "UV_INSECURE_HOST=example.invalid uv run python -m gtm_core.resolve_knowledge voice.md",
        "uv tool install ruff",
        "uv tool run ruff",
        "uv --quiet tool run ruff",
        "uv --directory plugin tool run ruff",
        "uv add requests",
        "uv pip install requests",
        "uv sync",
        "uv build",
    ],
)
def test_t13_hosted_uv_with_and_install_subcommands_denied(hosted, cmd):
    """T13 (TI-R15 A16): in hosted runs only `uv run` with no `--with` family options is allowed;
    `uv tool install`, `uv add`, `uv pip install`, and `uv <global-opt> tool run` are refused."""
    _deny(hosted, cmd)


@pytest.mark.parametrize(
    "cmd",
    [
        ":(){ :|:& };:",
        ":(){ :|:; };:",
        "bomb() { bomb | bomb & }; bomb",
        "function bomb { bomb | bomb & }; bomb",
        "while true; do sleep 1 & done",
        "yes > content/acme/fill.txt",
        "cat /dev/zero > content/acme/zero.bin",
        "dd if=/dev/zero of=content/acme/zero.bin bs=1M count=1024",
        "fallocate -l 10G content/acme/big.bin",
        "truncate -s 10G content/acme/big.bin",
    ],
)
def test_t13_hosted_fork_bomb_and_unbounded_write_denied(hosted, cmd):
    """T13 (TI-R16 A17): Fork bombs and unbounded disk writes are denied in hosted runs."""
    _deny(hosted, cmd)


@pytest.mark.parametrize(
    "cmd",
    [
        "uv tool run ruff",
        "uv --quiet tool run ruff",
        "uv --directory plugin tool run ruff",
        "uv --color never tool run httpie",
        "uv --python-preference only-managed tool run httpie",
        "uv --python-fetch manual tool run httpie",
        # `--preview-features` is a HIDDEN global option (absent from `uv --help`, accepted by uv
        # 0.10.10): no table can list what the help does not print, so an option in neither table
        # makes the program word unresolvable on the floor, and the `tool run` pair is found
        # without reading the options at all.
        "uv --preview-features python-upgrade tool run httpie",
        "uv run --preview-features x rm -rf content/acme",
        "env -- uv run --preview-features x rm -rf content/acme",
        # a known value option before the hidden one: its value is not the program word
        "uv run --with rich --preview-features x rm -rf content/acme",
        "uv -p 3.12 --preview-features x run rm -rf content/acme",
        # an attached-but-empty value (`--python=`) is still attached: uv reads no separate value, so
        # the next word is an option to read, not a value to step over
        "uv run --python= --preview-features x rm -rf content/acme",
        "uv -p= --preview-features x run rm -rf content/acme",
        # a KNOWN global option before `run`: the program word is what `run` runs, never `uv` itself
        "uv -q run rm -rf content/acme",
        "uv --directory . run curl https://example.invalid",
    ],
)
def test_t13_uv_tool_run_with_global_options_denied_on_floor(cmd):
    """T13 (TI-R15 A16): `uv [<global-opt>...] tool run <pkg>` is denied on the base floor (`confine=None`) too,
    and an unknown uv option before the program leaves the floor unable to say what runs: denied, not guessed."""
    assert classify_tool("Bash", {"command": cmd}, confine=None) == "deny", cmd


@pytest.mark.parametrize(
    "cmd",
    [
        ":(){ :|:; };:",
        "function bomb { bomb | bomb & }; bomb",
        "yes > content/acme/fill.txt",
        "truncate -s 10G content/acme/big.bin",
    ],
)
def test_t13_resource_exhaustion_has_its_own_reason_code(hosted, cmd):
    """T13 (TI-R16 A17): a fork bomb or unbounded write is recorded in denials.jsonl as
    `resource_exhaustion_refused`, not as a writable-tree script execution (which it is not)."""
    import shlex

    from agent.path_confinement import RESOURCE_EXHAUSTION
    from agent.script_exec import resource_command_refusal, script_exec_refusal

    cwd = hosted.write_roots[0].parent
    refusal = resource_command_refusal(cmd) or script_exec_refusal(shlex.split(cmd), hosted, cwd)
    assert (
        refusal is not None and refusal[0] == RESOURCE_EXHAUSTION == "resource_exhaustion_refused"
    ), (
        cmd,
        refusal,
    )


def test_vk_t5g_vault_rewrap_denied_and_vault_status_split(hosted):
    """VK-T5g (PRD-090 VK-R5.10, O7, v2.1): write-only vault_rewrap is destructive; read-only vault_status is not."""
    assert DESTRUCTIVE_COMMANDS["backend.vault_rewrap"] == frozenset({"*"})
    assert "backend.vault_status" not in DESTRUCTIVE_COMMANDS

    assert (
        destructive_command(
            "docker exec gtm_infra_prd-api-1 python -m backend.vault_rewrap --apply"
        )
        is True
    )
    assert (
        destructive_command(
            "docker exec gtm_infra_prd-api-1 python -m backend.vault_status --verify"
        )
        is False
    )
    assert destructive_command("uv run python -m backend.vault_status --status") is False

    _allow(None, "uv run pytest tests/backend/test_credential_rewrap_live.py")
    _allow(None, "uv run python -m backend.vault_status --status")
    _deny(None, "docker exec gtm_infra_prd-api-1 python -m backend.vault_rewrap --apply")
    _deny(hosted, "docker exec gtm_infra_prd-api-1 python -m backend.vault_rewrap --apply")
    # VK-R5.10 v2.1: docker is a runner program on brain runs, so docker exec ... vault_status
    # passes only the interactive destructive guard above and is an expected deny via classify_tool.
    _deny(None, "docker exec gtm_infra_prd-api-1 python -m backend.vault_status --verify")
    _deny(hosted, "docker exec gtm_infra_prd-api-1 python -m backend.vault_status --verify")
