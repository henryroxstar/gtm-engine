"""Doc-freshness gates for the docs no generator owns.

Every doc in this repo that has a *generator* stayed correct on its own
(``docs/SKILLS.md`` via ``tests/skills/test_codegen.py``, ``docs/knowledge-usage.md``
via ``tests/skills/test_knowledge_usage.py`` — both drift-gated). Every doc a *human*
maintains drifted: on 2026-08-15 an audit found ``README.md`` claiming 43 skills while
the generated inventory said 44, the umbrella build spec citing schema ``V001-V008``
against a tree at ``V020``, and a locked decision naming a repo URL that 404s after a
rename. All three had been wrong for weeks with CI green.

These gates cover the mechanically-checkable subset of that class. They deliberately do
NOT try to prove a narrative is current — no test can. The umbrella's §0 status table
still depends on the repo's Definition of Done; what is enforced here is only the part
where a number in prose must equal a number derivable from the tree.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from gtm_core.skills import registry

REPO = Path(__file__).resolve().parents[2]


# ── 1. Hand-maintained skill counts ─────────────────────────────────────────────
# docs/SKILLS.md is generated and already gated. These three are hand-written and are
# the user-facing surfaces: the plugin manifest a user installs, and the two READMEs
# they read first. The Definition of Done lists them as a manual checklist item and warns
# that "a new skill can pass all eight gates and still be invisible to a user" — this
# turns the count half of that warning into a gate.


def _skill_count() -> int:
    return len(registry.all_skills())


@pytest.mark.parametrize(
    ("rel_path", "pattern", "fix"),
    [
        (
            "README.md",
            r"## GTM skill suite \((\d+) skills",
            "update the heading and the categorized table below it",
        ),
        (
            "plugin/README.md",
            r"The full set is \*\*(\d+) skills\*\*",
            "update the count",
        ),
    ],
)
def test_hand_maintained_skill_count_matches_registry(
    rel_path: str, pattern: str, fix: str
) -> None:
    text = (REPO / rel_path).read_text(encoding="utf-8")
    match = re.search(pattern, text)
    assert match is not None, (
        f"{rel_path}: could not find the skill-count line (pattern: {pattern})"
    )
    claimed = int(match.group(1))
    assert claimed == _skill_count(), (
        f"{rel_path} claims {claimed} skills; the registry has {_skill_count()} — {fix}. "
        "Generated inventory: docs/SKILLS.md."
    )


def test_plugin_manifest_count_and_enumeration_match_registry() -> None:
    """The manifest carries BOTH a count and an explicit list; drift either way is
    user-visible in the plugin marketplace, so check both against the registry."""
    manifest = json.loads((REPO / "plugin/.claude-plugin/plugin.json").read_text(encoding="utf-8"))
    description = manifest["description"]

    match = re.search(r"(\d+) skills:", description)
    assert match is not None, "plugin.json description has no 'N skills:' enumeration"
    claimed = int(match.group(1))
    assert claimed == _skill_count(), (
        f"plugin.json claims {claimed} skills; the registry has {_skill_count()}"
    )

    # The enumeration is the tail of the description after "N skills:", comma-separated.
    listed = {
        name.strip().rstrip(".")
        for name in description.split(f"{claimed} skills:", 1)[1].split(",")
        if name.strip()
    }
    expected = {s.name for s in registry.all_skills()}
    assert listed == expected, (
        "plugin.json's enumerated skill list drifted from the registry — "
        f"missing: {sorted(expected - listed)}; unknown: {sorted(listed - expected)}"
    )


# ── 1b. Hand-maintained pack inventory ─────────────────────────────────────────
# Same class as the skill count above, and it drifted the same way: on 2026-09-05 an audit
# found README.md claiming "Four packs ship in-repo — planning · marketing · prospecting ·
# solution-architecture" against a tree holding NINE packs and 22 graph variants. The whole
# creator (video) lane — 7 variants — was invisible in "what it does out of the box" while
# its ten skills were listed in the skill table two sections below. The count gate written
# in August covered skills only; this is the same gate for the layer above them.


def _pack_variants() -> dict[str, int]:
    """Pack slug -> number of graph variants, read off packs/ on disk."""
    root = REPO / "packs"
    assert root.is_dir(), "packs/ not found"
    return {
        d.name: len(list((d / "graphs").glob("*.toml")))
        for d in sorted(root.iterdir())
        if d.is_dir() and (d / "graphs").is_dir()
    }


#: README `### <heading>` -> the pack slug under packs/ that section describes. Only the packs the
#: README gives a section of their own; the rest are covered by the inventory test below.
_README_PACK_SECTIONS: dict[str, str] = {
    "Marketing": "marketing",
    "Video": "video",
    "Prospecting": "prospecting",
    "Solution architecture": "solution-architecture",
}

_H3 = re.compile(r"^### (.+?)\s*$", re.MULTILINE)


def _readme_section(text: str, heading: str) -> str:
    """The README block under one `### heading`, down to the next one."""
    match = re.search(rf"^### {re.escape(heading)}\s*$", text, re.MULTILINE)
    assert match, f"README.md has no `### {heading}` section"
    tail = text[match.end() :]
    nxt = _H3.search(tail)
    return tail[: nxt.start()] if nxt else tail


def _pack_node_ids(slug: str) -> set[str]:
    from gtm_core.packs.loader import load_pack_graph

    graphs = sorted((REPO / "packs" / slug / "graphs").glob("*.toml"))
    assert graphs, f"packs/{slug}/graphs/ has no variants"
    ids: set[str] = set()
    for path in graphs:
        ids |= set(load_pack_graph(path).ids)
    return ids


@pytest.mark.parametrize(
    ("heading", "slug"), sorted(_README_PACK_SECTIONS.items()), ids=lambda v: str(v)
)
def test_readme_pack_block_names_every_node_in_that_packs_graphs(heading: str, slug: str) -> None:
    """Every node a pack actually runs is named in the README block that describes it.

    ``test_readme_pack_inventory_matches_disk`` proves a pack is *named*; it cannot prove the
    description is *true*. Both gaps this found on its first run were real and load-bearing:
    `sequence-enroll`, the node that actually pushes leads to a third-party processor and that
    the agent is denied outright, appeared nowhere — the README described a flow that stopped one
    node before the only step with an external effect. And `cross-modal-campaign`'s three-way
    fan-out (`format-plan` → `text-studio` + `image-studio` + video) was named in the variants
    row and absent from the flow, so the one shape a reader could not guess was the one not shown.

    A node matches when its id appears, or when every hyphen-separated part of it does — the
    README writes prose ("fans research out into evidence + competitive"), not node ids, and
    requiring the literal id would be a style rule wearing a contract's clothes. The direction is
    deliberately one-way: a node absent from the prose is a finding; prose with no node behind it
    is just prose.
    """
    block = _readme_section((REPO / "README.md").read_text(encoding="utf-8"), heading).lower()
    missing = sorted(
        node
        for node in _pack_node_ids(slug)
        if node not in block and not all(part in block for part in node.split("-"))
    )
    assert not missing, (
        f"README.md's `### {heading}` block does not name {missing} — nodes packs/{slug}/ "
        "actually runs. A flow a reader cannot see is a step that happens without them."
    )


def test_every_readme_pack_section_maps_to_a_pack_on_disk() -> None:
    """The instrument check on the map above.

    A typo in a heading, or a pack renamed on disk, would make every case above pass by
    describing nothing — the section lookup asserts, but only if the parametrization still names
    a real pair. This pins both halves independently.
    """
    text = (REPO / "README.md").read_text(encoding="utf-8")
    for heading, slug in _README_PACK_SECTIONS.items():
        assert (REPO / "packs" / slug / "graphs").is_dir(), f"packs/{slug}/graphs/ missing"
        assert _readme_section(text, heading).strip(), f"`### {heading}` section is empty"
    assert _README_PACK_SECTIONS


def test_readme_pack_inventory_matches_disk() -> None:
    """The README's pack count, variant count, and pack names must match packs/.

    Both numbers are spelled exactly once (in "What it does out of the box"); everywhere
    else links to that section rather than restating them, so there is one place to fix.
    """
    packs = _pack_variants()
    assert packs, "no packs with a graphs/ directory found"
    text = (REPO / "README.md").read_text(encoding="utf-8")

    for pattern, actual, what in (
        (r"\*\*(\d+) packs ship in-repo", len(packs), "pack count"),
        (r"spanning (\d+) workflow variants", sum(packs.values()), "variant count"),
    ):
        found = re.findall(pattern, text)
        assert found, f"README.md: no {what} line matching {pattern!r}"
        assert len(found) == 1, (
            f"README.md states the {what} in {len(found)} places; it must be spelled once "
            "and linked to from anywhere else (a restated number goes stale silently)."
        )
        assert int(found[0]) == actual, (
            f"README.md claims {found[0]} for the {what}; packs/ has {actual} "
            f"({len(packs)} packs, {sum(packs.values())} variants). Update "
            "'What it does out of the box'."
        )

    lowered = text.lower()
    for slug in packs:
        assert slug.replace("-", " ") in lowered, (
            f"packs/{slug}/ ships but is not named in README.md's pack table — a pack a "
            "reader cannot discover is a pack that does not exist to them."
        )


# ── 1c. README internal anchors ────────────────────────────────────────────────
# The README is the source of truth for BOTH cuts (scripts/oss_readme.py renders the public
# one from it), so a dead in-page link ships twice. Some anchors embed a number the gates
# above force to change -- e.g. #gtm-skill-suite-58-skills--all-profile-driven -- which
# makes an unchecked table of contents a drift surface, not a convenience.


def _github_slug(heading: str) -> str:
    """GitHub's heading-anchor slug: lowercase, drop punctuation, spaces to hyphens."""
    slug = re.sub(r"[^\w\s-]", "", heading.strip().lower(), flags=re.UNICODE)
    return slug.replace(" ", "-")


