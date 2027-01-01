"""PRD-075 A1 Cut 3 / carried-forward D9: a hosted run's SHELL cannot change the ledger class.

Cut 0a stopped Write/Edit and a shell command naming ONE ledger file. A hosted run's Bash could still
change a ledger without ever spelling its name: ``sed -i`` on a glob, ``find ... -delete`` or ``-exec``
over the folder, ``mv`` of the folder (or of the ledger away), ``cp``/``ln`` that overwrites it from a
directory destination or hard-links it, ``tee``/``>``/``truncate`` through a glob or a brace list, an
in-place ``awk``, an archive extracted over it. The ledger class is: ``suppression.csv`` (and its
``.suppression.lock``, ``.suppression-folded``, ``*.folding`` and ``.pool/.snapshots/`` siblings),
anything under ``_workspace/`` or ``_system/``, the audit trail ``history.jsonl``,
``costs.jsonl``, ``denials.jsonl``, ``dispatch-intents.jsonl``, and the DNC cache ``dnc-emails.json``.

Every refusal has a planted ALLOWED control on the same verb, so a refusal cannot be a policy that
denies the verb outright (the second half of the file).

Since the PRD-086 audit (2026-11-17) a hosted run refuses some of these forms earlier, for their own
reason: every archive extraction and link (``archive_or_link_refused``), an awk/sed program the command
does not show (``program_text_unreadable``), arithmetic over a name (``credential_read_refused``). The
ledger guard is still the path layer's (``shell_paths.bash_refusal``), the one a confined run without a
workspace (the operator's ``spec_regen``) meets, so the ledger reason is asserted on that layer and the
hosted decision is asserted ``deny``; a control the hosted rules now refuse is listed in
:data:`HOSTED_REFUSED`, with the reason it is refused for.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from agent.path_confinement import LEDGER, UNRESOLVABLE, Confinement, refusal
from agent.permissions import classify_tool
from agent.shell_paths import bash_refusal

WS = "cccccccc-cccc-cccc-cccc-cccccccccccc"


@pytest.fixture
def w(tmp_path, monkeypatch):
    monkeypatch.setenv("GTM_WORKSPACES_ROOT", str(tmp_path / "data" / "workspaces"))
    repo = tmp_path / "repo"
    for d in ("plugin", "packs", "schemas"):
        (repo / d).mkdir(parents=True)
    content = tmp_path / "data" / "workspaces" / WS / "content"
    acme = content / "acme"
    pool = acme / "prospects" / "sequences" / ".pool"
    (pool / ".snapshots").mkdir(parents=True)
    (content / "_workspace").mkdir()
    (content / "_system").mkdir()
    (acme / "accounts" / "example-co").mkdir(parents=True)
    (acme / "scratch").mkdir()
    (acme / "fake").mkdir()
    ledgers = {
        pool / "suppression.csv": "email,reason\nperson@example.test,dnc-optout\n",
        pool / ".suppression.lock": "",
        pool / "suppression.csv.folding": "email\n",
        pool / ".snapshots" / "suppression-folded-1.csv": "email\n",
        content / "_workspace" / "suppression.csv": "email,reason\n",
        content / "_system" / "history.jsonl": "{}\n",
        acme / "history.jsonl": "{}\n",
        acme / "costs.jsonl": "{}\n",
        acme / "denials.jsonl": "{}\n",
    }
    ordinary = {
        pool / "master-list.csv": "name\n",
        acme / "notes.md": "notes\n",
        acme / "accounts" / "example-co" / "brief.md": "brief\n",
        acme / "scratch" / "one.tmp": "x\n",
        acme / "scratch" / "keep.md": "x\n",
        acme / "fake" / "suppression.csv": "email,reason\n",  # a lookalike in a tenant's own folder
        acme / "x.tar": "",
        acme / "x.zip": "",
    }
    for path, text in {**ledgers, **ordinary}.items():
        path.write_text(text)
    os.symlink(acme / "history.jsonl", acme / "hl")  # a symlink to a ledger, inside the tree
    return type(
        "W",
        (),
        {
            "c": str(content),
            "acme": str(acme),
            "pool": str(pool),
            "confine": Confinement.for_workspace(WS, repo, profile_name="acme"),
            "content": content,
        },
    )


def _why(w, command: str):
    return refusal("Bash", {"command": command}, w.confine)


def _fmt(w, template: str) -> str:
    return template.format(c=w.c, acme=w.acme, pool=w.pool)


def _denied_as_ledger(w, template: str) -> None:
    command = _fmt(w, template)
    got = bash_refusal(
        command, w.confine
    )  # the path layer's ledger guard (see the module docstring)
    assert got is not None and got[0] == LEDGER, f"{command!r} -> {got}"
    assert classify_tool("Bash", {"command": command}, confine=w.confine) == "deny"


#: Controls the PRD-086 audit's hosted rules now refuse, with the reason (the path layer still allows
#: them, which :func:`_allowed_by_the_ledger_guard` checks).
HOSTED_REFUSED = {
    "awk -i inplace {{print}} {acme}/notes.md": "program_text_unreadable",
    "rsync -a {acme}/accounts/ {acme}/accounts-copy/": "archive_or_link_refused",
    "ln -s {acme}/notes.md {acme}/notes-link": "archive_or_link_refused",
    "tar xf {acme}/x.tar -C {acme}/scratch": "archive_or_link_refused",
    "unzip {acme}/x.zip -d {acme}/scratch": "archive_or_link_refused",
    "ln -s {acme}/scratch {acme}/s2 && ls {acme}/s2": "archive_or_link_refused",
    "ln -s {acme}/scratch {acme}/s2 && cat {acme}/s2/keep.md": "archive_or_link_refused",
    "rsync -a --delete {acme}/accounts/ {acme}/accounts-copy/": "archive_or_link_refused",
    "7z x {acme}/x.zip -o{acme}/scratch": "archive_or_link_refused",
    "cd {acme}/scratch && cpio -idv < {acme}/x.tar": "archive_or_link_refused",
}


def _allowed_by_the_ledger_guard(w, template: str) -> None:
    command = _fmt(w, template)
    assert bash_refusal(command, w.confine) is None, (
        f"{command!r} -> {bash_refusal(command, w.confine)}"
    )
    if template in HOSTED_REFUSED:
        assert _why(w, command)[0] == HOSTED_REFUSED[template], command
        assert classify_tool("Bash", {"command": command}, confine=w.confine) == "deny"
        return
    assert _why(w, command) is None, f"{command!r} -> {_why(w, command)}"
    assert classify_tool("Bash", {"command": command}, confine=w.confine) == "allow"


# ── one test per verb family: the denied call is denied ──────────────────────────────────────────


@pytest.mark.parametrize(
    "template",
    [
        "sed -i s/a/b/ {pool}/suppression.csv",
        "sed -i s/a/b/ {pool}/*.csv",  # a glob over the ledger's folder
        "sed -i s/a/b/ {acme}/*.jsonl",  # the audit trail, by glob
        "sed -i s/a/b/ {c}/*/history.jsonl",  # a wildcard folder
        "sed -i s/a/b/ {acme}/{{history,costs}}.jsonl",  # a brace list
        "sed --in-place=.bak s/a/b/ {acme}/denials.jsonl",
        "cd {pool} && sed -i s/a/b/ *.csv",  # relative to a cd
        "cd {acme} && sed -i s/a/b/ ./*.jsonl",
        "sed -i s/a/b/ {acme}/hl",  # a symlink that resolves to a ledger
        "awk -i inplace {{print}} {pool}/suppression.csv",  # gawk in place
        "gawk -i inplace {{print}} {acme}/*.jsonl",
        "ed {acme}/history.jsonl",
    ],
)
def test_sed_awk_ed_in_place_are_refused(w, template):
    _denied_as_ledger(w, template)


@pytest.mark.parametrize(
    "template",
    [
        "find {acme} -name history.jsonl -delete",
        "find {acme}/prospects -type f -delete",  # no name filter: the folder holds a ledger
        "find {pool} -delete",
        "find {c} -name suppression.csv -exec mv {{}} {acme}/bk \\;",
        "find {acme} -name '*.jsonl' -exec truncate -s 0 {{}} +",
        "find {c} -name '_workspace' -delete",
        "find {acme} -type f -execdir tee {{}} \\;",
    ],
)
def test_find_delete_and_exec_are_refused(w, template):
    _denied_as_ledger(w, template)


@pytest.mark.parametrize(
    "template",
    [
        "mv {pool}/suppression.csv {acme}/x.csv",  # the ledger moved away
        "mv {acme}/notes.md {pool}/suppression.csv",  # something moved over it
        "mv {pool} {acme}/old-pool",  # the folder
        "mv {acme}/prospects {acme}/p2",  # an ancestor of the folder
        "mv {c}/_workspace {acme}/ws",
        "mv {acme}/*.jsonl {acme}/scratch/",  # a glob over the audit trail
        "mv {acme}/fake/suppression.csv {pool}/",  # a ledger-named file into the ledger's folder
        "cd {acme} && mv history.jsonl scratch/h",
    ],
)
def test_mv_onto_or_from_a_ledger_or_its_folder_is_refused(w, template):
    _denied_as_ledger(w, template)


@pytest.mark.parametrize(
    "template",
    [
        "cp {acme}/notes.md {pool}/suppression.csv",
        "cp {acme}/fake/suppression.csv {pool}/",  # a directory destination: lands as the ledger
        "cp {acme}/fake/*.csv {pool}/",
        "cp -r {acme}/fake {acme}/prospects/sequences/",  # a tree that carries a ledger-named file
        "cp -l {acme}/history.jsonl {acme}/h2",  # a hard link is the same inode
        "cp --link {acme}/costs.jsonl {acme}/c2",
        "rsync -a {acme}/fake/ {pool}/",
    ],
)
def test_cp_rsync_install_over_a_ledger_are_refused(w, template):
    _denied_as_ledger(w, template)


def test_install_over_a_ledger_is_refused_as_a_program_hosted_runs_do_not_use(w):
    """PRD-086 HS-R2 item 4: a hosted run refuses ``install`` before the ledger question is asked."""
    command = _fmt(w, "install {acme}/notes.md {pool}/suppression.csv")
    assert _why(w, command)[0] == "program_not_for_hosted_runs"
    assert classify_tool("Bash", {"command": command}, confine=w.confine) == "deny"


@pytest.mark.parametrize(
    "template",
    [
        "ln -sfn {acme}/scratch {pool}",  # the folder replaced by a link
        "ln {acme}/history.jsonl {acme}/h2",  # a hard link to a ledger
        "ln -sf {acme}/scratch {c}/_workspace",
        "ln -s {acme}/notes.md {pool}/suppression.csv",
        "ln -s {acme}/history.jsonl {acme}/ledger-link",  # a link to a ledger is a way to write it
    ],
)
def test_ln_onto_or_from_a_ledger_or_its_folder_is_refused(w, template):
    _denied_as_ledger(w, template)


@pytest.mark.parametrize(
    "template",
    [
        "echo x | tee {pool}/suppression.csv",
        "echo x | tee -a {acme}/*.jsonl",
        "echo x | tee {acme}/{{history,costs}}.jsonl",
        "echo x >> {acme}/history.jsonl",
        "echo x > {c}/_workspace/suppression.csv",
        ": > {acme}/costs.jsonl",
        "echo x >> {acme}/*.jsonl",
        "echo x >> {acme}/hl",  # through a symlink
        "truncate -s 0 {acme}/history.jsonl",
        "truncate -s 0 {acme}/*.jsonl",
        "sort -o {acme}/history.jsonl {acme}/history.jsonl",
        "touch {pool}/.suppression.lock",
        "echo x > {pool}/suppression.csv.folding",
        "echo x > {pool}/.snapshots/suppression-folded-2.csv",
    ],
)
def test_tee_redirects_and_truncate_are_refused(w, template):
    _denied_as_ledger(w, template)


@pytest.mark.parametrize(
    "template",
    [
        "tar xf {acme}/x.tar -C {acme}/prospects",
        "tar -xf {acme}/x.tar --directory={pool}",
        "unzip {acme}/x.zip -d {acme}/prospects",
        "unzip -o {acme}/x.zip -d {c}",
        "python -m json.tool {acme}/notes.md {acme}/history.jsonl",
        "uv run python -m json.tool {acme}/notes.md {pool}/suppression.csv",
    ],
)
def test_archive_extraction_and_python_module_writes_are_refused(w, template):
    _denied_as_ledger(w, template)


def test_python_zipfile_is_refused_before_the_ledger_layer_sees_it(w):
    """A hosted run's ``python -m`` is an allowlist (agent/script_exec.py), and ``zipfile`` is not on it:
    the call is denied as an unlisted module, a stronger floor than the ledger-class refusal it used to
    reach. ``json.tool``, which IS on the allowlist, stays refused as a ledger write in the test above."""
    command = _fmt(w, "python -m zipfile -e {acme}/x.zip {acme}/prospects")
    assert _why(w, command) is not None
    assert classify_tool("Bash", {"command": command}, confine=w.confine) == "deny"


def test_a_variable_or_substitution_in_the_target_is_refused_not_guessed(w):
    for cmd in (
        f'F={w.pool}/suppression.csv; sed -i s/a/b/ "$F"',
        f"D={w.acme}; sed -i s/a/b/ $D/*.jsonl",
        f"echo x >> $(echo {w.acme}/history.jsonl)",
        f"mv $SRC {w.acme}/x",
    ):
        got = bash_refusal(cmd, w.confine)
        assert got is not None and got[0] == UNRESOLVABLE, f"{cmd!r} -> {got}"
        assert classify_tool("Bash", {"command": cmd}, confine=w.confine) == "deny"


def test_dd_and_inline_python_never_reach_the_path_check(w):
    """``dd`` and ``python -c`` / ``python -`` are denied outright by the base policy, so they have
    no path rule to bypass; a planted script in the tenant's own tree is refused as an exec."""
    for cmd in (
        f"dd if=/dev/zero of={w.acme}/history.jsonl",
        f"python -c \"open('{w.acme}/history.jsonl','w')\"",
        f"uv run python -c \"open('{w.acme}/history.jsonl','w')\"",
        "python - <<'EOF'\nopen('x','w')\nEOF",
    ):
        assert classify_tool("Bash", {"command": cmd}, confine=w.confine) == "deny", cmd
    script = Path(w.acme) / "scratch" / "x.py"
    script.write_text("open('history.jsonl','w')\n")
    got = _why(w, f"python {script}")
    assert got is not None and got[0] == "writable_script_exec_refused"


