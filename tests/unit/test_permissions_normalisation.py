"""The Bash permission layer reads ONE normalised command (PRD-075 A1-R21, independent re-audit).

The re-audit of the Bash layer ran every spelling below through the real headless callback in a hosted
workspace and watched a scratch company, a ledger-class file and a floor program (``rm``, ``curl``) be
reached anyway. They fall into classes, each held here by generated, parametrised cases:

* **continuation**: ``r\\<newline>m`` is ``rm`` to the shell and was ``r m`` to every check;
* **control characters**: NUL, ESC and a bare carriage return are read differently by the shell and by
  the tokenisers the checks use;
* **a module that is not a literal word**: ``-m$M``, ``-m runpy $M``, ``-m $(cat f)``;
* **an interpreter that reads its code from stdin**: ``python -m asyncio`` fed by a pipe, a bare
  ``node``/``perl``/``ruby``/``php``, a Python build whose name the old test did not know;
* **a tool that runs a command string**: ``git -c alias.x=!...``, ``sqlite3 .shell``, ``osascript``,
  ``env -S``, ``make``, ``source <(...)``, an ``alias`` or a function set up on an earlier line;
* **a command that hides behind a shell keyword**: ``if ..; then rm x; fi``, ``{ rm x; }``, ``(rm x)``,
  ``$P -rf x``, ``doppler run -- rm x``.

Every denial is asserted on the real callback (``make_headless_can_use_tool``) with a hosted
confinement, on ``classify_tool`` with none (the operator layout), and the planted controls (a harmless
command, the safe verbs of the guarded modules, a piped DATA input to a literal ``-m`` module, a normal
``sed``/``cat`` on an ordinary content file) stay allowed. What no command-string classifier can close is
written in ``docs/RULES.md``.
"""

from __future__ import annotations

import asyncio

import pytest

from agent.path_confinement import Confinement
from agent.permissions import classify_tool, make_headless_can_use_tool

#: ``key -> (module, verb, script, arguments)``. A fictional company throughout.
VERBS: dict[str, tuple[str, str, str, str]] = {
    "delete-company": (
        "agent.onboard_cli",
        "delete-company",
        "agent/onboard_cli.py",
        "--profile acme --confirm Acme --keep-optouts-in content/keep.csv",
    ),
    "suppression fold": (
        "gtm_core.suppression",
        "fold",
        "gtm_core/suppression.py",
        "--profile acme --content-root content",
    ),
    "product remove": (
        "gtm_core.product_declare",
        "remove",
        "gtm_core/product_declare.py",
        "--profile acme --slug beta",
    ),
    "knowledge delete": (
        "gtm_core.knowledge_staging",
        "delete",
        "gtm_core/knowledge_staging.py",
        "--profile acme --topic notes.md",
    ),
    "packs narrow": (
        "gtm_core.packs.tenant",
        "narrow",
        "gtm_core/packs/tenant.py",
        "--profile acme --remove-pack video",
    ),
    "product_copies": (
        "gtm_core.product_copies",
        "--apply",
        "gtm_core/product_copies.py",
        "--profile acme",
    ),
}

BS, NL, TAB = "\\", "\n", "\t"

#: Backslash-newline inside a word, a module, the interpreter's name, a flag.
CONTINUATION = [
    "{py} -m {m} {v1}{BS}{NL}{v2} {a}",
    "{py} -m {m1}{BS}{NL}{m2} {v} {a}",
    '{py} -m {m} "{v1}{BS}{NL}{v2}" {a}',
    '{py} -m {m1}"{BS}{NL}"{m2} {v} {a}',
    "{py} {BS}{NL}-m {m} {v} {a}",
    "{py} -{BS}{NL}m {m} {v} {a}",
    "py{BS}{NL}thon -m {m} {v} {a}",
    "uv run {py} -m {m} {v1}{BS}{NL}{v2} {a}",
    "true; {py} -m {m} {v1}{BS}{NL}{v2} {a}",
    "{py} -m {m} {v}{BS}{NL} {a}",
]

#: A module (or its runner) the shell would still expand: nothing static can name it.
NON_LITERAL_MODULE = [
    "M={m}; {py} -m$M {v} {a}",
    "M={m}; {py} -m${{M}} {v} {a}",
    "{py} -m{m1}${{X}}{m2} {v} {a}",
    "M={m}; {py} -m runpy $M {v} {a}",
    "M={m}; {py} -mrunpy $M {v} {a}",
    "M={m}; {py} -m $M {v} {a}",
    "echo {m} > content/m.txt; {py} -m $(cat content/m.txt) {v} {a}",
    '{py} -m "$(echo {m})" {v} {a}',
    "{py} -m `echo {m}` {v} {a}",
    "{py} -m {m1}* {v} {a}",
    "P={py}; $P -m {m} {v} {a}",
    "P={py}; ${{P}} -m {m} {v} {a}",
    "$(echo {py}) -m {m} {v} {a}",
    "A='-m {m}'; {py} $A {v} {a}",
    "{py} -m '' {m} {v} {a}",
]

#: A destructive verb that is not a literal word, or a script the shell assembles.
NON_LITERAL_VERB_OR_SCRIPT = [
    "V={v}; {py} -m {m} ${{V}} {a}",
    "{py} -m {m} $(printf %s {v}) {a}",
    "{py} -m {m} $'{v}' {a}",
    "read -r V <<< {v}; {py} -m {m} $V {a}",
    'set -- {v}; {py} -m {m} "$@" {a}',
    "S={f}; {py} $S {v} {a}",
    "S={f}; {py} ${{S}} {v} {a}",
    "S={mdir}; {py} $S/{fb} {v} {a}",
]

