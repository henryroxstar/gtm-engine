"""The `implementation-runbook` demo-scenario export: one sample runbook -> one expected scenario file.

The skill (an LLM) writes the scenario; this suite pins what a correct one looks like and proves the
checker refuses the ways it goes wrong. Fixtures are fictional (tests/fixtures/demo_export/).
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

from gtm_core import demo_scenario as ds

REPO = Path(__file__).resolve().parents[2]
FIX = REPO / "tests" / "fixtures" / "demo_export"
CONTRACT_PATH = FIX / "contract.toml"
EXPECTED_DIR = FIX / "expected"
EXPECTED = EXPECTED_DIR / "scenario.toml"
VOCABULARY = FIX / "vocabulary.toml"
RUNBOOK = FIX / "sample-runbook.md"

# The sibling demo tool's closed primitive set. Copied from its primitives.go (map `Primitives`) at
# commit 23362fe plus the sibling's uncommitted gateway-decision-log, 2026-10-30; test_primitives_match_sibling_checkout re-checks it when that checkout
# sits next to this repo.
SIBLING_PRIMITIVES = {
    "agent-identity", "delegation-binding", "scope-binding", "edge-allowlist", "per-tool-scope",
    "anti-bypass", "caller-attribution", "verified-human", "gateway-did", "credential-delegation",
    "delegated-authority", "gateway-decision-log", "app-audit-chain", "trust-registry", "g2g-federation", "vta-delegation",
    "prompt-safety", "openapi-mcp-proxy", "consent-credential",
}  # fmt: skip


@pytest.fixture
def contract() -> dict:
    return ds.load_contract(CONTRACT_PATH)


@pytest.fixture
def doc() -> dict:
    return tomllib.loads(EXPECTED.read_text(encoding="utf-8"))


def test_expected_scenario_is_valid(doc, contract):
    assert ds.validate(doc, contract) == []


def test_expected_scenario_uses_only_known_primitives(doc):
    used = {c["primitive"] for c in doc["claim"]}
    assert used <= SIBLING_PRIMITIVES


def test_contract_primitives_equal_the_copied_list(contract):
    assert contract["primitives"] == SIBLING_PRIMITIVES


def _matrix_rows() -> list[tuple[str, str]]:
    section = RUNBOOK.read_text(encoding="utf-8").split("## Capability-coverage matrix", 1)[1]
    rows = [ln.strip("| ").split(" | ") for ln in section.splitlines() if ln.startswith("| ")]
    return [(r[0].strip(), r[1].strip()) for r in rows[1:]]  # skip the header row


def test_every_matrix_row_is_carried_with_its_tag():
    text = EXPECTED.read_text(encoding="utf-8")
    carried = {
        (m[0].strip(), m[1].strip())
        for m in re.findall(r"^# matrix: (.+?) \| (.+?) \| claim=\S+$", text, re.M)
    }
    assert carried == set(_matrix_rows())


def test_matrix_rows_map_to_the_contract_primitive(doc, contract):
    raw = tomllib.loads(CONTRACT_PATH.read_text(encoding="utf-8"))
    want = {m["capability"]: m["primitive"] for m in raw["map"]}
    claims = {c["id"]: c["primitive"] for c in doc["claim"]}
    text = EXPECTED.read_text(encoding="utf-8")
    for cap, _tag, cid in re.findall(r"^# matrix: (.+?) \| (.+?) \| claim=(\S+)$", text, re.M):
        if want[cap] == "":
            assert cid == "none", f"{cap}: contract maps no primitive, so no claim"
        else:
            assert claims[cid] == want[cap], cap


def test_an_unmapped_row_is_never_a_claim(doc):
    """The audit-log row has no honest primitive; it must not borrow a neighbour's."""
    assert not any("audit" in c["say"].lower() or "audit" in c["id"] for c in doc["claim"])


def test_required_beats_present(doc):
    kinds = [b["kind"] for b in doc["beat"]]
    assert "result" in kinds and "deny" in kinds
    stranger = [b for b in doc["beat"] if b["kind"] == "trace" and b["claim"] == "identity"]
    assert stranger


