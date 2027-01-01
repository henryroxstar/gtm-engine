"""Check a demo-scenario TOML against a product's demo-export contract.

The `implementation-runbook` skill can emit `demo-scenario-<company>-<date>/` (a `scenario.toml` plus lens files), a machine-readable
scenario for a sibling demo tool. That tool's schema is its own and lives outside this repo, so the
skill never holds it: each product ships `references/demo-export.toml` (the closed primitive list, the
coverage-row map, banned wording, required beats) and this module checks a generated file against it
before the skill saves one. The check mirrors the sibling tool's own validation for the tables the skill
emits (agent, tool, claim, beat, scenario), so a file that passes here loads there.

    python -m gtm_core.demo_scenario check <folder> --contract <demo-export.toml> [--vocabulary <role-vocabulary.toml>]

The folder is a scenario pack, the shape the sibling tool's importer takes (its own scenario-input contract,
held in that repo): `pack.toml` (schema and provenance), `scenario.toml`, one or more
`lens-<seat>.toml`, and `fixtures/*.json`, the staged data each tool returns. The sibling owns the
schema; this checker holds the producer's side of it (seats, staged fixtures, wording) plus a mirror of
the sibling's own rules for the tables the skill emits. Nothing here calls the sibling: a person copies
the folder across and imports it there.
Exit 0: valid (prints how many lines still carry the DRAFT marker).
Exit 1: findings on stderr. Exit 2: unreadable input.
Stdlib only; the file is untrusted brain output (§R5), so it is parsed and validated, never executed.
"""

from __future__ import annotations

import argparse
import re
import sys
import tomllib
from pathlib import Path

from gtm_core.demo_pack import check_authority, check_people, validate_fixtures, validate_pack

ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
SCOPE_RE = re.compile(r"^[a-z0-9:._-]+$")
EM_DASH = "—"

# Keys the skill may emit, per table. The sibling tool rejects unknown keys, so a typo here must fail
# the same way instead of silently becoming a missing field.
TABLE_KEYS: dict[str, frozenset[str]] = {
    "scenario": frozenset(
        {"slug", "title", "use_case", "industry", "archetype", "products", "markets", "brain"}
    ),
    "agent": frozenset({"id", "name", "role", "scopes", "acts_for", "acts_for_role"}),
    "person": frozenset({"id", "role", "may"}),
    "authority": frozenset(
        {"grantor", "holder", "delegator", "context", "tools", "agents", "days"}
    ),
    "tool": frozenset({"name", "description", "requires", "fixture"}),
    "claim": frozenset({"id", "primitive", "say", "stand_in"}),
    "beat": frozenset({"id", "kind", "agent", "tool", "claim", "say"}),
}


REQUIRED_KINDS = (("result", "a result beat"), ("deny", "a sub-agent deny beat"))


class ContractError(ValueError):
    """The contract itself is unusable (missing or malformed): exit 2, not a finding."""


def load_contract(path: Path) -> dict:
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ContractError(f"contract {path}: {exc}") from exc
    try:
        contract = {
            "primitives": frozenset(raw["primitives"]["ids"]),
            "external": frozenset(raw["primitives"].get("external", [])),
            "forbidden": frozenset(raw["primitives"].get("forbidden", [])),
            "kinds": frozenset(raw["beats"]["kinds"]),
            "brains": frozenset(raw["scenario"]["brains"]),
            "banned": tuple(p.lower() for p in raw.get("banned", {}).get("phrases", [])),
            "stranger_primitive": raw["require"]["stranger_primitive"],
            "pack_schemas": frozenset(raw["pack"]["schemas"]),
        }
    except (KeyError, TypeError) as exc:
        raise ContractError(f"contract {path}: missing {exc}") from exc
    if not contract["primitives"] or not contract["kinds"]:
        raise ContractError(f"contract {path}: empty primitive or beat-kind list")
    return contract


def _strings(doc: dict) -> list[tuple[str, str]]:
    """Every visible string in the document with a locator, for the em-dash and banned-phrase scans."""
    out: list[tuple[str, str]] = []
    for table, rows in doc.items():
        items = [rows] if isinstance(rows, dict) else rows
        for i, row in enumerate(items):
            for key, val in row.items():
                if isinstance(val, str):
                    out.append((f"{table}[{i}].{key}", val))
    return out


