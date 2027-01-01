"""Pack graph + inputs loader — TOML via stdlib ``tomllib`` (consistent with
``gtm_core/models.toml``; no new dependency; PRD's YAML examples were illustrative).

Fail-closed at load, mirroring ``capability_registry``'s reject-unknown-slug posture: an invalid
pack graph never reaches the runner — it raises :class:`PackValidationError` with a rule name, at
load time, not at first use.

Deliberately returns plain data (:class:`PackNode`/:class:`PackGraph`), never an
``agent.graph.Graph`` — this package must never import ``agent/`` (engine sits above the
pack layer; see the layering rule enforced by tests/contracts/test_layering.py). The
engine-side converter lives in ``agent/packs.py``.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from gtm_core.capabilities import Entitlement
from gtm_core.models import resolve_model
from gtm_core.packs._inputs_parse import (
    parse_context_section,
    parse_integrations_section,
    parse_knowledge_section,
    parse_settings_section,
)
from gtm_core.packs.effort_rules import EffortLevel, LatencyClass, validate_node_effort_and_tier
from gtm_core.packs.input_limits import LINE_MAX_LENGTH
from gtm_core.paths import _safe_segment
from gtm_core.skills.registry import all_skills

_VALID_SETTING_SOURCES = frozenset({"ask", "derive"})
_VALID_FRESHNESS = frozenset({"evergreen", "90d"})
# NONE is the resolver's "not yet synced" sentinel, never an authorable tier.
_VALID_MIN_ENTITLEMENTS = frozenset(e.value for e in Entitlement if e is not Entitlement.NONE)

# The closed set of external_effect values a gate=true node may declare. Each names a
# Python-only dispatcher that runs the effect after operator approval — "publish"
# (agent/publish_dispatch.py, agent/publish.py) and "email_enroll" (agent/email_dispatch.py,
# the Saleshandy lead-enrollment PII egress). Adding a third value is the same class of
# change as adding one of these two: it needs its own Python dispatcher, its own tool-level
# denial in agent/permissions.py, and Gate-2 branching in the runner — never just flipping this set.
# The closed set of declared external effects. Widening it is the same class of change as
# adding a publish path, never a rule tweak: each value pairs with its OWN Python-only
# dispatcher and its OWN tool-level denial in agent/permissions.py, and it must be widened
# in all places that hardcode it (`tests/contracts/test_closed_sets_agree.py`).
#
# `dnc_add` added 2026-09-21 (SC9), ADD ONLY: no removal effect exists or may be added,
# because nothing in this system may un-suppress a person who opted out.
_ALLOWED_EXTERNAL_EFFECTS = frozenset({"publish", "email_enroll", "dnc_add"})

# The closed set of graph-level ``egress_scope`` values. A scope names a gate the OPERATOR-side
# runner must build and apply to every node of the graph (agent/egress_scope.py holds one builder
# per member; tests/contracts/test_internal_pack_graphs.py asserts the two sets agree). A scope
# narrows what a run may reach, never widens it. Widening this set needs its own builder.
_ALLOWED_EGRESS_SCOPES = frozenset({"capture_manifest"})

# The closed set of third-party integration providers admissible in [[integrations]] (BYOK).
# Parity held by tests/contracts/test_integration_providers_agree.py against backend ProviderType.
_VALID_INTEGRATION_PROVIDERS = frozenset(
    {"saleshandy", "instantly", "smartlead", "lemlist", "apollo", "rocketreach", "syften"}
)

#: The closed set of MCP servers admissible in [[nodes]].mcp_servers
_VALID_MCP_SERVERS = frozenset(
    {
        "news",
        "google",
        "worker",
        "vision",
        "judge",
        "gemini_image",
        "higgsfield_video",
        "tts",
        "deck",
        "firecrawl",
        "rocketreach",
        "apollo",
        "saleshandy",
        "sequencer",
        "syften",
        "web_extract",
    }
)


class PackValidationError(ValueError):
    """Raised when a pack graph or inputs file fails a named validation rule."""

    def __init__(self, rule: str, message: str) -> None:
        self.rule = rule
        super().__init__(f"[{rule}] {message}")


@dataclass(frozen=True)
class PackNode:
    """One node in a pack graph — data, mirrors ``agent.graph.Node`` plus pack metadata."""

    id: str
    depends_on: tuple[str, ...] = ()
    model_role: str = "brain_plan"
    skill: str | None = None
    prompt: str = ""
    gate: bool = False
    # Declared external side effect, if any. Only a value in _ALLOWED_EXTERNAL_EFFECTS
    # ("publish", "email_enroll") may coexist with gate=True — each names a Python-only
    # dispatcher (agent/publish_dispatch.py, agent/email_dispatch.py) that runs the actual
    # side effect after operator approval; the brain never calls it directly
    # (agent/pipeline_executor.py short-circuits the node to SKIPPED before any model call).
    # Any other value would mark a gate on a node that does something irreversible besides
    # pausing for review or dispatching through one of those two Python paths, which is not
    # what a gate is for (§6 rule 5).
    external_effect: str | None = None
    # RESERVED, and refused at load: the engine has no revision-loop semantics, so a
    # declared back-edge would validate and then be dropped by
    # agent/packs.py:pack_graph_to_engine_graph. The fields stay on the dataclass so the
    # refusal in `validate_node_semantics` has something to see; they are never satisfiable.
    revisable_from: tuple[str, ...] = ()
    max_visits: int | None = None
    mcp_servers: tuple[str, ...] | None = None
    # Files under `content/<profile>/` the node must leave behind; the executor fails the node
    # when one is missing or empty (client issue #415: a run "completed" having saved nothing).
    outputs: tuple[str, ...] = ()
    effort: EffortLevel | None = None
    latency_class: LatencyClass | None = None
    role_override_reason: str | None = None


@dataclass(frozen=True)
class PackGraph:
    """A validated pack graph — pure data, loaded from ``packs/<pack>/graphs/<variant>.toml``.

    ``title``/``description``/``min_entitlement`` are optional API-layer annotations
    (graph metadata): human display strings and the minimum entitlement tier
    required to run the variant. Absent on packs that never declare them; enforcement of
    ``min_entitlement`` is the pack API's job — the engine ignores it.
    """

    pack: str
    variant: str
    nodes: tuple[PackNode, ...]
    title: str | None = None
    description: str | None = None
    min_entitlement: str | None = None
    # An operator-only graph: hidden from the pack catalog and refused by backend run dispatch
    # (backend/pack_catalog.py), so only a VPS/cockpit/agent runner can run it. Strict bool.
    internal: bool = False
    # A declared egress scope (a member of _ALLOWED_EGRESS_SCOPES) the runner must enforce on
    # every node. Only an internal graph may carry one: the backend builds no scope gate.
    egress_scope: str | None = None

    @property
    def ids(self) -> tuple[str, ...]:
        return tuple(n.id for n in self.nodes)

    def node(self, node_id: str) -> PackNode:
        for n in self.nodes:
            if n.id == node_id:
                return n
        raise KeyError(node_id)


def _assert_acyclic(nodes: tuple[PackNode, ...]) -> None:
    by_id = {n.id: n for n in nodes}
    WHITE, GRAY, BLACK = 0, 1, 2
    color = dict.fromkeys(by_id, WHITE)

    def visit(node_id: str, path: list[str]) -> None:
        color[node_id] = GRAY
        for dep in by_id[node_id].depends_on:
            if color[dep] == GRAY:
                cycle = [*path, node_id, dep]
                raise PackValidationError("cycle", f"depends_on cycle: {' -> '.join(cycle)}")
            if color[dep] == WHITE:
                visit(dep, [*path, node_id])
        color[node_id] = BLACK

    for node_id in by_id:
        if color[node_id] == WHITE:
            visit(node_id, [])


def validate_node_semantics(nodes: tuple[PackNode, ...]) -> None:
    """Per-node fail-closed rules shared by every path that can produce a graph.

    Called by :func:`load_pack_graph` AND by ``tenant.merge_pack_override`` — a tenant
    override must not be able to introduce a node the base loader would have rejected
    (unknown skill/role, unsafe gate, side effect on an ungated node, a revision back-edge
    the engine cannot run).
    """
    skills_by_name = {s.name: s for s in all_skills()}
    known_skill_names = set(skills_by_name)
    for n in nodes:
        if n.revisable_from or n.max_visits is not None:
            raise PackValidationError(
                "unsupported_revision",
                f"node {n.id!r} declares revisable_from/max_visits, but the engine has no "
                "revision-loop semantics: agent/packs.py:pack_graph_to_engine_graph builds "
                "Node(id, depends_on, gate, external_effect) and drops both fields, and "
                "agent/graph.py:Node has nowhere to put them. Accepting the declaration "
                "would validate config that then silently does nothing. Model an iteration "
                "loop INSIDE a node instead — e.g. the judge's repair cycle, capped at three "
                "by gtm_core.adjudication repair-queue. Lift this rule only together with "
                "engine support.",
            )
        if n.skill is not None and n.skill not in known_skill_names:
            raise PackValidationError(
                "unknown_skill", f"node {n.id!r} references unknown skill {n.skill!r}"
            )
        try:
            model_spec = resolve_model(n.model_role)
        except ValueError as exc:
            raise PackValidationError("unknown_model_role", f"node {n.id!r}: {exc}") from exc
        validate_node_effort_and_tier(
            node_id=n.id,
            model_role=n.model_role,
            spec=model_spec,
            skill_name=n.skill,
            effort=n.effort,
            latency_class=n.latency_class,
            role_override_reason=n.role_override_reason,
            skills_by_name=skills_by_name,
            error_cls=PackValidationError,
        )
        if (
            n.gate
            and n.external_effect is not None
            and n.external_effect not in _ALLOWED_EXTERNAL_EFFECTS
        ):
            raise PackValidationError(
                "unsafe_gate",
                f"node {n.id!r} has gate=true with external_effect={n.external_effect!r} — "
                "a gate may only pause for review, or dispatch through one of "
                f"{sorted(_ALLOWED_EXTERNAL_EFFECTS)}, never another irreversible side effect",
            )
        if n.gate and not n.external_effect:
            # SC9. A gate's approval promotes exactly ONE draft, and the draft's SHAPE is
            # what says which effect it is for (a plan, an enroll list, a DNC address
            # list). A gated node with two differently-effected successors would hand that
            # one draft to two dispatchers, and the VPS path (which loops over successors)
            # and the backend path (which takes the first match) would not even agree on
            # which. No shipped pack does this; refusing at load is what keeps it that way.
            effects = {
                m.external_effect
                for m in nodes
                if n.id in m.depends_on and m.external_effect is not None
            }
            if len(effects) > 1:
                raise PackValidationError(
                    "ambiguous_gate_dispatch",
                    f"node {n.id!r} is a gate whose successors declare more than one "
                    f"external_effect ({sorted(effects)}) — one approval promotes one draft, "
                    "so the effect it dispatches would be ambiguous. Split them into "
                    "separate gates.",
                )
        if not n.gate and n.external_effect is not None:
            raise PackValidationError(
                "unsafe_external_effect",
                f"node {n.id!r} declares external_effect={n.external_effect!r} without "
                "gate=true — through the pack API a node with an external effect is always "
                "gated, so gate=false nodes are side-effect-free by construction "
                "(pack-descriptor contract)",
            )
        if n.mcp_servers is not None:
            if not isinstance(n.mcp_servers, (tuple, list)) or not all(
                isinstance(s, str) for s in n.mcp_servers
            ):
                raise PackValidationError(
                    "invalid_mcp_servers", f"node {n.id!r}: mcp_servers must be a list of strings"
                )
            for s in n.mcp_servers:
                if s not in _VALID_MCP_SERVERS:
                    raise PackValidationError(
                        "unknown_mcp_server",
                        f"node {n.id!r}: unknown mcp server {s!r} (must be one of {sorted(_VALID_MCP_SERVERS)})",
                    )
        for o in n.outputs:
            if not isinstance(o, str) or not o or o.startswith(("/", "~")) or ".." in o.split("/"):
                raise PackValidationError(
                    "invalid_outputs",
                    f"node {n.id!r}: outputs must be non-empty relative paths under the "
                    f"profile's content tree, got {o!r}",
                )


def _read_internal_and_scope(path: Path, raw: dict) -> tuple[bool, str | None]:
    """The graph-level ``internal`` / ``egress_scope`` fields, strictly typed and closed-set."""
    internal = raw.get("internal", False)
    if not isinstance(internal, bool):
        raise PackValidationError(
            "invalid_internal", f"{path}: internal={internal!r} must be a bool (true or false)"
        )
    scope = raw.get("egress_scope")
    if scope is None:
        return internal, None
    if not isinstance(scope, str) or scope not in _ALLOWED_EGRESS_SCOPES:
        raise PackValidationError(
            "unknown_egress_scope",
            f"{path}: egress_scope={scope!r} not in {sorted(_ALLOWED_EGRESS_SCOPES)}",
        )
    if not internal:
        raise PackValidationError(
            "egress_scope_requires_internal",
            f"{path}: egress_scope={scope!r} needs internal=true — only an operator-side runner "
            "builds the scope's gate, so a graph the backend could run would run ungated",
        )
    return internal, scope


def _build_node(raw: dict) -> PackNode:
    node_id = raw.get("id")
    if not node_id or not isinstance(node_id, str):
        raise PackValidationError("missing_id", f"node missing a string 'id': {raw!r}")
    # Read but do not judge: `validate_node_semantics` owns the refusal, so that the tenant
    # merge path (which constructs PackNode directly and never calls _build_node) is covered
    # by the same single rule.
    revisable_from = tuple(raw.get("revisable_from", ()))
    max_visits = raw.get("max_visits")
    raw_mcp = raw.get("mcp_servers")
    if raw_mcp is not None and not isinstance(raw_mcp, (list, tuple)):
        raise PackValidationError(
            "invalid_mcp_servers", f"node {node_id!r}: mcp_servers must be a list of strings"
        )
    mcp_servers = tuple(raw_mcp) if raw_mcp is not None else None
    raw_outputs = raw.get("outputs", ())
    if not isinstance(raw_outputs, (list, tuple)):
        raise PackValidationError(
            "invalid_outputs", f"node {node_id!r}: outputs must be a list of relative paths"
        )
    return PackNode(
        id=node_id,
        depends_on=tuple(raw.get("depends_on", ())),
        model_role=raw.get("model_role", "brain_plan"),
        skill=raw.get("skill"),
        prompt=raw.get("prompt", ""),
        gate=bool(raw.get("gate", False)),
        external_effect=raw.get("external_effect"),
        revisable_from=revisable_from,
        max_visits=max_visits,
        mcp_servers=mcp_servers,
        outputs=tuple(raw_outputs),
        effort=raw.get("effort"),
        latency_class=raw.get("latency_class"),
        role_override_reason=raw.get("role_override_reason"),
    )


def load_pack_graph(path: Path) -> PackGraph:
    """Load and fail-closed-validate a pack graph TOML file.

    Raises :class:`PackValidationError` (rule name in ``.rule``) on: a missing/duplicate
    node id, a dependency on an undeclared node, a dependency cycle, an unknown
    ``model_role``, an unknown ``skill``, any ``revisable_from``/``max_visits``
    declaration (the engine cannot run a revision back-edge), ``gate=true`` combined with an
    ``external_effect`` outside ``_ALLOWED_EXTERNAL_EFFECTS`` (``"publish"``/``"email_enroll"``),
    an ``external_effect`` on a non-gated node, an ``outputs`` entry that is not a relative
    path inside the content tree, or an unknown ``min_entitlement``.
    """
    with Path(path).open("rb") as f:
        raw = tomllib.load(f)

    pack = raw.get("pack")
    variant = raw.get("variant")
    if not pack or not variant:
        raise PackValidationError("missing_header", f"{path}: 'pack' and 'variant' are required")

    min_entitlement = raw.get("min_entitlement")
    if min_entitlement is not None and min_entitlement not in _VALID_MIN_ENTITLEMENTS:
        raise PackValidationError(
            "unknown_entitlement",
            f"{path}: min_entitlement={min_entitlement!r} not in {sorted(_VALID_MIN_ENTITLEMENTS)}",
        )

    internal, egress_scope = _read_internal_and_scope(path, raw)

    raw_nodes = raw.get("nodes", [])
    if not raw_nodes:
        raise PackValidationError("empty_graph", f"{path}: pack graph declares no nodes")

    nodes = tuple(_build_node(n) for n in raw_nodes)

    ids = [n.id for n in nodes]
    if len(ids) != len(set(ids)):
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        raise PackValidationError("duplicate_node", f"duplicate node ids: {dupes}")

    known = set(ids)
    for n in nodes:
        unknown_deps = [d for d in n.depends_on if d not in known]
        if unknown_deps:
            raise PackValidationError(
                "dangling_dependency",
                f"node {n.id!r} depends_on undeclared node(s): {unknown_deps}",
            )

    _assert_acyclic(nodes)

    validate_node_semantics(nodes)

    return PackGraph(
        pack=pack,
        variant=variant,
        nodes=nodes,
        title=raw.get("title"),
        description=raw.get("description"),
        min_entitlement=min_entitlement,
        internal=internal,
        egress_scope=egress_scope,
    )


@dataclass(frozen=True)
class PackInputSetting:
    key: str
    source: str  # "ask" | "derive"
    required: bool = False
    variants: tuple[str, ...] = ()
    max_length: int = LINE_MAX_LENGTH  # characters (code points), see input_limits.py


@dataclass(frozen=True)
class PackInputKnowledge:
    topic: str
    required: bool = False
    freshness: str = "evergreen"  # "evergreen" | "90d"
    variants: tuple[str, ...] = ()


@dataclass(frozen=True)
class PackInputContext:
    """One caller-supplied context slot, declared for the variants named in ``variants``.

    ``variants`` defaults to ``()`` only so a slot can be built in code without naming one; the
    loader refuses an ``inputs.toml`` entry that does not name at least one
    (``missing_context_variants``). A slot's text is appended to EVERY node's prompt of each variant
    it names, so :func:`validate_context_variants` admits only variants whose nodes are all
    ``brain_plan``."""

    name: str
    required: bool = False
    max_bytes: int | None = None
    variants: tuple[str, ...] = ()


@dataclass(frozen=True)
class PackInputIntegration:
    provider: str
    required: bool = True


# The closed set of ``requires`` values a ``[scope]`` table may declare. "ready": the run must name
# a product that is selectable now (the default product, or a second product holding all its files).
# "declared": any declared non-default product, however far along (the intake run that builds one).
_VALID_SCOPE_REQUIRES = frozenset({"ready", "declared"})
# Every top-level table `inputs.toml` may hold. Anything else used to be ignored silently, which
# let a misspelt `[sttings]` or a tenant-invented table pass for a declaration it was not.
_VALID_INPUTS_TABLES = frozenset({"settings", "knowledge", "context", "integrations", "scope"})
# The run-input key a `[scope]` pack reserves for the product choice; a `settings` entry of the same
# name would be filled from PROFILE.md, which is exactly the ambient product `scope` exists to avoid.
_SCOPE_RESERVED_KEY = "product"


@dataclass(frozen=True)
class PackInputScope:
    """The pack's runs are for ONE product, named by the caller (``inputs.product``), never defaulted."""

    requires: str  # "ready" | "declared"