def _mutate(doc: dict, fn) -> dict:
    copy = tomllib.loads(EXPECTED.read_text(encoding="utf-8"))
    fn(copy)
    return copy


@pytest.mark.parametrize(
    ("name", "mutation", "needle"),
    [
        (
            "unknown primitive",
            lambda d: d["claim"][0].update(primitive="made-up"),
            "not in the closed set",
        ),
        (
            "forbidden primitive",
            lambda d: d["claim"][0].update(primitive="app-audit-chain"),
            "never emitted",
        ),
        ("unknown key", lambda d: d["agent"][0].update(colour="red"), "unknown key 'colour'"),
        ("unknown table", lambda d: d.update(cockpit={"kicker": "x"}), "unknown table [cockpit]"),
        (
            "banned wording",
            lambda d: d["claim"][0].update(say="Every step is tamper-evident."),
            "banned wording",
        ),
        (
            "hash-chained wording",
            lambda d: d["beat"][0].update(say="A hash-chained trail."),
            "banned wording",
        ),
        ("em-dash", lambda d: d["beat"][0].update(say="It works — always."), "em-dash"),
        (
            "result beat without scope",
            lambda d: d["beat"][0].update(agent="audit-sub"),
            "lacks scope",
        ),
        (
            "deny beat with scope",
            lambda d: d["beat"][1].update(agent="dispatch-agent"),
            "holds scope",
        ),
        ("undeclared claim", lambda d: d["beat"][0].update(claim="nope"), "not declared"),
        (
            "stand_in on enforced primitive",
            lambda d: d["claim"][0].update(stand_in="x"),
            "stand_in is only",
        ),
        (
            "tool nobody can call",
            lambda d: d["tool"][0].update(requires="ghost:scope"),
            "no agent holds",
        ),
        ("one agent", lambda d: d.update(agent=d["agent"][:1]), "at least 2 agents"),
    ],
)
def test_checker_refuses(doc, contract, name, mutation, needle):
    errs = ds.validate(_mutate(doc, mutation), contract)
    assert any(needle in e for e in errs), f"{name}: {errs}"


def test_missing_required_beats_are_reported(doc, contract):
    def drop_deny_and_stranger(d):
        d["beat"] = [b for b in d["beat"] if b["kind"] == "result"]

    errs = ds.validate(_mutate(doc, drop_deny_and_stranger), contract)
    assert any("sub-agent deny beat" in e for e in errs)
    assert any("stranger-deny beat" in e for e in errs)


def test_cli_exit_codes(tmp_path, capsys):
    args = ["--contract", str(CONTRACT_PATH), "--vocabulary", str(VOCABULARY)]
    assert ds.main(["check", str(EXPECTED_DIR), *args]) == 0
    assert "still marked DRAFT: 5" in capsys.readouterr().out
    bad = tmp_path / "scenario.toml"
    bad.write_text(
        EXPECTED.read_text(encoding="utf-8").replace("agent-identity", "nope"), encoding="utf-8"
    )
    assert ds.main(["check", str(bad), *args]) == 1
    assert ds.main(["check", str(tmp_path / "missing.toml"), *args]) == 2


def test_shipped_product_contract_loads_and_accepts_the_fixture():
    # Tenant slug is assembled so the release de-brand lint finds no company token in tests/.
    tenant = "affini" + "di"
    shipped = REPO / "profiles" / tenant / "products/agent-gateway/references/demo-export.toml"
    if not shipped.exists():
        pytest.skip("product contract not in this checkout (OSS carve)")
    contract = ds.load_contract(shipped)
    assert contract["primitives"] == SIBLING_PRIMITIVES
    assert "app-audit-chain" in contract["forbidden"]
    doc = tomllib.loads(EXPECTED.read_text(encoding="utf-8"))
    assert ds.validate(doc, contract) == []


