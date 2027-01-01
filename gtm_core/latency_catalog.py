"""Bounded latency catalog and plain-English node labels (PRD-102 ER-R5.2).

Single pure computation shared by REST ``GET /v1/packs``, MCP ``describe()``, and CLI
callers so every surface agrees on honest range labels (``basis="prior"``) vs empirical
percentiles (``basis="empirical"``, gated on ``sample_count >= 10`` across ``>= 3``
workspaces via ``rollup_node_latencies(30, 200)``).

Zero orchestration leaks: never emits ``model_role`` or ``effort``.
"""

from __future__ import annotations

import asyncio
import importlib
import logging
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

from gtm_core.packs.loader import PackGraph, PackNode
from gtm_core.skills.base import GTMSkill
from gtm_core.skills.registry import all_skills


class _RollupConn(Protocol):
    async def fetch(self, query: str, /, *args: object) -> Sequence[Mapping[str, object]]: ...


class _AcquireCM(Protocol):
    async def __aenter__(self) -> _RollupConn: ...
    async def __aexit__(self, *args: object) -> bool | None: ...


class _RollupPool(Protocol):
    def acquire(self) -> _AcquireCM: ...


log = logging.getLogger(__name__)


def _pg_exception_types() -> tuple[type[BaseException], ...]:
    """Optional asyncpg exception base classes without adding a hard runtime import."""
    try:
        mod = importlib.import_module("asyncpg")
    except ImportError:
        return ()
    out: list[type[BaseException]] = []
    for attr in ("PostgresError", "InterfaceError"):
        cls = getattr(mod, attr, None)
        if isinstance(cls, type) and issubclass(cls, BaseException):
            out.append(cls)
    return tuple(out)


_PG_ERRORS: tuple[type[BaseException], ...] = _pg_exception_types()

LatencyClass = Literal["instant", "interactive", "marathon"]
LatencyBasis = Literal["prior", "empirical"]
RollupKey = tuple[str, str, str, str]

MIN_EMPIRICAL_SAMPLES = 10

_PRIOR_LABELS: dict[LatencyClass, str] = {
    "instant": "Under 10s",
    "interactive": "Usually ~1 min",
    "marathon": "Usually 3–10 min — sharpens after 10 runs",
}

_NODE_LABELS: dict[str, str] = {
    "radar": "Scan market signals",
    "plan": "Draft plan",
    "research": "Research & gather evidence",
    "studio": "Draft deliverables",
    "prospect": "Find target accounts & contacts",
    "dossier": "Build account dossier",
    "outreach": "Draft personalized outreach",
    "quality": "Review & quality check",
    "reply": "Draft reply",
    "listen": "Scan community mentions",
    "triage": "Triage & prioritize items",
    "refresh": "Refresh knowledge base",
    "sync": "Sync outcomes",
    "capture": "Capture source material",
    "audit": "Run audit",
    "score": "Score & evaluate",
    "script": "Write script",
    "storyboard": "Build storyboard",
    "render": "Render media",
    "decompile": "Analyze source clip",
    "publish": "Publish approved output",
    "enroll": "Enroll in sequence",
    "suppress": "Add to suppression list",
    "format-plan": "Format plan",
}


@dataclass(frozen=True)
class NodeLatencyRollup:
    """One row returned by ``rollup_node_latencies(p_window_days, p_sample_limit)``."""

    pack: str
    variant: str
    node_id: str
    model_role: str
    sample_count: int
    p50_s: int
    p90_s: int

    @property
    def key(self) -> RollupKey:
        return (self.pack, self.variant, self.node_id, self.model_role)


def human_node_label(node: PackNode) -> str:
    """Plain-English stage label for a pack node; never exposes model_role or effort."""
    preset = _NODE_LABELS.get(node.id)
    if preset is not None:
        return preset
    cleaned = node.id.replace("-", " ").replace("_", " ").strip()
    return cleaned.capitalize() if cleaned else "Run step"


def effective_node_latency_class(
    node: PackNode, skills_by_name: Mapping[str, GTMSkill]
) -> LatencyClass:
    """Resolve a node's latency class, honoring explicit ``PackNode.latency_class`` overrides."""
    if node.latency_class is not None:
        return node.latency_class
    if node.skill and node.skill in skills_by_name:
        return skills_by_name[node.skill].latency_class
    return "interactive"


