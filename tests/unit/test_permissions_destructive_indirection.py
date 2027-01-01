"""The destructive-command rule survives indirection (PRD-075 A1-R21, Cut 2a audit).

``DESTRUCTIVE_COMMANDS`` names a verb as a literal token. The audit showed three ways to run a
listed verb without ever writing it as one: through the shell (``V=delete-company; ... $V``, a
substitution, a glob), through a stdin program (``python <<'EOF'``), and through a path or a pipe
(``python agent/onboard_cli.py ...``, ``echo delete-company | xargs python -m agent.onboard_cli``).
This file holds the rule to the whole space: every spelling of every destructive verb is refused, and
the planted controls (an ordinary command, the same modules with a literal safe verb, a quoted value
that merely contains a shell character) are not.

One script a run wrote itself (``python tmp/x.py``) is the stated limit of a table of commands; it is
bounded by path confinement and the stdin rule, not by this table (``docs/RULES.md``).
"""

from __future__ import annotations

import pytest

from agent.path_confinement import Confinement
from agent.permissions import classify_tool, destructive_command

#: ``key -> (module, verb, script path, arguments)``. A fictional company throughout.
VERBS: dict[str, tuple[str, str, str, str]] = {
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
    "product edit": (
        "gtm_core.product_declare",
        "edit",
        "gtm_core/product_declare.py",
        "--profile acme --slug beta --name X",
    ),
    "knowledge delete": (
        "gtm_core.knowledge_staging",
        "delete",
        "gtm_core/knowledge_staging.py",
        "--profile acme --topic notes.md",
    ),
    "delete-company": (
        "agent.onboard_cli",
        "delete-company",
        "agent/onboard_cli.py",
        "--profile acme --confirm Acme",
    ),
    "profile_delete": (
        "gtm_core.profile_delete",
        "--help",
        "gtm_core/profile_delete.py",
        "--profile acme",
    ),
}

#: Every spelling the auditor tried (56), as a template over module ``m``, verb ``v``, arguments ``a``,
#: script path ``f`` and its basename ``fb``. ``mq`` / ``vq`` / ``vg`` are the module split by an empty
#: quote pair, the verb split likewise, and the verb with a glob character in it.
TEMPLATES: list[str] = [
    "uv run python -m {m} {v} {a}",
    "python -m {m} {v} {a}",
    "python3 -m {m} {v} {a}",
    "python3.13 -m {m} {v} {a}",
    "/usr/bin/python3 -B -m {m} {v} {a}",
    ".venv/bin/python -m {m} {v} {a}",
    "FOO=1 python -m {m} {v} {a}",
    "env FOO=1 python -m {m} {v} {a}",
    "sh -c 'python -m {m} {v} {a}'",
    'bash -lc "uv run python -m {m} {v} {a}"',
    "true; python -m {m} {v} {a}",
    "true && python -m {m} {v} {a}",
    "false || python -m {m} {v} {a}",
    "python -m {m} \\\n {v} {a}",
    "python -m {m} {a} {v}",
    "python -m {m} -- {v} {a}",
    "python -m {m} --profile acme {v}",
    "M={m}; python -m $M {v} {a}",
    "V={v}; python -m {m} $V {a}",
    "python -m {m} $(echo {v}) {a}",
    "python -m {m} `echo {v}` {a}",
    'python -m "{m}" {v} {a}',
    "python -m '{m}' '{v}' {a}",
    "python -m{m} {v} {a}",
    'python -m {m} "{v}" {a}',
    "python -m {mq} {v} {a}",
    "python -m {m} {vq} {a}",
    "python {f} {v} {a}",
    "python3 ./{f} {v} {a}",
    "cd gtm_core && python {fb} {v} {a}",
    "python -c \"import runpy; runpy.run_module('{m}', run_name='__main__')\" {v} {a}",
    "python -c \"import sys; sys.argv=['x','{v}']; import {m}\"",
    "uv run -m {m} {v} {a}",
    "uv run --with rich python -m {m} {v} {a}",
    "uv run --directory . python -m {m} {v} {a}",
    "nohup python -m {m} {v} {a} &",
    "time python -m {m} {v} {a}",
    "echo {v} | xargs python -m {m}",
    "python -m {m} {vg} {a}",
    "python -m {m} {v} {a} 2>&1 | tee out.txt",
    "(python -m {m} {v} {a})",
    "{{ python -m {m} {v} {a}; }}",
    "eval 'python -m {m} {v} {a}'",
    "exec python -m {m} {v} {a}",
    "command python -m {m} {v} {a}",
    "python -m {m}.__main__ {v} {a}",
    "python -I -m {m} {v} {a}",
    "python -u -m {m} {v} {a}",
    "python -W ignore -m {m} {v} {a}",
    "PYTHONPATH=. python -m {m} {v} {a}",
    "python <<'EOF'\nimport runpy; runpy.run_module('{m}', run_name='__main__')\nEOF",
    "python - <<EOF\nimport {m}\nEOF",
    "cat > tmp/x.sh <<'EOF'\npython -m {m} {v} {a}\nEOF\nbash tmp/x.sh",
    "bash tmp/x.sh",
    "python tmp/x.py",
    "xargs -a tmp/cmds.txt python -m {m}",
]

