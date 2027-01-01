"""Hook bank persistence — path resolution, load/save, the legacy matrix parser, and migration.

Split from hooks.py (PRD-101 PI-R4.1 Batch 6.9); code moved verbatim.
"""

from __future__ import annotations

import re
from pathlib import Path

from .. import fsio
from ..paths import resolve_knowledge_file
from .schema import BannedConfig, Hook, HookBank
from .toml_io import _read_toml, _render_toml

__all__ = [
    "hooks_toml_path",
    "hooks_matrix_path",
    "load_hooks",
    "_writable_hooks_path",
    "save_hooks",
    "_parse_hook_matrix",
    "migrate_from_matrix",
]


def hooks_toml_path(
    profiles_root: Path,
    profile: str,
    product: str | None = None,
    overlay: str | None = None,
) -> Path:
    """Resolve the hooks.toml path using the standard knowledge-file fallback.

    ``overlay`` is the messaging experiment rung, admitted since 2026-09-23. Explicit and
    never ambient, exactly like ``product``: an experiment that could be bound from the
    environment would outlive the run that asked for it, and a week of copy would quietly
    be written against a hook bank nobody chose that morning. Whether the experiment exists
    and may override this file is decided once by ``gtm_core.experiments.admit``; this is a
    path resolver and validates nothing.
    """
    return resolve_knowledge_file(
        profiles_root, profile, "hooks.toml", product=product, overlay=overlay
    )


def hooks_matrix_path(
    profiles_root: Path,
    profile: str,
    product: str | None = None,
    overlay: str | None = None,
) -> Path:
    return resolve_knowledge_file(
        profiles_root, profile, "hook-matrix.md", product=product, overlay=overlay
    )


def load_hooks(
    profiles_root: Path,
    profile: str,
    *,
    product: str | None = None,
    content_root: Path | None = None,
    overlay: str | None = None,
) -> HookBank:
    """Load the hook bank for `profile`.

    Reads `hooks.toml` if it exists and is authoritative. Falls back to parsing
    `hook-matrix.md` if `hooks.toml` is absent. Existing tenants keep working
    unchanged during the migration window.

    The fallback **refuses** a `hook-matrix.md` generated from `angles.toml`
    (`ValueError`, see `_parse_hook_matrix`) rather than returning an empty bank:
    a tenant on the generated matrix with no `hooks.toml` has no hooks, and that
    must be said rather than silently returned as a bank of zero.
    """
    toml_path = hooks_toml_path(profiles_root, profile, product=product, overlay=overlay)
    if toml_path.is_file():
        data = _read_toml(toml_path)
        return HookBank(
            hooks=[Hook.from_raw(h) for h in data.get("hook", [])],
            banned=BannedConfig.from_raw(data.get("banned")),
            authoritative=str(data.get("authoritative", "hooks.toml")),
            migrated_from_sha=data.get("migrated_from_sha"),
        )

    matrix_path = hooks_matrix_path(profiles_root, profile, product=product, overlay=overlay)
    if matrix_path.is_file():
        return _parse_hook_matrix(matrix_path)

    return HookBank(hooks=[], authoritative="hook-matrix.md")


def _writable_hooks_path(profiles_root: Path, profile: str, product: str | None) -> Path:
    """Where a write for ``product`` may land.

    The bank falls back to the company's file when a product has none of its own. This writer is in
    the closed ``profiles/`` set and must not replace the company's file on a second product's
    behalf (red team F4): a second product writes its own copy, or the write is refused.
    """
    from .. import run_scope

    scope = run_scope.require(profile, product, profiles_root=profiles_root)
    target = hooks_toml_path(profiles_root, profile, product=product)
    if scope.writes_as_second:
        own = profiles_root / profile / "products" / (scope.product or "") / target.name
        if target.resolve() != own.resolve():
            raise run_scope.ScopeError(
                "product-file-missing",
                f"{scope.product_display} has no {target.name} of its own, so this write would "
                f"replace {scope.default_display or 'the default product'}'s. Copy the company "
                f"file to products/{scope.product}/{target.name} first.",
            )
    return target