@dataclass(frozen=True)
class PackInputs:
    settings: tuple[PackInputSetting, ...] = ()
    knowledge: tuple[PackInputKnowledge, ...] = ()
    context: tuple[PackInputContext, ...] = ()
    integrations: tuple[PackInputIntegration, ...] = ()
    scope: PackInputScope | None = None

    def context_for(self, variant: str) -> tuple[PackInputContext, ...]:
        """The context slots declared for ``variant`` and no other: the only view a run or a
        descriptor of that variant may read, so a slot never reaches a variant that did not name it."""
        return tuple(c for c in self.context if variant in c.variants)

    def knowledge_for(self, variant: str) -> tuple[PackInputKnowledge, ...]:
        return tuple(k for k in self.knowledge if not k.variants or variant in k.variants)

    def settings_for(self, variant: str) -> tuple[PackInputSetting, ...]:
        return tuple(s for s in self.settings if not s.variants or variant in s.variants)


def capability_slugs_for_pack(pack: PackGraph) -> frozenset[str]:
    """Union of ``requires_capability`` slugs declared by every skill this pack references.

    Additive alongside — deliberately NOT replacing —
    ``gtm_core.capability_registry.KNOWN_CAPABILITIES``: only one pack graph exists today
    (marketing/linkedin-post) and several capability-gated skills aren't yet referenced by
    any pack, so swapping onboarding's validation over to "union of installed packs" now
    would silently shrink the valid set and break onboarding for those skills (E-3 exit
    criteria explicitly scope this as deferred until the pack roster covers the full skill
    set). This function exists so that swap is a one-line change later, not a rewrite.
    """
    by_name = {s.name: s for s in all_skills()}
    slugs: set[str] = set()
    for n in pack.nodes:
        if n.skill and n.skill in by_name:
            slugs.update(by_name[n.skill].requires_capability)
    return frozenset(slugs)