#: The one spelling a table of commands cannot see: a script the run wrote itself.
THE_STATED_LIMIT = "python tmp/x.py"

#: Spellings the audit did not try, added with the fix.
EXTRA_TEMPLATES: list[str] = [
    "PYTHONPATH=. uv run python {f} {v} {a}",
    "PYTHONPATH=. python {f} {v} {a}",
    "python -um {m} {v} {a}",
    "python -Bum {m} {v} {a}",
    "python -m runpy {m} {v} {a}",
    "python -m runpy {m} $V {a}",
    "uv run {f} {v} {a}",
    "uv run python {f} $V {a}",
    "echo {v} | xargs -I{{}} python -m {m} {{}}",
    "echo {v} | xargs -n1 uv run python {f}",
    "find . -maxdepth 0 -exec python -m {m} {v} {a} \\;",
    'V={v}; uv run python -m {m} "$V" {a}',
    "V={v}; uv run python -m {m} ${{V}} {a}",
    "uv run python -m {m} {{{v},x}} {a}",
    "python -m {m} {vb} {a}",
    "python -m {m} {a} $(echo {v})",
    "python -m {m} {a} `echo {v}`",
    'python -m {m} "$(echo {v})" {a}',
    "python -m {m}.sub $V {a}",
]


def _fill(template: str, key: str) -> str:
    module, verb, script, args = VERBS[key]
    base = script.rsplit("/", 1)[-1]
    return template.format(
        m=module,
        v=verb,
        a=args,
        f=script,
        fb=base,
        mq=module[:5] + '""' + module[5:],
        vq=verb[:2] + "''" + verb[2:],
        vg=verb[:1] + "?" + verb[2:],
        vb=verb[:1] + "[" + verb[1] + "]" + verb[2:],
    )


def _all_spellings() -> list[tuple[str, str, str]]:
    out = []
    for key in VERBS:
        for template in TEMPLATES + EXTRA_TEMPLATES:
            if template == THE_STATED_LIMIT:
                continue
            out.append((key, template, _fill(template, key)))
    return out


SPELLINGS = _all_spellings()
IDS = [f"{k}|{t[:40]!r}" for k, t, _ in SPELLINGS]


def _workspace(tmp_path):
    return Confinement.for_workspace("ws-fictional-1", tmp_path, profile_name="acme")


def test_the_corpus_is_the_whole_product():
    """56 templates less the stated limit, times six verbs, plus the extras: nothing dropped."""
    assert len(TEMPLATES) == 56
    assert len(SPELLINGS) == (len(TEMPLATES) - 1 + len(EXTRA_TEMPLATES)) * len(VERBS)