# ── the controls: an ordinary command on an ordinary content file is allowed ─────────────────────


@pytest.mark.parametrize(
    "template",
    [
        "sed -i s/a/b/ {acme}/notes.md",
        "sed -i s/a/b/ {acme}/*.md",
        "sed -i s/a/b/ {acme}/accounts/*/brief.md",
        "sed -i s/a/b/ {pool}/master-list.csv",  # a build output beside the ledger
        "cd {acme} && sed -i s/a/b/ notes.md",
        "awk -i inplace {{print}} {acme}/notes.md",
        "find {acme}/scratch -name '*.tmp' -delete",
        "find {acme} -name '*.tmp' -delete",  # an ancestor of ledgers, but no ledger can match
        "find {acme}/accounts -type f -delete",
        "find {acme} -name '*.md' -exec sed -i s/a/b/ {{}} +",
        "mv {acme}/notes.md {acme}/notes2.md",
        "mv {acme}/scratch {acme}/scratch2",
        "mv {acme}/scratch/*.tmp {acme}/accounts/",
        "cp {acme}/notes.md {acme}/copy.md",
        "cp {acme}/notes.md {pool}/notes-copy.md",  # a new file in the ledger's folder
        "cp {acme}/notes.md {pool}/",
        "cp {acme}/history.jsonl {acme}/hist-copy.jsonl",  # a plain copy is a read
        "cp -r {acme}/accounts {acme}/accounts-copy",
        "cp -r {acme}/scratch {acme}/scratch-copy",
        "rsync -a {acme}/accounts/ {acme}/accounts-copy/",
        "ln -s {acme}/notes.md {acme}/notes-link",
        # (a link TO a ledger is refused now: the re-audit wrote through one, see the end of the file)
        "echo x | tee {acme}/notes.md",
        "echo x | tee -a {acme}/accounts/example-co/brief.md",
        "echo x >> {acme}/notes.md",
        "echo x > {acme}/scratch/new.tmp",
        ": > {acme}/notes.md",
        "truncate -s 0 {acme}/notes.md",
        "touch {acme}/notes.md",
        "tar xf {acme}/x.tar -C {acme}/scratch",
        "unzip {acme}/x.zip -d {acme}/scratch",
        "unzip -l {acme}/x.zip",
        "python -m json.tool {acme}/notes.md {acme}/scratch/out.json",
        # reading is untouched, ledgers included
        "cat {acme}/history.jsonl",
        "grep -c x {pool}/suppression.csv",
        "wc -l {acme}/*.jsonl",
        "head -n 3 {c}/_workspace/suppression.csv",
        "ls -la {pool}",
        "find {pool} -name '*.csv'",
        "sort {acme}/history.jsonl",
        "sed -n 1p {acme}/history.jsonl",
        "mv {acme}/scratch/keep.md {acme}/scratch/keep2.md",
    ],
)
def test_ordinary_commands_on_ordinary_content_stay_allowed(w, template):
    _allowed_by_the_ledger_guard(w, template)


