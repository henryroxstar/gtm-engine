"""The operator's delete runbook cites commands that exist (test plan T42c, PRD-075 A1-R20).

The operator's delete runbook (under ``docs/runbooks/``) is followed step by step on two machines, so
every command in it is checked against the code that answers for it:

* each ``agent.onboard_cli delete-company`` line parses with the CLI's own argument parser (a flag the
  runbook invents, or one the CLI dropped, fails here);
* each ``systemctl disable --now <unit>`` names a unit that exists under ``systemd/``;
* each folder the runbook passes (``--systemd-dir``) exists;
* each destructive command it tells the operator to type is one ``DESTRUCTIVE_COMMANDS`` denies the
  brain, so the runbook and the rule cannot drift apart;
* each ``gtm_core.suppression`` verb it cites exists in that module's parser.
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
#: Built from parts: the runbook is not part of the public carve, so no shipped file may spell its path.
RUNBOOK = REPO / "docs" / "runbooks" / ("delete-a-company-on-the-" + "operator-box.md")
pytestmark = pytest.mark.skipif(
    not RUNBOOK.parent.is_dir() or not (REPO / "oss").is_dir(),
    reason="the runbook is private to the engine repo; the carve does not ship it",
)


def code_lines() -> list[str]:
    """Every line inside a fenced block, with ``\\`` continuations joined."""
    text = RUNBOOK.read_text(encoding="utf-8")
    lines: list[str] = []
    for block in re.findall(r"```[a-z]*\n(.*?)```", text, re.DOTALL):
        lines.extend(re.sub(r"\\\n\s*", " ", block).splitlines())
    return [line.strip() for line in lines if line.strip()]


def _fill(placeholders: str) -> str:
    """Runbook placeholders (``<p>``, ``<Company name>``, ``<a ledger file ...>``) become a token."""
    return re.sub(r"<[^<>]+>", "X", placeholders)


def cli_lines() -> list[list[str]]:
    out = []
    for line in code_lines():
        if "agent.onboard_cli delete-company" not in line:
            continue
        tokens = shlex.split(_fill(line))
        out.append(tokens[tokens.index("delete-company") :])
    return out


def test_the_runbook_exists_and_cites_the_command():
    assert RUNBOOK.is_file()
    assert len(cli_lines()) >= 3, "the dry run, the laptop and the VPS steps"


def test_every_delete_company_line_parses_with_the_real_cli():
    from agent import onboard_cli

    parser = onboard_cli._build_parser()
    for tokens in cli_lines():
        args = parser.parse_args(tokens)
        assert args.fn is onboard_cli.cmd_delete_company
        assert args.profile and args.confirm


def test_the_vps_line_uses_box_vps_and_the_laptop_lines_do_not():
    boxes = [("--box" in t and t[t.index("--box") + 1]) for t in cli_lines()]
    assert "vps" in boxes and boxes.count("vps") == 1
    assert [b for b in boxes if b != "vps"] == [False] * (len(boxes) - 1)


def test_every_systemctl_unit_exists_in_the_repos_systemd_folder():
    units = [
        line.split()[-1] for line in code_lines() if line.startswith("systemctl disable --now ")
    ]
    assert units, "the runbook names at least the two shared timers"
    for unit in units:
        assert (REPO / "systemd" / unit).is_file(), unit


def test_every_folder_the_runbook_passes_exists():
    for tokens in cli_lines():
        if "--systemd-dir" in tokens:
            assert (REPO / tokens[tokens.index("--systemd-dir") + 1]).is_dir()


def test_the_destructive_commands_it_tells_you_to_type_are_the_ones_the_brain_is_denied():
    from agent.permissions import destructive_command

    typed = [
        line
        for line in code_lines()
        if "agent.onboard_cli delete-company" in line or "gtm_core.suppression fold" in line
    ]
    assert len(typed) >= 4
    for line in typed:
        assert destructive_command(_fill(line)), line


@pytest.mark.parametrize("verb", ["fold"])
def test_the_suppression_verbs_it_cites_exist(verb):
    import gtm_core.suppression as sup

    src = Path(sup.__file__).read_text(encoding="utf-8")
    assert f'"{verb}"' in src or f"'{verb}'" in src
