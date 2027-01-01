"""Finish-manifest loading, identity fill and whole-file render validation.

Split from render_manifest.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import json
from dataclasses import fields
from pathlib import Path

from ..render_manifest_pool import validate_draft_pool
from .model import FinishManifest
from .validate import (
    _validate_cost,
    _validate_identity,
    _validate_lip_sync,
    _validate_paths_exist,
    _validate_prompt,
)
from .write import load_render

__all__ = [
    "load_finish",
    "validate_render_file",
]


def load_finish(path: Path) -> FinishManifest:
    data = json.loads(path.read_text())
    known = {f.name for f in fields(FinishManifest)}
    data = {k: v for k, v in data.items() if k in known}
    data["stages"] = tuple(data.get("stages", ()))
    data["lint_suppressions"] = tuple(data.get("lint_suppressions", ()))
    data["identity_used"] = tuple(data.get("identity_used", ()))
    return FinishManifest(**data)


def validate_render_file(path: Path, *, synthetic: bool, repo_root: Path | None = None) -> None:
    """Re-run the write-time rules against an already-written manifest. Raises ManifestError.

    ``repo_root`` defaults to the CWD, **matching :func:`write_render_manifest`** — a relative
    ``asset_path`` means the same thing to the writer and to this re-check. It previously defaulted
    to the manifest's own parent directory, which made the two disagree: a manifest written
    repo-relative (the convention every writer here uses, including
    :func:`gtm_core.video_finish._write_manifest`) could never pass the ``validate`` CLI that
    ``video-render`` Step 5 instructs the caller to run before reporting, because the parent dir
    got prepended to an already-repo-relative path. Fixed 2026-08-19; the CLI also grew
    ``--repo-root`` so a non-CWD invocation is expressible instead of silently wrong.

    **The cost rule runs here too, since 2026-09-03.** It did not, and that omission is half of
    why the gate never bound: ``write_render_manifest`` refused an unmetered synthetic spend, but
    the video lane never called the writer — it hand-authored the JSON and then ran *this*
    function, which checked identity, prompt, lip sync and paths and said ``OK`` to a manifest
    recording 405 credits and no ledger row. A gate that is only enforced on the path nobody takes
    is not enforced.

    ``_validate_storyboard`` and ``_validate_engine`` are still writer-only, deliberately: unlike
    cost, neither fact has a home in the companion shape the skill writes, so running them here
    would fail every existing manifest for reasons unrelated to the spend it never metered. They
    bind on the ``write_render_manifest`` path; closing them on this one is separate work.
    """
    m = load_render(path)
    _validate_identity(m.identity_used, synthetic=synthetic)
    _validate_prompt(m.prompt, synthetic=synthetic)
    _validate_lip_sync(m.identity_used, m.lip_sync_source)
    _validate_cost(m.cost_source, m.cost_credits, m.cost_ledger_ts, synthetic=synthetic)
    validate_draft_pool(m.draft_pool_size, m.draft_rank, m.pool_predictor_score, m.pool_succeeded)
    root = repo_root if repo_root is not None else Path.cwd()
    _validate_paths_exist({"asset_path": m.asset_path}, repo_root=root)
