"""Graph-level overrides and stub-bearing graph declarations.

Split from gating.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import fnmatch
from collections.abc import Sequence
from pathlib import Path

from ..capabilities import Entitlement, entitlement_rank
from .entitlement import commercial_floor, stub_list
from .policy import GatingPolicy, GatingPolicyError, _policy

__all__ = [
    "_match_graph_override",
    "derive_graph_floor",
    "resolve_graph_entitlement",
    "_graph_refs_for_skill",
    "stub_bearing_graphs",
    "undeclared_stub_bearing_graphs",
    "stale_stub_bearing_declarations",
]


def _match_graph_override(pack: str, variant: str, policy: GatingPolicy) -> dict | None:
    key = f"{pack}/{variant}"
    for pattern, entry in policy.graph_overrides.items():
        if fnmatch.fnmatchcase(key, pattern):
            return entry
    return None


def derive_graph_floor(nodes: Sequence[object], *, policy: GatingPolicy | None = None) -> str:
    """``max(commercial_floor(node.skill) for every skill-bearing node)``; ``"free"``
    when the graph has no skill-bearing node (structurally impossible today, but the
    loader's own graph contract doesn't rule it out)."""
    policy = policy or _policy()
    floor = Entitlement.FREE.value
    for n in nodes:
        skill_name = getattr(n, "skill", None)
        if skill_name is None:
            continue
        candidate = commercial_floor(skill_name, policy=policy)
        if entitlement_rank(candidate) > entitlement_rank(floor):
            floor = candidate
    return floor


def resolve_graph_entitlement(
    pack: str,
    variant: str,
    nodes: Sequence[object],
    *,
    explicit: str | None = None,
    policy: GatingPolicy | None = None,
) -> str:
    """Effective ``min_entitlement`` for a graph: the node-derived floor, raised (never
    lowered) by a matching ``[graphs.*]`` override, raised again (never lowered) by an
    explicit literal header on the graph TOML itself, if the caller passes one.

    Raises :class:`GatingPolicyError` (rule ``override_below_floor`` /
    ``below_floor``) rather than silently ignoring an override or header that would
    *lower* the effective value below what the graph's own nodes require — a stale
    override that no longer covers its graph is a bug worth surfacing, not masking.
    """
    policy = policy or _policy()
    floor = derive_graph_floor(nodes, policy=policy)
    effective = floor
    override = _match_graph_override(pack, variant, policy)
    if override is not None:
        value = override["min_entitlement"]
        if entitlement_rank(value) < entitlement_rank(floor):
            raise GatingPolicyError(
                "override_below_floor",
                f"[graphs] override for {pack}/{variant} sets min_entitlement={value!r}, "
                f"below the floor {floor!r} derived from its node skill tiers",
            )
        effective = value
    if explicit is not None:
        if entitlement_rank(explicit) < entitlement_rank(effective):
            raise GatingPolicyError(
                "below_floor",
                f"{pack}/{variant}: declared min_entitlement={explicit!r} is below the "
                f"required floor {effective!r}",
            )
        effective = explicit
    return effective


# ── OSS carve stubbing (Gate C) ────────────────────────────────────────────────────


def _graph_refs_for_skill(skill_name: str, packs_root: Path) -> list[str]:
    """Every ``<pack>/<variant>`` whose graph references ``skill_name`` as a node —
    informational only (folded into the generated stub body); never raises on a
    malformed graph file, which is another gate's job."""
    from ..packs.loader import PackValidationError, load_pack_graph

    refs: list[str] = []
    if not packs_root.is_dir():
        return refs
    for graph_path in sorted(packs_root.glob("*/graphs/*.toml")):
        try:
            graph = load_pack_graph(graph_path)
        except PackValidationError:
            continue
        if any(n.skill == skill_name for n in graph.nodes):
            refs.append(f"{graph.pack}/{graph.variant}")
    return refs


def stub_bearing_graphs(
    packs_root: Path, *, policy: GatingPolicy | None = None
) -> dict[str, list[str]]:
    """``{"<pack>/<variant>": [private skill names it runs as nodes]}`` for every graph
    under ``packs_root`` that references at least one ``oss = "private"`` skill.

    This is the OSS-distribution counterpart to
    ``test_no_private_skill_sits_in_a_free_graph``'s entitlement invariant, and the gap
    that test cannot see: a self-hoster has no entitlement at all (the unscoped
    cockpit/VPS path runs ``allowed_skills=None``), so the commercial floor that keeps a
    free workspace away from a stub does nothing for them. Such a graph is still
    shippable — the stub says plainly that the node is hosted-only — but it must be a
    DECLARED choice in ``[carve].stub_bearing_graphs``, not a silent by-product of a
    later gating edit.
    """
    from ..packs.loader import PackValidationError, load_pack_graph

    policy = policy or _policy()
    private = stub_list(policy=policy)
    out: dict[str, list[str]] = {}
    if not packs_root.is_dir():
        return out
    for graph_path in sorted(packs_root.glob("*/graphs/*.toml")):
        try:
            graph = load_pack_graph(graph_path)
        except PackValidationError:
            continue
        hits = sorted({n.skill for n in graph.nodes if n.skill in private})
        if hits:
            out[f"{graph.pack}/{graph.variant}"] = hits
    return out


def undeclared_stub_bearing_graphs(
    packs_root: Path, *, policy: GatingPolicy | None = None
) -> dict[str, list[str]]:
    """The subset of :func:`stub_bearing_graphs` that ``[carve].stub_bearing_graphs``
    does not declare. Non-empty means the carve is about to ship a graph whose render
    node is a stub without anyone having decided that — the fail-closed case."""
    policy = policy or _policy()
    found = stub_bearing_graphs(packs_root, policy=policy)
    return {k: v for k, v in found.items() if k not in policy.carve_stub_bearing_graphs}


def stale_stub_bearing_declarations(
    packs_root: Path, *, policy: GatingPolicy | None = None
) -> list[str]:
    """Declared entries that no longer name a stub-bearing graph — a stale allowlist
    entry silently widens what a future edit may ship, so it is surfaced too."""
    policy = policy or _policy()
    found = stub_bearing_graphs(packs_root, policy=policy)
    return sorted(policy.carve_stub_bearing_graphs - set(found))
