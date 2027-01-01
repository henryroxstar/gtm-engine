"""Tenant pack activation + monotone-stricter override merge (E-3, PRD §12.4).

``profiles/<tenant>/packs.toml`` names which packs are active and may declare an
**override** per pack: additions only. A tenant may add nodes or upgrade a node to a
gate; a tenant can never remove a node, weaken a gate, or drop a dependency the base
pack graph declared. Any attempt to do so is a fail-closed rejection at merge time —
CLAUDE.md's "Two human gates are permanent" invariant holds regardless of tenant config,
by construction, not by convention.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, replace
from pathlib import Path

from .loader import (
    _VALID_MCP_SERVERS,
    PackGraph,
    PackNode,
    PackValidationError,
    _assert_acyclic,
    _build_node,
    validate_node_semantics,
)
from .needs import unmet_needs


@dataclass(frozen=True)
class StrengthenEntry:
    """A tenant patch to an EXISTING base node: may add depends_on, add a gate, add required
    outputs, or narrow mcp_servers."""

    id: str
    add_depends_on: tuple[str, ...] = ()
    add_gate: bool = False  # True = "turn this node's gate on"; False = "leave as base declared"
    mcp_servers: tuple[str, ...] | None = None
    add_outputs: tuple[str, ...] = ()  # more files the node must write; never fewer


@dataclass(frozen=True)
class PackOverride:
    pack: str
    variant: str
    add_nodes: tuple[PackNode, ...] = ()
    strengthen: tuple[StrengthenEntry, ...] = ()


@dataclass(frozen=True)
class TenantPackActivation:
    active: tuple[str, ...]
    overrides: dict[str, PackOverride]


#: The complete, deliberate override schema. Additions-only, monotone-stricter by construction —
#: there is no removal verb (F6). An unrecognised
#: key (e.g. a hypothetical future `remove_nodes`) must be REJECTED, not silently ignored: before
#: this check, `overrides.<pack>.remove_nodes = ["finish"]` parsed with no error and did nothing —
#: safe only by accident, and a live footgun the moment someone implemented that key without also
#: updating every reader of this dict.
_KNOWN_OVERRIDE_KEYS = frozenset({"variant", "add_nodes", "strengthen"})
_KNOWN_STRENGTHEN_KEYS = frozenset(
    {"id", "add_depends_on", "add_gate", "mcp_servers", "add_outputs"}
)


def load_pack_activation(path: Path) -> TenantPackActivation:
    """Load ``profiles/<tenant>/packs.toml``. Raises :class:`PackValidationError` on a
    malformed override (unknown pack referenced, an unrecognised override/strengthen key,
    etc.) — activation itself never silently no-ops on bad config."""
    with Path(path).open("rb") as f:
        raw = tomllib.load(f)

    raw_active = raw.get("active", [])
    if not isinstance(raw_active, list) or not all(isinstance(x, str) for x in raw_active):
        raise PackValidationError(
            "invalid_active_packs",
            f"{path}: 'active' must be a list of pack-name strings",
        )
    active = tuple(raw_active)
    overrides: dict[str, PackOverride] = {}
    for pack_name, raw_override in raw.get("overrides", {}).items():
        unknown = set(raw_override) - _KNOWN_OVERRIDE_KEYS
        if unknown:
            raise PackValidationError(
                "unknown_override_key",
                f"overrides.{pack_name}: unknown key(s) {sorted(unknown)} — only "
                f"{sorted(_KNOWN_OVERRIDE_KEYS)} are recognised. Overrides are additions-only "
                "(monotone-stricter by construction); a key that isn't one of these has no "
                "effect in this schema and would otherwise be silently ignored rather than "
                "rejected.",
            )
        variant = raw_override.get("variant")
        if not variant:
            raise PackValidationError(
                "missing_override_variant", f"overrides.{pack_name}: 'variant' is required"
            )
        add_nodes = tuple(_build_node(n) for n in raw_override.get("add_nodes", []))
        for s in raw_override.get("strengthen", []):
            unknown_s = set(s) - _KNOWN_STRENGTHEN_KEYS
            if unknown_s:
                raise PackValidationError(
                    "unknown_strengthen_key",
                    f"overrides.{pack_name}.strengthen: unknown key(s) {sorted(unknown_s)} — "
                    f"only {sorted(_KNOWN_STRENGTHEN_KEYS)} are recognised.",
                )
            if "id" not in s:
                raise PackValidationError(
                    "missing_strengthen_id", f"overrides.{pack_name}.strengthen: entry has no 'id'"
                )
            if "mcp_servers" in s and s["mcp_servers"] is not None:
                if not isinstance(s["mcp_servers"], (list, tuple)) or not all(
                    isinstance(x, str) for x in s["mcp_servers"]
                ):
                    raise PackValidationError(
                        "invalid_mcp_servers",
                        f"overrides.{pack_name}.strengthen: node {s['id']!r} mcp_servers must be a list of strings",
                    )
            if not isinstance(s.get("add_outputs", ()), (list, tuple)):
                raise PackValidationError(
                    "invalid_outputs",
                    f"overrides.{pack_name}.strengthen: node {s['id']!r} add_outputs must be a list",
                )
        strengthen = tuple(
            StrengthenEntry(
                id=s["id"],
                add_depends_on=tuple(s.get("add_depends_on", ())),
                add_gate=bool(s.get("add_gate", False)),
                mcp_servers=tuple(s["mcp_servers"])
                if "mcp_servers" in s and s["mcp_servers"] is not None
                else None,
                add_outputs=tuple(s.get("add_outputs", ())),
            )
            for s in raw_override.get("strengthen", [])
        )
        overrides[pack_name] = PackOverride(
            pack=pack_name, variant=variant, add_nodes=add_nodes, strengthen=strengthen
        )

    return TenantPackActivation(active=active, overrides=overrides)


def _narrowed_mcp_servers(n: PackNode, s: StrengthenEntry) -> tuple[str, ...] | None:
    """The step's servers after a tenant override: unchanged, or narrowed to a subset that still provides
    every capability the step's skill needs (a narrowing that drops them would make preflight say "used later")."""
    if s.mcp_servers is None:
        return n.mcp_servers
    for srv in s.mcp_servers:
        if srv not in _VALID_MCP_SERVERS:
            raise PackValidationError(
                "unknown_mcp_server",
                f"node {n.id!r}: unknown mcp server {srv!r} in tenant override (must be one of {sorted(_VALID_MCP_SERVERS)})",
            )
    if n.mcp_servers is not None and not (set(s.mcp_servers) <= set(n.mcp_servers)):
        raise PackValidationError(
            "mcp_servers_widened",
            f"node {n.id!r}: tenant override cannot widen mcp_servers beyond base {sorted(n.mcp_servers)}",
        )
    if unmet := unmet_needs(n.skill, s.mcp_servers):
        raise PackValidationError(
            "override_drops_required_connector",
            f"node {n.id!r}: narrowing mcp_servers to {sorted(s.mcp_servers)} drops every provider of "
            f"{', '.join(f'{k} ({v})' for k, v in unmet.items())}, which skill {n.skill!r} needs",
        )
    return s.mcp_servers