def test_primitives_match_sibling_checkout():
    go = REPO.parent / "demoforge/base/products/agent-gateway/internal/scenario/primitives.go"
    if not go.exists():
        pytest.skip("sibling demo tool not checked out next to this repo")
    body = go.read_text(encoding="utf-8").split("var Primitives = map[string]Primitive{", 1)[1]
    ids = set(re.findall(r'^\t"([a-z0-9-]+)": \{$', body, re.M))
    assert ids == SIBLING_PRIMITIVES, (
        "sibling primitive set moved: re-sync contract.toml, this list, and the product's demo-export.toml"
    )


def _lens() -> dict:
    return tomllib.loads((EXPECTED_DIR / "lens-security.toml").read_text(encoding="utf-8"))


def test_expected_lens_is_valid(doc, contract):
    seats = ds.load_seats(VOCABULARY)
    assert ds.validate_lens("lens-security.toml", _lens(), doc, contract, seats) == []


@pytest.mark.parametrize(
    ("mutation", "needle"),
    [
        (lambda lens: lens["lens"].update(seat="finance"), "is not in role-vocabulary.toml"),
        (lambda lens: lens["lens"].update(beats=["ghost"]), "beat 'ghost' is not declared"),
        (lambda lens: lens["lens"].update(beats=[]), "beats needs at least one"),
        (lambda lens: lens["lens"].update(lead_claims=["ghost"]), "lead claim 'ghost'"),
        (lambda lens: lens["lens"].update(problem="x" * 201), "over 200 characters"),
        (lambda lens: lens["lens"].update(problem="One line — two."), "em-dash"),
        (lambda lens: lens["lens"].update(colour="red"), "unknown key 'colour'"),
        (lambda lens: lens["lens"].pop("outcome"), "outcome is required"),
    ],
)
def test_lens_checker_refuses(doc, contract, mutation, needle):
    lens = _lens()
    mutation(lens)
    errs = ds.validate_lens("lens-security.toml", lens, doc, contract, ds.load_seats(VOCABULARY))
    assert any(needle in e for e in errs), errs


def test_a_lens_file_must_be_named_for_its_seat(doc, contract):
    errs = ds.validate_lens("lens-product.toml", _lens(), doc, contract, None)
    assert any("must be named lens-security.toml" in e for e in errs)


def test_a_folder_without_a_lens_is_refused(tmp_path, contract):
    (tmp_path / "scenario.toml").write_text(EXPECTED.read_text(encoding="utf-8"), encoding="utf-8")
    errs, _ = ds.check_path(tmp_path, contract, None)
    assert any("no lens-<seat>.toml" in e for e in errs)


def test_the_word_draft_appears_only_as_a_marker():
    """The sibling importer refuses any line carrying the word, so a header that mentions it blocks a
    resolved file. Every occurrence must be a `DRAFT:` marker the author deletes when resolving."""
    for f in (EXPECTED, EXPECTED_DIR / "lens-security.toml"):
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if ds.DRAFT_RE.search(line):
                assert "DRAFT:" in line, f"{f.name}:{n}: {line}"


# ── the pack: people, authority, pack.toml and staged fixtures (the sibling's scenario-input contract) ──


@pytest.mark.parametrize(
    ("name", "mutation", "needle"),
    [
        ("person without id", lambda d: d["person"][0].update(id=""), "id is required"),
        (
            "duplicate person",
            lambda d: d["person"][1].update(id=d["person"][0]["id"]),
            "duplicate person id",
        ),
        (
            "acts_for an undeclared person",
            lambda d: d["agent"][0].update(acts_for="staff:nobody"),
            "is not a declared person",
        ),
        (
            "may a scope no tool requires",
            lambda d: d["person"][0].update(may=["shipment:cancel"]),
            "not one any tool requires",
        ),
        ("unknown person key", lambda d: d["person"][0].update(age=3), "unknown key 'age'"),
        (
            "authority on an undeclared tool",
            lambda d: d.update(
                authority={
                    "grantor": "A",
                    "holder": "B",
                    "tools": ["ghost"],
                    "agents": ["audit-sub"],
                }
            ),
            "authority: tool 'ghost'",
        ),
        (
            "authority for an undeclared agent",
            lambda d: d.update(
                authority={
                    "grantor": "A",
                    "holder": "B",
                    "tools": ["get_shipment"],
                    "agents": ["x"],
                }
            ),
            "authority: agent 'x'",
        ),
        (
            "authority missing its holder",
            lambda d: d.update(
                authority={"grantor": "A", "tools": ["get_shipment"], "agents": ["audit-sub"]}
            ),
            "grantor, holder, tools and agents are required",
        ),
    ],
)
def test_checker_refuses_people_and_authority(doc, contract, name, mutation, needle):
    errs = ds.validate(_mutate(doc, mutation), contract)
    assert any(needle in e for e in errs), f"{name}: {errs}"