def test_the_guard_names_agree_with_the_writer_that_owns_them():
    """The opt-out writer owns the lock, fold marker and fold suffix names; the guard repeats them
    (it must not import ``gtm_core.suppression`` at policy time), so a rename there fails here."""
    from agent import ledger_guard
    from gtm_core import suppression

    assert suppression.LOCK_NAME in ledger_guard.LEDGER_FILE_NAMES
    assert suppression.FOLD_MARKER in ledger_guard.LEDGER_FILE_NAMES
    assert suppression.FOLDING_SUFFIX == ledger_guard.FOLDING_SUFFIX


def test_a_glob_too_large_to_check_fails_closed(w, monkeypatch):
    from agent import ledger_guard

    monkeypatch.setattr(ledger_guard, "_MATCH_CAP", 1)
    got = _why(w, f"sed -i s/a/b/ {w.acme}/*")  # many matches: over the cap
    assert got is not None and got[0] == LEDGER


# ── the independent re-audit of the shell layer: what it still wrote through ───────────────────────
#
# The re-audit planted a ledger-class file in a scratch workspace tree, ran each command below through
# the real headless callback and kept the ones that were allowed AND changed or removed a ledger. They
# are a symbolic link made and written in one command line, the order of a ``find``'s tests and
# actions, writers the model did not list (compressors, ``zip -m``, ``uniq``'s second operand, ``git
# diff --output``, a ``sed`` ``w`` command, an ``awk`` redirect, ``rsync --delete``), a file name in
# another case on a case-insensitive file system, and a program nobody modelled handed a ledger.