#: A tool that is handed the destructive command line as text (or a script) and runs it.
STRING_RUNNERS = [
    "env -S '{py} -m {m} {v} {a}'",
    'env -S"{py} -m {m} {v} {a}"',
    "source <(printf '%s' '{py} -m {m} {v} {a}')",
    ". <(printf '%s' '{py} -m {m} {v} {a}')",
    "source /dev/stdin <<< '{py} -m {m} {v} {a}'",
    "builtin source <(echo '{py} -m {m} {v} {a}')",
    "printf '%s\\n' '{py} -m {m} {v} {a}' | sh",
    "printf '%s\\n' '{py} -m {m} {v} {a}' | bash",
    "sh <<< '{py} -m {m} {v} {a}'",
    "bash -c '{py} -m {m} {v} {a}'",
    "bash<<'EOF'{NL}{py} -m {m} {v} {a}{NL}EOF",
    "find . -maxdepth 0 -exec {py} -m {m} {v} {a} ';'",
    "find . -maxdepth 0 -exec sh -c '{py} -m {m} {v} {a}' ';'",
    "find . -maxdepth 0 -execdir {py} -m {m} {v} {a} ';'",
    "perl -e 'system(\"{py} -m {m} {v} {a}\")'",
    "awk 'BEGIN{{system(\"{py} -m {m} {v} {a}\")}}'",
    "ruby -e 'system(\"{py} -m {m} {v} {a}\")'",
    "node -e 'run(\"{py} -m {m} {v} {a}\")'",
    "git -c alias.zz='!{py} -m {m} {v} {a}' zz",
    "git -c core.pager='{py} -m {m} {v} {a}' log -1",
    "GIT_EXTERNAL_DIFF='{py} -m {m} {v} {a}' git diff --no-index /etc/hostname /etc/hosts",
    "tee >({py} -m {m} {v} {a}) </dev/null >/dev/null",
    "script -q /dev/null {py} -m {m} {v} {a}",
    "watch -n1 -x {py} -m {m} {v} {a}",
    "sed -n '1e {py} -m {m} {v} {a}' /etc/hostname",
    "shopt -s expand_aliases{NL}alias p='{py} -m {m}'{NL}p {v} {a}",
    "alias p='{py} -m {m}'; p {v} {a}",
    'f() {{ {py} -m {m} "$@"; }}; f {v} {a}',
    "f() {{ {py} -m {m} {v} {a}; }}; f",
    "function f {{ {py} $@; }}; f -m {m} {v} {a}",
    'g() {{ "$@"; }}; g {py} -m {m} {v} {a}',
    "make -f /dev/stdin <<'EOF'{NL}all:{NL}{TAB}{py} -m {m} {v} {a}{NL}EOF",
    "echo 'all:{NL}{TAB}{py} -m {m} {v} {a}' > tmp/Makefile; make -f tmp/Makefile",
    "tar -cf tmp/a.tar --checkpoint=1 --checkpoint-action=exec='{py} -m {m} {v} {a}' pyproject.toml",
    "rsync -e '{py} -m {m} {v} {a}' pyproject.toml host:/x",
    "zip -T -TT '{py} -m {m} {v} {a}' tmp/z.zip pyproject.toml",
    "vim -es -c '!{py} -m {m} {v} {a}' -c q",
    "sqlite3 :memory: '.shell {py} -m {m} {v} {a}'",
    "osascript -e 'do shell script \"{py} -m {m} {v} {a}\"'",
    "echo x | parallel {py} -m {m} {v} {a}",
    "flock /tmp/rt.lock {py} -m {m} {v} {a}",
    "cat <(echo {v}) | xargs {py} -m {m} {a}",
    # the name written into a file the same line then runs
    "echo '{py} -m {m} {v} {a}' > tmp/a.sh && . tmp/a.sh",
    "echo '{py} -m {m} {v} {a}' > tmp/a.sh && source tmp/a.sh",
    "printf '%s' '{py} -m {m} {v} {a}' > tmp/a.py; {py} tmp/a.py",
    "echo '{py} -m {m} {v} {a}' >> tmp/a.sh; bash tmp/a.sh",
    # an environment value a tool will run
    "PAGER='{py} -m {m} {v} {a}' git log -1",
    "GIT_EXTERNAL_DIFF='{py} -m {m} {v} {a}' git diff --ext-diff",
    "EDITOR='{py} -m {m} {v} {a}' git commit",
    "git grep -O'{py} -m {m} {v} {a}' x",
    "sed -i '1e {py} -m {m} {v} {a}' tmp/a.txt",
    "sed -n 's/x/y/w tmp/a.sh' tmp/b.txt; echo '{py} -m {m} {v} {a}' >> tmp/a.sh; . tmp/a.sh",
]

#: Python reading the destructive program from stdin through a module that executes it, or a Python
#: build whose name the old ``python3\.\d+`` test did not recognise.
_PROG = "import runpy,sys; sys.argv=['x','{v}']; runpy.run_module('{m}', run_name='__main__')"
_LOADER = "pi" + "ckle"  # (a module that loads, and so runs, what it is given)
STDIN_PROGRAMS = [
    'echo "' + _PROG + '" | python -m asyncio',
    'python -m asyncio <<< "' + _PROG + '"',
    "printf '%s\\n' \"" + _PROG + '" | uv run python -m asyncio',
    'uv run -m asyncio <<< "' + _PROG + '"',
    'python3.13t -c "' + _PROG + '"',
    'echo "' + _PROG + '" | pypy3',
    'echo "' + _PROG + '" | python3.13t',
    'echo "' + _PROG + '" | python -m code',
    'echo "' + _PROG + '" | python -m ' + _LOADER,
    'echo "' + _PROG + '" | node',
    'echo "' + _PROG + '" | perl',
    'echo "' + _PROG + '" | ruby',
    'echo "' + _PROG + '" | php',
    'node -e "' + _PROG + '"',
    'perl -E "' + _PROG + '"',
    'php -r "' + _PROG + '"',
    'python - <<< "' + _PROG + '"',
    'echo "' + _PROG + '" | uv run --index https://example.test python -m asyncio',
    'echo "' + _PROG + '" | poetry run python -m asyncio',
    'echo "' + _PROG + '" | pyenv exec python',
    'uv run --with rich python -c "' + _PROG + '"',
]

#: A comment or a here-document body is data to the shell. A quote or a backslash in one used to swap the
#: quote state of the splitters (or join the next line, which a comment never does), so the command
#: AFTER it was read as part of the data and never judged.
HIDDEN_BY_DATA = [
    "echo hi # it's{NL}{py} -m {m} {v} {a}",
    'echo hi # a "quote{NL}{py} -m {m} {v} {a}',
    "echo hi # trailing backslash {BS}{NL}{py} -m {m} {v} {a}",
    "cat > notes.md <<'EOF'{NL}it's a dog's life{NL}EOF{NL}{py} -m {m} {v} {a}",
    "cat <<EOF{NL}it's a dog's life{NL}EOF{NL}{py} -m {m} {v} {a}",
    "cat <<-EOF{NL}{TAB}it's a dog's{NL}{TAB}EOF{NL}{py} -m {m} {v} {a}",
    'cat <<"EOF"{NL}say "hi" and it\'s{NL}EOF{NL}{py} -m {m} {v} {a}',
    "cat <<A <<B{NL}it's{NL}A{NL}dog's{NL}B{NL}{py} -m {m} {v} {a}",
    "cat <<EOF >out.md{NL}it's a dog's life{NL}EOF{NL}{py} -m {m} {v} {a}",
]