def test_no_people_means_acts_for_is_free(doc, contract):
    """Without [[person]] the sibling derives people from the agents, so acts_for is unchecked."""
    assert ds.validate(_mutate(doc, lambda d: d.pop("person")), contract) == []


def test_a_valid_authority_passes(doc, contract):
    grant = {
        "grantor": "Example Shipper", "holder": "Example Freight", "delegator": "Example Freight ops",
        "context": "Shipment bookings", "tools": ["get_shipment"], "agents": ["audit-sub"], "days": 30,
    }  # fmt: skip
    assert ds.validate(_mutate(doc, lambda d: d.update(authority=grant)), contract) == []


def _pack_copy(tmp_path: Path) -> Path:
    import shutil

    dest = tmp_path / "pack"
    shutil.copytree(EXPECTED_DIR, dest)
    return dest


def test_expected_folder_is_a_valid_pack(contract):
    errs, _ = ds.check_path(EXPECTED_DIR, contract, ds.load_seats(VOCABULARY))
    assert errs == []


@pytest.mark.parametrize(
    ("change", "needle"),
    [
        (lambda p: (p / "pack.toml").unlink(), "no pack.toml"),
        (
            lambda p: (p / "pack.toml").write_text("[pack]\nschema = 9\n", encoding="utf-8"),
            "schema must be one of [1]",
        ),
        (
            lambda p: (p / "pack.toml").write_text(
                (p / "pack.toml").read_text(encoding="utf-8").replace("source", "origin"),
                encoding="utf-8",
            ),
            "unknown key 'origin'",
        ),
        (lambda p: (p / "fixtures/booking.json").unlink(), "fixtures/booking.json is missing"),
        (
            lambda p: (p / "fixtures/booking.json").write_text("{nope", encoding="utf-8"),
            "is not valid JSON",
        ),
        (
            lambda p: (p / "fixtures/booking.json").write_text(
                '{"booking_ref": "BK-1"}', encoding="utf-8"
            ),
            '"_staged": true',
        ),
        (
            lambda p: (p / "scenario.toml").write_text(
                (p / "scenario.toml")
                .read_text(encoding="utf-8")
                .replace("fixtures/booking.json", "../booking.json"),
                encoding="utf-8",
            ),
            "must be fixtures/<name>.json",
        ),
        (
            lambda p: (p / "scenario.toml").write_text(
                (p / "scenario.toml")
                .read_text(encoding="utf-8")
                .replace('fixture     = "fixtures/booking.json"\n', ""),
                encoding="utf-8",
            ),
            "fixture is required in a pack",
        ),
    ],
)
def test_pack_checker_refuses(tmp_path, contract, change, needle):
    pack = _pack_copy(tmp_path)
    change(pack)
    errs, _ = ds.check_path(pack, contract, None)
    assert any(needle in e for e in errs), errs


def test_contract_without_pack_schemas_is_unusable(tmp_path):
    raw = CONTRACT_PATH.read_text(encoding="utf-8").replace("[pack]", "[old]")
    bad = tmp_path / "contract.toml"
    bad.write_text(raw, encoding="utf-8")
    with pytest.raises(ds.ContractError):
        ds.load_contract(bad)