def _check_keys(doc: dict) -> list[str]:
    errs = [
        f"unknown table [{t}]; the skill emits only {', '.join(TABLE_KEYS)}"
        for t in doc
        if t not in TABLE_KEYS
    ]
    for table, allowed in TABLE_KEYS.items():
        rows = doc.get(table, [])
        for i, row in enumerate([rows] if isinstance(rows, dict) else rows):
            errs += [f"{table}[{i}]: unknown key {k!r}" for k in sorted(set(row) - allowed)]
    return errs


def _check_meta(meta: dict, contract: dict) -> list[str]:
    errs = []
    if not SLUG_RE.match(str(meta.get("slug", ""))):
        errs.append("scenario.slug must be lowercase letters, digits and hyphens")
    errs += [
        f"scenario.{k} is required"
        for k in ("title", "use_case", "industry")
        if not str(meta.get(k, "")).strip()
    ]
    if not 0 <= meta.get("archetype", 0) <= 7:
        errs.append("scenario.archetype is outside 1-7 (0 means unset)")
    if not meta.get("products"):
        errs.append("scenario.products needs at least one entry")
    if meta.get("brain", "scripted") not in contract["brains"]:
        errs.append(f"scenario.brain must be one of {sorted(contract['brains'])}")
    return errs


def _check_agent(a: dict, scopes_of: dict[str, set[str]]) -> list[str]:
    aid = a.get("id", "")
    if not ID_RE.match(aid):
        return [f"agent: id {aid!r} must be lowercase letters, digits, - or _"]
    errs = []
    if aid in scopes_of:
        errs.append(f"agent[{aid}]: duplicate agent id")
    if not str(a.get("name", "")).strip():
        errs.append(f"agent[{aid}]: name is required")
    scopes = a.get("scopes", [])
    if not scopes:
        errs.append(f"agent[{aid}]: needs at least one scope")
    errs += [
        f"agent[{aid}]: scope {sc!r} must be lowercase letters, digits and : . _ -"
        for sc in scopes
        if not SCOPE_RE.match(sc)
    ]
    scopes_of[aid] = set(scopes)
    return errs


def _check_tools(doc: dict, scopes_of: dict[str, set[str]]) -> tuple[dict[str, str], list[str]]:
    errs: list[str] = []
    tools: dict[str, str] = {}
    for t in doc.get("tool", []):
        name = t.get("name", "")
        if name in tools:
            errs.append(f"tool[{name}]: duplicate tool name")
        tools[name] = t.get("requires", "")
        if not tools[name]:
            errs.append(f"tool[{name}]: requires is empty")
        elif not any(tools[name] in held for held in scopes_of.values()):
            errs.append(f"tool[{name}]: requires scope {tools[name]!r}, which no agent holds")
    if (
        tools
        and len(scopes_of) >= 2
        and all(r in h for r in tools.values() for h in scopes_of.values())
    ):
        errs.append(
            "tool: every agent can call every tool; one must be out of reach for some agent"
        )
    return tools, errs


def _check_claims(doc: dict, contract: dict) -> tuple[dict[str, str], list[str]]:
    errs: list[str] = []
    claims: dict[str, str] = {}
    for c in doc.get("claim", []):
        cid = c.get("id", "")
        if not ID_RE.match(cid):
            errs.append(f"claim: id {cid!r} must be lowercase letters, digits, - or _")
            continue
        if cid in claims:
            errs.append(f"claim[{cid}]: duplicate claim id")
        prim = claims[cid] = c.get("primitive", "")
        if prim in contract["forbidden"]:
            errs.append(
                f"claim[{cid}]: primitive {prim!r} is never emitted from a runbook (see the contract's forbidden list)"
            )
        elif prim not in contract["primitives"]:
            closed = ", ".join(sorted(contract["primitives"]))
            errs.append(f"claim[{cid}]: primitive {prim!r} is not in the closed set: {closed}")
        elif c.get("stand_in") and prim not in contract["external"]:
            errs.append(
                f"claim[{cid}]: stand_in is only for external primitives; {prim!r} is not one"
            )
    return claims, errs


def _check_call_beat(
    b: dict, where: str, scopes_of: dict[str, set[str]], tools: dict[str, str]
) -> list[str]:
    """A result/deny beat names an agent and a tool, and the agent's scopes must agree with the kind."""
    agent, tool, kind = b.get("agent", ""), b.get("tool", ""), b["kind"]
    if not (agent and tool):
        return [f"{where}: a {kind} beat needs both agent and tool"]
    if agent not in scopes_of or tool not in tools:
        return []
    holds = tools[tool] in scopes_of[agent]
    if kind == "result" and not holds:
        return [f"{where}: result beat, but {agent!r} lacks scope {tools[tool]!r}"]
    if kind == "deny" and holds:
        return [f"{where}: deny beat, but {agent!r} holds scope {tools[tool]!r}"]
    return []