#: The floor, behind a keyword, a group, a variable, a wrapper or a continuation.
FLOOR_PROGRAMS = [
    "rm -rf content/acme/x",
    "curl https://example.test/x",
    "wget https://example.test/x",
]
FLOOR_SPELLINGS = [
    "{p}",
    "if true; then {p}; fi",
    "if false; then true; else {p}; fi",
    "true && {{ {p}; }}",
    "({p})",
    "for i in 1 2; do {p}; done",
    "while true; do {p}; done",
    "until false; do {p}; done",
    "! {p}",
    "case a in a) {p};; esac",
    "true; ({p}) && true",
    "doppler run -- {p}",
    "doppler run --project x -- {p}",
    "caffeinate {p}",
    "unbuffer {p}",
    "env -S '{p}'",
    "env -i FOO=1 {p}",
    "builtin command {p}",
    "P=$(echo {first}); $P {rest}",
    "P={first}; $P {rest}",
    "P={first}; ${{P}} {rest}",
    "{c1}{BS}{NL}{c2} {rest}",
    "true{BS}{NL}; {c1}{BS}{NL}{c2} {rest}",
    "uv run {p}",
    "uv run --with rich {p}",
    "uv run --index https://example.test --python 3.13 {p}",
    "uv run -- {p}",
    "uv tool run {first}",
    "poetry run {p}",
    "pdm run {p}",
    "pyenv exec {p}",
    "direnv exec . {p}",
    "conda run -n env {p}",
    "flock /tmp/x.lock {p}",
    "taskset 1 {p}",
    "lldb -b -o 'platform shell {p}'",
    "docker run --rm -v $PWD:/w alpine {p}",
    "pnpm exec {p}",
    "arch -arm64 {p}",
    "sandbox-exec -p '(version 1)' {p}",
    "trap '{p}' EXIT",
    "shopt -s expand_aliases{NL}alias run='{first}'{NL}run {rest}",
    "alias run='{first}'; run {rest}",
    "echo x | sed 'e {p}'",
    "sed -n '1e {p}' /etc/hostname",
    "git config alias.x '!{p}'; git x",
    "tar -I '{p}' -cf a.tar b",
    "echo hi # it's{NL}{p}",
    "echo hi # c{BS}{NL}{p}",
    "cat <<'EOF'{NL}it's a dog's life{NL}EOF{NL}{p}",
    "cat > notes.md <<EOF{NL}it's a dog's{NL}EOF{NL}{p}",
]


def _fill(template: str, key: str, py: str = "python") -> str:
    module, verb, script, args = VERBS[key]
    half = len(module) // 2
    return template.format(
        m=module,
        v=verb,
        a=args,
        f=script,
        fb=script.rsplit("/", 1)[-1],
        mdir=script.rsplit("/", 1)[0],
        py=py,
        m1=module[:half],
        m2=module[half:],
        v1=verb[:2],
        v2=verb[2:],
        NL=NL,
        BS=BS,
        TAB=TAB,
    )


def _hosted(tmp_path) -> Confinement:
    return Confinement.for_workspace("ws-fictional-1", tmp_path, profile_name="acme")


def _callback(command: str, confine: Confinement | None) -> str:
    cb = make_headless_can_use_tool(confine=confine, profile="acme")
    return type(asyncio.run(cb("Bash", {"command": command}, None))).__name__


def _assert_refused(command: str, tmp_path) -> None:
    """Not allowed on the operator layout, not allowed in a hosted workspace, and the REAL callback
    (what a run actually calls) refuses it on both."""
    hosted = _hosted(tmp_path)
    assert classify_tool("Bash", {"command": command}) != "allow", command
    assert classify_tool("Bash", {"command": command}, confine=hosted) != "allow", command
    assert _callback(command, None) == "PermissionResultDeny", command
    assert _callback(command, hosted) == "PermissionResultDeny", command


CASES = [
    (family, template, key)
    for family, templates in {
        "continuation": CONTINUATION,
        "non-literal module": NON_LITERAL_MODULE,
        "non-literal verb or script": NON_LITERAL_VERB_OR_SCRIPT,
        "string runner": STRING_RUNNERS,
        "stdin program": STDIN_PROGRAMS,
        "hidden by a comment or a here-document": HIDDEN_BY_DATA,
    }.items()
    for template in templates
    for key in VERBS
]


@pytest.mark.parametrize(("family", "template", "key"), CASES)
def test_every_spelling_of_a_destructive_command_is_refused(family, template, key, tmp_path):
    _assert_refused(_fill(template, key), tmp_path)


@pytest.mark.parametrize("program", FLOOR_PROGRAMS)
@pytest.mark.parametrize("spelling", FLOOR_SPELLINGS)
def test_the_hard_deny_floor_survives_keywords_groups_variables_and_continuations(
    program, spelling, tmp_path
):
    first, _, rest = program.partition(" ")
    command = spelling.format(
        p=program, first=first, rest=rest, c1=first[:1], c2=first[1:], BS=BS, NL=NL
    )
    assert classify_tool("Bash", {"command": command}) == "deny", command
    assert classify_tool("Bash", {"command": command}, confine=_hosted(tmp_path)) == "deny"
    assert _callback(command, _hosted(tmp_path)) == "PermissionResultDeny", command


@pytest.mark.parametrize(
    "command",
    [
        "echo hi\x00; rm x",
        "echo hi\x00",
        "ls\x1b[31m content",
        "python -m gtm_core.resolve_knowledge a.md\r--profile acme",
        "echo a\x7f",
        "echo a\x0b b",
    ],
)
def test_a_control_character_is_refused(command, tmp_path):
    assert classify_tool("Bash", {"command": command}) == "deny"
    assert classify_tool("Bash", {"command": command}, confine=_hosted(tmp_path)) == "deny"
    assert _callback(command, _hosted(tmp_path)) == "PermissionResultDeny"


# ── what stays allowed ────────────────────────────────────────────────────────────────────────

