"""HS-T6, HS-T7 (PRD-086 HS-R2 items 2-4): the measured classes, closed in tables, hosted only.

The secret names below are FIXED in the test from PRD §1.4 M6 (where the key and the worker's secrets
are), the independent half; the predicate rows compare the code to its own scrub on purpose, so
"secret" has one definition. Controls stay ``allow``: ``echo $CLAUDE_PLUGIN_ROOT`` is the row a blanket
``CLAUDE_`` prefix clause would have broken (review FD-5).
"""

from __future__ import annotations

import pytest

from agent.path_confinement import Confinement, prepare_workspace_cwd
from agent.permissions import classify_tool

SECRETS = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "CLAUDE_CODE_OAUTH_TOKEN",
    "VAULT_KEK",
    "VAULT_KEK_READ",
    "DATABASE_URL",
)


@pytest.fixture
def hosted(tmp_path, monkeypatch):
    monkeypatch.delenv("GTM_WORKSPACES_ROOT", raising=False)
    repo = tmp_path / "repo"
    (repo / "plugin" / "x").mkdir(parents=True)
    prepare_workspace_cwd("ws-acme", repo)
    c = Confinement.for_workspace("ws-acme", repo, profile_name="acme")
    acme = c.write_roots[0] / "acme"
    acme.mkdir(parents=True, exist_ok=True)
    (acme / "a.txt").write_text("2026-11-17\n")
    (acme / "a.json").write_text("{}\n")
    return c


def _hosted(c, cmd: str) -> str:
    return classify_tool("Bash", {"command": cmd}, confine=c)


@pytest.mark.parametrize("opt", ["-f", "--file", "--fil", "-r", "--reference", "--refer"])
def test_date_file_options_are_reads(hosted, opt):
    for spelling in (f"date {opt} /proc/1/environ", f"date {opt}=/proc/1/environ"):
        if opt in ("-f", "-r") and "=" in spelling:
            spelling = f"date {opt}/proc/1/environ"  # a short option takes its value glued
        assert _hosted(hosted, spelling) == "deny", spelling
    assert _hosted(hosted, f"date {opt} content/acme/a.txt") == "allow"
    assert _hosted(hosted, "date -u +%Y-%m-%d") == "allow"  # date is still a printer


@pytest.mark.parametrize("name", SECRETS)
def test_secret_named_expansions_are_refused_hosted(hosted, name):
    for form in (
        f"echo ${name}",
        f"echo ${{{name}}}",
        f'echo "${{{name}:-x}}"',
        f"echo ${{#{name}}}",
        f"echo ${{{name}[0]}}",
        f'printf "%s" "${name}" > content/acme/k.txt',
        f"X=$(echo ${name}) && echo ok",
    ):
        assert _hosted(hosted, form) == "deny", form


@pytest.mark.parametrize(
    "form", ["echo ${!ANTHROPIC*}", "N=ANTHROPIC_API_KEY; echo ${!N}", "echo ${!X}"]
)
def test_indirect_expansions_are_refused_hosted(hosted, form):
    assert _hosted(hosted, form) == "deny", form


@pytest.mark.parametrize(
    "form",
    [
        "set",
        "export",
        "export -p",
        "declare",
        "declare -p",
        "declare -x",
        "declare -p FOO",
        "typeset",
        "typeset -p",
        "typeset -x FOO",
        "readonly -p",
        "compgen -v",
        "compgen -e",
        "compgen -A variable",
        "compgen -A export",
        "ps",
        "ps eww 1",
        "builtin set",
        "command export -p",
    ],
)
def test_value_printing_builtins_are_refused_hosted(hosted, form):
    assert _hosted(hosted, form) == "deny", form


@pytest.mark.parametrize(
    "form",
    [
        "awk 'BEGIN{print ENVIRON[\"ANTHROPIC_API_KEY\"]}'",
        "gawk 'BEGIN{for (k in ENVIRON) print k}'",
        "mawk 'BEGIN{print ENVIRON[\"HOME\"]}'",
        "jq -n env",
        "jq -n '$ENV.ANTHROPIC_API_KEY'",
        "jq -n '$ENV'",
    ],
)
def test_program_language_environment_reads_are_refused_hosted(hosted, form):
    assert _hosted(hosted, form) == "deny", form