@pytest.mark.parametrize(
    "template",
    [
        "ln -s {pool}/suppression.csv {acme}/lnk",
        "ln -sf {acme}/history.jsonl {acme}/lnk",
        "ln -sfn {pool} {acme}/p2",  # a folder that holds a ledger
        "ln -s {acme}/prospects {acme}/p2",
        "ln -s {c}/_workspace {acme}/w",
        "ln -s {c}/_system {acme}/sy",
        "cp -s {pool}/suppression.csv {acme}/lnk",
        "cp --symbolic-link {acme}/history.jsonl {acme}/lnk",
        "cd {acme} && ln -s history.jsonl h && echo x >> h",
        "cd {acme} && ln -s prospects p2; sed -i s/b/X/ p2/*",
        "cd {acme} && ln -s ../_workspace w; cp notes.md w/other.json",
        "cd {pool} && ln -s suppression.csv l && echo x > l",
        "cd {acme} && ln -s prospects/sequences/.pool/suppression.csv lnk; tee lnk <<< x",
    ],
)
def test_a_symbolic_link_to_a_ledger_or_its_folder_is_refused(w, template):
    _denied_as_ledger(w, template)


@pytest.mark.parametrize(
    "template",
    [
        # the target holds no ledger today, but the link is WRITTEN in the same command line
        "ln -s {acme}/scratch {acme}/s2; echo x > {acme}/s2/new.tmp",
        "ln -s {acme}/notes.md {acme}/nl; echo x >> {acme}/nl",
        "ln -s {acme}/scratch {acme}/s2 && cp {acme}/notes.md {acme}/s2/",
        "ln -s {acme}/scratch {acme}/s2 && mv {acme}/notes.md {acme}/s2/",
        "ln -s {acme}/scratch {acme}/s2 && touch {acme}/s2/suppression.csv",
        "ln -s {acme}/scratch {acme}/s2; echo x | tee {acme}/s2/a.txt",
        "cd {acme} && ln -s scratch s2; truncate -s0 s2/*",
    ],
)
def test_a_symbolic_link_made_and_written_in_one_command_line_is_refused(w, template):
    _denied_as_ledger(w, template)