def merge_pack_override(base: PackGraph, override: PackOverride) -> PackGraph:
    """Merge a tenant override into ``base``. Monotone-stricter only:

    - ``add_nodes`` may declare wholly NEW node ids (never re-declare a base id — that's
      how a tenant would sneak in a weakened replacement; use ``strengthen`` instead).
    - ``strengthen`` entries must reference an EXISTING base node id, and may only
      *append* to its ``depends_on`` (superset — more prerequisites, never fewer) and/or
      turn its ``gate`` on if it was off (never off if it was on), and/or append to its
      ``outputs`` (more required files, never fewer).

    Raises :class:`PackValidationError` (rule ``override_removal`` or
    ``override_unknown_target``) on any attempt that isn't purely additive, and
    re-validates the merged graph as a whole (cycle/unknown-skill/unknown-role/etc.)
    so an override cannot introduce a new violation either.
    """
    if override.pack != base.pack or override.variant != base.variant:
        raise PackValidationError(
            "override_mismatch",
            f"override targets {override.pack}/{override.variant}, "
            f"base graph is {base.pack}/{base.variant}",
        )

    base_ids = set(base.ids)
    new_ids = {n.id for n in override.add_nodes}
    collide = new_ids & base_ids
    if collide:
        raise PackValidationError(
            "override_removal",
            f"add_nodes re-declares existing base node id(s) {sorted(collide)} — "
            "use 'strengthen' to patch an existing node, never re-add it",
        )

    strengthen_by_id = {s.id: s for s in override.strengthen}
    unknown_targets = set(strengthen_by_id) - base_ids
    if unknown_targets:
        raise PackValidationError(
            "override_unknown_target",
            f"strengthen references node(s) not in the base graph: {sorted(unknown_targets)}",
        )

    merged_nodes = []
    for n in base.nodes:
        s = strengthen_by_id.get(n.id)
        if s is None:
            merged_nodes.append(n)
            continue
        new_depends_on = tuple(dict.fromkeys((*n.depends_on, *s.add_depends_on)))
        new_gate = n.gate or s.add_gate  # OR — can only turn on, never off
        new_mcp = _narrowed_mcp_servers(n, s)
        merged = replace(
            n,
            depends_on=new_depends_on,
            gate=new_gate,
            mcp_servers=new_mcp,
            outputs=tuple(dict.fromkeys((*n.outputs, *s.add_outputs))),  # superset, never fewer
        )
        # Defense in depth: the construction above cannot weaken by design, but assert
        # it explicitly so a future edit to this function fails loudly, not silently.
        if not new_gate and n.gate:
            raise PackValidationError(
                "override_removal", f"merge would remove node {n.id!r}'s gate"
            )
        if not set(n.depends_on) <= set(new_depends_on):
            raise PackValidationError(
                "override_removal", f"merge would drop a prerequisite of node {n.id!r}"
            )
        merged_nodes.append(merged)

    merged_nodes.extend(override.add_nodes)

    all_ids = [n.id for n in merged_nodes]
    if len(all_ids) != len(set(all_ids)):
        raise PackValidationError("duplicate_node", "merge produced duplicate node ids")
    known = set(all_ids)
    for n in merged_nodes:
        unknown_deps = [d for d in n.depends_on if d not in known]
        if unknown_deps:
            raise PackValidationError(
                "dangling_dependency",
                f"node {n.id!r} depends_on undeclared node(s): {unknown_deps}",
            )
    _assert_acyclic(tuple(merged_nodes))

    # The docstring's "re-validates the merged graph as a whole" promise, made real:
    # an override must not introduce a node the base loader would have rejected
    # (unknown skill/role, unsafe gate, external effect on an ungated node).
    validate_node_semantics(tuple(merged_nodes))

    return PackGraph(
        pack=base.pack,
        variant=base.variant,
        nodes=tuple(merged_nodes),
        title=base.title,
        description=base.description,
        min_entitlement=base.min_entitlement,
        internal=base.internal,
        egress_scope=base.egress_scope,
    )