def _read_scope(path: Path, raw: dict) -> PackInputScope | None:
    """The optional ``[scope]`` table: exactly one key, ``requires``, from a closed set.

    Also refuses any top-level table ``inputs.toml`` does not define (``unknown_inputs_table``)."""
    unknown_tables = sorted(set(raw) - _VALID_INPUTS_TABLES)
    if unknown_tables:
        raise PackValidationError(
            "unknown_inputs_table",
            f"{path}: unknown table(s) {unknown_tables} (must be one of "
            f"{sorted(_VALID_INPUTS_TABLES)})",
        )
    if "scope" not in raw:
        return None
    table = raw["scope"]
    if not isinstance(table, dict) or set(table) != {"requires"}:
        raise PackValidationError(
            "invalid_scope", f"{path}: [scope] must be a table holding exactly one key, 'requires'"
        )
    requires = table["requires"]
    if not isinstance(requires, str) or requires not in _VALID_SCOPE_REQUIRES:
        raise PackValidationError(
            "invalid_scope",
            f"{path}: scope.requires={requires!r} not in {sorted(_VALID_SCOPE_REQUIRES)}",
        )
    return PackInputScope(requires=requires)


def _refuse_reserved_key(
    path: Path, scope: PackInputScope | None, settings: list[PackInputSetting]
) -> None:
    if scope is not None and any(s.key == _SCOPE_RESERVED_KEY for s in settings):
        raise PackValidationError(
            "reserved_input_key",
            f"{path}: settings key {_SCOPE_RESERVED_KEY!r} is reserved by [scope]: the product is "
            "named by the caller and is never filled from the profile",
        )


