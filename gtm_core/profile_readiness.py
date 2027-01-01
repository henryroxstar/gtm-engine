"""Deterministic profile depth & readiness scanner (PRD-111 PD-R1).

Evaluates a tenant's live knowledge corpus against the closed 18-topic ``CORE_TOPICS`` set
across 5 deepening waves (``MISSING``, ``TEMPLATE_STUB``, ``STARTER_SCRAPE``, ``DEEP_VERIFIED``).
Pure stdlib + ``gtm_core`` only; read-only (zero writes, zero network, zero paid calls).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tomllib
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path

from . import knowledge_meta as km
from . import knowledge_staging, run_scope
from . import profile_readiness_checks as chk
from .messaging import registry as msg_registry
from .paths import (
    _safe_segment,
    resolve_knowledge_file,
    resolve_profiles_root,
    template_knowledge_dir,
)

TOPIC_STATES: tuple[str, ...] = ("MISSING", "TEMPLATE_STUB", "STARTER_SCRAPE", "DEEP_VERIFIED")
REMEDIATION_KINDS: tuple[str, ...] = ("outside_in_research", "internal_material_needed", "none")

WAVE_SPECS: tuple[tuple[int, str, tuple[str, ...]], ...] = (
    (1, "Wave 1: ICP & Scoring", ("icp-personas.md", "icp-scoring.toml", "scorecard.toml")),
    (2, "Wave 2: Regulatory & Hold Boundaries", ("regulators.toml", "strategic-accounts.toml")),
    (
        3,
        "Wave 3: Buying Motion & Verbatim Public Pricing",
        ("buyer-journey.md", "commercial/pricing.toml"),
    ),
    (
        4,
        "Wave 4: Competitors & Outbound Fact Registry",
        (
            "competitors.toml",
            "competitive-positioning.md",
            "case-studies.md",
            "premise-vocab.toml",
            "claims.toml",
            "proof.toml",
            "angles.toml",
            "hook-matrix.md",
        ),
    ),
    (
        5,
        "Wave 5: Intent & Signal Calibration",
        ("market-scan-config.md", "kinetic-chains.toml", "web-sweep.toml"),
    ),
)

CORE_TOPICS: tuple[str, ...] = tuple(t for _, _, topics in WAVE_SPECS for t in topics)
INTERNAL_MATERIAL_TOPICS: frozenset[str] = frozenset({"case-studies.md", "commercial/pricing.toml"})
OPTIONAL_TOPICS: tuple[str, ...] = ("role-vocabulary.toml", "audience-psychology.md")
OPTIONAL_DIRS: tuple[str, ...] = ("adversary-testing", "industry", "use-cases", "guidance")

_REPO_TEMPLATE_KNOWLEDGE = Path(__file__).resolve().parents[1] / "profiles/_template/knowledge"
_DEFAULT_TOML_CADENCE_DAYS = 90


@dataclass(frozen=True)
class TopicAssessment:
    topic: str
    wave: int
    state: str
    remediation: str
    detail: str
    path: str | None = None
    refreshed: str | None = None
    stale: bool = False
    staged_pending: bool = False
    excluded_from_denominator: bool = False


@dataclass(frozen=True)
class ReadinessReport:
    profile: str
    product: str | None
    overlay: str | None
    readiness_pct: int
    parity_score: int
    eligible_core_topics: int
    deep_verified: int
    starter_scrape: int
    template_stub: int
    missing: int
    manifest_present: bool
    manifest_valid: bool
    manifest_error: str | None
    live_angles: int
    draft_angles: int
    scope_warning: str | None
    topics: tuple[TopicAssessment, ...]
    optional_topics: tuple[TopicAssessment, ...]
    optional_dirs: dict[str, int]
    stale_topics: tuple[str, ...]
    staged_pending: tuple[str, ...]
    waves: dict[str, dict[str, int]] = field(default_factory=dict)


def _matches_template(topic: str, path: Path, text: str, profiles_root: Path) -> bool:
    tenant_side = profiles_root / "_template" / "knowledge"
    for root in (tenant_side, _REPO_TEMPLATE_KNOWLEDGE, template_knowledge_dir()):
        cand = root / topic
        if cand.is_file():
            try:
                tmpl_text = cand.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if chk.strip_provenance(path, text) in chk.starter_bodies(topic, cand, tmpl_text):
                return True
    return False


def _resolve_topic_path(
    profiles_root: Path,
    profile: str,
    topic: str,
    *,
    product: str | None = None,
    overlay: str | None = None,
) -> Path:
    profile_dir = profiles_root / _safe_segment(profile, "profile")
    if "/" in topic:
        return profile_dir / "knowledge" / Path(topic)
    return resolve_knowledge_file(profiles_root, profile, topic, product=product, overlay=overlay)


def _is_stale(path: Path, profile_dir: Path, today: date) -> tuple[str | None, bool]:
    ref = km.refreshed_date(path)
    ref_s = ref.isoformat() if ref else None
    if path.suffix == ".md":
        knowledge_dir = profile_dir / "knowledge"
        base_dir = knowledge_dir if knowledge_dir in path.parents else path.parent
        meta = km.read_meta(path, base_dir)
        if meta.generated:
            return None, False
        return ref_s, km.status_of(meta, today) == "overdue"
    return (ref_s, (today - ref).days >= _DEFAULT_TOML_CADENCE_DAYS) if ref else (None, False)


def _normalize_staged_set(
    content_root: Path | None, profiles_root: Path, profile: str, product: str | None
) -> set[str]:
    if content_root is None:
        return set()
    items = knowledge_staging.list_staged(
        content_root, profile, product=product, profiles_root=profiles_root
    )
    return chk.normalize_staged_set(items)


def _check_topic_substance(
    topic: str,
    path: Path,
    text: str,
    *,
    tmpl_match: bool,
    reg_loaded: msg_registry.Registry | None,
    reg_error: str | None,
) -> tuple[bool, str, int, int]:
    if (
        topic in (CORE_TOPICS[10], CORE_TOPICS[11], CORE_TOPICS[12], CORE_TOPICS[13])
        and reg_error is not None
        and not tmpl_match
    ):
        return False, f"registry error: {reg_error}", 0, 0
    if topic == CORE_TOPICS[13]:  # angles.toml
        ok, detail, live_n, draft_n = chk.check_angles(text)
        return (
            (False, "unmodified _template copy", 0, 0)
            if tmpl_match and ok
            else (ok, detail, live_n, draft_n)
        )
    if topic == CORE_TOPICS[14]:  # hook-matrix.md
        ok, detail = chk.check_hook_matrix(
            path, text, tmpl_match=tmpl_match, reg_loaded=reg_loaded, reg_error=reg_error
        )
        return ok, detail, 0, 0
    if topic == CORE_TOPICS[15]:  # market-scan-config.md
        found = chk.parse_intent_topics_section(text)
        ok, detail = (
            (False, "0 topics under '## Intent topics'")
            if (tmpl_match or not found)
            else (True, f"{len(found)} intent topic(s)")
        )
        return ok, detail, 0, 0
    if topic == OPTIONAL_TOPICS[0]:  # role-vocabulary.toml
        try:
            ok = not tmpl_match and bool(tomllib.loads(text))
            return (
                ok,
                ("custom role vocabulary" if ok else "template or empty role vocabulary"),
                0,
                0,
            )
        except tomllib.TOMLDecodeError as exc:
            return False, f"invalid TOML: {exc}", 0, 0

    checkers = {
        CORE_TOPICS[1]: lambda: chk.check_icp_scoring(path, text),
        CORE_TOPICS[2]: lambda: chk.check_scorecard(text),
        CORE_TOPICS[3]: lambda: chk.check_regulators(text),
        CORE_TOPICS[4]: lambda: chk.check_strategic_accounts(text),
        CORE_TOPICS[6]: lambda: chk.check_pricing(path),
        CORE_TOPICS[7]: lambda: chk.check_competitors(text),
        CORE_TOPICS[10]: lambda: chk.check_premise_vocab(text),
        CORE_TOPICS[11]: lambda: chk.check_claims(text),
        CORE_TOPICS[12]: lambda: chk.check_proof(text),
        CORE_TOPICS[16]: lambda: chk.check_kinetic_chains(path),
        CORE_TOPICS[17]: lambda: chk.check_web_sweep(text),
    }
    if tmpl_match:
        return False, "unmodified _template copy", 0, 0
    fn = checkers.get(topic)
    ok, detail = fn() if fn is not None else chk.check_md_substance(text)
    return ok, detail, 0, 0


@dataclass(frozen=True)
class _EvalContext:
    profiles_root: Path
    profile: str
    product: str | None
    overlay: str | None
    manifest: dict[str, str]
    manifest_valid: bool
    reg_loaded: msg_registry.Registry | None
    reg_error: str | None
    staged_set: set[str]
    today: date


def _evaluate_topic(topic: str, wave: int, ctx: _EvalContext) -> tuple[TopicAssessment, int, int]:
    profile_dir = ctx.profiles_root / _safe_segment(ctx.profile, "profile")
    path = _resolve_topic_path(
        ctx.profiles_root, ctx.profile, topic, product=ctx.product, overlay=ctx.overlay
    )
    is_internal = topic in INTERNAL_MATERIAL_TOPICS
    staged_flag = topic in ctx.staged_set
    if not path.is_file():
        rem = "internal_material_needed" if is_internal else "outside_in_research"
        hint = (
            "use 'learn from my material' or 'write a case study'"
            if is_internal
            else "missing core topic"
        )
        return (
            TopicAssessment(
                topic=topic,
                wave=wave,
                state="MISSING",
                remediation=rem,
                detail=hint,
                staged_pending=staged_flag,
                excluded_from_denominator=is_internal,
            ),
            0,
            0,
        )

    text = path.read_text(encoding="utf-8", errors="replace")
    ref_s, stale = _is_stale(path, profile_dir, ctx.today)
    tmpl_match = _matches_template(topic, path, text, ctx.profiles_root)
    ok, detail, live_n, draft_n = _check_topic_substance(
        topic, path, text, tmpl_match=tmpl_match, reg_loaded=ctx.reg_loaded, reg_error=ctx.reg_error
    )
    if not ok:
        state = "TEMPLATE_STUB"
    else:
        rel_in_profile = (
            path.relative_to(profile_dir).as_posix() if profile_dir in path.parents else ""
        )
        live_sha = hashlib.sha256(path.read_bytes()).hexdigest()
        state = (
            "STARTER_SCRAPE"
            if (
                ctx.manifest_valid
                and rel_in_profile
                and ctx.manifest.get(rel_in_profile) == live_sha
            )
            else "DEEP_VERIFIED"
        )
    rem = (
        "none"
        if state == "DEEP_VERIFIED"
        else ("internal_material_needed" if is_internal else "outside_in_research")
    )
    return (
        TopicAssessment(
            topic=topic,
            wave=wave,
            state=state,
            remediation=rem,
            detail=detail,
            path=str(path),
            refreshed=ref_s,
            stale=stale,
            staged_pending=staged_flag,
            excluded_from_denominator=is_internal and state in ("MISSING", "TEMPLATE_STUB"),
        ),
        live_n,
        draft_n,
    )


def assess_profile(
    profile: str,
    *,
    profiles_root: Path | None = None,
    content_root: Path | None = None,
    product: str | None = None,
    overlay: str | None = None,
    today: date | None = None,
) -> ReadinessReport:
    """Assess knowledge depth and readiness for ``profile`` across all 5 waves."""
    root = profiles_root if profiles_root is not None else resolve_profiles_root()
    slug = _safe_segment(profile, "profile")
    profile_dir = root / slug
    if not profile_dir.is_dir():
        raise FileNotFoundError(f"profile directory not found: {profile_dir}")
    as_of = today or date.today()
    manifest_present, manifest_valid, manifest_error, manifest = chk.load_manifest(profile_dir)
    staged_set = _normalize_staged_set(content_root, root, slug, product)

    reg_loaded: msg_registry.Registry | None = None
    reg_error: str | None = None
    scope_warning: str | None = None
    try:
        reg_loaded = msg_registry.load(slug, profiles_root=root, product=product, overlay=overlay)
    except run_scope.ScopeError as exc:
        scope_warning = f"{exc.code}: {exc}"
    except (msg_registry.RegistryError, FileNotFoundError, ValueError) as exc:
        reg_error = str(exc)

    assessments: list[TopicAssessment] = []
    live_angles = draft_angles = 0
    wave_counts: dict[str, dict[str, int]] = {}
    ctx = _EvalContext(
        profiles_root=root,
        profile=slug,
        product=product,
        overlay=overlay,
        manifest=manifest,
        manifest_valid=manifest_valid,
        reg_loaded=reg_loaded,
        reg_error=reg_error,
        staged_set=staged_set,
        today=as_of,
    )
    for wave_num, wave_label, topics in WAVE_SPECS:
        w_stats = dict.fromkeys(TOPIC_STATES, 0)
        for topic in topics:
            item, live_n, draft_n = _evaluate_topic(topic, wave_num, ctx)
            assessments.append(item)
            w_stats[item.state] += 1
            live_angles += live_n
            draft_angles += draft_n
        wave_counts[wave_label] = w_stats

    opt_assessments: list[TopicAssessment] = []
    for topic in OPTIONAL_TOPICS:
        item, _, _ = _evaluate_topic(topic, 0, ctx)
        if topic == OPTIONAL_TOPICS[0] and item.state == "MISSING":
            item = TopicAssessment(
                topic=topic,
                wave=0,
                state="MISSING",
                remediation="none",
                detail="optional; satisfied by DEFAULT_VOCABULARY",
                staged_pending=item.staged_pending,
            )
        opt_assessments.append(item)

    opt_dirs: dict[str, int] = {}
    for dname in OPTIONAL_DIRS:
        files = (
            {p.name for p in (profile_dir / "knowledge" / dname).glob("*.md") if p.is_file()}
            if (profile_dir / "knowledge" / dname).is_dir()
            else set()
        )
        if dname == "industry" and overlay:
            odir = profile_dir / "experiments" / _safe_segment(overlay, "overlay") / "industry"
            if odir.is_dir():
                files.update(p.name for p in odir.glob("*.md") if p.is_file())
        opt_dirs[dname] = len(files)

    eligible = [a for a in assessments if not a.excluded_from_denominator]
    deep_n = sum(1 for a in eligible if a.state == "DEEP_VERIFIED")
    starter_n = sum(1 for a in eligible if a.state == "STARTER_SCRAPE")
    stub_n = sum(1 for a in assessments if a.state == "TEMPLATE_STUB")
    missing_n = sum(1 for a in assessments if a.state == "MISSING")
    pct = round(100 * (deep_n + 0.5 * starter_n) / len(eligible)) if eligible else 0

    return ReadinessReport(
        profile=slug,
        product=product,
        overlay=overlay,
        readiness_pct=pct,
        parity_score=pct,
        eligible_core_topics=len(eligible),
        deep_verified=deep_n,
        starter_scrape=starter_n,
        template_stub=stub_n,
        missing=missing_n,
        manifest_present=manifest_present,
        manifest_valid=manifest_valid,
        manifest_error=manifest_error,
        live_angles=live_angles,
        draft_angles=draft_angles,
        scope_warning=scope_warning,
        topics=tuple(assessments),
        optional_topics=tuple(opt_assessments),
        optional_dirs=opt_dirs,
        stale_topics=tuple(sorted(a.topic for a in (*assessments, *opt_assessments) if a.stale)),
        staged_pending=tuple(
            sorted(a.topic for a in (*assessments, *opt_assessments) if a.staged_pending)
        ),
        waves=wave_counts,
    )


def render_text(report: ReadinessReport) -> str:
    lines = [
        f"Profile readiness — {report.profile}: {report.readiness_pct}% "
        f"({report.deep_verified} deep, {report.starter_scrape} starter, "
        f"{report.template_stub} stub, {report.missing} missing; "
        f"{report.eligible_core_topics} eligible core topics)",
        f"Outbound angles: {report.live_angles} live, {report.draft_angles} draft",
    ]
    if report.scope_warning:
        lines.append(f"Scope note: {report.scope_warning}")
    if not report.manifest_valid and report.manifest_error:
        lines.append(f"Manifest warning: {report.manifest_error}")
    for wave_num, wave_label, _ in WAVE_SPECS:
        w = report.waves[wave_label]
        lines.append(
            f"\n{wave_label} (DEEP={w['DEEP_VERIFIED']} STARTER={w['STARTER_SCRAPE']} "
            f"STUB={w['TEMPLATE_STUB']} MISSING={w['MISSING']})"
        )
        for item in (t for t in report.topics if t.wave == wave_num):
            tags = [item.state] + ([item.remediation] if item.remediation != "none" else [])
            tags += (["STALE"] if item.stale else []) + (
                ["STAGED_PENDING"] if item.staged_pending else []
            )
            lines.append(f"  - {item.topic}: [{', '.join(tags)}] {item.detail}")
    if report.stale_topics:
        lines.append(f"\nStale topics: {', '.join(report.stale_topics)}")
    if report.staged_pending:
        lines.append(f"Staged pending: {', '.join(report.staged_pending)}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m gtm_core.profile_readiness",
        description="Assess tenant knowledge depth across all 5 deepening waves (read-only).",
        allow_abbrev=False,
    )
    parser.add_argument("--profile", required=True)
    parser.add_argument("--product", default=None)
    parser.add_argument("--overlay", default=None)
    parser.add_argument("--profiles-root", default=None)
    parser.add_argument("--content-root", default=None)
    parser.add_argument("--json", dest="as_json", action="store_true")
    args = parser.parse_args(argv)
    profiles_root = (
        Path(args.profiles_root).expanduser().resolve()
        if args.profiles_root
        else resolve_profiles_root()
    )
    content_root = Path(args.content_root).expanduser().resolve() if args.content_root else None
    try:
        report = assess_profile(
            args.profile,
            profiles_root=profiles_root,
            content_root=content_root,
            product=args.product,
            overlay=args.overlay,
        )
    except (FileNotFoundError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(asdict(report), indent=2) if args.as_json else render_text(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