# ---------------------------------------------------------------------------------------------
# Narrowing (PRD-075 A1-R17, D16): the ONE writer behind `PATCH /v1/profiles/{p}/packs` and
# `python -m gtm_core.packs.tenant narrow`. A company may turn workflows OFF from here and never ON:
# adding a pack widens what a hosted run may reach, and that is a support decision.
# ---------------------------------------------------------------------------------------------


class PackChangeNotNarrowing(ValueError):
    """The request names a pack the company does not have active. ``added`` lists them."""

    def __init__(self, added: tuple[str, ...]) -> None:
        super().__init__(f"packs {list(added)} are not active, and narrowing cannot add one")
        self.added = added


class PackUpdateUnverified(ValueError):
    """The edit could not be proven to change nothing but ``active``, so nothing was written."""


@dataclass(frozen=True)
class PacksView:
    active: tuple[str, ...]
    with_overrides: tuple[str, ...]


@dataclass(frozen=True)
class NarrowResult:
    before: tuple[str, ...]
    after: tuple[str, ...]

    @property
    def changed(self) -> bool:
        return self.before != self.after


def _packs_path(profile: str, profiles_root: Path) -> Path:
    from ..paths import _safe_segment

    return Path(profiles_root) / _safe_segment(profile, "profile") / "packs.toml"


def _read_text(path: Path) -> str | None:
    if path.is_symlink():
        raise PackUpdateUnverified("packs.toml is a link, which this will not edit")
    try:
        return path.read_bytes().decode("utf-8")  # bytes: line endings must survive
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as exc:
        raise PackUpdateUnverified("packs.toml could not be read") from exc


def _active_of(raw: dict) -> tuple[str, ...]:
    active = raw.get("active", [])
    if not isinstance(active, list) or not all(isinstance(p, str) for p in active):
        raise PackUpdateUnverified("packs.toml `active` is not a list of names")
    return tuple(active)


def read_packs(profile: str, *, profiles_root: Path) -> PacksView:
    """The packs a company has active and which of them carry an override. A missing file activates
    nothing (fail-closed, like the catalog). Reads only the two keys, so a malformed override cannot
    make the read fail."""
    text = _read_text(_packs_path(profile, profiles_root))
    if text is None:
        return PacksView((), ())
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise PackUpdateUnverified("packs.toml is not valid TOML") from exc
    overrides = raw.get("overrides", {})
    return PacksView(_active_of(raw), tuple(overrides) if isinstance(overrides, dict) else ())