def _read_context_variants(path: Path, name: str, raw_variants: object) -> tuple[str, ...]:
    """A ``[[context]]`` entry's ``variants``: a non-empty list of bare graph-file stems."""
    if not isinstance(raw_variants, list) or not raw_variants:
        raise PackValidationError(
            "missing_context_variants",
            f"{path}: context.{name} must name the variants it is declared for, "
            'e.g. variants = ["from-source"]',
        )
    for v in raw_variants:
        try:
            if not isinstance(v, str):
                raise ValueError(f"context variant {v!r} must be a string")
            _safe_segment(v, "context variant")
        except ValueError as exc:
            raise PackValidationError("invalid_context_variant", f"{path}: {exc}") from exc
    return tuple(raw_variants)


def load_pack_inputs(path: Path) -> PackInputs:
    """Load and fail-closed-validate a pack's ``inputs.toml`` (§5's two-class inputs).

    A missing ``inputs.toml`` is a declared-no-inputs pack, not an error: the pack API must be able
    to describe it. Malformed content still fails closed, and so does a top-level table outside
    ``_VALID_INPUTS_TABLES`` (``unknown_inputs_table``).
    """
    path = Path(path)
    if not path.exists():
        return PackInputs()
    with path.open("rb") as f:
        raw = tomllib.load(f)

    scope = _read_scope(path, raw)
    settings = cast(
        "tuple[PackInputSetting, ...]",
        parse_settings_section(
            path,
            raw.get("settings", []),
            valid_sources=_VALID_SETTING_SOURCES,
            setting_cls=PackInputSetting,
            error_cls=PackValidationError,
        ),
    )
    knowledge = cast(
        "tuple[PackInputKnowledge, ...]",
        parse_knowledge_section(
            path,
            raw.get("knowledge", []),
            valid_freshness=_VALID_FRESHNESS,
            knowledge_cls=PackInputKnowledge,
            error_cls=PackValidationError,
        ),
    )
    context = cast(
        "tuple[PackInputContext, ...]",
        parse_context_section(
            path,
            raw.get("context", []),
            read_variants=_read_context_variants,
            context_cls=PackInputContext,
            error_cls=PackValidationError,
        ),
    )
    integrations = cast(
        "tuple[PackInputIntegration, ...]",
        parse_integrations_section(
            path,
            raw.get("integrations", []),
            valid_providers=_VALID_INTEGRATION_PROVIDERS,
            integration_cls=PackInputIntegration,
            error_cls=PackValidationError,
        ),
    )

    _refuse_reserved_key(path, scope, list(settings))

    return PackInputs(
        settings=settings,
        knowledge=knowledge,
        context=context,
        integrations=integrations,
        scope=scope,
    )