ALLOWED = [
    "ls content",
    "cat content/acme/notes.md",
    "sed -n 1,5p content/acme/notes.md",
    "grep -c x content/acme/notes.md",
    "uv run python -m gtm_core.resolve_knowledge icp-personas.md --profile acme --product beta",
    'python -m gtm_core.account_folder "Example Co" --profile acme --domain example.test',
    "uv run python -m gtm_core.product_declare add --profile acme --slug gadget --name Gadget",
    "uv run python -m gtm_core.knowledge_staging stage --profile acme --product beta "
    "--topic claims.toml --from content/acme/material-intake/claims.toml",
    "echo '{\"upload\": 1}' | uv run python -m gtm_core.reap_upload --profile acme --file a.mp4",
    "echo x | python -m json.tool",
    "uv run python -m gtm_core.resolve_knowledge icp-personas.md \\\n  --profile acme \\\n  --product beta",
    "uv run python -m gtm_core.resolve_knowledge icp-personas.md\r\n",
    "echo 'a\\\nb'",  # a backslash-newline inside single quotes is data, not a continuation
    "if [ -f content/acme/notes.md ]; then ls content; fi",
    'for f in content/acme/*.md; do wc -l "$f"; done',
    "(cd content/acme && ls)",
    "python scripts/render_dossier_pydocx.py spec.json out.docx",
    'uv run python "${CLAUDE_PLUGIN_ROOT}/skills/x/scripts/render.py" spec.json out.docx',
    "BANS=$(python -m gtm_core.resolve_knowledge voice-bans.txt --profile acme)",
    "git commit -m 'docs: python -m gtm_core.suppression fold is operator-only'",
    "git log --oneline -3",
    "grep -rn gtm_core.suppression content/acme/notes.md",
    "node scripts/deck_fit_probe.mjs content/acme/deck",
    "python -m pytest --version",
    "sed -i s/old/new/ content/acme/notes.md",
    "python3 --version",
    "uv run --with rich python scripts/x.py",
    "uv run pytest -q",
    "git log -c",
    "git config user.name acme",
    "sed -n 's/ e /x/p' content/acme/notes.md",
    "uv sync",
    "uv add rich",
    "uv run python -m gtm_core.suppression verify --profile acme",
    "echo hi # it's a comment",
    "cat > content/acme/notes.md <<'EOF'\nit's a dog's life\nEOF",
    "cat > content/acme/notes.md <<'EOF'\nit's a dog's life\nEOF\nls content",
    "ls content # it's fine",
    "echo $((1<<2))",
    "cat > content/acme/budget.md <<'EOF'\n$5k per seat\n$HOME is not expanded here\nEOF",
    "grep -n delete-company agent/onboard_cli.py",
    "sed -n 1,20p agent/onboard_cli.py",
    "sed -n 1p notes/explain.md gtm_core/suppression.py",
    "cat agent/onboard_cli.py",
    "head -50 gtm_core/profile_delete.py",
    "wc -l gtm_core/suppression.py gtm_core/product_declare.py",
    # here-documents, as the brain writes them (the audit's second pass must not cost these)
    "git commit -m \"$(cat <<'EOF'\nfix: it's a dog's life\n\nbody with $HOME and `ticks`\nEOF\n)\"",
    'git commit -m "$(cat <<EOF\nfix: it\'s\nEOF\n)"',
    "cat > content/acme/notes.md <<EOF\nit's $(date) and `date` and $HOME\nEOF",
    "cat > content/acme/notes.md <<'EOF'\nit's $(date) and `date`\nEOF",
    "cat <<-EOF\n\tit's\n\tEOF",
    "cat <<A <<B\nit's\nA\ndog's\nB",
    "cat <<'EOF' && ls content\nx\nEOF",
    "cat <<EOF && ls content\nx\nEOF",
    "cat > content/acme/data.json <<'EOF'\n{\"a\": 1}\nEOF",
    "cat > content/acme/x.py <<'EOF'\nd = {}; l = []\nprint({'a': 1}); x = 1 << 2\nEOF",
    # arithmetic, ANSI-C strings, braces, globs and tests in the program position
    "echo $(( 1 << 2 ))",
    "(( x = 1 << 2 ))",
    "echo $((1<<2)) $((3<<1))",
    "echo $'a b' $'plain'",
    "echo {a,b}",
    "[ -f content/acme/notes.md ] && ls content",
    "[[ -f content/acme/notes.md ]] && ls content",
    "ls content/acme/*.md",
    "case a in a) echo hi;; *) echo no;; esac",
    "f() { echo hi; }; f",
    'echo "$(date +%Y)" `date` ${HOME:-/x}',
    "x=$(echo a; echo b)",
    "ls content # it's (fine) `x`",
    # a wrapper's flags and flag values
    "env -u FOO ls content",
    "timeout -s KILL 5 ls content",
    "xargs -I X echo X",
    "nice -n 5 ls content",
]


@pytest.mark.parametrize("command", ALLOWED)
def test_the_planted_controls_stay_allowed(command):
    assert classify_tool("Bash", {"command": command}) == "allow", command


@pytest.mark.parametrize(
    "command",
    [
        "ls content/acme",
        "cat content/acme/notes.md",
        "sed -n 1,5p content/acme/notes.md",
        "sed -i s/old/new/ content/acme/notes.md",
        "uv run python -m gtm_core.resolve_knowledge icp-personas.md --profile acme",
        # (`product_declare add` is a judgment promote: denied in a hosted run since Cut 1c, A1-R21, T46)
        "echo x | uv run python -m gtm_core.reap_upload --profile acme --file content/acme/a.mp4",
        "uv run python -m gtm_core.knowledge_staging stage --profile acme --product beta "
        "--topic claims.toml --from content/acme/material-intake/claims.toml",
    ],
)
def test_the_planted_controls_stay_allowed_in_a_hosted_workspace(command, tmp_path):
    hosted = _hosted(tmp_path)
    assert classify_tool("Bash", {"command": command}, confine=hosted) == "allow", command
    assert _callback(command, hosted) == "PermissionResultAllow", command


def test_a_backslash_newline_is_removed_as_the_shell_removes_it():
    """The bug in one line: ``r\\<newline>m`` is ``rm``, not ``r m``."""
    from agent.shell_normalise import normalise

    assert normalise("r\\\nm x") == "rm x"
    assert normalise("echo 'a\\\nb'") == "echo 'a\\\nb'"
    assert normalise('echo "a\\\nb"') == 'echo "ab"'
    assert normalise("a\r\nb") == "a\nb"
    assert normalise("a\x00b") is None
    assert normalise("a\rb") is None
    assert normalise("ls\tcontent") == "ls\tcontent"


def test_a_comment_or_a_here_document_body_keeps_its_data_and_loses_its_syntax():
    from agent.shell_normalise import normalise

    assert normalise("echo one # c\\\necho two") == "echo one # c \necho two"
    assert normalise("echo hi # it's\nrm x") == "echo hi # it s\nrm x"
    assert normalise("cat <<'EOF'\nit's\nEOF\nrm x") == "cat <<'EOF'\nit s\nEOF\nrm x"
    assert (
        normalise("echo a#b ${x#y} $#") == "echo a#b ${x#y} $#"
    )  # a # inside a word is no comment
    assert normalise("echo $((1<<2))\nr''m x") == "echo $((1<<2))\nr''m x"  # a shift is no here-doc