def test_readme_internal_anchors_resolve() -> None:
    is_public = not (REPO / "scripts/oss-export.sh").exists()
    min_readmes = 1 if is_public else 6
    readme_files = sorted(REPO.glob("README*.md"))
    assert len(readme_files) >= min_readmes, (
        f"Expected at least {min_readmes} README files, found: {readme_files}"
    )
    for path in readme_files:
        text = path.read_text(encoding="utf-8")
        headings = {
            _github_slug(line.lstrip("#").strip())
            for line in text.splitlines()
            if re.match(r"#{1,6} \S", line)
        }
        md_anchors = re.findall(r"\]\(#([^)]+)\)", text)
        html_anchors = re.findall(r"<a\s+href=\"#([^\"]+)\"", text)
        dead = sorted({a for a in (md_anchors + html_anchors) if a not in headings})
        assert not dead, (
            f"{path.name} links to headings that do not exist: {dead}. Known anchors: {sorted(headings)}"
        )

    # Also verify rendered public README.md anchors
    try:
        import sys

        if str(REPO) not in sys.path:
            sys.path.insert(0, str(REPO))
        import scripts.oss_readme as oss_readme

        raw_readme = (REPO / "README.md").read_text(encoding="utf-8")
        rendered_readme = oss_readme.render(raw_readme)
        rendered_headings = {
            _github_slug(line.lstrip("#").strip())
            for line in rendered_readme.splitlines()
            if re.match(r"#{1,6} \S", line)
        }
        rendered_md_anchors = re.findall(r"\]\(#([^)]+)\)", rendered_readme)
        rendered_html_anchors = re.findall(r"<a\s+href=\"#([^\"]+)\"", rendered_readme)
        dead_rendered = sorted(
            {a for a in (rendered_md_anchors + rendered_html_anchors) if a not in rendered_headings}
        )
        assert not dead_rendered, (
            f"Rendered public README.md links to headings that do not exist: {dead_rendered}"
        )
    except ImportError:
        pass


