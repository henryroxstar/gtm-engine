"""HS-T13, HS-T15 (PRD-086 HS-R3 item 2): one closed table decides every environment write in a hosted
run, in every write form (PRD-082 T1e, widened; T2's controls).

The protected names are a FIXED list copied here from PRD §3.1 ``HS-R3`` item 2 (not read from the
table, review QA-5), so dropping a name from the table fails ``test_the_protected_table_contains_the_prd_list``
and the property test. The draws cover every write form of item 1, the ``builtin``/``command``/``env``
prefixes, and quoting and whitespace variants.
"""

from __future__ import annotations

import pytest

hypothesis = pytest.importorskip("hypothesis")
from hypothesis import given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

from agent.path_confinement import Confinement, prepare_workspace_cwd  # noqa: E402
from agent.permissions import classify_tool  # noqa: E402

#: PRD §3.1 HS-R3 item 2, copied by hand: today's script_exec._DANGEROUS_EXEC_ENV is checked separately.
PRD_LOADER_NAMES = (
    "PYTHONUSERBASE",
    "PYTHONPLATLIBDIR",
    "HOME",
    "PATH",
    "XDG_CONFIG_HOME",
    "XDG_CONFIG_DIRS",
    "XDG_DATA_HOME",
    "LD_AUDIT",
    "GCONV_PATH",
    "LOCPATH",
    "LESSOPEN",
    "LESSCLOSE",
    "http_proxy",
    "https_proxy",
    "all_proxy",
    "no_proxy",
    "ftp_proxy",
    "HTTPS_PROXY",
    "All_Proxy",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "REQUESTS_CA_BUNDLE",
    "CURL_CA_BUNDLE",
    "NODE_EXTRA_CA_CERTS",
    "PYTHONPATH",
    "NODE_OPTIONS",
    "BASH_ENV",
    "LD_PRELOAD",
    # the 2026-11-17 audit's additions (I4, I9 and the review of the loader membership rule)
    "OPENSSL_CONF",
    "OPENSSL_MODULES",
    "OPENSSL_ENGINES",
    "PYTHONPYCACHEPREFIX",
    "PYTHONINSPECT",
    "XDG_CACHE_HOME",
    "PS0",
    "PS1",
    "PS2",
    "PS4",
    "PROMPT_COMMAND",
    "CDPATH",
    "TAR_OPTIONS",
    "PERLLIB",
    "PERL5DB",
    "SSLKEYLOGFILE",
)
PRD_TENANCY = (
    "GTM_CONTENT_ROOT",
    "GTM_PROFILES_ROOT",
    "GTM_WORKSPACE_ID",
    "GTM_WORKSPACES_ROOT",
    "WORKSPACE_ID",
    "ACTIVE_PROFILE",
)
#: Any name with one of these prefixes is a tenancy name too (audit RT-F2); a sample for the draws.
ENGINE_SAMPLE = ("GTM_PROFILE", "GTM_REPO_ROOT", "GTM_EMAIL_ENROLL_ENABLED", "HERMES_MODEL")
PROTECTED = (*PRD_LOADER_NAMES, *PRD_TENANCY, *ENGINE_SAMPLE, "PYTHONNOUSERSITE", "PYTHONSAFEPATH")

#: Every write form of HS-R3 item 1, as a template over {n} (the name) and {v} (a value).
FORMS = (
    "{n}={v} python3 -m json.tool content/acme/a.json",
    "{n}+={v} python3 -m json.tool content/acme/a.json",
    "{n}={v}",
    "export {n}={v}",
    "export {n}",
    "declare {n}={v}",
    "declare -g {n}={v}",
    "declare -n R={n}",
    "typeset {n}={v}",
    "readonly {n}={v}",
    "local {n}={v}",
    "printf -v {n} %s {v}",
    "printf -v{n} %s {v}",
    "read {n} < content/acme/a.txt",
    "read -r {n} <<< {v}",
    "read -a {n} < content/acme/a.txt",
    "mapfile -t {n} < content/acme/a.txt",
    "readarray {n} < content/acme/a.txt",
    "for {n} in {v}; do echo; done",
    "select {n} in {v}; do echo; done",
    "getopts ab {n}",
    "env {n}={v} python3 -m json.tool content/acme/a.json",
)
PREFIXES = ("", "builtin ", "command ")
VALUES = ("content/acme", "x.example:8080", "''", '""', "1")