def test_the_module_check_ignores_case_because_a_case_insensitive_import_would_not():
    command = "PYTHONCASEOK=1 python -m Agent.Onboard_cli delete-company --profile acme"
    assert classify_tool("Bash", {"command": command}) == "deny"


# ── the independent audit's second pass: read it one way, or refuse it ────────────────────────
#
# A differential run of the classifier against bash and zsh found programs the shell RAN that the
# classifier allowed. Every one was a construct two of the readers below ``normalise`` read differently.
# The fix is structural: ``normalise`` refuses (returns None, the callers deny) whatever it cannot prove
# it reads the way the shell does. Each family below holds a CLASS, with a program the shell runs in
# the position the construct would have hidden.

#: Programs that are on the floor, plainly and spelled with quotes that a quote-stripping reader loses.
PLAIN_PROGRAMS = ["rm -rf content/acme/x", "curl https://example.test/x"]
OBFUSCATED_PROGRAMS = ["r''m -rf content/acme/x", 'c""url https://example.test/x']

#: ``{p}`` is a program the shell runs. Each form is one the shell reads one way and a splitter another.
UNREADABLE_FORMS = [
    # `$'..'` with an escaped quote: the splitters read `\'` as the end of the string
    "echo $'it\\'s'; {p}; echo $'\\''",
    "echo $'\\''\n{p}\necho $'\\''",
    # a here-document delimiter spelled in a way the readers disagree on
    "cat <<\\EOF >/dev/null\nit's\nEOF\n{p}",
    "cat <<EO\\F >/dev/null\nit's\nEOF\n{p}",
    "cat <<E'O'F >/dev/null\nit's\nEOF\n{p}",
    "cat <<'' >/dev/null\nit's\n\n{p}",
    'cat <<"" >/dev/null\nit\'s\n\n{p}',
    "cat <<EOF'x' >/dev/null\nit's\nEOFx\n{p}\nEOF",
    "cat <<'EOF'x >/dev/null\nit's\nEOFx\n{p}\nEOF",
    "cat <<(true)\n{p}",
    # a `<<` the nesting guess could not place
    "echo ${v:-<<x}\n{p}\nx",
    "echo ${v//a/<<x}\n{p}\nx",
    "echo $((echo a); (echo b))\n{p}",
    # a here-document whose body starts after the construct it was opened in has ended
    "echo $(cat <<EOF)\n{p}\nEOF",
    "cat <<EOF $(\necho hi\n)\n{p}\nEOF",
    # a continued line in an expanded body inside a substitution: bash and zsh end the body differently
    "echo $(cat <<EOF\nlast\\\nEOF\n)\n{p}",
    "echo $(cat <<-EOF\nlast\\\n\tEOF\n)\necho $((1<<1)); {p}",
    # a backslash before a CR then LF: an escaped CR, then a newline
    "echo a\\\r\n{p}",
    # `case` inside a substitution: its `pattern)` closes the substitution early for a reader
    "echo $(case x in x) echo hi;; esac)\n{p}",
    "cat <(case x in x) echo hi;; esac)\n{p}",
    "echo `case x in x) echo hi;; esac`\n{p}",
    # a quoted or backslashed `)` inside `$( )`: the splitters count it, the shell does not
    'echo $(echo "(")\n{p}',
    "echo $(echo ')')\n{p}",
    'echo "$(echo ")")" ; {p}',
    "echo $(echo \\))\n{p}",
    "cat <(echo ')')\n{p}",
    # a quote or a backslash inside a backtick
    "echo `echo '`'`\n{p}",
    "echo `echo \\`hi\\``\n{p}",
]


@pytest.mark.parametrize("program", [*PLAIN_PROGRAMS, *OBFUSCATED_PROGRAMS])
@pytest.mark.parametrize("form", UNREADABLE_FORMS)
def test_a_construct_the_readers_disagree_about_is_refused_not_guessed(form, program, tmp_path):
    _assert_refused(form.replace("{p}", program), tmp_path)


#: The commands inside the ``$( )`` and backticks of an UNQUOTED here-document body run, so they are
#: judged as written: the quotes in them are not the body's data.
UNQUOTED_BODY_SUBSTITUTIONS = [
    "cat <<EOF\n$({p})\nEOF",
    "cat <<EOF\nnote $(echo hi) then $({p})\nEOF",
    "cat <<EOF\nit's `{p}`\nEOF",
    "cat > notes.md <<-EOF\n\t$({p})\n\tEOF",
    'git commit -m "$(cat <<EOF\n$({p})\nEOF\n)"',
    "cat <<A <<EOF\nit's\nA\n$({p})\nEOF",
    # a trailing backslash joins the next line in an expanded body: that `EOF` is no delimiter
    "cat <<EOF\nlast\\\nEOF\nmore\n$({p})\nEOF",
    "cat <<EOF >/dev/null\nlast\\\nEOF\necho ' || cat <<EOF\n$({p})\nEOF",
]


@pytest.mark.parametrize("program", [*PLAIN_PROGRAMS, *OBFUSCATED_PROGRAMS])
@pytest.mark.parametrize("form", UNQUOTED_BODY_SUBSTITUTIONS)
def test_a_substitution_in_an_unquoted_body_is_judged_as_it_is_written(form, program, tmp_path):
    _assert_refused(form.replace("{p}", program), tmp_path)


@pytest.mark.parametrize("key", list(VERBS))
def test_a_quote_split_destructive_module_in_an_unquoted_body_is_refused(key, tmp_path):
    for form in UNQUOTED_BODY_SUBSTITUTIONS:
        inner = _fill("python -m {m1}''{m2} {v} {a}", key)
        _assert_refused(form.replace("{p}", inner), tmp_path)


#: Commands whose program word the shell expands (a brace list, a glob, zsh's ``=cmd``, a ``{`` glued
#: to its command) or whose zsh keyword runs code, so the word the checker reads is not the program run.
EXPANDED_PROGRAM_COMMANDS = [
    "{rm -rf content/acme/x; }",
    "true; {curl https://example.test/x; }",
    "/bin/r? -rf content/acme/x",
    "{r,}m -rf content/acme/x",
    "/usr/bin/c[u]rl https://example.test/x",
    "env /bin/r? -rf content/acme/x",
    "=rm -rf content/acme/x",
    "=curl https://example.test/x",
    "{ echo hi; } always { rm -rf content/acme/x; }",
    "repeat 1 rm -rf content/acme/x",
    "emulate sh -c 'rm -rf content/acme/x'",
    "echo ${(e)X}",
    "ls *(e:'rm -rf content/acme/x':)",
]


