"""Pre-A4 audit fix: indirect shell paths in ``agent/shell_paths.py`` and ``agent/shell_ledger.py``.

Verifies that modelled shell programs cannot bypass workspace confinement or ledger protection
by obtaining target paths indirectly from:
1. Listfiles or stdin (`--files-from`, `-T`, `--files0-from`, `-files0-from`, `zip -@`, `7z @list`, `cpio -o/-p`).
2. `_PATTERN_FIRST` file/exec/output flags (`--ignore-file`, `--exclude-from`, `jq -L/--rawfile/--slurpfile`, `rg --pre`, `gawk -o/-D/-p/-l`).
3. `sed` script file reads/writes (`r`, `R`, `w`, `W`, `s///w`) and `-e`/`--expression` `e` execution.
4. Glued `-o`/`-t`, `--file=`, `tar -C` in non-extract mode, and archive extraction sources/destinations.
"""

from __future__ import annotations

import os

import pytest

from agent.path_confinement import Confinement, refusal
from agent.permissions import classify_tool

WS = "dddddddd-dddd-dddd-dddd-dddddddddddd"


@pytest.fixture
def w(tmp_path, monkeypatch):
    monkeypatch.setenv("GTM_WORKSPACES_ROOT", str(tmp_path / "data" / "workspaces"))
    repo = tmp_path / "repo"
    for d in ("plugin", "packs", "schemas"):
        (repo / d).mkdir(parents=True)
    ws_root = tmp_path / "data" / "workspaces" / WS
    content = ws_root / "content"
    profiles = ws_root / "profiles"
    acme = content / "acme"
    (content / "_workspace").mkdir(parents=True)
    (acme / "scratch").mkdir(parents=True)
    (profiles / "acme").mkdir(parents=True)
    (profiles / "acme" / "PROFILE.md").write_text("# Profile\n")
    (acme / "notes.md").write_text("hello\n")
    (acme / "list.txt").write_text("/etc/passwd\n")
    (acme / "history.jsonl").write_text("{}\n")
    outside = tmp_path / "outside.tar"
    outside.write_text("")
    os.symlink(outside, acme / "outside_link.tar")
    return Confinement.for_workspace(WS, repo, profile_name="acme")


@pytest.mark.parametrize(
    "cmd",
    [
        # 1. Indirect listfile / stdin flags
        "tar -cf content/acme/scratch/out.tar -T content/acme/list.txt",
        "tar -cf content/acme/scratch/out.tar -Tcontent/acme/list.txt",
        "tar -cf content/acme/scratch/out.tar --files-from=content/acme/list.txt",
        "tar -cf content/acme/scratch/out.tar --files-from content/acme/list.txt",
        "rsync -a --files-from=content/acme/list.txt . content/acme/scratch/",
        "wc --files0-from=content/acme/list.txt",
        "du --files0-from=content/acme/list.txt",
        "sort --files0-from=content/acme/list.txt",
        "find content/acme -files0-from content/acme/list.txt",
        "zip content/acme/scratch/out.zip -@",
        "7z a content/acme/scratch/out.7z @content/acme/list.txt",
        "7z a content/acme/scratch/out.7z -i@content/acme/list.txt",
        "cpio -o < content/acme/list.txt > content/acme/scratch/out.cpio",
        "cpio -p content/acme/scratch < content/acme/list.txt",
        # 2. _PATTERN_FIRST file/exec/output options
        "rg --ignore-file /etc/passwd pat content/acme/notes.md",
        "rg --ignore-file=/etc/passwd pat content/acme/notes.md",
        "grep --exclude-from /etc/passwd pat content/acme/notes.md",
        "grep --exclude-from=/etc/passwd pat content/acme/notes.md",
        "ag --path-to-ignore /etc/passwd pat content/acme/notes.md",
        "jq -L /etc '.foo' content/acme/notes.md",
        "jq -L/etc '.foo' content/acme/notes.md",
        "jq --library-path /etc '.foo' content/acme/notes.md",
        "jq --rawfile v /etc/passwd '.foo' content/acme/notes.md",
        "jq --slurpfile v /etc/passwd '.foo' content/acme/notes.md",
        "jq --argfile v /etc/passwd '.foo' content/acme/notes.md",
        "rg --pre /bin/sh pat content/acme/notes.md",
        "rg --pre=/bin/sh pat content/acme/notes.md",
        "gawk -o content/acme/history.jsonl '{print}' content/acme/notes.md",
        "gawk -ocontent/acme/history.jsonl '{print}' content/acme/notes.md",
        "gawk --pretty-print=content/acme/history.jsonl '{print}' content/acme/notes.md",
        "gawk -D content/acme/history.jsonl '{print}' content/acme/notes.md",
        "gawk -p content/acme/history.jsonl '{print}' content/acme/notes.md",
        "gawk -l filefuncs '{print}' content/acme/notes.md",
        # 3. sed script file reads/writes
        "sed '1r /etc/passwd' content/acme/notes.md",
        "sed '1R /etc/passwd' content/acme/notes.md",
        "sed -e '1r /etc/passwd' content/acme/notes.md",
        "sed 'w profiles/acme/PROFILE.md' content/acme/notes.md",
        "sed 'W /tmp/out.txt' content/acme/notes.md",
        "sed 's/hello/world/w profiles/acme/PROFILE.md' content/acme/notes.md",
        "sed 's/hello/world/w content/acme/history.jsonl' content/acme/notes.md",
        # 4. Glued short flags, --file=, tar -C in create mode, archive extraction
        "sort -ocontent/acme/history.jsonl content/acme/notes.md",
        "cp -tcontent/_workspace content/acme/notes.md",
        "tar --file=content/acme/history.jsonl -c content/acme/notes.md",
        "tar -cf content/acme/scratch/out.tar -C /etc passwd",
        "tar -cf content/acme/scratch/out.tar --directory=/etc passwd",
        "tar -xf content/acme/outside_link.tar -C content/acme/scratch",
        "tar --file=/etc/outside.tar -xf -C content/acme/scratch",
        "tar -xf /etc/outside.tar -C /tmp",
    ],
)
def test_indirect_shell_paths_are_refused(w, cmd):
    assert refusal("Bash", {"command": cmd}, w) is not None, f"expected refusal for: {cmd}"