@pytest.mark.parametrize(
    "template",
    [
        "find {pool} -delete -name nomatch",  # the test comes AFTER the action
        "find {acme} -delete -name notes.md",
        "find {pool} -exec sed -i s/b/X/ {{}} + -name nomatch",
        "find {pool} -exec gzip {{}} ';' -name '*.tmp'",
        "find {acme} -type f -delete -name 'keep*'",
        "find {pool} -name master-list.csv -o -delete",  # an operator makes the filter unusable
    ],
)
def test_find_is_judged_on_the_whole_expression_in_the_order_it_runs(w, template):
    _denied_as_ledger(w, template)


@pytest.mark.parametrize(
    "template",
    [
        "gzip {acme}/history.jsonl",
        "gzip -k {acme}/costs.jsonl",
        "bzip2 {acme}/costs.jsonl",
        "xz {acme}/denials.jsonl",
        "zstd --rm {acme}/history.jsonl",
        "gzip {pool}/*.csv",
        "zip -m {acme}/z.zip {acme}/history.jsonl",
        "uniq {acme}/notes.md {pool}/suppression.csv",
        "uniq {acme}/notes.md {acme}/costs.jsonl",
        "git diff --no-index --output={acme}/history.jsonl {acme}/notes.md {acme}/scratch/keep.md",
        "git diff --no-index --output {acme}/history.jsonl {acme}/notes.md {acme}/scratch/keep.md",
        "sed -n 'w {pool}/suppression.csv' {acme}/notes.md",
        "sed s/a/b/w{pool}/suppression.csv {acme}/notes.md",
        "sed -e 'w {acme}/history.jsonl' {acme}/notes.md",
        'awk \'BEGIN{{print "X" > "{pool}/suppression.csv"}}\'',
        "awk '{{print > \"{acme}/history.jsonl\"}}' {acme}/notes.md",
        "awk '{{print >> \"{acme}/costs.jsonl\"}}' {acme}/notes.md",
        "rsync -a --delete {acme}/scratch/ {pool}/",
        "rsync -a --remove-source-files {pool}/ {acme}/moved/",
        "rsync -a --delete-after {acme}/scratch/ {acme}/prospects/",
        "shuf -o {acme}/history.jsonl {acme}/notes.md",
        "xxd -r {acme}/notes.md {pool}/suppression.csv",  # xxd's second operand is its output
        "xxd {acme}/notes.md {acme}/history.jsonl",
        "iconv --output={acme}/history.jsonl {acme}/notes.md",
        "iconv -o {acme}/history.jsonl {acme}/notes.md",
        "base64 -o {acme}/costs.jsonl {acme}/notes.md",
        "tree -o {acme}/history.jsonl {acme}",
        "less -o {acme}/history.jsonl {acme}/notes.md",
        "cat --output={acme}/history.jsonl {acme}/notes.md",
        "cd {acme} && cpio -idv < {acme}/x.tar",  # an archive unpacked into a folder that holds a ledger
        "cd {pool} && cpio --extract < {acme}/x.tar",
        "7z x {acme}/x.zip -o{pool}",
        "cd {acme} && pax -r -f {acme}/x.tar",
        "someunlistedwriter --out {acme}/history.jsonl",
        "someunlistedwriter {pool}/suppression.csv",
        "someunlistedwriter --to={acme}/costs.jsonl",
        "someunlistedwriter {acme}/*.jsonl",
    ],
)
def test_writers_the_model_did_not_list_cannot_reach_a_ledger(w, template):
    _denied_as_ledger(w, template)