def _check_beat(
    b: dict,
    contract: dict,
    scopes_of: dict[str, set[str]],
    tools: dict[str, str],
    claims: dict[str, str],
) -> list[str]:
    where = f"beat[{b.get('id', '')}]"
    kind = b.get("kind", "")
    if kind not in contract["kinds"]:
        return [f"{where}: kind {kind!r} must be one of {sorted(contract['kinds'])}"]
    errs = []
    if b.get("agent") and b["agent"] not in scopes_of:
        errs.append(f"{where}: agent {b['agent']!r} is not declared")
    if b.get("tool") and b["tool"] not in tools:
        errs.append(f"{where}: tool {b['tool']!r} is not declared")
    if kind in ("result", "deny"):
        errs += _check_call_beat(b, where, scopes_of, tools)
    claim = b.get("claim", "")
    if not claim:
        errs.append(f"{where}: claim is required: every beat is evidence for a declared claim")
    elif claim not in claims:
        errs.append(f"{where}: claim {claim!r} is not declared")
    return errs


def _check_beats(
    doc: dict,
    contract: dict,
    scopes_of: dict[str, set[str]],
    tools: dict[str, str],
    claims: dict[str, str],
) -> list[str]:
    beats = doc.get("beat", [])
    errs = [] if beats else ["beat: needs at least one beat"]
    seen: set[str] = set()
    for b in beats:
        bid = b.get("id", "")
        if not ID_RE.match(bid):
            errs.append(f"beat: id {bid!r} must be lowercase letters, digits, - or _")
            continue
        if bid in seen:
            errs.append(f"beat[{bid}]: duplicate beat id")
        seen.add(bid)
        errs += _check_beat(b, contract, scopes_of, tools, claims)
    kinds = {b.get("kind") for b in beats}
    errs += [
        f"require: the scenario needs {label}"
        for kind, label in REQUIRED_KINDS
        if kind not in kinds
    ]
    stranger = any(
        b.get("kind") == "trace"
        and claims.get(b.get("claim", "")) == contract["stranger_primitive"]
        for b in beats
    )
    if not stranger:
        errs.append(
            "require: the scenario needs a stranger-deny beat "
            f"(a trace beat on a {contract['stranger_primitive']!r} claim)"
        )
    return errs


def _check_copy(doc: dict, contract: dict) -> list[str]:
    errs = []
    for where, text in _strings(doc):
        if EM_DASH in text:
            errs.append(f"{where}: contains an em-dash; rewrite the sentence")
        low = text.lower()
        errs += [
            f"{where}: contains banned wording {p!r} (see the contract's [banned] list)"
            for p in contract["banned"]
            if p in low
        ]
    return errs


def validate(doc: dict, contract: dict) -> list[str]:
    errs = _check_keys(doc) + _check_meta(doc.get("scenario", {}), contract)
    agents = doc.get("agent", [])
    if len(agents) < 2:
        errs.append("agent: needs at least 2 agents, so least privilege is visible")
    scopes_of: dict[str, set[str]] = {}
    for a in agents:
        errs += _check_agent(a, scopes_of)
    tools, tool_errs = _check_tools(doc, scopes_of)
    claims, claim_errs = _check_claims(doc, contract)
    errs += tool_errs + claim_errs + _check_beats(doc, contract, scopes_of, tools, claims)
    errs += check_people(doc, tools) + check_authority(doc, tools)
    return errs + _check_copy(doc, contract)


MAX_PROBLEM_RUNES = (
    200  # the sibling tool's MaxProblemRunes: a lens problem is one line above the fold
)
DRAFT_RE = re.compile(r"\bDRAFT\b")  # the sibling's importer refuses any line containing this word
LENS_KEYS = frozenset({"seat", "outcome", "problem", "beats", "lead_claims"})


def load_seats(path: Path) -> frozenset[str]:
    """Seat names from a profile's role-vocabulary.toml (`[[seat]] name = ...`)."""
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ContractError(f"vocabulary {path}: {exc}") from exc
    return frozenset(s["name"] for s in raw.get("seat", []) if "name" in s)


