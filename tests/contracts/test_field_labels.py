"""Every field a person fills in has a plain label and help line (client-app issue 177).

The wording lives in one place per field (``gtm_core/field_labels.py`` for run inputs, knowledge
topics and connected services; ``agent/onboard/card_fields.py`` for the company card). These tests
walk the places fields are DECLARED, so a new field without wording fails here, and so does wording
that shows a person a file name, a command or an internal key.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from agent.onboard.card_fields import CARD_FIELDS, SECTION_HELP
from agent.onboard.card_save import _EDITABLE_SETTINGS, _EDITABLE_TOP_LEVEL
from agent.onboard.render import CARD_SECTIONS
from agent.readiness import check_readiness
from gtm_core import field_labels as fl
from gtm_core.knowledge_meta import EXCLUDED_DIRS
from gtm_core.messaging_intake.readiness import PRODUCT_ONBOARD_FILES
from gtm_core.packs.loader import _VALID_INTEGRATION_PROVIDERS, load_pack_inputs
from gtm_core.profile_readiness import CORE_TOPICS, OPTIONAL_TOPICS

REPO = Path(__file__).resolve().parents[2]

#: What a person must never be shown. Each pattern is proved by a known-bad line below.
INTERNAL_TEXT = {
    "backtick": re.compile(r"`"),
    "snake_case": re.compile(r"\b[A-Za-z0-9]+(?:_[A-Za-z0-9]+)+\b"),
    "file name": re.compile(r"\b[\w-]+\.(?:md|toml|py|json|jsonl|txt|css|ya?ml|env|csv)\b", re.I),
    "path": re.compile(r"(?:^|\s)[\w.<>-]*/[\w.<>-]+/|\b(?:knowledge|profiles|content|docs)/"),
    "command": re.compile(r"\b(?:python|uv run|pip|npm|git|curl)\b|(?<!\w)--?[a-z][\w-]+"),
    "document number": re.compile(r"\bPRD\b|§|#\d+|\b[A-Z]{1,3}-R?\d+\b"),
    "placeholder": re.compile(r"<[^>]*>|\{[^}]*\}"),
    "jargon": re.compile(
        r"\b(?:ICP|BYOK|payload|schema|frontmatter|slug|corpus|rubric|cohort|overlay|tenant|"
        r"skill|linter|variant|pack)\b",
        re.I,
    ),
}


def internal_text(text: str) -> list[str]:
    return [name for name, pattern in INTERNAL_TEXT.items() if pattern.search(text)]


@pytest.mark.parametrize(
    ("bad", "why"),
    [
        ("Set `voice` first.", "backtick"),
        ("Your brand_name", "snake_case"),
        ("Needs GTM_CONTENT_ROOT", "snake_case"),
        ("Add it to PROFILE.md", "file name"),
        ("Look in knowledge/brand", "path"),
        ("Run python to fix it", "command"),
        ("Pass --profile first", "command"),
        ("See PRD 075", "document number"),
        ("Tracked in #412", "document number"),
        ("Hello <Company>", "placeholder"),
        ("Your ICP", "jargon"),
    ],
)
def test_the_scan_catches_known_bad_text(bad: str, why: str) -> None:
    assert why in internal_text(bad)


def test_the_scan_passes_plain_text() -> None:
    assert (
        internal_text("Who do you sell to? For example, heads of finance at 50-500 people.") == []
    )


def _declared_pack_inputs() -> list[tuple[str, str, str]]:
    out: list[tuple[str, str, str]] = []
    for path in sorted((REPO / "packs").glob("*/inputs.toml")):
        inputs = load_pack_inputs(path)
        pack = path.parent.name
        out += [(pack, "setting", s.key) for s in inputs.settings]
        out += [(pack, "knowledge", k.topic) for k in inputs.knowledge]
        out += [(pack, "context", c.name) for c in inputs.context]
        out += [(pack, "integration", i.provider) for i in inputs.integrations]
    return out


def test_every_declared_pack_input_has_a_label_and_help() -> None:
    declared = _declared_pack_inputs()
    assert len(declared) > 30, "the walk over packs/*/inputs.toml found almost nothing"
    missing = [d for d in declared if set(fl.copy_for(d[1], d[2])) != {"label", "help"}]
    assert missing == [], "add these to gtm_core/field_labels.py"


def test_a_field_nobody_described_is_reported_missing() -> None:
    """The known-bad half of the walk above: an undescribed field has no wording to fall back on."""
    assert fl.copy_for("setting", "a_brand_new_setting") == {}
    assert fl.copy_for("knowledge", "a-brand-new-topic") == {}
    assert fl.copy_for("no-such-kind", "voice") == {}


def test_every_provider_has_a_label_and_help() -> None:
    assert set(fl.PROVIDER_NAMES) == set(_VALID_INTEGRATION_PROVIDERS)
    for provider in _VALID_INTEGRATION_PROVIDERS:
        assert set(fl.copy_for("integration", provider)) == {"label", "help"}


def test_a_budget_the_work_only_aims_for_is_not_called_a_limit() -> None:
    copy = fl.SETTINGS["monthly_tool_budget_usd"]
    assert "limit" not in copy.label.lower()


def test_every_known_knowledge_topic_has_a_label_and_help() -> None:
    topics = [*CORE_TOPICS, *OPTIONAL_TOPICS, *(name for name, _, _ in PRODUCT_ONBOARD_FILES)]
    starters = REPO / "profiles" / "_template" / "knowledge"
    topics += [
        p.relative_to(starters).as_posix()
        for p in starters.rglob("*")
        if p.suffix in (".md", ".txt", ".toml")
        and not EXCLUDED_DIRS & set(p.relative_to(starters).parts[:-1])
    ]
    topics += [f for _, _, files in CARD_SECTIONS for f in files if not f.endswith(".css")]
    missing = [t for t in topics if set(fl.copy_for("knowledge", t)) != {"label", "help"}]
    assert missing == []


def test_a_topic_is_found_however_it_is_written() -> None:
    bare = fl.copy_for("knowledge", "icp-personas")
    assert bare
    for spelling in (
        "icp-personas.md",
        "knowledge/icp-personas.md",
        "products/picker/icp-personas.md",
    ):
        assert fl.copy_for("knowledge", spelling) == bare


def _card_paths() -> set[str]:
    """Every value the company card can save, from the draft's own schema."""
    schema = json.loads((REPO / "schemas" / "profile-draft.schema.json").read_text("utf-8"))
    paths: set[str] = set()

    def walk(node: dict, prefix: str) -> None:
        if "properties" in node:
            for key, child in node["properties"].items():
                walk(child, f"{prefix}.{key}" if prefix else key)
        elif isinstance(node.get("items"), dict) and "properties" in node["items"]:
            paths.add(prefix)
            walk(node["items"], f"{prefix}[]")
        else:
            paths.add(prefix)

    walk(schema, "")
    # Written by the reader, not by a person: where the text came from and what it could not find.
    not_asked = {"source", "confidence", "gaps"}
    return {
        p
        for p in paths
        if (top := re.split(r"[.\[]", p)[0]) in _EDITABLE_TOP_LEVEL - not_asked
        and p != "company.slug"  # never changes
        and (top != "settings" or p.split(".")[1] in _EDITABLE_SETTINGS)
    }


