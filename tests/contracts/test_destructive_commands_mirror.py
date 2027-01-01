"""``DESTRUCTIVE_COMMANDS`` and the ``.claude/settings.json`` deny rules agree (PRD-075 A1-R21, T45).

The code classifier in ``agent/permissions/`` is authoritative for a headless run. The settings
deny rules are the floor under an interactive Claude Code session on the laptop, which is refused the
same commands: the operator types them. Two lists that must agree drift, so this holds them together
the way the writer-set contract holds ``PROMOTING_COMMANDS`` to the RULES.md table: every
``(module, verb)`` of the code table has a deny rule for each way a shell spells the interpreter, and
no rule names a verb the table does not (a stale rule would deny a safe verb to the operator's own
session). Both directions have a planted control.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from agent.permissions import DESTRUCTIVE_COMMANDS
from tests.conftest import IS_PUBLIC_CUT

REPO = Path(__file__).resolve().parents[2]

#: The ways a Bash prefix rule can spell the interpreter. A prefix rule matches the literal start of
#: the command, so each spelling is its own rule.
LAUNCHERS = ("uv run python -m", "uv run python3 -m", "python -m", "python3 -m")

_RULE = re.compile(
    r"^Bash\((?P<launcher>.+?) (?P<module>[A-Za-z_][\w.]*)(?: (?P<verb>[\w-]+))?:\*\)$"
)


def expected_rules(table: dict[str, frozenset[str]]) -> set[str]:
    rules = set()
    for module, verbs in table.items():
        for launcher in LAUNCHERS:
            if "*" in verbs:
                rules.add(f"Bash({launcher} {module}:*)")
                continue
            rules.update(f"Bash({launcher} {module} {verb}:*)" for verb in verbs)
    return rules


def deny_rules() -> list[str]:
    settings = json.loads((REPO / ".claude" / "settings.json").read_text(encoding="utf-8"))
    return list(settings["permissions"]["deny"])


def drift(deny: list[str], table: dict[str, frozenset[str]]) -> tuple[set[str], set[str]]:
    """``(missing, stale)``: rules the table needs and the file lacks; destructive-looking rules the
    table does not justify (a rule naming one of the table's modules with a verb it does not list)."""
    want = expected_rules(table)
    have = set(deny)
    stale = set()
    for rule in have - want:
        m = _RULE.match(rule)
        if m and m["launcher"] in LAUNCHERS and m["module"] in table:
            stale.add(rule)
    return want - have, stale


def test_every_destructive_verb_has_a_deny_rule_for_each_spelling():
    missing, stale = drift(deny_rules(), DESTRUCTIVE_COMMANDS)
    assert not missing, f"add to .claude/settings.json permissions.deny: {sorted(missing)}"
    assert not stale, f"rules the DESTRUCTIVE_COMMANDS table does not list: {sorted(stale)}"


def test_the_table_is_not_empty_and_every_module_is_a_real_module():
    assert DESTRUCTIVE_COMMANDS
    for module in DESTRUCTIVE_COMMANDS:
        if IS_PUBLIC_CUT and module.startswith(("backend.", "mcp_server.", "scripts.")):
            continue
        path = REPO / Path(*module.split("."))
        assert path.with_suffix(".py").is_file() or (path / "__init__.py").is_file(), module


# ── an oracle that does not derive from LAUNCHERS ─────────────────────────────────────────────

#: The four literal rules for the company delete, written out by hand. ``expected_rules`` builds its
#: strings from ``LAUNCHERS``, so a launcher dropped from that tuple would drop its rule from both
#: lists at once and the drift check would stay green. These four strings do not depend on it.
COMPANY_DELETE_RULES = frozenset(
    {
        "Bash(uv run python -m agent.onboard_cli delete-company:*)",
        "Bash(uv run python3 -m agent.onboard_cli delete-company:*)",
        "Bash(python -m agent.onboard_cli delete-company:*)",
        "Bash(python3 -m agent.onboard_cli delete-company:*)",
    }
)


def test_the_company_delete_oracle_is_in_both_lists():
    assert COMPANY_DELETE_RULES <= set(deny_rules()), "a settings.json deny rule is gone"
    assert COMPANY_DELETE_RULES <= expected_rules(DESTRUCTIVE_COMMANDS), "the code table lost it"


def test_control_the_oracle_goes_red_when_a_launcher_is_dropped(monkeypatch):
    import sys

    monkeypatch.setattr(sys.modules[__name__], "LAUNCHERS", LAUNCHERS[:-1])
    assert not COMPANY_DELETE_RULES <= expected_rules(DESTRUCTIVE_COMMANDS)


# ── the planted controls: the checker goes red on each bad shape ──────────────────────────────


def test_control_a_removed_rule_is_reported_missing():
    deny = deny_rules()
    victim = "Bash(uv run python -m gtm_core.knowledge_staging delete:*)"
    assert victim in deny
    missing, _ = drift([r for r in deny if r != victim], DESTRUCTIVE_COMMANDS)
    assert missing == {victim}


def test_control_a_new_verb_in_the_table_without_a_rule_is_reported():
    grown = {
        **DESTRUCTIVE_COMMANDS,
        "gtm_core.product_declare": frozenset({"remove", "edit", "wipe"}),
    }
    missing, _ = drift(deny_rules(), grown)
    assert {m for m in missing if " wipe:" in m} and len(missing) == len(LAUNCHERS)


def test_control_a_rule_for_a_verb_the_table_lacks_is_reported_stale():
    deny = [*deny_rules(), "Bash(uv run python -m gtm_core.product_declare add:*)"]
    _, stale = drift(deny, DESTRUCTIVE_COMMANDS)
    assert stale == {"Bash(uv run python -m gtm_core.product_declare add:*)"}


def test_control_an_unrelated_deny_rule_is_not_stale():
    deny = [*deny_rules(), "Bash(rm:*)", "Read(**/.env)"]
    assert drift(deny, DESTRUCTIVE_COMMANDS)[1] == set()