def validate_lens(
    name: str, doc: dict, doc_scn: dict, contract: dict, seats: frozenset[str] | None
) -> list[str]:
    """One lens file: the seat's framing of the scenario. `name` is the file name."""
    lens = doc.get("lens", {})
    errs = [f"{name}: unknown table [{t}]" for t in doc if t != "lens"]
    errs += [f"{name}: unknown key {k!r}" for k in sorted(set(lens) - LENS_KEYS)]
    seat = lens.get("seat", "")
    if name != f"lens-{seat}.toml":
        errs.append(f"{name}: must be named lens-{seat or '<seat>'}.toml")
    if seats is not None and seat not in seats:
        errs.append(
            f"{name}: seat {seat!r} is not in role-vocabulary.toml ({', '.join(sorted(seats))})"
        )
    errs += [
        f"{name}: {k} is required"
        for k in ("outcome", "problem")
        if not str(lens.get(k, "")).strip()
    ]
    if len(str(lens.get("problem", ""))) > MAX_PROBLEM_RUNES:
        errs.append(f"{name}: problem is over {MAX_PROBLEM_RUNES} characters; keep it to one line")
    beat_ids = [b.get("id", "") for b in doc_scn.get("beat", [])]
    claim_ids = {c.get("id", "") for c in doc_scn.get("claim", [])}
    beats = lens.get("beats", [])
    if not beats:
        errs.append(f"{name}: beats needs at least one beat id")
    errs += [f"{name}: beat {b!r} is not declared" for b in beats if b not in beat_ids]
    errs += [
        f"{name}: beat {b!r} is listed twice" for b in sorted(set(beats)) if beats.count(b) > 1
    ]
    errs += [
        f"{name}: lead claim {c!r} is not declared"
        for c in lens.get("lead_claims", [])
        if c not in claim_ids
    ]
    return errs + [f"{name}: {e}" for e in _check_copy({"lens": lens}, contract)]


def check_path(path: Path, contract: dict, seats: frozenset[str] | None) -> tuple[list[str], int]:
    """Check a scenario pack folder or a bare scenario file.

    Returns (findings, count of lines still carrying the DRAFT marker). A folder is a full pack: it
    needs `pack.toml`, at least one lens, and a staged fixture for every tool. A bare file is checked
    as a scenario only.
    """
    scn = path / "scenario.toml" if path.is_dir() else path
    lenses = sorted(path.glob("lens-*.toml")) if path.is_dir() else []
    texts = {f: f.read_text(encoding="utf-8") for f in [scn, *lenses]}
    drafts = sum(1 for t in texts.values() for ln in t.splitlines() if DRAFT_RE.search(ln))
    doc = tomllib.loads(texts[scn])
    errs = validate(doc, contract)
    if path.is_dir() and not lenses:
        errs.append(
            "no lens-<seat>.toml next to scenario.toml: a scenario needs at least one seat's framing"
        )
    if path.is_dir():
        manifest = path / "pack.toml"
        if manifest.is_file():
            errs += validate_pack(manifest.read_text(encoding="utf-8"), contract)
        else:
            errs.append("no pack.toml: a pack records its schema and where it came from")
        errs += validate_fixtures(path, doc)
    for f in lenses:
        errs += validate_lens(f.name, tomllib.loads(texts[f]), doc, contract, seats)
    return errs, drafts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m gtm_core.demo_scenario")
    sub = parser.add_subparsers(dest="cmd", required=True)
    check = sub.add_parser(
        "check", help="validate a demo-scenario folder against a demo-export contract"
    )
    check.add_argument(
        "path",
        type=Path,
        help="pack folder (pack.toml, scenario.toml, lens-<seat>.toml, fixtures/), or one scenario file",
    )
    check.add_argument("--contract", type=Path, required=True)
    check.add_argument(
        "--vocabulary", type=Path, help="role-vocabulary.toml; when given, lens seats must be in it"
    )
    args = parser.parse_args(argv)

    try:
        contract = load_contract(args.contract)
        seats = load_seats(args.vocabulary) if args.vocabulary else None
        errs, drafts = check_path(args.path, contract, seats)
    except (ContractError, OSError, tomllib.TOMLDecodeError) as exc:
        print(f"demo_scenario: {exc}", file=sys.stderr)
        return 2
    for e in errs:
        print(f"demo_scenario: {e}", file=sys.stderr)
    if errs:
        print(f"demo_scenario: {len(errs)} finding(s)", file=sys.stderr)
        return 1
    print(
        f"ok: {args.path.name} (lines still marked DRAFT: {drafts}; the importer refuses these until resolved)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