def _topological_order(nodes: list[PackNode]) -> list[PackNode]:
    """Return ``nodes`` in topological order (stable declaration tie-breaking)."""
    by_id = {n.id: n for n in nodes}
    work_ids = set(by_id)
    indeg: dict[str, int] = {n.id: sum(1 for d in n.depends_on if d in work_ids) for n in nodes}
    children: dict[str, list[str]] = {n.id: [] for n in nodes}
    for n in nodes:
        for d in n.depends_on:
            if d in work_ids:
                children[d].append(n.id)
    ready = [n.id for n in nodes if indeg[n.id] == 0]
    ordered: list[PackNode] = []
    while ready:
        nid = ready.pop(0)
        ordered.append(by_id[nid])
        for child in children[nid]:
            indeg[child] -= 1
            if indeg[child] == 0:
                ready.append(child)
    if len(ordered) < len(nodes):
        seen = {n.id for n in ordered}
        ordered.extend(n for n in nodes if n.id not in seen)
    return ordered


def _critical_path_seconds(
    nodes: list[PackNode],
    durations: Mapping[str, int],
    *,
    stop_at_node: str | None = None,
) -> int:
    """Compute critical-path duration (seconds) across a topologically sorted DAG.

    Dependencies are evaluated strictly before their downstream dependents regardless of
    TOML declaration order; when ``stop_at_node`` is supplied, returns elapsed seconds up to
    and including that gate node.
    """
    ordered = _topological_order(nodes)
    work_ids = {n.id for n in ordered}
    finish: dict[str, int] = {}
    for n in ordered:
        dep_finish = max((finish.get(d, 0) for d in n.depends_on if d in work_ids), default=0)
        finish[n.id] = dep_finish + max(0, int(durations.get(n.id, 0)))
        if stop_at_node is not None and n.id == stop_at_node:
            return finish[n.id]
    return max(finish.values(), default=0)


def _format_duration_s(seconds: int) -> str:
    if seconds < 10:
        return "under 10s"
    if seconds < 60:
        return f"~{seconds}s"
    mins = max(1, round(seconds / 60))
    return f"~{mins} min"


def _format_empirical_label(p50_s: int, p90_s: int) -> str:
    base = _format_duration_s(p50_s)
    if p90_s > p50_s + 30:
        hi = _format_duration_s(p90_s).lstrip("~")
        return f"Usually {base} (up to {hi})"
    return f"Usually {base}"


def _variant_latency_class(
    work_nodes: list[PackNode], skills_by_name: Mapping[str, GTMSkill]
) -> LatencyClass:
    if not work_nodes:
        return "instant"
    classes = [effective_node_latency_class(n, skills_by_name) for n in work_nodes]
    if "marathon" in classes or len(work_nodes) >= 4:
        return "marathon"
    if all(c == "instant" for c in classes) and len(work_nodes) <= 2:
        return "instant"
    return "interactive"


def compute_variant_latency(
    graph: PackGraph,
    *,
    rollups: Mapping[RollupKey, NodeLatencyRollup] | None = None,
    skills_by_name: Mapping[str, GTMSkill] | None = None,
) -> dict[str, object]:
    """Compute honest client-facing latency metadata for one pack variant.

    - Excludes ``external_effect`` dispatch pseudo-nodes from stage denominators.
    - Populates integer ``p50_s``, ``p90_s``, and ``time_to_first_gate_p50_s`` ONLY when
      ``basis == "empirical"`` (every work node has ``sample_count >= 10`` from
      ``rollup_node_latencies``).
    - Emits ``p50_s = None``, ``p90_s = None``, ``time_to_first_gate_p50_s = None`` and an
      honest range ``label`` when ``basis == "prior"``.
    """
    skills_map = skills_by_name if skills_by_name is not None else {s.name: s for s in all_skills()}
    work_nodes = [n for n in graph.nodes if not n.external_effect]
    variant_class = _variant_latency_class(work_nodes, skills_map)
    first_gate = next((n.id for n in work_nodes if n.gate), None)

    matched: dict[str, NodeLatencyRollup] = {}
    if rollups and work_nodes:
        for n in work_nodes:
            key: RollupKey = (graph.pack, graph.variant, n.id, n.model_role)
            row = rollups.get(key)
            if row is not None and row.sample_count >= MIN_EMPIRICAL_SAMPLES:
                matched[n.id] = row

    if work_nodes and len(matched) == len(work_nodes):
        p50_map = {nid: r.p50_s for nid, r in matched.items()}
        p90_map = {nid: r.p90_s for nid, r in matched.items()}
        p50_s = _critical_path_seconds(work_nodes, p50_map)
        p90_s = max(p50_s, _critical_path_seconds(work_nodes, p90_map))
        first_gate_p50 = (
            _critical_path_seconds(work_nodes, p50_map, stop_at_node=first_gate)
            if first_gate is not None
            else None
        )
        sample_count = min(r.sample_count for r in matched.values())
        return {
            "latency_class": variant_class,
            "basis": "empirical",
            "label": _format_empirical_label(p50_s, p90_s),
            "p50_s": p50_s,
            "p90_s": p90_s,
            "time_to_first_gate_p50_s": first_gate_p50,
            "sample_count": sample_count,
            "stage_count": len(work_nodes),
            "has_gate": first_gate is not None,
        }

    return {
        "latency_class": variant_class,
        "basis": "prior",
        "label": _PRIOR_LABELS[variant_class],
        "p50_s": None,
        "p90_s": None,
        "time_to_first_gate_p50_s": None,
        "sample_count": 0,
        "stage_count": len(work_nodes),
        "has_gate": first_gate is not None,
    }


