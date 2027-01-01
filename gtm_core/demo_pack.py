"""The scenario-pack layer of the demo-scenario export: people, the delegated grant, `pack.toml` and the
staged fixtures. Split from `gtm_core.demo_scenario` (which imports these) to keep each file small.

A pack is untrusted brain output (§R5): parsed and validated, never executed. Stdlib only.
"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path


def check_people(doc: dict, tools: dict[str, str]) -> list[str]:
    """The people agents act for. Mirrors the sibling's lint: unique non-empty ids; once anyone is
    declared, every `acts_for` names a declared person; every `may` scope is one some tool requires."""
    people = doc.get("person", [])
    errs: list[str] = []
    ids: set[str] = set()
    for i, p in enumerate(people):
        pid = str(p.get("id", "")).strip()
        if not pid:
            errs.append(f"person[{i}]: id is required")
            continue
        if pid in ids:
            errs.append(f"person[{pid}]: duplicate person id")
        ids.add(pid)
        if not str(p.get("role", "")).strip():
            errs.append(f"person[{pid}]: role is required")
        required = set(tools.values())
        errs += [
            f"person[{pid}]: may scope {sc!r} is not one any tool requires"
            for sc in p.get("may", [])
            if sc not in required
        ]
    if ids:
        errs += [
            f"agent[{a.get('id', '')}]: acts_for {a['acts_for']!r} is not a declared person"
            for a in doc.get("agent", [])
            if a.get("acts_for") and a["acts_for"] not in ids
        ]
    return errs


def check_authority(doc: dict, tools: dict[str, str]) -> list[str]:
    """The grant a scenario's delegated mandates are cut from (sibling `Authority`)."""
    a = doc.get("authority")
    if a is None:
        return []
    errs = []
    if not all(a.get(k) for k in ("grantor", "holder", "tools", "agents")):
        errs.append("authority: grantor, holder, tools and agents are required")
    errs += [f"authority: tool {t!r} is not declared" for t in a.get("tools", []) if t not in tools]
    agents = {ag.get("id") for ag in doc.get("agent", [])}
    errs += [
        f"authority: agent {x!r} is not declared" for x in a.get("agents", []) if x not in agents
    ]
    days = a.get("days", 90)
    if not isinstance(days, int) or days < 1:
        errs.append("authority: days must be a whole number of days, at least 1")
    return errs


PACK_KEYS = frozenset({"schema", "produced_by", "produced_at", "source"})
FIXTURE_RE = re.compile(r"^fixtures/[a-z0-9][a-z0-9_-]*\.json$")


def validate_pack(text: str, contract: dict) -> list[str]:
    """`pack.toml`: the pack schema the sibling reads, plus provenance a person can trace back."""
    try:
        doc = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        return [f"pack.toml: not valid TOML: {exc}"]
    pack = doc.get("pack", {})
    errs = [f"pack.toml: unknown table [{t}]" for t in doc if t != "pack"]
    errs += [f"pack.toml: unknown key {k!r}" for k in sorted(set(pack) - PACK_KEYS)]
    if pack.get("schema") not in contract["pack_schemas"]:
        errs.append(
            f"pack.toml: schema must be one of {sorted(contract['pack_schemas'])} (the contract's [pack] schemas)"
        )
    errs += [
        f"pack.toml: {k} is required"
        for k in ("produced_by", "produced_at", "source")
        if not str(pack.get(k, "")).strip()
    ]
    return errs


def validate_fixtures(path: Path, doc: dict) -> list[str]:
    """Every tool returns a staged fixture inside the pack: `fixtures/<name>.json`, a JSON object
    carrying `"_staged": true`. Never a real record, and never a path outside the folder."""
    errs = []
    for t in doc.get("tool", []):
        name, rel = t.get("name", ""), t.get("fixture", "")
        if not rel:
            errs.append(f"tool[{name}]: fixture is required in a pack (fixtures/<name>.json)")
            continue
        if not FIXTURE_RE.match(rel):
            errs.append(f"tool[{name}]: fixture {rel!r} must be fixtures/<name>.json")
            continue
        try:
            data = json.loads((path / rel).read_text(encoding="utf-8"))
        except OSError:
            errs.append(f"tool[{name}]: fixture {rel} is missing")
            continue
        except json.JSONDecodeError as exc:
            errs.append(f"tool[{name}]: fixture {rel} is not valid JSON: {exc}")
            continue
        if not isinstance(data, dict) or data.get("_staged") is not True:
            errs.append(f'tool[{name}]: fixture {rel} must be a JSON object with "_staged": true')
    return errs