@pytest.mark.parametrize(
    "cmd",
    [
        "sed -e '1e id' content/acme/notes.md",
        "sed -e1e id content/acme/notes.md",
        "sed --expression='1e id' content/acme/notes.md",
        "sed -e 's/a/b/e' content/acme/notes.md",
    ],
)
def test_sed_dash_e_exec_is_denied_or_refused(w, cmd):
    denied = classify_tool("Bash", {"command": cmd}) == "deny"
    refused = refusal("Bash", {"command": cmd}, w) is not None
    assert denied or refused, f"expected deny or refusal for: {cmd}"


def test_allowed_controls_still_pass(w):
    """Legitimate commands on confined workspace files remain allowed."""
    for cmd in (
        "rg --ignore-file content/acme/notes.md pat content/acme/notes.md",
        "jq --rawfile v content/acme/notes.md '.foo' content/acme/notes.md",
        "sed 's/hello/world/w content/acme/scratch/out.md' content/acme/notes.md",
        "sort -o content/acme/scratch/sorted.md content/acme/notes.md",
        "sort -ocontent/acme/scratch/sorted.md content/acme/notes.md",
    ):
        assert refusal("Bash", {"command": cmd}, w) is None, f"unexpected refusal for: {cmd}"


# ── PRD-086 HS-R3 (PRD-082 DD-R1 absorbed, 086-D1): the tenancy binding ────────────────────────────

TENANCY_NAMES = (
    "GTM_CONTENT_ROOT",
    "GTM_PROFILES_ROOT",
    "GTM_WORKSPACE_ID",
    "GTM_WORKSPACES_ROOT",
    "WORKSPACE_ID",
    "ACTIVE_PROFILE",
)
TENANCY = "tenancy_binding_refused"
CANDIDATES = ("", " ", '""', "''", "$X", "${X}", "%X%", "  $HOME/x", "content/acme", "ws-other")


def _reason(w, cmd: str):
    found = refusal("Bash", {"command": cmd}, w)
    return found[0] if found else None