@pytest.fixture(scope="module")
def hosted(tmp_path_factory):
    repo = tmp_path_factory.mktemp("repo")
    (repo / "plugin" / "x").mkdir(parents=True)
    prepare_workspace_cwd("ws-acme", repo)
    c = Confinement.for_workspace("ws-acme", repo, profile_name="acme")
    (c.write_roots[0] / "acme").mkdir(parents=True, exist_ok=True)
    (c.write_roots[0] / "acme" / "a.txt").write_text("x\n")
    return c


def _decide(c, cmd: str) -> str:
    return classify_tool("Bash", {"command": cmd}, confine=c)


@settings(max_examples=400, deadline=None)
@given(
    name=st.sampled_from(PROTECTED),
    form=st.sampled_from(FORMS),
    prefix=st.sampled_from(PREFIXES),
    value=st.sampled_from(VALUES),
    pad=st.sampled_from(("", " ", "  ")),
)
def test_protected_names_refused_for_every_generated_form(hosted, name, form, prefix, value, pad):
    if form.startswith("{n}") and prefix:
        prefix = ""  # a prefix assignment has no builtin/command spelling
    cmd = pad + prefix + form.format(n=name, v=value) + pad
    # Since the 2026-11-17 audit (RT-F2) a tenancy name is refused whatever it is set to, its own
    # value included: no carve-out for a value the path layer would allow.
    assert _decide(hosted, cmd) == "deny", cmd


def test_the_protected_table_contains_the_prd_list():
    from agent.hosted_shell import HARDENING_NAMES, LOADER_NAMES, PROXY_NAMES, TENANCY_NAMES

    for name in PRD_LOADER_NAMES:
        assert name in LOADER_NAMES or name.lower() in PROXY_NAMES, name
    assert set(PRD_TENANCY) == set(TENANCY_NAMES)
    from agent.hosted_shell import ENGINE_PREFIXES, is_tenancy_name

    assert ENGINE_PREFIXES == ("GTM_", "HERMES_")
    assert all(is_tenancy_name(n) for n in ENGINE_SAMPLE)
    assert HARDENING_NAMES == {"PYTHONNOUSERSITE", "PYTHONSAFEPATH"}
    assert "PAGER" not in LOADER_NAMES  # the membership rule keeps it out


LOADER_SAMPLE = ("HOME", "PATH", "XDG_CONFIG_HOME", "LD_AUDIT", "https_proxy", "LESSOPEN")


@pytest.mark.parametrize("name", LOADER_SAMPLE)
def test_loader_names_refused_and_unprotected_names_allowed(hosted, name):
    """HS-T15: each loader or route name is refused for each form, for WRITABLE_SCRIPT_EXEC."""
    from agent.path_confinement import WRITABLE_SCRIPT_EXEC, refusal
    from agent.shell_env_reads import DANGEROUS_EXEC_ENV

    for cmd in (
        f"{name}=content/acme python3 -m json.tool content/acme/a.json",
        f"export {name}=x.example:8080",
        f"printf -v {name} x",
    ):
        assert _decide(hosted, cmd) == "deny", cmd
        assert refusal("Bash", {"command": cmd}, hosted)[0] == WRITABLE_SCRIPT_EXEC, cmd
        if name in DANGEROUS_EXEC_ENV:
            # PRD-112 R4d promoted these loader/proxy vars (including indirect writes) to operator too.
            assert classify_tool("Bash", {"command": cmd}) == "deny", cmd
        else:
            assert classify_tool("Bash", {"command": cmd}) != "deny"  # operator: T2
    assert _decide(hosted, f"unset {name}") == "allow"  # unset of a loader name is allowed


def test_the_hardening_default_may_not_be_unset_and_controls_stay_allowed(hosted):
    for cmd in (
        "unset PYTHONNOUSERSITE",
        "PYTHONNOUSERSITE=0 python3 -m json.tool content/acme/a.json",
        "unset PYTHONSAFEPATH",
        "PYTHONSAFEPATH=0 python3 -m json.tool content/acme/a.json",
    ):
        assert _decide(hosted, cmd) == "deny", cmd
    for cmd in ("unset PAGER", "FOO= python -m gtm_core.paths", "w=0"):
        assert _decide(hosted, cmd) == "allow", cmd
        assert classify_tool("Bash", {"command": cmd}) == "allow", cmd