def test_every_company_card_field_has_a_label_and_help() -> None:
    declared = _card_paths()
    assert {"company.name", "icp.personas[].title", "pillars"} <= declared
    assert set(CARD_FIELDS) == declared
    assert set(SECTION_HELP) == {key for key, _, _ in CARD_SECTIONS}


def _all_copy() -> dict[str, fl.Copy]:
    out = {f"card {k}": v for k, v in CARD_FIELDS.items()}
    out |= {f"section {k}": fl.Copy("Section", v) for k, v in SECTION_HELP.items()}
    for kind, table in fl.TABLES.items():
        out |= {f"{kind} {k}": v for k, v in table.items()}
    return out


def test_no_label_or_help_shows_internal_text() -> None:
    copy = _all_copy()
    assert len(copy) > 100
    found = {
        f"{name} ({part})": hits
        for name, entry in copy.items()
        for part, text in entry.as_dict().items()
        if (hits := internal_text(text))
    }
    assert found == {}


def test_labels_are_short_and_help_is_a_sentence() -> None:
    for name, entry in _all_copy().items():
        assert entry.label.strip() and len(entry.label) <= 60, name
        assert entry.help.strip() and len(entry.help) <= 200, name
        assert entry.help.rstrip()[-1] in ".?!", name


def test_no_readiness_reason_shows_internal_text(tmp_path: Path) -> None:
    """What the app prints under a piece of work when nothing at all has been filled in."""
    (tmp_path / "acme").mkdir()
    (tmp_path / "acme" / "PROFILE.md").write_text("# empty\n", encoding="utf-8")
    reasons: set[str] = set()
    for path in sorted((REPO / "packs").glob("*/inputs.toml")):
        report = check_readiness(tmp_path, "acme", load_pack_inputs(path), context={})
        reasons |= {i.detail for i in report.items if i.detail}
    assert len(reasons) > 15
    assert {r: hits for r in reasons if (hits := internal_text(r))} == {}