def default_wait_seconds_for_graph(graph: PackGraph) -> int:
    """Default MCP ``dispatch`` wait: 5s on ``instant`` variants, 0s otherwise (ER-R5.3)."""
    meta = compute_variant_latency(graph)
    return 5 if meta["latency_class"] == "instant" else 0


class LatencyRollupCache:
    """60s in-process cache over ``rollup_node_latencies(30, 200)`` (ER-R5.2).

    Fails open to ``{}`` when no DB pool is attached or the query errors so pack listings
    always degrade cleanly to ``basis="prior"`` without adding latency or 500s.
    """

    def __init__(self, *, ttl_s: float = 60.0, window_days: int = 30, sample_limit: int = 200):
        self._ttl_s = ttl_s
        self._window_days = window_days
        self._sample_limit = sample_limit
        self._expires_at = 0.0
        self._cached: dict[RollupKey, NodeLatencyRollup] = {}
        self._lock: asyncio.Lock | None = None

    def clear(self) -> None:
        self._expires_at = 0.0
        self._cached = {}

    def _get_lock(self) -> asyncio.Lock:
        if self._lock is None:
            self._lock = asyncio.Lock()
        return self._lock

    async def get(self, pool: _RollupPool | None) -> dict[RollupKey, NodeLatencyRollup]:
        now = time.monotonic()
        if now < self._expires_at:
            return dict(self._cached)
        if pool is None or not hasattr(pool, "acquire"):
            return {}
        async with self._get_lock():
            now = time.monotonic()
            if now < self._expires_at:
                return dict(self._cached)
            try:
                async with pool.acquire() as conn:
                    rows = await conn.fetch(
                        "SELECT pack, variant, node_id, model_role, sample_count, p50_s, p90_s "
                        "FROM rollup_node_latencies($1, $2)",
                        self._window_days,
                        self._sample_limit,
                    )
                fresh: dict[RollupKey, NodeLatencyRollup] = {}
                for r in rows or ():
                    raw_role = r.get("model_role")
                    raw_p50 = r.get("p50_s")
                    raw_p90 = r.get("p90_s")
                    if raw_role is None or raw_p50 is None or raw_p90 is None:
                        continue
                    item = NodeLatencyRollup(
                        pack=str(r["pack"]),
                        variant=str(r["variant"]),
                        node_id=str(r["node_id"]),
                        model_role=str(raw_role),
                        sample_count=int(float(str(r["sample_count"]))),
                        p50_s=max(0, round(float(str(raw_p50)))),
                        p90_s=max(0, round(float(str(raw_p90)))),
                    )
                    fresh[item.key] = item
            except (*_PG_ERRORS, OSError, RuntimeError, TimeoutError, TypeError, ValueError):
                log.debug(
                    "rollup_node_latencies query failed; using prior estimates", exc_info=True
                )
                self._expires_at = now + min(5.0, self._ttl_s)
                return dict(self._cached)
            self._cached = fresh
            self._expires_at = now + self._ttl_s
            return dict(fresh)