def refuse_context_on_non_brain_plan(variant: str, graph: PackGraph, inputs: PackInputs) -> None:
    """Refuse ``graph`` when ``inputs`` declare context for ``variant`` and any node is not
    ``brain_plan``, unless the declared context consists exclusively of non-PII signal slots
    (e.g., ``signal_brief``). Context is appended to every node's prompt, so each receiving node may see
    customer data, and a ``brain_radar`` node may run on a worker model."""
    ctx_slots = inputs.context_for(variant)
    if not ctx_slots:
        return
    if all(getattr(c, "name", str(c)) in {"signal_brief"} for c in ctx_slots):
        return
    for node in graph.nodes:
        if node.model_role != "brain_plan":
            raise PackValidationError(
                "context_on_non_brain_plan_variant",
                f"variant {variant!r} declares context, but node {node.id!r} has "
                f"model_role={node.model_role!r}: context reaches every node's prompt, so a "
                "variant that declares it must be brain_plan throughout",
            )


def validate_context_variants(pack_dir: Path, inputs: PackInputs) -> None:
    """Cross-check a pack's ``[[context]]`` declarations against its graphs (``pack_dir/graphs``).

    ``load_pack_inputs`` sees one file, so the join lives here. Raises
    :class:`PackValidationError`: ``unknown_context_variant`` when a declared variant has no graph,
    ``context_on_non_brain_plan_variant`` when any node of a declared variant is not ``brain_plan``.
    """
    graphs_dir = Path(pack_dir) / "graphs"
    variants = {p.stem: p for p in sorted(graphs_dir.glob("*.toml"))} if graphs_dir.is_dir() else {}
    for decl in inputs.context:
        for variant in decl.variants:
            if variant not in variants:
                raise PackValidationError(
                    "unknown_context_variant",
                    f"{pack_dir}: context.{decl.name} names variant {variant!r}, which has no "
                    f"graph under {graphs_dir}",
                )
            refuse_context_on_non_brain_plan(variant, load_pack_graph(variants[variant]), inputs)