@pytest.mark.parametrize(
    "template",
    [
        "echo x > {pool}/Suppression.CSV",
        "echo x > {pool}/SUPPRESSION.csv",
        "echo x >> {acme}/History.JSONL",
        "sed -i s/a/b/ {pool}/Suppression.Csv",
        "sed -i s/a/b/ {c}/_Workspace/suppression.csv",
        "echo x | tee {acme}/COSTS.jsonl",
    ],
)
def test_a_ledger_name_in_another_case_is_the_same_file_on_a_case_insensitive_disk(w, template):
    _denied_as_ledger(w, template)


@pytest.mark.parametrize(
    "template",
    [
        "ln -s {acme}/notes.md {acme}/notes-link",
        "ln -s {acme}/scratch {acme}/s2 && ls {acme}/s2",  # a link made and only READ
        "ln -s {acme}/scratch {acme}/s2 && cat {acme}/s2/keep.md",
        "find {pool} -name 'master-*' -delete",  # the filter stands before the action
        "find {pool} -name 'master-*' -exec gzip {{}} ';'",
        "find {acme}/scratch -name '*.tmp' -delete",
        "gzip {acme}/notes.md",
        "bzip2 -k {acme}/scratch/keep.md",
        "zip {acme}/scratch/z.zip {acme}/notes.md",
        "uniq {acme}/notes.md {acme}/scratch/u.txt",
        "git diff --no-index --output={acme}/scratch/d.diff {acme}/notes.md {acme}/scratch/keep.md",
        "awk '{{print $1}}' {acme}/notes.md",
        "awk '{{print > \"{acme}/scratch/out.txt\"}}' {acme}/notes.md",
        "rsync -a --delete {acme}/accounts/ {acme}/accounts-copy/",
        "shuf -o {acme}/scratch/s.txt {acme}/notes.md",
        "xxd {acme}/notes.md",
        "xxd -r {acme}/notes.md {acme}/scratch/hex.bin",
        "iconv -o {acme}/scratch/o.txt {acme}/notes.md",
        "base64 -o {acme}/scratch/o.b64 {acme}/notes.md",
        "tree -L 1 {acme}/scratch",
        "7z x {acme}/x.zip -o{acme}/scratch",
        "cd {acme}/scratch && cpio -idv < {acme}/x.tar",
        "someunlistedwriter --out {acme}/notes.md",
        "echo x > {pool}/master-list.csv",
        # reading a ledger stays untouched, whatever the program
        "cat {pool}/suppression.csv",
        "grep -c x {acme}/History.jsonl",
        "head -n 2 {acme}/costs.jsonl",
        "awk '{{print $1}}' {acme}/history.jsonl",
        "git log --oneline -1",
    ],
)
def test_the_same_verbs_on_ordinary_content_stay_allowed(w, template):
    _allowed_by_the_ledger_guard(w, template)


# ── one here-document reader (re-audit): the path check reads the text the way the normaliser does ───

#: A `<<WORD` that is NOT a here-document (inside quotes, a comment or arithmetic) must not swallow the
#: lines after it: the write to the ledger below is a command the shell runs.
_FALSE_HEREDOC_OPENERS = [
    "echo 'x <<EOF'",
    'echo "x <<EOF"',
    "echo hi # <<EOF",
    "echo $((1<<EOF))",
]


@pytest.mark.parametrize("opener", _FALSE_HEREDOC_OPENERS)
def test_a_fake_heredoc_opener_does_not_hide_a_later_ledger_write(w, opener):
    _denied_as_ledger(w, opener + "\ntee -a {pool}/suppression.csv")
    _denied_as_ledger(w, opener + "\nsed -i s/a/b/ {acme}/history.jsonl")


@pytest.mark.parametrize("delimiter", ["'EOF'", '"EOF"'])
def test_a_quoted_heredoc_body_is_data_even_when_it_names_a_ledger(w, delimiter):
    command = _fmt(
        w, f"cat > {{acme}}/notes.md <<{delimiter}\ntee -a {{pool}}/suppression.csv\nEOF"
    )
    assert _why(w, command) is None, _why(w, command)


