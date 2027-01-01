"""Field validators: identity, prompt, lip sync, cost, engine, caption route, paths, storyboard.

Split from render_manifest.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .model import CAPTION_ROUTES, KNOWN_IDENTITY_VALUES, LIP_SYNC_SOURCES, ManifestError

__all__ = [
    "_sha256",
    "_validate_identity",
    "_validate_prompt",
    "_validate_lip_sync",
    "COST_SOURCES",
    "_validate_cost",
    "_validate_engine",
    "_validate_caption_route",
    "_validate_paths_exist",
    "_validate_storyboard",
]


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def _validate_identity(identity_used: tuple[str, ...], *, synthetic: bool) -> None:
    unknown = set(identity_used) - KNOWN_IDENTITY_VALUES
    if unknown:
        raise ManifestError(f"unknown identity_used value(s): {sorted(unknown)}")
    if synthetic and not identity_used:
        raise ManifestError(
            "synthetic=True (a generated or restyled asset) but identity_used is empty — "
            "every AI-generated/restyled render must carry at least 'generated' (EU AI Act "
            "Art. 50). If this asset is genuinely not synthetic (e.g. video-clip trimming the "
            "operator's own footage), pass synthetic=False instead."
        )
    if "voice" in identity_used:
        pass  # lip_sync_source is checked separately — the caller must supply it


def _validate_prompt(prompt: str, *, synthetic: bool) -> None:
    if synthetic and not prompt.strip():
        raise ManifestError(
            "synthetic=True but prompt is empty — every generated/restyled asset must record "
            "the verbatim prompt that produced it (assembled per "
            "plugin/skills/video-render/references/prompt-recipes.md), or the exact bytes sent "
            "to the provider are unrecoverable and no prompt-level learning loop can exist"
        )


def _validate_lip_sync(identity_used: tuple[str, ...], lip_sync_source: str | None) -> None:
    if lip_sync_source == "post_hoc":
        raise ManifestError(
            "lip_sync_source='post_hoc' — post-hoc lip sync is retired and may not be shipped. "
            "It visibly damages a trained likeness (verified 2026-08-18). Re-testing a newer "
            "version does not change the architecture."
        )
    if lip_sync_source is not None and lip_sync_source not in LIP_SYNC_SOURCES:
        raise ManifestError(
            f"lip_sync_source={lip_sync_source!r} is not one of {sorted(LIP_SYNC_SOURCES)}"
        )
    if lip_sync_source == "drawn_visemes":
        if "soul" in identity_used or "voice" in identity_used:
            raise ManifestError(
                "lip_sync_source='drawn_visemes' is only permitted on generated cartoon assets "
                "without 'soul' or 'voice' in identity_used."
            )
        return
    if "voice" not in identity_used:
        return
    if lip_sync_source is None:
        raise ManifestError(
            "identity_used carries 'voice' but lip_sync_source is unset — every VO-bearing "
            "asset must record how the voice track was driven (audio_references or "
            "text_prompt_only), so a render without a lip-sync-capable model is auditable"
        )


COST_SOURCES = frozenset({"preflight", "post-hoc-balance-delta", "free"})


def _validate_cost(
    cost_source: str, cost_credits: float, cost_ledger_ts: str, *, synthetic: bool
) -> None:
    """A synthetic render must name how it was costed and the ledger row that metered it.

    Fail-closed, in the same shape as :func:`_validate_prompt` and :func:`_validate_storyboard`:
    an unrecordable spend is an unshippable one. Real (uncaptured) footage costs nothing to
    generate and is exempt, exactly as it is exempt from the storyboard gate.
    """
    if not synthetic:
        return
    if cost_source not in COST_SOURCES:
        raise ManifestError(
            f"cost_source must be one of {sorted(COST_SOURCES)} for a synthetic asset, "
            f"got {cost_source!r}. An omitted cost is how ~580 credits of video spend became "
            "invisible to the monthly cap in August 2026 — say how it was costed, even when the "
            "provider has no preflight ('post-hoc-balance-delta')."
        )
    if cost_source == "free":
        if cost_credits:
            raise ManifestError(
                f"cost_source='free' but cost_credits={cost_credits} — a free path spends nothing."
            )
        return
    if cost_credits <= 0:
        raise ManifestError(
            f"cost_source={cost_source!r} requires cost_credits > 0, got {cost_credits}. "
            "If the render genuinely cost nothing, say so with cost_source='free'."
        )
    if not cost_ledger_ts.strip():
        raise ManifestError(
            "cost_ledger_ts is required — it ties this render to its costs.jsonl row (the row's "
            "`ts`, returned by Ledgers.append_cost). Log the cost BEFORE writing the manifest; a "
            "spend nothing metered does not reach the profile's monthly cap."
        )


def _validate_engine(render_engine: str, lip_sync_source: str | None) -> None:
    """Refuse an asset produced by an engine the registry has retired.

    Post-hoc lip sync (``sync_so`` and any successor) re-renders the mouth region at lower
    fidelity and composites it back over the whole frame: waxy skin, erased stubble, uniform
    teeth, a pasted-on mouth. That is architectural, not a version defect, so a "v4" must not
    silently qualify — the registry marks the whole approach retired and this refuses anything
    that names it.
    """
    if lip_sync_source == "post_hoc":
        raise ManifestError(
            "lip_sync_source='post_hoc' — post-hoc lip sync is retired and may not be shipped. "
            "It visibly damages a trained likeness (verified 2026-08-18). Re-testing a newer "
            "version does not change the architecture."
        )
    if not render_engine.strip():
        return
    try:
        from gtm_core import render_engines
    except ImportError:  # pragma: no cover - registry module is part of the package
        return
    try:
        registry = render_engines.load_registry()
    except render_engines.EngineError:  # pragma: no cover - surfaced by the registry's own tests
        return
    engines = registry.get("engines", {})
    if render_engine not in engines:
        raise ManifestError(
            f"render_engine={render_engine!r} is not in gtm_core/render_engines.toml. "
            "An asset whose engine the registry does not know is an asset nothing can audit."
        )
    table = engines[render_engine]
    if table.get("retired"):
        raise ManifestError(
            f"render_engine={render_engine!r} is retired and may not be shipped. "
            f"{str(table.get('notes', '')).strip()}"
        )
    # A claim the engine cannot back. `native_audio`/`native_script` assert the mouth was
    # generated from the audio; only an engine the registry marks `lip_sync = "native"` does that.
    # This is the August 2026 defect written from the other end: back then the RENDER was wrong
    # and the record said nothing. A record that can assert native sync over a model incapable of
    # it would let the same failure ship while looking audited.
    if lip_sync_source in {"native_audio", "native_script"}:
        actual = str(table.get("lip_sync", "none"))
        if actual != "native":
            raise ManifestError(
                f"lip_sync_source={lip_sync_source!r} claims the mouth was generated from the "
                f"audio, but render_engine={render_engine!r} has lip_sync={actual!r} in "
                "gtm_core/render_engines.toml. Either the engine is wrong or the claim is — and "
                "an unbacked sync claim in the audit record is worse than no record, because it "
                "is what a reviewer would trust instead of watching the frames."
            )


def _validate_caption_route(
    caption_route: str,
    suppression: str,
    *,
    preset_resolved: bool | None,
    declared_route: str = "",
) -> None:
    """A resolving caption preset may not be bypassed silently.

    ``preset_resolved`` is the tenant's ``captions.preset`` state as the CALLER read it:
    ``True``/``False`` when it was actually looked up, ``None`` when this writer had no brand kit
    in hand — the same three-state convention ``shots_lint``'s ``voice_grade`` uses, and for the
    same reason: a manifest written by a caller that never had the fact should not fail on it.

    ``declared_route`` is the tenant's ``captions.route`` as the caller read it. A kit that
    declares ``route = "local"`` beside its preset has CHOSEN the local burn — the preset is then
    a style/placement hint, and the local route is the sanctioned one, not a bypass — so no
    suppression is owed. Only an undeclared or reap-declared route makes the preset the route.

    The rule this encodes is the one the ``video-finish`` body already stated in prose and that
    was skipped anyway: with a preset resolving, the Reap route is the default, and taking the
    local path instead is a decision that has to be written down with a reason. Not forbidden —
    *recorded*. An operator reading the manifest afterwards can then see that a choice was made,
    which is precisely what was missing when twenty-four locally-burned caption screens shipped
    against a preset nobody noticed was configured.
    """
    if not caption_route:
        raise ManifestError(
            "caption_route is unset — record which renderer burned the captions "
            f"({sorted(CAPTION_ROUTES)}). A route nobody wrote down is a route nobody can audit, "
            "and 'we meant to use the configured preset' is not something a later reader can "
            "check against the asset."
        )
    if caption_route not in CAPTION_ROUTES:
        raise ManifestError(
            f"caption_route={caption_route!r} is not one of {sorted(CAPTION_ROUTES)}"
        )

    if caption_route != "local" and suppression:
        raise ManifestError(
            f"caption_route={caption_route!r} carries a caption_route_suppression "
            f"({suppression!r}), but a suppression only means something when the configured "
            "route was NOT taken. Clear it, or the record claims a decision nobody made."
        )
    preset_is_the_route = bool(preset_resolved) and declared_route != "local"
    if caption_route == "local" and preset_is_the_route and not suppression.strip():
        raise ManifestError(
            "caption_route='local' while the tenant's captions.preset resolves — this is the "
            "bypass that shipped 24 caption screens over the speaker's face on 2026-08-18 while "
            "the Reap plan sat at 0 of 600 credits used. Take the Reap route (`transcribe` for "
            "real per-word timings, then `add_captions` with the preset), or record why not in "
            "caption_route_suppression. A configured route may be overridden; it may not be "
            "quietly skipped."
        )


def _validate_paths_exist(paths: dict[str, str], *, repo_root: Path) -> None:
    for field_name, raw in paths.items():
        if not raw:
            continue
        p = Path(raw)
        candidate = p if p.is_absolute() else (repo_root / p)
        if not candidate.exists():
            raise ManifestError(
                f"{field_name} names a path that does not exist on disk: {raw!r} "
                f"(resolved: {candidate})"
            )


def _validate_storyboard(storyboard_path: str, *, synthetic: bool, repo_root: Path) -> None:
    """A synthetic asset must name the storyboard the operator approved before the spend.

    ``video-storyboard`` ends its turn on ⟦GATE:plan⟧ precisely so a person sees the frames
    while they are still free to reject. A render that cannot name an approved storyboard did
    not pass that gate. Enforced here rather than in the skill's prose because prose is what
    gets skipped: on 2026-08-18 a full render ran end to end without the storyboard stage ever
    being invoked, and nothing objected until the operator watched the result.
    """
    if not synthetic:
        return
    if not (storyboard_path or "").strip():
        raise ManifestError(
            "synthetic render has no storyboard_path — run the video-storyboard stage and get "
            "⟦GATE:plan⟧ approval before spending on the render"
        )
    p = Path(storyboard_path)
    candidate = p if p.is_absolute() else (repo_root / p)
    if not candidate.exists():
        raise ManifestError(
            f"storyboard_path names a file that does not exist: {storyboard_path!r} "
            f"(resolved: {candidate})"
        )
    try:
        data = json.loads(candidate.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ManifestError(f"storyboard is unreadable: {storyboard_path!r} ({exc})") from exc
    if not data.get("approved"):
        raise ManifestError(
            f"storyboard {storyboard_path!r} is not marked approved — the ⟦GATE:plan⟧ decision "
            "is what authorises the render spend"
        )
