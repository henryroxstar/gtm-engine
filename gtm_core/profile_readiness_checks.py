"""Per-topic substance & template-stub checkers for :mod:`gtm_core.profile_readiness` (PRD-111).

Pure stdlib + ``gtm_core`` only; read-only.
"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

from . import commercial
from . import knowledge_meta as km
from .messaging import matrix_view
from .messaging import registry as msg_registry
from .prospects_backlog import rubric_usable
from .signal_events.kinetic import load_kinetic_chains_config
from .starter_copy import starter_forms

_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_INTENT_HEADING_RE = re.compile(r"^##\s+Intent\s+topics\b", re.IGNORECASE)
_ANY_H2_RE = re.compile(r"^##\s+")
_TEMPLATE_COMPETITOR_NAMES = frozenset({"contoso agent broker", "northwind nhi"})
_TEMPLATE_REGULATOR_NAMES = frozenset({"examplia central bank"})


def strip_provenance(path: Path, text: str) -> str:
    if path.suffix == ".md":
        _, body = km.parse_frontmatter(text)
        return body.strip()
    # Comments say what a starter is for; they are not something a person filled in. The hosted copy's
    # comment is worded from the field's label, so a later rewording must not read as an edit.
    kept = (line.rstrip() for line in text.splitlines() if not line.lstrip().startswith("#"))
    return "\n".join(line for line in kept if line)


def starter_bodies(topic: str, path: Path, template_text: str) -> set[str]:
    """What an unfilled copy of the starter at ``path`` reads like, in every form a company may hold."""
    return {strip_provenance(path, form) for form in starter_forms(topic, template_text)}


def substantive_md_lines(text: str) -> list[str]:
    _, body = km.parse_frontmatter(text)
    out: list[str] = []
    for raw in body.splitlines():
        s = raw.strip()
        if not s or s.startswith(("#", "<!--", "---")):
            continue
        if s.lower().startswith("> template placeholder"):
            continue
        out.append(s)
    return out


def parse_intent_topics_section(text: str) -> list[str]:
    """Extract topic labels under ``## Intent topics`` in ``market-scan-config.md``."""
    _, body = km.parse_frontmatter(text)
    in_section = False
    found: list[str] = []
    for raw in body.splitlines():
        s = raw.strip()
        if _INTENT_HEADING_RE.match(s):
            in_section = True
            continue
        if in_section and _ANY_H2_RE.match(s):
            break
        if not in_section or not s or s.startswith(("<!--", ">", "```")):
            continue
        if s.startswith("|"):
            cells = [c.strip() for c in s.strip("|").split("|")]
            if not cells or all(set(c) <= {"-", ":"} for c in cells):
                continue
            if cells[0].lower() in {"topic", "intent topic", "category", "tier", "signal"}:
                continue
            if cells[0] and not cells[0].startswith("<"):
                found.append(cells[0])
            continue
        item = re.sub(r"^[-*+]\s+", "", s).strip()
        if item and not item.startswith(("<", "###")):
            found.append(item)
    return found


