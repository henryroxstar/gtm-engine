"""HS-T5 (PRD-086 HS-R2 item 1): an option that runs a program is refused on EVERY path, hosted or not,
in every spelling GNU accepts: a separate value, ``=value``, a glued short option, and an abbreviation.

Oracle: GNU's documented options for each program (coreutils ``split --filter=COMMAND``, ``sort
--compress-program=PROG``; GNU tar ``-F``/``--info-script``/``--new-volume-script``; diffutils ``sdiff``
and ``diff3 --diff-program=PROGRAM``), and getopt_long's rule that any unique prefix of a long option is
that option. The operator golden (``tests/agent/test_permissions_golden.py``) holds none of these.
"""

from __future__ import annotations

import pytest

from agent.path_confinement import Confinement, prepare_workspace_cwd
from agent.permissions import classify_tool

SPELLINGS = (
    # split --filter=COMMAND
    "split -l1 --filter=id content/acme/a.txt",
    "split -l1 --filter id content/acme/a.txt",
    "split -l1 --filt=id content/acme/a.txt",
    "split -l1 --f id content/acme/a.txt",
    # sort --compress-program=PROG
    "sort --compress-program=id content/acme/a.txt",
    "sort --compress-program id content/acme/a.txt",
    "sort -S1K --compress-prog=id content/acme/a.txt",
    "sort --co id content/acme/a.txt",
    # tar -F / --info-script / --new-volume-script
    "tar -F content/acme/x.sh -cf content/acme/o.tar content/acme/a.txt",
    "tar -Fcontent/acme/x.sh -cf content/acme/o.tar content/acme/a.txt",
    "tar -cF content/acme/x.sh -f content/acme/o.tar content/acme/a.txt",
    "tar cF content/acme/x.sh content/acme/a.txt",
    "tar --info-script=content/acme/x.sh -cf content/acme/o.tar content/acme/a.txt",
    "tar --info-script content/acme/x.sh -cf content/acme/o.tar content/acme/a.txt",
    "tar --info=content/acme/x.sh -cf content/acme/o.tar content/acme/a.txt",
    "tar --new-volume-script=content/acme/x.sh -cf content/acme/o.tar content/acme/a.txt",
    "tar --new-volume content/acme/x.sh -cf content/acme/o.tar content/acme/a.txt",
    # sdiff / diff3 --diff-program=PROGRAM
    "sdiff --diff-program=id content/acme/a.txt content/acme/b.txt",
    "sdiff --diff-program id content/acme/a.txt content/acme/b.txt",
    "sdiff --diff=id content/acme/a.txt content/acme/b.txt",
    "diff3 --diff-program=id content/acme/a.txt content/acme/b.txt content/acme/c.txt",
    "diff3 --d id content/acme/a.txt content/acme/b.txt content/acme/c.txt",
)

#: Same programs, options that run nothing: still allowed hosted.
CONTROLS = (
    "split -l1 content/acme/a.txt content/acme/part-",
    "sort -n -r content/acme/a.txt",
    "tar -cf content/acme/o.tar content/acme/a.txt",
    "sdiff content/acme/a.txt content/acme/b.txt",
    "diff3 content/acme/a.txt content/acme/b.txt content/acme/c.txt",
)


@pytest.fixture
def hosted(tmp_path, monkeypatch):
    monkeypatch.delenv("GTM_WORKSPACES_ROOT", raising=False)
    repo = tmp_path / "repo"
    (repo / "plugin" / "x").mkdir(parents=True)
    prepare_workspace_cwd("ws-acme", repo)
    c = Confinement.for_workspace("ws-acme", repo, profile_name="acme")
    (c.write_roots[0] / "acme").mkdir(parents=True, exist_ok=True)
    return c


@pytest.mark.parametrize("cmd", SPELLINGS)
def test_options_that_run_a_program_are_refused_on_every_path(hosted, cmd):
    assert classify_tool("Bash", {"command": cmd}) == "deny", f"operator path: {cmd}"
    assert classify_tool("Bash", {"command": cmd}, confine=hosted) == "deny", f"hosted: {cmd}"


@pytest.mark.parametrize("cmd", CONTROLS)
def test_the_same_programs_without_those_options_stay_allowed(hosted, cmd):
    assert classify_tool("Bash", {"command": cmd}, confine=hosted) == "allow", cmd