def _array_end(text: str, start: int) -> int:
    """The index just past the ``]`` that closes the array opening at ``text[start]``."""
    depth, i, quote = 0, start, ""
    while i < len(text):
        ch = text[i]
        if quote:
            quote = "" if ch == quote else quote
        elif ch in "\"'":
            quote = ch
        elif ch == "#":
            i = text.find("\n", i)
            if i == -1:
                break
        elif ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    raise PackUpdateUnverified("packs.toml `active` array is not closed")


def _replace_active(text: str, after: tuple[str, ...]) -> str:
    """``text`` with the top-level ``active = [...]`` value replaced and every other byte kept."""
    import json
    import re

    offset = 0
    for line in text.splitlines(keepends=True):
        stripped = line.lstrip()
        if stripped.startswith("["):  # a table header: a later `active` belongs to the table
            break
        if re.match(r"active\s*=\s*\[", stripped) and line == stripped:
            start = offset + line.index("[")
            end = _array_end(text, start)
            return text[:start] + "[" + ", ".join(json.dumps(p) for p in after) + "]" + text[end:]
        offset += len(line)
    raise PackUpdateUnverified("packs.toml has no top-level `active` list to edit")


def narrow(
    profile: str,
    desired: list[str] | tuple[str, ...],
    *,
    profiles_root: Path,
    content_root: Path,
    wait: bool = True,
) -> NarrowResult:
    """Keep only ``desired`` of the company's active packs. Returns the packs before and after.

    Raises :class:`PackChangeNotNarrowing` (nothing written) when ``desired`` names a pack that is not
    active, :class:`PackUpdateUnverified` when the file cannot be edited provably, and
    :class:`~gtm_core.locks.LockBusy` when ``wait=False`` and a run holds the company. The order of the
    packs that stay is the file's. Only the ``active`` line changes; overrides, comments and line
    endings are kept, and the new text is re-parsed to prove it before it lands.
    """
    from ..fsio import atomic_write_text
    from ..locks import profile_lock

    path = _packs_path(profile, profiles_root)
    with profile_lock(content_root, path.parent.name, blocking=wait):
        text = _read_text(path)
        try:
            parsed = tomllib.loads(text) if text is not None else {}
        except tomllib.TOMLDecodeError as exc:
            raise PackUpdateUnverified("packs.toml is not valid TOML") from exc
        current = _active_of(parsed) if text is not None else ()
        wanted = tuple(dict.fromkeys(desired))
        if added := tuple(p for p in wanted if p not in current):
            raise PackChangeNotNarrowing(added)
        after = tuple(p for p in current if p in wanted)
        if text is None or after == current:
            return NarrowResult(current, current)
        crlf = "\r\n" in text
        new_text = _replace_active(text.replace("\r\n", "\n"), after)
        try:
            ok = tomllib.loads(new_text) == {**parsed, "active": list(after)}
        except tomllib.TOMLDecodeError:
            ok = False
        if not ok:
            raise PackUpdateUnverified("the edit could not be proven to change only `active`")
        atomic_write_text(path, new_text.replace("\n", "\r\n") if crlf else new_text)
    return NarrowResult(current, after)


def main(argv: list[str] | None = None) -> int:
    """``python -m gtm_core.packs.tenant narrow --profile P --remove-pack X [--remove-pack Y]``.

    The operator's adapter over :func:`narrow`; there is deliberately no way to add a pack."""
    import argparse
    import sys

    from ..paths import resolve_content_root, resolve_profiles_root

    parser = argparse.ArgumentParser(prog="python -m gtm_core.packs.tenant")
    sub = parser.add_subparsers(dest="verb", required=True)
    cmd = sub.add_parser("narrow", help="turn packs off for a company")
    cmd.add_argument("--profile", required=True)
    cmd.add_argument("--remove-pack", action="append", required=True, dest="remove")
    cmd.add_argument("--profiles-root", default=None)
    cmd.add_argument("--content-root", default=None)
    args = parser.parse_args(argv)
    profiles_root = Path(args.profiles_root) if args.profiles_root else resolve_profiles_root()
    content_root = Path(args.content_root) if args.content_root else resolve_content_root()
    try:
        view = read_packs(args.profile, profiles_root=profiles_root)
        unknown = [p for p in args.remove if p not in view.active]
        if unknown:
            print(f"not active, nothing changed: {', '.join(unknown)}", file=sys.stderr)
            return 2
        keep = [p for p in view.active if p not in args.remove]
        result = narrow(args.profile, keep, profiles_root=profiles_root, content_root=content_root)
    except (PackUpdateUnverified, ValueError) as exc:
        print(f"nothing changed: {exc}", file=sys.stderr)
        return 2
    print(f"active: {', '.join(result.after) or '(none)'}  (removed: {', '.join(args.remove)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