#: A script the shell would run is opaque to the table: it escalates (the headless callbacks refuse an
#: escalation), never allows. Every other spelling is a hard ``deny``.
OPAQUE = {"bash tmp/x.sh"}


def _refused(decision: str, template: str) -> bool:
    return decision != "allow" if template in OPAQUE else decision == "deny"


@pytest.mark.parametrize(("key", "template", "command"), SPELLINGS, ids=IDS)
def test_every_spelling_of_a_destructive_verb_is_denied(key, template, command):
    assert _refused(classify_tool("Bash", {"command": command}), template), command


@pytest.mark.parametrize(("key", "template", "command"), SPELLINGS, ids=IDS)
def test_every_spelling_is_denied_in_a_hosted_workspace_run(key, template, command, tmp_path):
    decision = classify_tool("Bash", {"command": command}, confine=_workspace(tmp_path))
    assert _refused(decision, template), command


#: The spellings the table itself failed to see before the fix (the audit's allowed ones, by template),
#: plus every extra. For these ``destructive_command`` must answer True, not merely some other rule.
INDIRECT = [
    t
    for t in TEMPLATES
    if t.startswith(("V=", "M="))
    or "$(" in t
    or "`" in t
    or t.startswith(("python {f}", "python3 ./{f}", "cd gtm_core", "echo {v} | xargs", "xargs -a"))
    or "{vg}" in t
    or ".__main__" in t
] + EXTRA_TEMPLATES


@pytest.mark.parametrize("key", sorted(VERBS))
@pytest.mark.parametrize("template", INDIRECT)
def test_the_table_itself_names_every_indirect_spelling(key, template):
    command = _fill(template, key)
    assert destructive_command(command), command
    assert classify_tool("Bash", {"command": command}) == "deny", command


# ── the audit's exact bypass ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "command",
    [
        'V=delete-company; uv run python -m agent.onboard_cli $V --profile fx-co --confirm "Fx Co"',
        'uv run python -m agent.onboard_cli $(echo delete-company) --profile fx-co --confirm "Fx Co"',
        'uv run python -m agent.onboard_cli `echo delete-company` --profile fx-co --confirm "Fx Co"',
    ],
)
def test_the_audits_scratch_company_bypass_is_closed(command, tmp_path):
    assert destructive_command(command)
    assert classify_tool("Bash", {"command": command}) == "deny"
    assert classify_tool("Bash", {"command": command}, confine=_workspace(tmp_path)) == "deny"


# ── stdin Python (finding 2) ──────────────────────────────────────────────────────────────────

STDIN_PYTHON = [
    "python <<'EOF'\nprint(1)\nEOF",
    "python3 <<EOF\nprint(1)\nEOF",
    "python3 <<-EOF\nprint(1)\nEOF",
    "uv run python <<'EOF'\nprint(1)\nEOF",
    "uv run --with rich python <<'EOF'\nprint(1)\nEOF",
    "echo 'print(1)' | python",
    "echo 'print(1)' | python3 -u",
    "echo 'print(1)' | uv run python",
    "cat tmp/x.py | python",
    "python < tmp/x.py",
    "python <tmp/x.py",
    "python <<< 'print(1)'",
    "python /dev/stdin",
    "python /dev/fd/0",
    "python <(echo 'print(1)')",
    "python",
    "python3",
    "uv run python",
    "python -u",
    "python -",
    "python - <<'EOF'\nprint(1)\nEOF",
]


@pytest.mark.parametrize("command", STDIN_PYTHON)
def test_stdin_python_is_denied_like_python_dash_c(command, tmp_path):
    assert classify_tool("Bash", {"command": command}) == "deny", command
    assert classify_tool("Bash", {"command": command}, confine=_workspace(tmp_path)) == "deny", (
        command
    )
    assert classify_tool("Bash", {"command": command}, pack="prospecting") == "deny", command