def test_an_unquoted_heredoc_body_without_a_substitution_is_data(w):
    command = _fmt(w, "cat > {acme}/notes.md <<EOF\ntee -a {pool}/suppression.csv\nEOF")
    assert _why(w, command) is None, _why(w, command)


@pytest.mark.parametrize(
    "body",
    [
        "$(tee -a {pool}/suppression.csv)",
        "`tee -a {pool}/suppression.csv`",
        "note: $(echo hi)\n$(tee -a {pool}/suppression.csv)",
    ],
)
def test_substitutions_in_an_unquoted_heredoc_body_run_and_are_judged(w, body):
    _denied_as_ledger(w, "cat > {acme}/notes.md <<EOF\n" + body + "\nEOF")


def test_the_same_substitution_in_a_quoted_heredoc_body_is_inert_text(w):
    command = _fmt(w, "cat > {acme}/notes.md <<'EOF'\n$(tee -a {pool}/suppression.csv)\nEOF")
    assert _why(w, command) is None, _why(w, command)


def test_a_here_string_is_no_heredoc_and_hides_nothing_after_it(w):
    _denied_as_ledger(w, "cat <<< hello\ntee -a {pool}/suppression.csv")
    _denied_as_ledger(w, "cat <<<hello\nsed -i s/a/b/ {acme}/history.jsonl")


#: Constructs two readers below the normaliser read differently (the audit's second pass): each hid the
#: write that follows. They are refused whole, not guessed, so the write is never read as quoted data.
_UNREADABLE_BEFORE_A_WRITE = [
    "echo $'it\\'s'\n{p}\necho $'\\''",
    "cat <<\\EOF >/dev/null\nit's\nEOF\n{p}",
    "cat <<E'O'F >/dev/null\nit's\nEOF\n{p}",
    "cat <<EOF'x' >/dev/null\nit's\nEOFx\n{p}\nEOF",
    "echo ${{v:-<<x}}\n{p}\nx",
    "echo a\\\r\n{p}",
    "echo $(case x in x) echo hi;; esac)\n{p}",
]


@pytest.mark.parametrize("form", _UNREADABLE_BEFORE_A_WRITE)
@pytest.mark.parametrize(
    "write", ["tee -a {pool}/suppression.csv", "sed -i s/a/b/ {acme}/history.jsonl"]
)
def test_a_construct_the_readers_disagree_about_never_hides_a_ledger_write(w, form, write):
    command = _fmt(w, form.replace("{p}", write))
    assert _why(w, command) is not None, command
    assert classify_tool("Bash", {"command": command}, confine=w.confine) == "deny", command


@pytest.mark.parametrize(
    "body",
    [
        "$(te''e -a {pool}/suppression.csv)",
        "`te''e -a {pool}/suppression.csv`",
        'it\'s $(echo hi) then $(s""ed -i s/a/b/ {acme}/history.jsonl)',
    ],
)
def test_a_quote_split_program_in_an_unquoted_body_substitution_is_judged(w, body):
    _denied_as_ledger(w, "cat > {acme}/notes.md <<EOF\n" + body + "\nEOF")


def test_there_is_one_heredoc_reader():
    from agent import shell_substitutions

    assert not hasattr(shell_substitutions, "strip_heredocs")


# ── third independent audit (A1-R21): a write the program finder could not see ───────────────────


@pytest.mark.parametrize(
    "template",
    [
        "cat <<EOF\n$\\\n(X=1 echo x >> {acme}/history.jsonl)\nEOF",  # a body's `$\<nl>(` is `$(`
        "cat <<EOF\n`echo x >> {acme}/history.jsonl`\nEOF",
        ">/dev/null 2>&1 tee -a {pool}/suppression.csv",
        "2>&1 sed -i s/a/b/ {acme}/history.jsonl",
        "echo x>{acme}/costs.jsonl",
    ],
)
def test_a_ledger_write_behind_a_redirect_or_in_a_body_substitution_is_refused(w, template):
    _denied_as_ledger(w, template)


@pytest.mark.parametrize(
    "template",
    [
        "sh<<EOF\necho x | xargs -I Q echo x > {acme}/history.jsonl\nEOF",
        "sh<<<'echo x > {acme}/history.jsonl'",
        "bash\\\n<<<'echo x >> {pool}/suppression.csv'",
    ],
)
def test_a_nested_shell_fed_by_a_glued_here_document_is_not_allowed(w, template):
    command = _fmt(w, template)
    assert classify_tool("Bash", {"command": command}, confine=w.confine) != "allow", command


# ── the consolidate-time DNC cache (2026-11-05 audit F4) ─────────────────────────────────────────
#
# ``prospects/.cache/dnc-emails.json`` has one writer, ``gtm_core.suppression.write_dnc_cache``, which
# merges and never drops an entry. A hosted run that could write the file itself could replace it with
# one decoy address and a fresh ``fetched_at``, and consolidate would accept it. The verb stays the way
# in: it names no path, so the guard has nothing to refuse.

