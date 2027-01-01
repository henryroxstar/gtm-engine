"""Every command a pack skill documents runs on a hosted run, with the arguments a real run passes.

``test_skill_command_corpus.py`` classifies the shipped commands with no confinement, i.e. as the
operator. A hosted run is confined to its workspace tree (``agent/path_confinement.py``) and may run
only the reviewed ``python -m`` allowlist (``agent/script_exec.py``), so a command can pass there and
still be refused for every customer. 2026-11-17 measured 26 of 204 such commands, in four classes:

* a platform tool run by a FILE PATH that only exists relative to the operator's cwd (the repo root):
  ``tests/linter/*.py``, a skill's ``scripts/…``, ``${CLAUDE_PLUGIN_ROOT}/…``. Fixed by naming the tool by
  module (``python -m gtm_core.outreach_lint`` / ``gtm_core.content_lint``) or by the ``plugin/`` path both
  kinds of run can read — never by allowing a repo path, which a tenant could shadow;
* a value the SHELL computes where a path or argument goes (``$(date …)`` in a file name, ``BANS=$(…)``,
  ``--voice-id "$(… brandkit …)"``): the classifier cannot know it, so the skills now resolve it in a
  separate step and pass the literal;
* a scratch file in ``/tmp``: outside the workspace; the skills now use a folder under ``content/``;
* a classifier misread or a by-design refusal: :data:`EXEMPT`, each with its reason.

Placeholders are filled the way a run fills them (:func:`realistic`): a placeholder that stands for a
FILE becomes a path in the workspace's content tree, any other becomes a word.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tomllib
from collections.abc import Iterator
from pathlib import Path

import pytest

from agent.path_confinement import Confinement, prepare_workspace_cwd, refusal
from agent.permissions import classify_tool
from tests.lint.test_skill_command_corpus import _commands, _shell_blocks

REPO = Path(__file__).resolve().parents[2]

_PLACEHOLDER = re.compile(r"<[A-Za-z0-9][^<>\n]*>")
_FILEISH = re.compile(
    r"\.(csv|jsonl?|md|txt|png|jpe?g|mp4|docx|pdf|toml|ya?ml|html)\b"
    r"|file|path|dir|out|dest|records|spec|report",
    re.I,
)

#: ``(skill, a substring of the command) -> why it is still refused hosted``. Kept short on purpose.
EXEMPT = {
    ("learn", "knowledge_staging promote"): (
        "by design: a hosted run is stage-only; promoting into live profile knowledge is a person's "
        "act (agent/permissions/promote.py PROMOTING_COMMANDS). Operator path: the operator's own session."
    ),
    ("video-avatar", "gtm_core.media_fetch"): (
        "classifier misread, PRD-086 follow-up: media_fetch's --dest is relative to content/<profile>/ "
        "by its own contract, but the shell model resolves it from the cwd "
        "(test_hosted_classifier_findings.py F1)."
    ),
}


def pack_skills() -> list[str]:
    """Every skill a pack graph names (the hosted pack surface)."""
    names: set[str] = set()

    def walk(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "skill" and isinstance(value, str):
                    names.add(value)
                else:
                    walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    for graph in sorted(REPO.glob("packs/*/graphs/*.toml")):
        walk(tomllib.loads(graph.read_text(encoding="utf-8")))
    return sorted(names)


def realistic(cmd: str) -> str:
    """Fill placeholders, innermost first, the way a run would."""

    def fill(m: re.Match) -> str:
        inner, s, e = m.group(0)[1:-1], m.start(), m.end()
        before = m.string[s - 1] if s else " "
        after = m.string[e] if e < len(m.string) else " "
        if before in " =\"'" and after in " \"'\n/" and _FILEISH.search(inner):
            return "content/demo/work/" + (re.sub(r"[^A-Za-z0-9.]+", "-", inner).strip("-") or "x")
        return "demo"

    while _PLACEHOLDER.search(cmd):
        cmd = _PLACEHOLDER.sub(fill, cmd)
    return cmd


@pytest.fixture(scope="module")
def hosted(tmp_path_factory) -> Iterator[Confinement]:
    root = tmp_path_factory.mktemp("workspaces")
    mp = pytest.MonkeyPatch()
    mp.setenv("GTM_WORKSPACES_ROOT", str(root))
    prepare_workspace_cwd("ws-demo", REPO)
    confine = Confinement.for_workspace("ws-demo", REPO)
    yield confine
    mp.undo()


def _hosted_ok(cmd: str, c: Confinement) -> bool:
    return classify_tool("Bash", {"command": cmd}, confine=c) == "allow"


def documented(skills: list[str]):
    for skill in skills:
        path = REPO / "plugin" / "skills" / skill / "SKILL.md"
        if path.exists():
            for start, body in _shell_blocks(path.read_text(encoding="utf-8")):
                for line, cmd in _commands(body, start):
                    yield skill, line, realistic(cmd)


def test_every_documented_pack_skill_command_runs_hosted(hosted):
    refused, used, present = [], set(), set()
    for skill, line, cmd in documented(pack_skills()):
        key = next((k for k in EXEMPT if k[0] == skill and k[1] in cmd), None)
        if key:
            present.add(key)
        if _hosted_ok(cmd, hosted):
            continue
        if key:
            used.add(key)
            continue
        why = refusal("Bash", {"command": cmd}, hosted)
        refused.append(f"plugin/skills/{skill}/SKILL.md:{line}: {why} {cmd[:140]}")
    assert not refused, "documented commands a hosted run refuses:\n" + "\n".join(refused)
    # Stale = the exempted command is still documented and now passes. An exemption whose command
    # this tree does not document (the public cut ships the video skills as stubs) has nothing to exempt.
    assert used == present, f"stale exemptions (the command passes now): {present - used}"


# --- the moved entry points: allowed hosted, and the same tool as the file they replace ---------


@pytest.mark.parametrize(
    "cmd",
    [
        "uv run python -m gtm_core.outreach_lint --list-rules content/demo/prospects/evals/rules.txt",
        "uv run python -m gtm_core.outreach_lint render content/demo/prospects/sequences/spec.md "
        "--csv content/demo/prospects/sequences/ready-to-load.csv --signoff Dana "
        "--json content/demo/prospects/evals/qa/s1-2026-11-17.json",
        "uv run python -m gtm_core.outreach_lint pack content/demo/prospects/sequences/pack.md "
        "--profile demo --ban-file profiles/demo/knowledge/voice-bans.txt",
        "uv run python -m gtm_core.content_lint content/demo/assets/item-1.asset.json "
        "--ban-file profiles/demo/knowledge/voice-bans.txt",
        "uv run python plugin/skills/account-dossier/scripts/render_dossier_pydocx.py "
        "content/demo/accounts/northwind/dossier-spec.json content/demo/accounts/northwind/d.docx",
    ],
)
def test_the_replacement_commands_run_hosted(hosted, cmd):
    assert _hosted_ok(cmd, hosted), refusal("Bash", {"command": cmd}, hosted)


@pytest.mark.parametrize(
    "cmd",
    [
        "uv run python tests/linter/outreach_linter.py --list-rules content/demo/rules.txt",
        "uv run python3 tests/linter/content_linter.py content/demo/assets/a.asset.json",
        "uv run python scripts/render_dossier_pydocx.py content/demo/a.json content/demo/a.docx",
    ],
)
def test_the_old_file_path_commands_stay_refused_hosted(hosted, cmd):
    """The fix is the module name, not a widened path rule: the old spellings are still refused."""
    assert not _hosted_ok(cmd, hosted)


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(  # noqa: S603 — fixed interpreter, repo modules, test-owned files
        [sys.executable, *args], cwd=REPO, capture_output=True, text=True, timeout=120, check=False
    )


def test_outreach_lint_module_is_the_same_tool_as_the_script(tmp_path):
    via_module, via_script = tmp_path / "m.txt", tmp_path / "s.txt"
    m = _run("-m", "gtm_core.outreach_lint", "--list-rules", str(via_module))
    s = _run("gtm_core/linters/outreach_linter.py", "--list-rules", str(via_script))
    assert m.returncode == s.returncode == 0, (m.stderr, s.stderr)
    assert via_module.read_text() == via_script.read_text()
    assert via_module.read_text().strip(), "the rule inventory is empty"


def test_content_lint_module_is_the_same_tool_as_the_script(tmp_path):
    asset = tmp_path / "item.asset.json"
    asset.write_text('{"platform": "linkedin", "body": "A short fictional post about build logs."}')
    m = _run("-m", "gtm_core.content_lint", str(asset))
    s = _run("-m", "gtm_core.linters.content_linter", str(asset))
    assert (m.returncode, m.stdout) == (s.returncode, s.stdout), (m.stderr, s.stderr)