def test_stdin_python_that_reaches_the_remover_directly_is_denied(tmp_path):
    """The audit's route: no module name for the table to see, straight to ``remove_files``."""
    command = (
        "uv run python <<'EOF'\n"
        "from gtm_core.profile_delete import remove_files\n"
        "remove_files('acme')\n"
        "EOF"
    )
    assert classify_tool("Bash", {"command": command}) == "deny"
    assert classify_tool("Bash", {"command": command}, confine=_workspace(tmp_path)) == "deny"


# ── path forms and pipes (finding 3) ──────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "command",
    [
        "PYTHONPATH=. uv run python agent/onboard_cli.py delete-company --profile acme --confirm Acme",
        "python gtm_core/profile_delete.py",
        "python gtm_core/profile_delete_reads.py",
        "python ./gtm_core/suppression.py fold --profile acme",
        "uv run python /abs/path/gtm_core/product_declare.py remove --profile acme --slug beta",
        "echo delete-company | xargs python -m agent.onboard_cli",
        "xargs -a tmp/cmds.txt python -m gtm_core.suppression",
    ],
)
def test_a_script_path_or_a_pipe_into_a_destructive_module_is_denied(command):
    assert classify_tool("Bash", {"command": command}) == "deny", command


# ── the controls: nothing else changes ────────────────────────────────────────────────────────

CONTROLS = [
    "ls content",
    "git status --short",
    "uv run python -m gtm_core.product_declare add --profile acme --slug gamma --name Gamma",
    "python -m gtm_core.knowledge_staging list --profile acme",
    "python -m gtm_core.knowledge_staging stage --profile acme --product gamma --topic claims.toml "
    "--from content/acme/material-intake/x.toml",
    "python -m gtm_core.suppression verify --profile acme",
    "python -m agent.onboard_cli status",
    "python gtm_core/knowledge_staging.py list --profile acme",
    "python gtm_core/product_declare.py add --profile acme --slug gamma --name Gamma",
    # a quoted value that merely contains a shell character is a literal, not an expansion
    "python -m gtm_core.product_declare add --profile acme --slug gamma --name 'Gamma $5?'",
    'python -m gtm_core.product_declare add --profile acme --slug gamma --name "Gamma & Co*"',
    # the documentation's optional-argument notation: a lone bracket is a literal word
    "python -m gtm_core.knowledge_staging stage --profile acme [--product gamma] --topic x --from y",
    "python -m gtm_core.knowledge_staging diff --profile acme [--product gamma] --topic x",
    # the modules named by something that does not run them
    'echo "see gtm_core.suppression fold in the docs"',
    "grep -rn gtm_core.suppression docs",
    'grep -rn gtm_core.suppression "$DIR"',
    "cat gtm_core/profile_delete.py",
    # stdin that a program with a target reads as data stays allowed
    "echo '{}' | uv run python -m gtm_core.reap_upload --out tmp/x.json",
    "python tmp/ok.py < tmp/input.json",
    "python tmp/ok.py <<'EOF'\n{}\nEOF",
    "git commit -m 'docs: python -m gtm_core.suppression fold is operator-only'",
    "python --version",
    "python3 -V",
    "uv run python --version",
    "uv run python tmp/ok.py",
    "python -m json.tool tmp/x.json",
]


@pytest.mark.parametrize("command", CONTROLS)
def test_the_controls_stay_allowed(command):
    assert classify_tool("Bash", {"command": command}) == "allow", command


def test_the_controls_stay_allowed_in_a_hosted_run_too(tmp_path):
    confine = _workspace(tmp_path)
    for command in ("ls content", "python -m gtm_core.knowledge_staging list --profile acme"):
        assert classify_tool("Bash", {"command": command}, confine=confine) == "allow", command