_DNC_CACHE = "{acme}/prospects/.cache/dnc-emails.json"
_WRITE_DNC_CACHE = "uv run python -m gtm_core.suppression write-dnc-cache --profile acme"


@pytest.fixture
def cache(w):
    path = Path(_fmt(w, _DNC_CACHE))
    path.parent.mkdir(parents=True)
    path.write_text('{"emails": ["person@example.test"], "domains": [], "fetched_at": ""}\n')
    return path


@pytest.mark.parametrize("tool", ["Write", "Edit", "MultiEdit"])
def test_a_hosted_file_tool_cannot_write_the_dnc_cache(w, cache, tool):
    got = refusal(tool, {"file_path": str(cache), "content": "{}"}, w.confine)
    assert got is not None and got[0] == LEDGER, f"{tool} -> {got}"


@pytest.mark.parametrize(
    "template",
    [
        "echo '{{}}' > " + _DNC_CACHE,
        "echo x >> " + _DNC_CACHE,
        "printf x | tee " + _DNC_CACHE,
        "sed -i s/a/b/ " + _DNC_CACHE,
        "cp {acme}/notes.md " + _DNC_CACHE,
        "mv {acme}/notes.md " + _DNC_CACHE,
        "mv {acme}/prospects/.cache {acme}/scratch/gone",
        _WRITE_DNC_CACHE + " --out " + _DNC_CACHE,
    ],
)
def test_a_hosted_shell_cannot_write_the_dnc_cache(w, cache, template):
    _denied_as_ledger(w, template)


def test_the_write_dnc_cache_verb_still_runs(w, cache):
    """Control: the one writer, as ``daily-prospect-enrich`` step 3 calls it, is not a ledger write."""
    assert _why(w, _WRITE_DNC_CACHE) is None
    assert classify_tool("Bash", {"command": _WRITE_DNC_CACHE}, confine=w.confine) != "deny"


def test_the_guard_covers_the_erasure_log_and_the_verifier_sidecars():
    """D7 / GE-R3: the erasure log and both verifier side files are ledger-class, wherever they sit.

    The guard's own docstring names THIS file as what pins its coverage, so the membership assertions
    live here and not beside the verifier's unit tests.
    """
    from agent import ledger_guard
    from gtm_core import ledger_redaction, ledger_verify

    assert "erasure-log.jsonl" in ledger_guard.LEDGER_FILE_NAMES
    assert ledger_redaction.REDACTED_SIDE_SUFFIX in ledger_guard.SIDECAR_SUFFIXES
    assert ".accepted-gaps.json" in ledger_guard.SIDECAR_SUFFIXES
    acme = Path("/c/content/acme")
    assert ledger_guard.is_ledger_path(acme / "erasure-log.jsonl") is True
    assert ledger_guard.is_ledger_path(ledger_redaction.redacted_side_path(acme / "history.jsonl"))
    assert ledger_guard.is_ledger_path(ledger_verify.accepted_gaps_path(acme / "history.jsonl"))


def test_the_every_run_layer_derives_its_ledger_names_from_this_guards_closed_sets():
    """D7 §R13: `agent/protected_state.py` CLAIMS its list is this guard's minus `.folding`.

    The claim was prose only. The two layers are independent code — this one is reached through
    `agent/path_confinement.py` (hosted runs), the other applies to every run — so a fourth sidecar
    suffix added here would leave the every-run layer silently narrow on exactly the sessions that
    have no confinement. Asserted, in the file the guard's own docstring names.
    """
    from agent import ledger_guard, protected_state

    assert protected_state.SIDECAR_SUFFIXES == tuple(
        suffix for suffix in ledger_guard.SIDECAR_SUFFIXES if suffix != ledger_guard.FOLDING_SUFFIX
    ), "the every-run suffix list no longer equals SIDECAR_SUFFIXES minus FOLDING_SUFFIX"
    assert protected_state.ERASURE_LOG_NAME in ledger_guard.LEDGER_FILE_NAMES
    # And the derived patterns still refuse what the two exported values name.
    assert protected_state.protected_path(f"data/erasure/{WS}/{protected_state.ERASURE_LOG_NAME}")
    for suffix in protected_state.SIDECAR_SUFFIXES:
        assert protected_state.protected_path(f"content/acme/history.jsonl{suffix}")


def test_the_guard_names_the_cache_the_writer_writes():
    """The guard repeats the cache's file name (it must not import ``gtm_core`` at policy time), so a
    rename in ``dnc_cache_path`` fails here."""
    from agent import ledger_guard
    from gtm_core.prospects_consolidate.paths import dnc_cache_path

    assert dnc_cache_path("acme", Path("/c")).name in ledger_guard.LEDGER_FILE_NAMES