# ── 2. Documented schema range vs. backend/schema/ ──────────────────────────────
# The build spec cited V001-V004 in three places and V001-V008 in two while the tree was
# at V020 — a reader sizing up the data spine would have been six months out of date.

#: The umbrella build spec. A private-tree doc — it is NOT in the OSS carve's SHIPPING_DOCS,
#: so both gates below feature-detect it and skip. Spelled once, here, because the export's
#: doc-reference gate holds every OTHER `docs/*.md` mention in the carve to "must exist";
#: this one is registered in that gate's allowlist as a guarded, absent-by-design reference.
_UMBRELLA = "docs/content-os-build-spec.md"


def _max_migration() -> int:
    versions: list[int] = []
    for path in (REPO / "backend/schema").glob("V*.sql"):
        m = re.match(r"V(\d+)__", path.name)
        if m:
            versions.append(int(m.group(1)))
    assert versions, "no migrations found under backend/schema/"
    return max(versions)


def test_documented_schema_range_matches_disk() -> None:
    """Any doc citing a ``V001-VNNN`` range must cite the real head migration.

    A doc may legitimately describe an *older* phase's scope (e.g. "Phase C laid
    V001-V004"), so only ranges that start at V001 AND are presented as the current
    extent are checked — enforced by requiring the head to appear at least once in
    each file that cites any V001- range.
    """
    if not (REPO / _UMBRELLA).exists():
        # Private umbrella doc, not in the OSS carve's SHIPPING_DOCS — nothing to check.
        pytest.skip(f"{_UMBRELLA} not present (private umbrella doc)")
    head = _max_migration()
    head_token = f"V{head:03d}"

    for rel_path in (_UMBRELLA,):
        text = (REPO / rel_path).read_text(encoding="utf-8")
        cited = re.findall(r"V001[–-]V(\d{3})", text)
        if not cited:
            continue
        assert head_token in text, (
            f"{rel_path} cites schema range(s) V001-V{max(cited)} but never mentions "
            f"the head migration {head_token} (backend/schema/ is at {head_token}). "
            "Either update the range or state explicitly which phase the older range describes."
        )
        schema_at_match = re.search(r"Schema is at \*\*V(\d{3})\*\*", text)
        if schema_at_match:
            claimed_head = f"V{schema_at_match.group(1)}"
            assert claimed_head == head_token, (
                f"{rel_path} states 'Schema is at **{claimed_head}**', but head migration is {head_token}."
            )