def test_tenancy_blank_values_follow_the_reader(w, monkeypatch):
    """HS-T9 (PRD-082 T1a). Oracle: ``gtm_core.paths.clean_env_var`` selects the blank set."""
    from gtm_core.paths import clean_env_var

    blank = []
    for value in CANDIDATES:
        monkeypatch.setenv("GTM_TEST_PROBE", value)
        if clean_env_var("GTM_TEST_PROBE") is None:
            blank.append(value)
    assert {"", " ", '""', "$X", "%X%"} <= set(blank) and "content/acme" not in blank
    for name in TENANCY_NAMES:
        for value in blank:
            cmd = (
                f"{name}={value!r} python -m gtm_core.paths"
                if value.strip()
                else f"{name}= python -m gtm_core.paths"
            )
            assert classify_tool("Bash", {"command": cmd}, confine=w) == "deny", cmd
            assert _reason(w, cmd) == TENANCY, cmd


@pytest.mark.parametrize(
    "form",
    [
        "unset GTM_CONTENT_ROOT",
        "unset -v GTM_PROFILES_ROOT",
        "GTM_CONTENT_ROOT= python -m gtm_core.paths",
        "export GTM_CONTENT_ROOT=",
        "declare -x WORKSPACE_ID=",
        "typeset GTM_PROFILES_ROOT=",
        "readonly GTM_CONTENT_ROOT=",
        "local GTM_CONTENT_ROOT=",
        "env -u GTM_CONTENT_ROOT python -m gtm_core.paths",
        "printf -v GTM_CONTENT_ROOT ''",
        "read GTM_CONTENT_ROOT < content/acme/notes.md",
        "mapfile -t GTM_CONTENT_ROOT < content/acme/notes.md",
        "for GTM_CONTENT_ROOT in x; do echo; done",
        "select GTM_CONTENT_ROOT in x; do echo; done",
        "getopts ab GTM_CONTENT_ROOT",
        "GTM_CONTENT_ROOT+=x python -m gtm_core.paths",
        "declare -n R=GTM_CONTENT_ROOT",
        "builtin unset GTM_CONTENT_ROOT",
        "command export GTM_CONTENT_ROOT=",
    ],
)
def test_tenancy_write_forms_are_refused(w, form):
    """HS-T10 (PRD-082 T1b's eight forms, plus the forms HS-R3 item 1 lists)."""
    assert classify_tool("Bash", {"command": form}, confine=w) == "deny", form
    assert _reason(w, form) == TENANCY, form


@pytest.mark.parametrize(
    "form",
    [
        'export "$N"=x',
        'printf -v "$N" x',
        'read "$N" < content/acme/notes.md',
        "unset $N",
        "declare ${N}=1",
    ],
)
def test_a_write_whose_name_is_an_expansion_is_refused(w, form):
    """HS-T10: a name the text does not give is refused, fail closed (review QA-5)."""
    assert classify_tool("Bash", {"command": form}, confine=w) == "deny", form


def test_tenancy_alias_rebind_and_name_set(w):
    """HS-T11 (PRD-082 T1c)."""
    from agent.hosted_shell import TENANCY_NAMES as TABLE

    assert sorted(TABLE) == sorted(TENANCY_NAMES)
    for cmd in ("WORKSPACE_ID= python -m gtm_core.paths", "unset WORKSPACE_ID"):
        assert _reason(w, cmd) == TENANCY, cmd
    other = "eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee"
    assert _reason(w, f"GTM_WORKSPACE_ID={other} python -m gtm_core.paths") == TENANCY
    assert _reason(w, f"GTM_WORKSPACES_ROOT={w.cwd} python -m gtm_core.paths") == TENANCY
    # Since the 2026-11-17 audit (RT-F2) its own binding is refused too: a hosted shell writes no
    # tenancy name, so the engine's roots always come from the session.
    assert _reason(w, f"GTM_WORKSPACE_ID={WS} python -m gtm_core.paths") == TENANCY
    assert _reason(w, f"GTM_WORKSPACES_ROOT={w.cwd.parent} python -m gtm_core.paths") == TENANCY


def test_env_u_and_indirect_refused_for_the_tenancy_reason(w):
    """HS-T14 (PRD-082 T1f): the tenancy reason, not ``path_unresolvable``."""
    for cmd in (
        "env -u GTM_CONTENT_ROOT python -m gtm_core.paths",
        "env -uGTM_PROFILES_ROOT python -m gtm_core.paths",
        "GTM_CONTENT_ROOT=$INDIRECT python -m gtm_core.paths",
        'GTM_PROFILES_ROOT="${INDIRECT}" python -m gtm_core.paths',
    ):
        assert _reason(w, cmd) == TENANCY, cmd