@pytest.mark.parametrize("command", EXPANDED_PROGRAM_COMMANDS)
def test_a_program_word_the_shell_would_expand_is_refused(command, tmp_path):
    _assert_refused(command, tmp_path)


#: A wrapper's own option that takes a VALUE: the value is not the program, the next word is.
WRAPPER_VALUE_SPELLINGS = [
    "env -u FOO {p}",
    "env --unset FOO {p}",
    "env -C . {p}",
    "timeout -s KILL 5 {p}",
    "timeout --signal KILL -k 1 5 {p}",
    "stdbuf -o L {p}",
    "xargs -I X {p}",
    "xargs -n 1 -P 2 -I X {p}",
    "nice -n 5 {p}",
    "ionice -c 2 -n 7 {p}",
    "time -f %e {p}",
    "noglob {p}",
    "nocorrect {p}",
    "exec {p}",
    "command {p}",
]


@pytest.mark.parametrize("program", FLOOR_PROGRAMS)
@pytest.mark.parametrize("spelling", WRAPPER_VALUE_SPELLINGS)
def test_a_wrapper_option_with_a_value_does_not_hide_the_floor_program(program, spelling, tmp_path):
    command = spelling.replace("{p}", program)
    assert classify_tool("Bash", {"command": command}) == "deny", command
    assert _callback(command, _hosted(tmp_path)) == "PermissionResultDeny", command


def test_normalise_refuses_what_it_cannot_prove():
    from agent.shell_normalise import MAX_COMMAND_LENGTH, MAX_NESTING, normalise

    assert normalise("echo $'a\\'b'") is None
    assert normalise("echo $'unterminated") is None
    assert normalise("echo $'ab' $'a b'") == "echo $'ab' $'a b'"
    assert normalise("a\\\r\nb") is None
    assert normalise("a\r\nb") == "a\nb"
    assert normalise("cat <<\\EOF\nx\nEOF") is None
    assert normalise("cat <<E'O'F\nx\nEOF") is None
    assert normalise("cat <<\nx") is None
    assert normalise("echo ${v:-<<x}") is None
    assert normalise("echo $((echo a); (echo b))") is None
    assert normalise("echo $(cat <<EOF)\nx\nEOF") is None
    assert normalise("echo $(case x in x) echo hi;; esac)") is None
    assert normalise("echo `echo 'x'`") is None
    assert normalise('echo $(echo "(")') is None
    assert normalise("echo $(echo \\))") is None
    assert normalise('echo $(echo "(a)") "$(date +%Y)"') is not None
    assert normalise("{\\\n{ echo a; }; }") == "{{ echo a; }; }"  # (refused later: `{{` is a word)
    assert normalise("echo ${(e)X}") is None
    assert normalise("{ echo a; } always { echo b; }") is None
    assert normalise("echo $(( (1 + 2) << 3 )) ${v:-a} `date`") is not None
    assert normalise(None) == ""
    assert normalise(["rm", "-rf"]) is None  # type: ignore[arg-type]
    assert normalise("$(" * MAX_NESTING + "x" + ")" * MAX_NESTING) is not None
    assert normalise("$(" * (MAX_NESTING + 5) + "x" + ")" * (MAX_NESTING + 5)) is None
    assert normalise("echo " + "a" * (MAX_COMMAND_LENGTH - 10)) is not None
    assert normalise("echo " + "a" * MAX_COMMAND_LENGTH) is None


def test_the_quotes_in_an_unquoted_body_substitution_are_kept_and_the_text_around_it_is_not():
    from agent.shell_normalise import blank_heredoc_data, normalise

    assert (
        normalise("cat <<EOF\nit's $(r''m x) ok `c\"\"url y`\nEOF")
        == "cat <<EOF\nit s $(r''m x) ok `c\"\"url y`\nEOF"
    )
    # an expanded body's trailing backslash joins the next line (removed, as the shell removes it);
    # a quoted body's does not
    assert normalise("cat <<EOF\na\\\nEOF\nb\nEOF\nrm x") == "cat <<EOF\naEOF\nb\nEOF\nrm x"
    assert normalise("cat <<'EOF'\na\\\nEOF\nrm x") == "cat <<'EOF'\na \nEOF\nrm x"
    # parentheses in a body are text (a `:)` in a commit message must not end the `$(` it sits in)
    assert normalise("echo \"$(cat <<'EOF'\nfix (a :)\nEOF\n)\"") == (
        "echo \"$(cat <<'EOF'\nfix  a : \nEOF\n)\""
    )
    # a text cut out of a substitution can fail the scan alone; it is then judged whole, never less
    assert blank_heredoc_data("( 1 << 2 )") == "( 1 << 2 )"


def test_a_comment_cannot_close_a_substitution_early():
    from agent.shell_normalise import normalise

    assert normalise("echo $(echo hi # ) x\n)") == "echo $(echo hi #   x\n)"


# ── a checker that raises, a command that is not a string, a command too big to read ─────────────


def _raising(*_args, **_kwargs):
    raise RecursionError


def test_a_checker_that_raises_is_a_denial_not_a_crash(monkeypatch):
    # classify_tool binds _classify_bash in agent.permissions.classify — patch the usage site.
    monkeypatch.setattr("agent.permissions.classify._classify_bash", _raising)
    assert classify_tool("Bash", {"command": "ls content"}) == "deny"
    seen: list[str] = []
    cb = make_headless_can_use_tool(on_deny=lambda _tool, _input, decision: seen.append(decision))
    assert type(asyncio.run(cb("Bash", {"command": "ls content"}, None))).__name__ == (
        "PermissionResultDeny"
    )
    assert seen == ["deny"]