def save_hooks(
    profiles_root: Path,
    profile: str,
    bank: HookBank,
    *,
    product: str | None = None,
) -> Path:
    """Write `bank` to `profiles/<profile>/knowledge/hooks.toml`.

    The immutability guard is enforced separately by callers that mutate a hook.
    """
    target = _writable_hooks_path(profiles_root, profile, product)
    target.parent.mkdir(parents=True, exist_ok=True)
    fsio.atomic_write_text(target, _render_toml(bank))
    return target


def _parse_hook_matrix(path: Path) -> HookBank:
    """Best-effort parse of a markdown hook-matrix table into a HookBank.

    The legacy `hook-matrix.md` uses tables with columns `id`, `Persona`,
    `Signal to open on`, `Hook angle`. We map those to `id`, `angle`, and stash
    the persona/signal in `source_signal`. Status defaults to `test`; formats is
    empty (to be filled by the operator during migration).

    **A GENERATED matrix is refused, not parsed.** Since FR2 (2026-09-24)
    `gtm_core.messaging.matrix_view` renders `hook-matrix.md` from `angles.toml`
    on a seat × (premise × opener_kind) axis, with no `id` column at all — so the
    `table_re` below matched nothing and this returned `HookBank(hooks=[])`: zero
    hooks, no defect, and every hook gate downstream passing by finding nothing.
    A tenant that adopts the generated matrix needs a real `hooks.toml`; the two
    files answer different questions and one is not a fallback for the other.
    Detected with `matrix_view.is_generated`, so there is one definition of "this
    file is generated" rather than a second banner test here. Imported inside the
    function because that package pulls the registry in with it, and a hook bank
    load must not depend on it at import time.
    """
    from ..messaging.matrix_view import is_generated

    text = path.read_text(encoding="utf-8")
    if is_generated(text):
        raise ValueError(
            f"{path}: this hook-matrix.md is GENERATED from angles.toml (seat × premise) and "
            "carries no hook ids — it is not a hook bank. Author "
            f"{path.parent / 'hooks.toml'} instead; an empty bank here would read as "
            "'no hooks configured' everywhere downstream."
        )
    hooks: list[Hook] = []

    # Match markdown tables with an id column.
    table_re = re.compile(
        r"\|\s*id\s*\|[^\n]*\n\|[-:\s|]+\n((?:\|[^\n]*\|\n?)+)",
        re.IGNORECASE,
    )
    for table_match in table_re.finditer(text):
        body = table_match.group(1)
        for line in body.splitlines():
            if not line.strip() or not line.startswith("|"):
                continue
            cells = [c.strip().strip('"').strip() for c in line.split("|")][1:-1]
            if not cells or not cells[0]:
                continue
            hook_id = cells[0]
            angle = cells[-1] if cells else ""
            signal = " | ".join(cells[1:-1]) if len(cells) > 2 else ""
            hooks.append(
                Hook(
                    id=hook_id,
                    angle=angle,
                    payoff_promise="",
                    status="test",
                    source_signal=signal or None,
                )
            )

    return HookBank(hooks=hooks, authoritative="hook-matrix.md")


def migrate_from_matrix(
    profiles_root: Path,
    profile: str,
    *,
    product: str | None = None,
) -> Path:
    """Generate a proposed `hooks.toml` from the existing `hook-matrix.md`.

    Proven status is assigned only when the matrix row is explicitly marked
    tested/verified; everything else becomes `test`. The operator reviews the
    draft before promotion.
    """
    matrix_path = hooks_matrix_path(profiles_root, profile, product=product)
    if not matrix_path.is_file():
        raise FileNotFoundError(f"no hook-matrix.md for profile {profile!r}")

    bank = _parse_hook_matrix(matrix_path)
    # Heuristic: rows with "tested" in the source signal text are proven.
    for hook in bank.hooks:
        signal = (hook.source_signal or "").lower()
        if "tested" in signal or "proven" in signal or "confirmed" in signal:
            hook.status = "proven"
        hook.payoff_promise = hook.angle  # best-effort fallback

    # Record SHA of the matrix file at migration time.
    import hashlib

    bank.migrated_from_sha = hashlib.sha256(matrix_path.read_bytes()).hexdigest()
    bank.authoritative = "hooks.toml (draft)"

    target = _writable_hooks_path(profiles_root, profile, product)
    target.parent.mkdir(parents=True, exist_ok=True)
    fsio.atomic_write_text(target, _render_toml(bank))
    return target