# ── 2b. Documented rule range vs. docs/RULES.md ────────────────────────────────
# Identical in shape to the schema-range gate above, and it had drifted just as far: on
# 2026-09-05, RULES.md held §R1-§R10 while README.md, CLAUDE.md's documentation map, the
# umbrella, and two files that SHIP to the public repo all still said §R1-§R8 or §R1-§R9.
# A dated design doc may legitimately cite the range as it stood, so only the living
# surfaces below are gated -- never docs/prds/ or docs/archive/.

#: Living docs that state the enforced-rule range as current fact. Feature-detected:
#: some are private-only, some are the public-carve sources.
_RULE_RANGE_DOCS = (
    "README.md",
    "CLAUDE.md",
    "docs/content-os-build-spec.md",
    "oss/CONTRIBUTING.md",
    "oss/readme/development-lead.md",
    "oss/overlays/docs/ARCHITECTURE.md",
)


def _max_rule() -> int:
    text = (REPO / "docs/RULES.md").read_text(encoding="utf-8")
    rules = [int(n) for n in re.findall(r"^## \u00a7R(\d+)", text, re.MULTILINE)]
    assert rules, "no '## \u00a7RN' headings found in docs/RULES.md"
    return max(rules)


def test_documented_rule_range_matches_rules_md() -> None:
    head = _max_rule()
    checked = 0
    for rel_path in _RULE_RANGE_DOCS:
        path = REPO / rel_path
        if not path.is_file():
            continue  # private-only doc absent from this tree (e.g. the OSS carve)
        checked += 1
        for cited in re.findall(r"\u00a7R1[\u2013-]\u00a7R(\d+)", path.read_text(encoding="utf-8")):
            assert int(cited) == head, (
                f"{rel_path} cites the enforced rules as \u00a7R1-\u00a7R{cited}, but docs/RULES.md "
                f"defines \u00a7R1-\u00a7R{head}. Update the range (or, for a historical claim, "
                "say which date it describes)."
            )
    assert checked, f"none of {_RULE_RANGE_DOCS} exist -- the gate is inert"


# ── 3. A recent PRD must be reachable from the umbrella ─────────────────────────
# CLAUDE.md's documentation map makes content-os-build-spec.md the umbrella source of
# truth. Track A (12 work items, 5 stacked PRs, 3 PRDs) landed 2026-08-09 and the
# umbrella had no record of it at all until 2026-08-15. A PRD nobody links is a design
# only its author knows about.