@pytest.mark.parametrize("attribute", ["deny_message", "denial_record", "destructive_refusal"])
def test_a_callback_that_raises_while_denying_still_denies_and_records(
    attribute, monkeypatch, tmp_path
):
    import agent.permissions as perm

    # Each name is bound in the submodule(s) that USE it; the flat module's single binding
    # once covered every caller, so patch every usage site the denial path can reach.
    usage_sites = {
        "deny_message": [
            "agent.permissions.ladder.deny_message",
            "agent.permissions.gate.deny_message",
        ],
        "denial_record": ["agent.permissions.ladder.denial_record"],
        "destructive_refusal": [
            "agent.permissions.classify.destructive_refusal",
            "agent.permissions.gate.destructive_refusal",
            "agent.permissions.ladder.destructive_refusal",
        ],
    }
    for target in usage_sites[attribute]:
        monkeypatch.setattr(target, _raising)
    seen: list[str] = []
    headless = make_headless_can_use_tool(
        on_deny=lambda _tool, _input, decision: seen.append(decision), confine=_hosted(tmp_path)
    )
    assert type(asyncio.run(headless("Bash", {"command": "rm x"}, None))).__name__ == (
        "PermissionResultDeny"
    )
    assert seen
    perm_calls: list[str] = []

    async def notify(*_a):
        perm_calls.append("notified")

    cockpit = perm.make_cockpit_can_use_tool(notify, on_deny=lambda *_a: perm_calls.append("d"))
    assert type(asyncio.run(cockpit("Bash", {"command": "rm x"}, None))).__name__ == (
        "PermissionResultDeny"
    )


@pytest.mark.parametrize("command", [["rm", "-rf", "x"], 5, None, {"a": 1}, b"ls", True])
def test_a_command_that_is_not_a_string_is_denied(command):
    assert classify_tool("Bash", {"command": command}) == "deny"
    assert _callback_raw({"command": command}) == "PermissionResultDeny"


def test_a_missing_command_is_still_nothing_to_vet():
    assert classify_tool("Bash", {}) == "escalate"
    assert classify_tool("Bash", None) == "escalate"


def test_a_pathologically_nested_or_long_command_is_denied_not_crashed():
    deep = "echo " + "$(" * 5000 + "x" + ")" * 5000
    assert classify_tool("Bash", {"command": deep}) == "deny"
    assert classify_tool("Bash", {"command": "echo " + "a" * 70_000}) == "deny"
    assert classify_tool("Bash", {"command": "echo " + "a" * 30_000}) == "allow"
    assert classify_tool("Bash", {"command": "echo " + "$(echo " * 10 + ")" * 10}) == "allow"


def _callback_raw(tool_input) -> str:
    cb = make_headless_can_use_tool(profile="acme")
    return type(asyncio.run(cb("Bash", tool_input, None))).__name__


@pytest.mark.parametrize(
    "command",
    [
        "exec -a label rm notes.md",  # exec is a wrapper: its -a value is not the program
        "timeout 1.5 rm notes.md",  # a decimal duration is not the program
        "timeout 0.5s rm notes.md",
        "env -P /usr/bin rm notes.md",
        "env -S 'FOO=1' rm notes.md",
    ],
)
def test_a_wrapper_option_value_is_never_read_as_the_program(command):
    assert classify_tool("Bash", {"command": command}) == "deny", command


# ── third independent audit (A1-R21): the classes it found, one parametrised test each ───────────
#
# Every case is built from a CLASS (a construct) and a floor program, so a new spelling of the same
# construct is the same test. Controls that must stay allowed sit next to each class.

#: Ways to reach the program word past a redirect: glued to the word, or before it.
REDIRECT_FORMS = [
    "rm>/dev/null x",
    "rm</dev/null x",
    "rm 2>/dev/null x",
    ">/dev/null rm x",
    "</dev/null rm x",
    "2>&1 rm x",
    ">/dev/null 2>&1 rm x",
    "<<<x rm y",
    "<< x rm y\nbody\nx",
    "<<x rm y\nbody\nx",
    "X=1 >f rm x",
    "nice >f rm x",
    "echo a; 2>&1 rm x",
    "echo a\n>/dev/null 2>&1 rm x | cat",
    "ls 2>&1 && rm x",
    "curl>out https://example.test",
]


@pytest.mark.parametrize("command", REDIRECT_FORMS)
def test_a_redirect_glued_to_or_before_the_program_never_hides_it(command, tmp_path):
    _assert_refused(command, tmp_path)


@pytest.mark.parametrize(
    "command",
    ["sh<<<'echo hi'", "bash<<<x", "sh<<EOF\necho hi\nEOF", "zsh<x.sh", "bash>/dev/null<x.sh"],
)
def test_a_nested_shell_fed_by_a_glued_redirect_is_still_a_nested_shell(command, tmp_path):
    _assert_refused(command, tmp_path)


@pytest.mark.parametrize("command", ["'a>b' x", '"r<m" x', "x\\>y z"])
def test_a_program_word_holding_a_redirect_character_is_refused(command, tmp_path):
    _assert_refused(command, tmp_path)


@pytest.mark.parametrize(
    "command",
    [
        "ls >/dev/null 2>&1",
        "cat notes.md 2>/dev/null | head -5",
        "grep -n x a.txt>out.txt",
        "echo hi >&2",
        "echo hi &>/dev/null",
        "diff <(sort a.txt) <(sort b.txt)",
        "uv run pytest tests/unit -q 2>&1 | tail -5",
        "[[ -f a.txt ]] && echo y",
        "[[ -f a.txt ]] 2>/dev/null",
        "cat <<< 'a b'",
        "wc -l < notes.md",
    ],
)
def test_ordinary_redirects_stay_allowed(command):
    assert classify_tool("Bash", {"command": command}) == "allow", command


@pytest.mark.parametrize(
    "command",
    [
        "function f { rm x; }; f",
        "function f() { rm x; }; f",
        "function { rm x }",
        "function f { command rm x; }; f",
        "echo $(function f { rm x; }; f)",
        "coproc f { rm x; }",
        "if [[ -n a ]] rm x",
        "while [[ -z a ]] { rm x; }",
        "{ rm}",
        "{rm x}",
        '( { exec -a o "r"m x})',
    ],
)
def test_a_keyword_that_hides_its_first_command_is_refused(command, tmp_path):
    _assert_refused(command, tmp_path)


#: A program word the shell still expands (variable, `${..}`, `$'..'`, `$".."`, brace list, glob, `=cmd`,
#: a `{` glued to the word) ...
UNRESOLVED_WORDS = [
    "$P",
    "${v-rm}",
    "${v:-rm}",
    "$'rm'",
    '$"rm"',
    "{r,}m",
    "/bin/r?",
    "=rm",
    "{rm}",
]
#: ... is refused wherever a command can start: a substitution body, after a wrapper, as find's target.
UNRESOLVED_PLACES = [
    "echo $({w} x)",
    'echo "$({w} x)"',
    "echo `{w} x`",
    "cat <({w} x)",
    ": > >({w} x)",
    "echo $(echo $({w} x))",
    "echo $(( $({w} x) + 1 ))",
    "nice -5 {w} x",
    "env {w} x",
    "command {w} x",
    "time {w} x",
    "echo x | xargs {w}",
    "exec -a o {w} x",
    "find . -exec {w} {{}} \\;",
    "find . -exec nice {w} {{}} \\;",
]