def load_manifest(profile_dir: Path) -> tuple[bool, bool, str | None, dict[str, str]]:
    manifest_file = profile_dir / ".rendered_manifest.json"
    if not manifest_file.is_file():
        return False, True, None, {}
    try:
        raw = json.loads(manifest_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return True, False, f"invalid JSON in .rendered_manifest.json ({type(exc).__name__})", {}
    if not isinstance(raw, dict):
        return True, False, ".rendered_manifest.json must be a JSON object", {}
    for key, val in raw.items():
        if not isinstance(key, str) or not isinstance(val, str) or not _HEX64_RE.match(val):
            return (
                True,
                False,
                f"invalid manifest entry for {key!r} (expected 64-char hex sha256)",
                {},
            )
    return True, True, None, dict(raw)


def normalize_staged_set(items: list[str]) -> set[str]:
    """Normalize staged topic paths into both bare and ``.md`` / product-tail lookup keys."""
    out: set[str] = set()
    for item in items:
        out.add(item)
        if not Path(item).suffix:
            out.add(f"{item}.md")
        parts = Path(item).parts
        if len(parts) >= 3 and parts[0] == "products":
            tail = "/".join(parts[2:])
            out.add(tail)
            if not Path(tail).suffix:
                out.add(f"{tail}.md")
    return out


def _loads_toml(text: str) -> tuple[dict | None, str | None]:
    try:
        return tomllib.loads(text), None
    except tomllib.TOMLDecodeError as exc:
        return None, f"invalid TOML: {exc}"


def _dict_rows(data: dict, key: str) -> list[dict] | None:
    raw = data.get(key)
    if raw is None:
        return []
    if not isinstance(raw, list):
        return None
    return [item for item in raw if isinstance(item, dict)]


def _pos_num(val: object) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and val > 0


def check_icp_scoring(path: Path, text: str) -> tuple[bool, str]:
    if "# DRAFT from onboarding" in text:
        return False, "still carries '# DRAFT from onboarding' starter header"
    err = rubric_usable(path)
    if err is not None:
        return False, err
    data, terr = _loads_toml(text)
    if data is None:
        return False, terr or "invalid TOML"
    raw_cohorts = _dict_rows(data, "cohort")
    if raw_cohorts is None:
        return False, "invalid [[cohort]] table"
    cohorts = [c for c in raw_cohorts if _pos_num(c.get("weight", 0))]
    weights = {c.get("weight") for c in cohorts}
    has_desc_kw = any(bool(c.get("description_keywords")) for c in cohorts)
    has_exclude = isinstance(data.get("exclude"), dict) and bool(data["exclude"])
    raw_intent = data.get("intent")
    intent = raw_intent if isinstance(raw_intent, dict) else {}
    has_intent_topics = bool(intent.get("topics"))
    if (
        cohorts
        and weights == {30}
        and not has_desc_kw
        and not has_exclude
        and not has_intent_topics
    ):
        return (
            False,
            "flat weight=30 cohorts with no description_keywords, [exclude], or [intent].topics",
        )
    return True, f"{len(cohorts)} weighted cohort(s)"


def check_scorecard(text: str) -> tuple[bool, str]:
    data, terr = _loads_toml(text)
    if data is None:
        return False, terr or "invalid TOML"
    axes = _dict_rows(data, "axis")
    if axes is None:
        return False, "invalid [[axis]] table"
    return (
        (True, f"{len(axes)} scoring axis/axes") if axes else (False, "no [[axis]] blocks defined")
    )


def check_regulators(text: str) -> tuple[bool, str]:
    data, terr = _loads_toml(text)
    if data is None:
        return False, terr or "invalid TOML"
    raw = _dict_rows(data, "body")
    if raw is None:
        return False, "invalid [[body]] table"
    bodies = [
        b
        for b in raw
        if str(b.get("name", "")).strip()
        and str(b.get("name", "")).strip().lower() not in _TEMPLATE_REGULATOR_NAMES
    ]
    return (
        (True, f"{len(bodies)} regulatory body/bodies")
        if bodies
        else (False, "0 non-placeholder [[body]] entries")
    )


def check_strategic_accounts(text: str) -> tuple[bool, str]:
    data, terr = _loads_toml(text)
    if data is None:
        return False, terr or "invalid TOML"
    raw = _dict_rows(data, "account")
    if raw is None:
        return False, "invalid [[account]] table"
    accts = [a for a in raw if str(a.get("name", "")).strip()]
    return (
        (True, f"{len(accts)} strategic account(s)") if accts else (False, "0 [[account]] entries")
    )


def check_competitors(text: str) -> tuple[bool, str]:
    data, terr = _loads_toml(text)
    if data is None:
        return False, terr or "invalid TOML"
    raw = _dict_rows(data, "competitor")
    if raw is None:
        return False, "invalid [[competitor]] table"
    rows = [
        c
        for c in raw
        if str(c.get("name", "")).strip()
        and str(c.get("name", "")).strip().lower() not in _TEMPLATE_COMPETITOR_NAMES
        and "template placeholder" not in str(c.get("note", "")).lower()
    ]
    return (
        (True, f"{len(rows)} competitor(s)")
        if rows
        else (False, "0 non-placeholder [[competitor]] entries")
    )


def check_pricing(path: Path) -> tuple[bool, str]:
    try:
        data = commercial.load_pricing(path)
    except (commercial.QuoteError, tomllib.TOMLDecodeError, OSError) as exc:
        return False, f"unreadable pricing pack: {exc}"
    problems = commercial.pricing_problems(data)
    if problems:
        return False, f"malformed pricing pack: {'; '.join(problems)}"
    keys = commercial.price_keys(data)
    return (
        (True, f"{len(keys)} public price key(s)")
        if keys
        else (False, "0 monthly price keys in pricing.toml")
    )


def check_premise_vocab(text: str) -> tuple[bool, str]:
    data, terr = _loads_toml(text)
    if data is None:
        return False, terr or "invalid TOML"
    raw = data.get("premise")
    entries = (
        list(raw.values()) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
    )
    premises = [
        p
        for p in entries
        if isinstance(p, dict)
        and isinstance(p.get("terms"), list)
        and any(str(t).strip() for t in p["terms"])
    ]
    return (
        (True, f"{len(premises)} term-bearing premise(s)")
        if premises
        else (False, "0 premises with non-empty terms")
    )


def check_claims(text: str) -> tuple[bool, str]:
    data, terr = _loads_toml(text)
    if data is None:
        return False, terr or "invalid TOML"
    raw = _dict_rows(data, "claim")
    if raw is None:
        return False, "invalid [[claim]] table"
    claims = [c for c in raw if str(c.get("status", "")).strip() in {"verified", "conditional"}]
    return (
        (True, f"{len(claims)} verified/conditional claim(s)")
        if claims
        else (False, "0 verified or conditional claims")
    )


def check_proof(text: str) -> tuple[bool, str]:
    data, terr = _loads_toml(text)
    if data is None:
        return False, terr or "invalid TOML"
    raw = _dict_rows(data, "proof")
    if raw is None:
        return False, "invalid [[proof]] table"
    proofs = [p for p in raw if str(p.get("id", "")).strip()]
    return (True, f"{len(proofs)} proof anchor(s)") if proofs else (False, "0 proof entries")


def check_angles(text: str) -> tuple[bool, str, int, int]:
    data, terr = _loads_toml(text)
    if data is None:
        return False, terr or "invalid TOML", 0, 0
    rows = _dict_rows(data, "angle")
    if rows is None:
        return False, "invalid [[angle]] table", 0, 0
    live = sum(1 for a in rows if str(a.get("status", "")).strip() == "live")
    draft = sum(1 for a in rows if str(a.get("status", "")).strip() == "draft")
    if live + draft == 0:
        return False, "0 live or draft angles", 0, 0
    return True, f"{live} live, {draft} draft angle(s)", live, draft


def check_kinetic_chains(path: Path) -> tuple[bool, str]:
    rules = load_kinetic_chains_config(path)
    return (
        (True, f"{len(rules)} kinetic chain rule(s)")
        if rules
        else (False, "0 valid kinetic chain rules")
    )


def check_web_sweep(text: str) -> tuple[bool, str]:
    data, terr = _loads_toml(text)
    if data is None:
        return False, terr or "invalid TOML"
    vocab, queries = data.get("ai_vocabulary"), data.get("queries")
    if not (isinstance(vocab, list) and vocab) and not (isinstance(queries, dict) and queries):
        return False, "missing ai_vocabulary and [queries]"
    return True, "configured search vocabulary"


def check_md_substance(text: str) -> tuple[bool, str]:
    if "⚠️" in text:
        return False, "contains unresolved ⚠️ confirmation markers"
    lines = substantive_md_lines(text)
    return (
        (True, f"{len(lines)} substantive lines")
        if len(lines) >= 4
        else (False, f"only {len(lines)} substantive line(s) (< 4)")
    )


def check_hook_matrix(
    path: Path,
    text: str,
    *,
    tmpl_match: bool,
    reg_loaded: msg_registry.Registry | None,
    reg_error: str | None,
) -> tuple[bool, str]:
    if tmpl_match or "> template placeholder" in text.lower():
        return False, "unmodified template placeholder hook-matrix"
    if reg_loaded is not None:
        mstate = matrix_view.matrix_state(reg_loaded, path)
        if mstate == matrix_view.STALE:
            return False, "generated hook-matrix.md is STALE relative to angles.toml"
        if mstate == matrix_view.ABSENT:
            return False, "hook-matrix.md absent"
        return True, f"matrix_state={mstate}"
    return (False, f"registry error: {reg_error}") if reg_error else check_md_substance(text)