# PRDs deliberately outside the umbrella's scope. The umbrella covers the *engine* and its
# productization; a build spec for one named customer's demo is tenant work whose owner doc
# lives under content/, so linking it here would put a customer in the engine narrative.
#
# The list lives beside the PRDs rather than here because every entry IS a customer name, and
# this file ships in the public carve while docs/prds/ does not (R9: third-party identity stays
# out of code). One filename per line; `#` comments and blank lines ignored. Absent -> empty,
# which is also what the carve sees, where the test skips for want of docs/prds anyway.
_UMBRELLA_EXEMPT_FILE = REPO / "docs/prds/.umbrella-exempt"


def _umbrella_exempt() -> frozenset[str]:
    if not _UMBRELLA_EXEMPT_FILE.exists():
        return frozenset()
    return frozenset(
        line.strip()
        for line in _UMBRELLA_EXEMPT_FILE.read_text().splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    )


def test_recent_prds_are_referenced_by_the_umbrella() -> None:
    """Every PRD dated within 30 days of the newest PRD must be named in the umbrella.

    Anchored to the newest PRD rather than today's date so the gate is deterministic and
    does not spontaneously fail on a quiet month or in a stale checkout.
    """
    if not (REPO / "docs/prds").exists():
        # docs/prds is excluded from the OSS carve by design (private design docs).
        pytest.skip("docs/prds not present (private design docs)")
    prds = sorted((REPO / "docs/prds").glob("20*-*.md"))
    assert prds, "no PRDs found"

    def _date(path: Path) -> str:
        match = re.match(r"(\d{4}-\d{2}-\d{2})-", path.name)
        return match.group(1) if match else ""

    newest = max(_date(p) for p in prds)
    year, month, day = (int(part) for part in newest.split("-"))
    # 30-day window, approximated by month arithmetic — exact day math is not needed,
    # the gate only has to catch "a whole program landed and nobody linked it".
    cutoff_month = month - 1 if month > 1 else 12
    cutoff_year = year if month > 1 else year - 1
    cutoff = f"{cutoff_year:04d}-{cutoff_month:02d}-{day:02d}"

    umbrella = (REPO / _UMBRELLA).read_text(encoding="utf-8")
    unreferenced = [
        path.name
        for path in prds
        if _date(path) >= cutoff
        and path.name not in _umbrella_exempt()
        and path.name not in umbrella
    ]
    assert not unreferenced, (
        f"PRD(s) dated on or after {cutoff} are not referenced anywhere in {_UMBRELLA} "
        f"(§0 status row or document map): {unreferenced}. "
        "Add a row, or add the filename to docs/prds/.umbrella-exempt with a reason."
    )


def test_backup_retention_disclosure_and_pending_hygiene() -> None:
    """HC-T17 / PRD-100 HC-R6.1 & HC-R6.3 (#821): privacy/runtime docs state the 14-day
    pre-migration dump & off-box backup retention schedule, and PENDING.md holds zero [x] items."""
    runtime_doc = REPO / "docs" / "reference" / "runtime-contract.md"
    sec_doc = REPO / "docs" / "SECURITY-SELF-ASSESSMENT.md"
    pending_doc = REPO / "PENDING.md"
    archive_doc = REPO.joinpath("docs", "archive", "pending-resolved-2026-11-22.md")

    if not pending_doc.is_file() or not sec_doc.is_file():
        pytest.skip("private docs not present in OSS carve")

    for doc in (runtime_doc, sec_doc):
        text = doc.read_text(encoding="utf-8")
        assert "14 days" in text or "14-day" in text, (
            f"{doc.relative_to(REPO)} must disclose the 14-day pre-migration dump retention window (#821)"
        )
        assert "gtm-prune-dumps.timer" in text, (
            f"{doc.relative_to(REPO)} must cite gtm-prune-dumps.timer for backup retention (#821)"
        )

    pending_lines = pending_doc.read_text(encoding="utf-8").splitlines()
    checked = [ln for ln in pending_lines if re.match(r"^\s*-\s*\[[xX]\]", ln)]
    assert not checked, f"PENDING.md must contain only open [ ] items: {checked[:3]}"
    assert archive_doc.is_file(), "expected archived pending resolved ledger"