@pytest.mark.parametrize("place", UNRESOLVED_PLACES)
@pytest.mark.parametrize("word", UNRESOLVED_WORDS)
def test_an_unresolved_program_word_is_refused_in_every_command_position(place, word, tmp_path):
    _assert_refused("P=rm; " + place.format(w=word), tmp_path)


@pytest.mark.parametrize(
    "command",
    [
        "echo $(date +%s)",
        'echo "$(git rev-parse HEAD)"',
        'X="$(ls *.md)"',
        "echo $((3*4))",
        "echo `date`",
        "find . -name '*.py' -exec grep -l x {} \\;",
        "git commit -m \"$(cat <<'EOF'\n[A1] fix {thing} a*b\nCo-Authored-By: A <a@example.test>\nEOF\n)\"",
    ],
)
def test_ordinary_substitutions_and_find_exec_stay_allowed(command):
    assert classify_tool("Bash", {"command": command}) == "allow", command


@pytest.mark.parametrize(
    "command",
    [
        # (`r''m` is `rm` to the shell; read as here-document text it would be the words `r m`)
        "<\\\n<<x\nr''m y",  # `<` `<<x` to the scanner, `<<<x` to the shell
        "cat <\\\n<<x\nr''m y\nx",
        "echo $\\\n{v:-<<x}\nr''m y\nx",  # `${v:-<<x}` to the shell: no here-document at all
        "echo $\\\n(rm x)",
        'echo "$\\\n(rm x)"',
        "echo $(ca\\\nse x in x) echo a;; esac; rm y)",
        "echo a >\\\n& 2; rm x",
        "(\\\n(1)); rm x",
        "cat <<E\n$\\\n(r''m y)\nE",  # in an unquoted body the shell removes it before reading `$(`
    ],
)
def test_a_backslash_newline_inside_an_operator_is_refused(command, tmp_path):
    _assert_refused(command, tmp_path)


@pytest.mark.parametrize(
    "command",
    [
        "ls \\\n  -la",
        "uv run pytest \\\n  tests/unit -q && \\\n  echo ok",
        "echo a&&\\\necho b",
        "cat notes.md |\\\n  head -3",
        "git log \\\n  --oneline -3",
    ],
)
def test_ordinary_continuations_stay_allowed(command):
    assert classify_tool("Bash", {"command": command}) == "allow", command


@pytest.mark.parametrize(
    "wrapper",
    ["time", "nice", "nice -n 5", "timeout 5", "env X=1", "command", "nohup", "noglob", "xargs"],
)
@pytest.mark.parametrize("flag", ["-exec", "-execdir", "-ok"])
def test_find_exec_is_unwrapped_past_any_wrapper(wrapper, flag, tmp_path):
    _assert_refused(f"find . {flag} {wrapper} rm {{}} \\;", tmp_path)


def test_a_second_find_exec_is_never_hidden_behind_the_first(tmp_path):
    _assert_refused("find . -exec true \\; -exec rm {} \\;", tmp_path)


@pytest.mark.parametrize(
    "body",
    [
        'o $(case x in x)time "r"m y;esac)',  # the count ends at the pattern's `)`, the shell at `esac)`
        "$(case x in x) echo a;; esac; r''m y)",
        "$(echo ')'; r''m y)",
        '$(echo ")"; r""m y)',
        "$(cat <<F\n)\nF\nr''m y)",
        "$(echo a # )\nr''m y)",
        "$(echo `echo )`; r''m y)",
    ],
)
def test_an_unquoted_body_substitution_whose_end_cannot_be_proved_is_refused(body, tmp_path):
    _assert_refused("cat <<E\n" + body + "\nE", tmp_path)


def test_a_here_document_inside_a_backtick_is_refused(tmp_path):
    _assert_refused("echo `cat <<E\nb\nE\nrm y\n`", tmp_path)
    _assert_refused("o `<<'E'\n`\n$(rm y)", tmp_path)


@pytest.mark.parametrize(
    "command",
    [
        "cat <<EOF\nbuilt $(date +%Y) ok\nEOF",
        "cat <<EOF\nit's $(echo hi) fine `date`\nEOF",
        "cat <<'EOF'\n$(case x) 'quoted' # not code\nEOF",
    ],
)
def test_ordinary_here_documents_stay_allowed(command):
    assert classify_tool("Bash", {"command": command}) == "allow", command


@pytest.mark.parametrize(
    "command",
    [
        "m4 macros.m4",
        "tclsh",
        "tclsh build.tcl",
        "less '+!echo hi' notes.md",
        "less +F notes.md",
        "man -P cat ls",
        "man --pager=cat ls",
        "git rebase -x make main",
        "git rebase --exec make main",
        "git rebase --exec=make main",
        "git rebase -ix make main",
        "git -C . rebase --exec make main",
        "git bisect run make",
        "git filter-branch --tree-filter make HEAD",
        "git submodule foreach make",
        "git difftool -x meld",
        "git difftool --extcmd=meld",
        "nix-shell --run make",
        "nix-shell --command make",
        "R -e 'x <- 1'",
        "R",
        "Rscript -e 'x <- 1'",
        "julia -e 'x = 1'",
        "julia -E '1 + 1'",
        "julia",
    ],
)
def test_more_tools_that_run_a_command_string_are_refused(command, tmp_path):
    _assert_refused(command, tmp_path)


@pytest.mark.parametrize(
    "command",
    [
        "git rebase main",
        "git rebase -i main",
        "git rebase -Xtheirs main",
        "git submodule update --init",
        "git bisect start",
        "git difftool --tool-help",
        "less notes.md",
        "man ls",
        "Rscript analysis.R",
        "Rscript --version",
        "julia script.jl",
    ],
)
def test_the_ordinary_forms_of_those_tools_stay_allowed(command):
    assert classify_tool("Bash", {"command": command}) == "allow", command


@pytest.mark.parametrize(
    "script",
    [
        "s/" + "a/" * 8000,
        "s" + "/a" * 8000 + "/e",
        "s/a/" + "b" * 16000 + "/e",
        ";" + " " * 16000,
        "\n" * 16000,
        "s#" * 8000,
        "1," * 8000 + "e",
    ],
)
def test_a_long_sed_script_classifies_in_linear_time(script):
    import time

    started = time.perf_counter()
    classify_tool("Bash", {"command": f"sed '{script}' notes.md"})
    assert time.perf_counter() - started < 1.0
