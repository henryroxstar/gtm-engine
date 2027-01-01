"""HS-T4 (PRD-086 HS-R1 item 3): every command a pack-reachable skill documents is ``allow`` under a
hosted confinement, or is a reviewed exemption.

The positive corpus is the only thing that can show a hosted rule breaking a skill. The oracle is the
skills' own documentation:

* the skill set is DERIVED at test time from ``packs/*/graphs/*.toml`` (every node's ``skill``), never a
  hand list;
* every logical command of their generated ``SKILL.md`` counts, from tagged shell fences (the shipped
  corpus test's own extraction, ``tests/lint/test_skill_command_corpus.py``) and from untagged fences whose
  first token is a program (review QA-7);
* one fixed placeholder table is applied first (:data:`PLACEHOLDERS`).

The commands refused BEFORE this PRD (PRD §1.4 M8) sit in ``fixtures/hosted_skill_command_exemptions.toml``
with a reason each. Its membership must be a SUBSET of its committed baseline
(``hosted_skill_command_exemptions.baseline``), so an entry cannot be swapped for another (review ST-5),
and no entry may be a command this PRD's rules refuse (``agent.hosted_shell``).
"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

import pytest

from agent.hosted_shell import hosted_refusal
from agent.path_confinement import Confinement, prepare_workspace_cwd, refusal
from agent.permissions import classify_tool
from tests.lint.test_skill_command_corpus import _FENCE_RE, _QUOTE_RE, SHELL_LANGS, _commands

REPO = Path(__file__).resolve().parents[2]
FIXTURES = Path(__file__).parent / "fixtures"
EXEMPTIONS = FIXTURES / "hosted_skill_command_exemptions.toml"
BASELINE = FIXTURES / "hosted_skill_command_exemptions.baseline"

#: Applied before classifying, longest key first; any other ``<placeholder>`` becomes ``acme``.
PLACEHOLDERS = {
    "<active>": "acme",
    "<profile>": "acme",
    "<slug>": "northwind-demo",
    "<account-slug>": "northwind-demo",
    "<run-id>": "run-0001",
    "<path>": "content/acme/notes.md",
    "<file>": "content/acme/notes.md",
}
_PLACEHOLDER = re.compile(r"<[A-Za-z][A-Za-z0-9_ .:/|-]*>")
#: An untagged fence counts when its first command starts with one of these (the M7 census's programs).
PROGRAMS = frozenset(
    "uv python python3 grep egrep pdftoppm echo wc sort awk sed soffice node jq cat ls mkdir cd "
    "date head tail find cp mv printf test".split()
)


def pack_skills() -> list[str]:
    """Every skill a pack graph names."""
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


def _blocks(text: str):
    """``(start, body, tagged)`` for every fence: tagged shell fences and untagged ones."""
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        opened = _FENCE_RE.match(lines[i])
        if opened is None:
            i += 1
            continue
        parts = opened.group("info").strip().lower().split()
        lang = parts[0] if parts else ""
        body, start = [], i + 2
        i += 1
        while i < len(lines):
            closer = _FENCE_RE.match(lines[i])
            if closer is not None and closer.group("info").strip() == "":
                break
            body.append(lines[i])
            i += 1
        i += 1
        if "interactive-only" in parts[1:] or (lang and lang not in SHELL_LANGS):
            continue
        if opened.group("quote"):
            body = [_QUOTE_RE.sub("", ln, count=1) for ln in body]
        yield start, body, bool(lang)


def _substitute(cmd: str) -> str:
    for key in sorted(PLACEHOLDERS, key=len, reverse=True):
        cmd = cmd.replace(key, PLACEHOLDERS[key])
    return _PLACEHOLDER.sub("acme", cmd)


def documented_commands(skills: list[str]):
    """``(rel_path, skill, line, command)`` for every logical command, placeholders substituted."""
    for skill in skills:
        skill_dir = REPO / "plugin" / "skills" / skill
        doc_paths = [
            skill_dir / "SKILL.md",
            *sorted(skill_dir.glob("references/**/*.md")),
        ]
        for path in doc_paths:
            if not path.exists():
                continue
            rel_path = path.relative_to(REPO)
            for start, body, tagged in _blocks(path.read_text(encoding="utf-8")):
                commands = list(_commands(body, start))
                if not tagged and not (commands and commands[0][1].split()[0] in PROGRAMS):
                    continue  # an untagged fence of output or prose
                for line_no, cmd in commands:
                    yield rel_path, skill, line_no, _substitute(cmd)


@pytest.fixture(scope="module")
def hosted(tmp_path_factory):
    repo = tmp_path_factory.mktemp("repo")
    (repo / "plugin" / "x").mkdir(parents=True)
    prepare_workspace_cwd("ws-acme", repo)
    c = Confinement.for_workspace("ws-acme", repo, profile_name="acme")
    (c.write_roots[0] / "acme").mkdir(parents=True, exist_ok=True)
    return c


def _exemptions() -> dict[tuple[str, str], str]:
    rows = tomllib.loads(EXEMPTIONS.read_text(encoding="utf-8"))["exemption"]
    return {(r["skill"], r["command"]): r["reason"] for r in rows}


def _baseline() -> set[tuple[str, str]]:
    """One ``<skill>\t<the command as a JSON string>`` line per committed member."""
    keys = set()
    for line in BASELINE.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            skill, _, command = line.partition("\t")
            keys.add((skill, json.loads(command)))
    return keys


def test_the_skill_set_is_derived_from_pack_graphs():
    skills = pack_skills()
    assert len(skills) >= 40, skills  # 44 on the baseline (PRD §1.4 M7)
    for skill in skills:
        assert (REPO / "plugin" / "skills" / skill / "SKILL.md").exists(), skill


def test_untagged_command_fences_are_included():
    text = "```\nuv run python -m gtm_core.paths\n```\n\n```\nCLAIM: an output sample\n```\n"
    found = [(start, tagged) for start, _, tagged in _blocks(text)]
    assert found == [(2, False), (6, False)]
    got = []
    for start, body, tagged in _blocks(text):
        commands = list(_commands(body, start))
        if not tagged and commands and commands[0][1].split()[0] in PROGRAMS:
            got += [cmd for _, cmd in commands]
    assert got == ["uv run python -m gtm_core.paths"]


def test_every_documented_pack_skill_command_is_allowed_hosted(hosted):
    exempt = _exemptions()
    refused = []
    for rel_path, skill, line, cmd in documented_commands(pack_skills()):
        if classify_tool("Bash", {"command": cmd}, confine=hosted) == "allow":
            continue
        if (skill, cmd) in exempt:
            continue
        why = refusal("Bash", {"command": cmd}, hosted)
        refused.append(f"{rel_path}:{line}: {why} {cmd[:120]}")
    assert not refused, "a hosted rule refuses a documented skill command:\n" + "\n".join(refused)


def test_the_exemption_list_is_a_subset_of_its_baseline(hosted):
    exempt = _exemptions()
    assert set(exempt) <= _baseline(), "an exemption that is not in the committed baseline"
    for (skill, cmd), reason in exempt.items():
        assert reason.strip(), (skill, cmd)
        assert hosted_refusal(cmd, hosted) is None, (
            f"{skill}: an exemption may never be a command this PRD's rules refuse: {cmd}"
        )
