"""Manifest writers and the render-manifest loader.

Split from render_manifest.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import json
from dataclasses import fields
from pathlib import Path

from ..render_manifest_pool import validate_draft_pool
from .model import FinishManifest, ManifestError, RenderManifest
from .validate import (
    _validate_caption_route,
    _validate_cost,
    _validate_engine,
    _validate_identity,
    _validate_lip_sync,
    _validate_paths_exist,
    _validate_prompt,
    _validate_storyboard,
)

__all__ = [
    "write_render_manifest",
    "write_finish_manifest",
    "load_render",
    "_REQUIRED_FIELDS",
    "_fill_identity_fields",
]


def write_render_manifest(
    manifest: RenderManifest,
    *,
    out_dir: Path,
    synthetic: bool,
    repo_root: Path | None = None,
) -> Path:
    """Validate and write render-<ratio>.json. Raises ManifestError on any violation — never a
    silent partial write."""
    _validate_identity(manifest.identity_used, synthetic=synthetic)
    _validate_prompt(manifest.prompt, synthetic=synthetic)
    _validate_storyboard(
        manifest.storyboard_path,
        synthetic=synthetic,
        repo_root=repo_root if repo_root is not None else Path.cwd(),
    )
    _validate_lip_sync(manifest.identity_used, manifest.lip_sync_source)
    _validate_engine(manifest.render_engine, manifest.lip_sync_source)
    _validate_cost(
        manifest.cost_source,
        manifest.cost_credits,
        manifest.cost_ledger_ts,
        synthetic=synthetic,
    )
    validate_draft_pool(
        manifest.draft_pool_size,
        manifest.draft_rank,
        manifest.pool_predictor_score,
        manifest.pool_succeeded,
    )
    root = repo_root if repo_root is not None else Path.cwd()
    _validate_paths_exist({"asset_path": manifest.asset_path}, repo_root=root)

    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"render-{manifest.ratio}.json"
    out_path.write_text(json.dumps(manifest.to_json(), indent=2, sort_keys=True) + "\n")
    return out_path


def write_finish_manifest(
    manifest: FinishManifest,
    *,
    out_dir: Path,
    repo_root: Path | None = None,
    preset_resolved: bool | None = None,
    declared_route: str = "",
) -> Path:
    """Validate and write finish-<ratio>.json. When ``executed`` is False (ffmpeg absent), the
    asset_path is NOT required to exist — that is the documented degraded-but-honest path.

    ``preset_resolved`` is whether the tenant's ``captions.preset`` resolved, as read by the
    caller; ``None`` means the caller never looked it up. ``declared_route`` is the kit's
    ``captions.route`` as the caller read it. See :func:`_validate_caption_route`.
    """
    _validate_caption_route(
        manifest.caption_route,
        manifest.caption_route_suppression,
        preset_resolved=preset_resolved,
        declared_route=declared_route,
    )
    root = repo_root if repo_root is not None else Path.cwd()
    if manifest.executed:
        _validate_paths_exist({"asset_path": manifest.asset_path}, repo_root=root)

    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"finish-{manifest.ratio}.json"
    out_path.write_text(json.dumps(manifest.to_json(), indent=2, sort_keys=True) + "\n")
    return out_path


def load_render(path: Path) -> RenderManifest:
    """Parse ``render-<ratio>.json`` into a :class:`RenderManifest`.

    Unlike :func:`load_finish`, this tolerates unknown top-level keys. Every
    ``render-<ratio>.json`` shipped in this repo to date was hand-authored by the ``video-render``
    skill's prose instructions, not written through :func:`write_render_manifest` — none of them
    were ever code-validated against this dataclass, and every one carries extra fields the skill
    also records (``source_item``, ``hook_id``, ``shots``, ``predictor``, ``cost``, ...). A strict
    ``RenderManifest(**data)`` call raises ``TypeError`` on every one of them (confirmed
    2026-08-17). Filtering to the dataclass's own field names is the load-bearing fix — the fields
    this module and its callers actually read (``identity_used``, ``lip_sync_source``, ``ratio``,
    ``asset_path``, the draft-pool trio) still round-trip; everything else is silently dropped
    rather than rejected, since this loader's contract is "give me the fields I know about", not
    "prove the whole file conforms to a schema nothing has ever written it against."
    """
    data = json.loads(path.read_text())
    known = {f.name for f in fields(RenderManifest)}
    filtered = {k: v for k, v in data.items() if k in known}
    filtered["identity_used"] = tuple(filtered.get("identity_used", ()))
    _fill_identity_fields(filtered, data, path)
    return RenderManifest(**filtered)


#: The four fields :class:`RenderManifest` requires positionally. A hand-authored manifest that
#: omits any of them made ``RenderManifest(**filtered)`` raise ``TypeError`` — not a
#: :class:`ManifestError` a caller can report, but a stack trace out of the loader, which is why
#: ``render_manifest validate`` could not be run at all against the multi-shot manifests the
#: ``video-render`` skill actually writes (reproduced 2026-09-03 on
#: ``content/<tenant>/video/2026-09-03-launch-film/render-9x16.json``: *"__init__()
#: missing 3 required positional arguments"*). A validator that cannot load its input is not a
#: gate. These three are all recoverable from what the file and its location already say.
_REQUIRED_FIELDS = ("profile", "slug", "ratio", "asset_path")


def _fill_identity_fields(filtered: dict, data: dict, path: Path) -> None:
    """Recover the identity fields a companion-shaped manifest states elsewhere.

    Deliberately narrow: it recovers only facts the file or its own path ALREADY asserts —

    * ``profile`` / ``slug`` from ``content/<profile>/video/<slug>/render-<ratio>.json``, the
      layout ``CLAUDE.md`` pins and ``ledger_cli reconcile-renders`` already globs;
    * ``ratio`` from the filename stem, which is where the writer put it;
    * ``asset_path`` from ``stitched_asset.path`` — the multi-shot shape's own name for "the
      asset this manifest is about".

    It recovers **nothing about cost**. ``cost_credits``/``cost_source``/``cost_ledger_ts`` are
    left exactly as written, so a manifest that never metered its spend still fails
    :func:`_validate_cost` rather than being quietly repaired into looking compliant. Inferring a
    spend from a free-text ``credits_spent`` blob would defeat the gate this loader exists to let
    run.
    """
    parts = path.resolve().parts
    if not filtered.get("slug"):
        filtered["slug"] = path.parent.name
    if not filtered.get("profile") and "content" in parts:
        after = parts[parts.index("content") + 1 :]
        if after:
            filtered["profile"] = after[0]
    if not filtered.get("ratio") and path.stem.startswith("render-"):
        filtered["ratio"] = path.stem[len("render-") :]
    if not filtered.get("asset_path"):
        stitched = data.get("stitched_asset")
        if isinstance(stitched, dict):
            filtered["asset_path"] = str(stitched.get("path", "") or "")
    still_missing = [f for f in _REQUIRED_FIELDS if not filtered.get(f)]
    if still_missing:
        raise ManifestError(
            f"{path} cannot be loaded as a render manifest: missing {still_missing} and nothing "
            "in the file or its path supplies them. Expected either the fields themselves or the "
            "conventional layout content/<profile>/video/<slug>/render-<ratio>.json with the "
            "asset named by `asset_path` (or `stitched_asset.path`)."
        )