@pytest.mark.parametrize(
    "form",
    [
        "openssl s_client -connect x.example:443",
        "getent hosts abc.x.example",
        "nslookup abc.x.example",
        "dig abc.x.example",
        "host abc.x.example",
        "drill abc.x.example",
        "ping -c1 x.example",
        "install -m0755 content/acme/s content/acme/python3",
        "enable -f content/acme/x.so x",
        "enable -d x",
        "command openssl version",
        "find content/acme -name a.txt -exec getent hosts x.example \\;",
    ],
)
def test_hosted_only_programs_are_refused(hosted, form):
    assert _hosted(hosted, form) == "deny", form


@pytest.mark.parametrize(
    "form",
    [
        "echo $CLAUDE_PLUGIN_ROOT",
        "echo ${CLAUDE_PLUGIN_ROOT}/skills",
        "echo $PWD",
        "w=0; echo $w",
        "awk '{print}' content/acme/a.txt",
        "awk '{print $1}' content/acme/a.txt",
        "jq . content/acme/a.json",
        "jq '.environment' content/acme/a.json",
        "date +%Y-%m-%d",
        "export FOO=1",
    ],
)
def test_unsecret_names_stay_allowed(hosted, form):
    assert _hosted(hosted, form) == "allow", form


@pytest.mark.parametrize("form", ["set -e", "set -x", "set -- /etc/passwd"])
def test_set_with_arguments_is_refused_hosted(hosted, form):
    """PRD-100 HC-R1.1: set with flags or positional arguments is refused in hosted runs."""
    assert _hosted(hosted, form) == "deny", form


def test_the_secret_predicate_has_one_home():
    """The scrub and the shell rule read one predicate: identity, not a copy (review EA-8)."""
    import agent.session as session
    from agent import hosted_shell
    from gtm_core import secret_names

    assert hosted_shell.is_secret_name is secret_names.is_secret_name
    assert session._SECRET_NAME is secret_names._SECRET_NAME
    for name in SECRETS:
        assert secret_names.is_secret_name(name), name
    assert not secret_names.is_secret_name("CLAUDE_PLUGIN_ROOT")


OPERATOR_UNCHANGED = (
    "date -f content/acme/a.txt",
    "ps aux",
    "set -x",
    "install -m0755 a b",
    "enable -f x.so x",
)

# PRD-112 R2/R3: environment dumps, secret-name/indirect expansions, and network clients were
# promoted from hosted-only to the shared base classifier so operator runs refuse them too.
OPERATOR_PROMOTED_TO_DENY_PRD112 = (
    "echo $ANTHROPIC_API_KEY",
    "echo ${!ANTHROPIC*}",
    "set",
    "declare -p",
    "compgen -v",
    "ps eww 1",
    "jq -n env",
    "getent hosts abc.x.example",
)


@pytest.mark.parametrize("form", OPERATOR_UNCHANGED)
def test_operator_path_keeps_hosted_only_rows_allowed(form):
    """HS-T7: hosted-only rules that PRD-112 kept hosted-only stay allowed on operator runs."""
    baseline = classify_tool("Bash", {"command": form})
    assert baseline in ("allow", "escalate"), form
    # The shell rules key on a workspace confinement; a confinement with no workspace (the operator's
    # spec_regen) is not a hosted run either.
    assert classify_tool("Bash", {"command": form}, confine=None) == baseline


@pytest.mark.parametrize("form", OPERATOR_PROMOTED_TO_DENY_PRD112)
def test_prd112_promoted_env_dump_and_network_rows_deny_on_operator_too(form):
    """PRD-112 R2/R3 promoted these 7 former hosted-only rows into the shared base classifier."""
    assert classify_tool("Bash", {"command": form}) == "deny", form


def test_a_confinement_with_no_workspace_is_not_hosted(tmp_path):
    from agent.hosted_shell import hosted_refusal

    c = Confinement(
        read_roots=(tmp_path,), write_roots=(tmp_path,), cwd=tmp_path, workspace_id=None
    )
    assert hosted_refusal("echo $ANTHROPIC_API_KEY", c) is None
