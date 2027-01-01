"""Render/finish manifest dataclasses, identity constants and ManifestError.

Split from render_manifest.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

__all__ = [
    "KNOWN_IDENTITY_VALUES",
    "LIP_SYNC_SOURCES",
    "CAPTION_ROUTES",
    "ManifestError",
    "RenderManifest",
    "FinishManifest",
]


#: Mirrors agent/publish.py's _KNOWN_IDENTITY_VALUES — kept as an independent literal (not an
#: import) because this module has no business depending on agent/, and a drift between the two
#: is exactly the kind of thing a shared test should catch, not a shared import should hide.
KNOWN_IDENTITY_VALUES = frozenset({"soul", "element", "voice", "generated"})

#: HOW the mouth in this asset was produced. The distinction is the whole lesson of August 2026
#: and must not be blurred, because the manifest is the only durable record of it:
#:
#:   ``"text_prompt_only"``  — mouth motion was described in prose. Unrelated to the words.
#:   ``"audio_references"``  — an audio file was passed to a general image-to-video model as a
#:                             REFERENCE input. Verified 2026-08-19: the mouth was closed in 9 of
#:                             10 sampled frames across a full spoken sentence. This is NOT lip
#:                             sync, and it is the token that records a render that only looked
#:                             like it had some. Never reuse it for an engine that genuinely syncs.
#:   ``"native_audio"``      — the engine GENERATED the mouth from an audio track we supplied
#:                             (HeyGen avatar_iv `audioUrl`/`audioAssetId`). The registry's
#:                             `lip_sync = "native"` engines, and the only path that survives the
#:                             presenter role's `requires`.
#:   ``"native_script"``     — the engine generated both the voice and the mouth from a text
#:                             script (HeyGen `script`, mutually exclusive with the audio inputs).
#:                             Native sync, but a VENDOR voice rather than the tenant's clone.
#:
#: ``"post_hoc"`` is deliberately ABSENT and refused by :func:`_validate_engine` — see there.
LIP_SYNC_SOURCES = frozenset(
    {"audio_references", "text_prompt_only", "native_audio", "native_script", "drawn_visemes"}
)

#: Which renderer actually burned the captions on this asset.
#:
#:   ``"reap"``   — the vendor's `add_captions` with the tenant's declared `captions.preset`,
#:                  timed from `transcribe`'s real per-word timings.
#:   ``"local"``  — the in-repo Pillow renderer, timing apportioned evenly across each screen.
#:   ``"none"``   — the finish plan had no caption stage at all.
#:
#: Recorded rather than inferred because the choice between the first two was, for three months,
#: a judgement call made silently at finish time — and it went the wrong way every time while the
#: Reap plan sat at 0 of 600 credits used. A route nobody wrote down is a route nobody can audit.
CAPTION_ROUTES = frozenset({"reap", "local", "none"})


class ManifestError(ValueError):
    """A manifest write was refused. The message names exactly what is wrong."""


@dataclass(frozen=True)
class RenderManifest:
    profile: str
    slug: str
    ratio: str
    asset_path: str
    identity_used: tuple[str, ...] = ()
    lip_sync_source: str | None = None
    provider: str = ""
    provider_job_id: str = ""
    cost_credits: float = 0.0
    duration_s: float = 0.0
    #: The verbatim prompt string sent to the provider for THIS asset (after assembly per
    #: plugin/skills/video-render/references/prompt-recipes.md, `<<<element_id>>>` tokens
    #: intact). Required for any synthetic asset. ``seed`` is the generation seed when the
    #: path exposes/reports one (the headless worker always does; the connector may not) —
    #: ``None`` means "not surfaced", never "not applicable".
    prompt: str = ""
    seed: int | None = None
    #: Draft-pool budget (video-render Phase 16).
    #: Set together, or not at all — an asset from the K-scored pool records all three; an asset
    #: from the unscored N-K batch omits all three rather than guessing a rank. draft_rank 1 is
    #: the best-of-K winner that decided whether the batch got spent.
    draft_pool_size: int | None = None
    draft_rank: int | None = None
    pool_predictor_score: float | None = None
    #: How many of ``draft_pool_size`` actually came back. C5: a pool of five where two renders
    #: failed is a choice made from THREE, and recording it as "1 of 5" overstates how much was
    #: looked at — which is the number a later reader would use to judge whether the pick was
    #: informed. ``None`` means every requested member succeeded.
    pool_succeeded: int | None = None
    #: HOW the winner was chosen (``operator_contact_sheet``, a scorer's name). C5: which member
    #: won is only meaningful alongside this; without it the record cannot tell an operator's eye
    #: from a scorer's number. Optional on the pre-C5 hook pool, whose criterion was implicit.
    selection_criterion: str = ""
    #: How ``cost_credits`` was determined, and the ledger row that metered it.
    #:
    #: W0.3. The August 2026 video programme
    #: spent ~580 credits that ``costs.jsonl`` records as $0: generations drew a PRE-PURCHASED
    #: credit pool, so no code path was forced to meter them, and the profile's monthly cap never
    #: saw the spend. Reading the ledger to answer "what did video cost" returned zero, and zero
    #: was wrong. A manifest may no longer record a synthetic render it cannot tie to a row.
    #:
    #: ``cost_source`` is one of:
    #:   ``"preflight"``               — the provider's own ``get_cost`` preflight supplied it.
    #:   ``"post-hoc-balance-delta"``  — the provider has no working preflight (observed live:
    #:                                   ``sync_so`` returns 422 on the same params the generation
    #:                                   requires), so cost is a measured balance delta. Explicit
    #:                                   and auditable, rather than a silently omitted field.
    #:   ``"free"``                    — a genuinely unmetered path (free web fallback). Requires
    #:                                   ``cost_credits == 0`` and needs no ledger row.
    #: ``cost_ledger_ts`` is the ``ts`` of the ``costs.jsonl`` row (rows carry no id; ``ts`` is
    #: their natural key), as returned by :meth:`gtm_core.ledgers.Ledgers.append_cost`.
    cost_source: str = ""
    cost_ledger_ts: str = ""
    #: The ``gtm_core/render_engines.toml`` engine that produced this asset, when the writer knows
    #: it. Optional so real footage and legacy manifests stay writable — but when present it MUST
    #: resolve in the registry and must not name a retired engine (W1.3).
    render_engine: str = ""
    #: The storyboard the operator approved at ``video-storyboard``'s ⟦GATE:plan⟧, repo-relative.
    #: Required for any SYNTHETIC asset: the gate exists so a person sees the frames before the
    #: render budget is spent, and a render that cannot name an approved storyboard skipped it.
    #: Real (uncaptured) footage needs no storyboard — nothing was generated to approve.
    storyboard_path: str = ""

    def to_json(self) -> dict:
        d = asdict(self)
        d["identity_used"] = list(self.identity_used)
        return d


@dataclass(frozen=True)
class FinishManifest:
    profile: str
    slug: str
    ratio: str
    asset_path: str
    stages: tuple[str, ...]
    census: dict[str, int] = field(default_factory=dict)
    executed: bool = True
    plan_id: str = ""
    lint_suppressions: tuple[dict, ...] = ()
    #: The captions.json payload (frame/screens/safe_area), embedded so video_lint's
    #: `--manifest finish-<ratio>.json` path has the geometry it needs without a second file
    #: read. None when the finish plan had no caption stage.
    captions: dict | None = None
    #: Carried forward verbatim from the render manifest's ``identity_used``. The finish manifest
    #: is the record of what SHIPPED, and identity provenance is a disclosure-grade fact (EU AI
    #: Act Art. 50), so it belongs on both. Concretely: ``video_lint``'s V3 face-band rule
    #: promotes a caption-over-face overlap from WARN to ERROR only when a rendered person is
    #: actually on screen, and `--manifest finish-<ratio>.json` is the documented lint invocation
    #: — without this field that rule could never fire at ERROR on a real asset.
    identity_used: tuple[str, ...] = ()
    #: Which renderer burned the captions — one of :data:`CAPTION_ROUTES`. Empty string means a
    #: legacy manifest written before this field existed; it is tolerated on load and refused on
    #: write, so old artifacts stay readable while new ones cannot omit the fact.
    caption_route: str = ""
    #: Why the local route was taken while the tenant's ``captions.preset`` resolved. Required in
    #: exactly that case and forbidden otherwise — see :func:`_validate_caption_route`.
    caption_route_suppression: str = ""
    #: What the producer knows about the MIX that no analysis of the finished file can recover:
    #: whether a music bed exists, whether it was ducked, and at what levels. ``video_lint``'s CLI
    #: merges its own measured keys (silence runs, integrated loudness) on top of this before
    #: evaluating V5 and V10.
    #:
    #: Until 2026-08-28 nothing wrote this key and the CLI read it unconditionally, so **V5 could
    #: never fire on any asset** — a dormant tier that looked live. Same for ``spoken_text`` and
    #: V8 below.
    audio_context: dict | None = None
    #: The voice-over line the captions were cut from, for V8's caption/voice divergence check.
    spoken_text: str = ""
    #: The captions were burned per shot BEFORE the stitch and ``captions`` above was ingested
    #: from the merged ``<source stem>.captions.json`` beside the finish source — not rendered by
    #: the finish run itself. Recorded because the two look identical in ``captions`` and are
    #: not: a pre-burned payload's timings were offset across a concat, and a reader who wants
    #: to re-render has no captions stage to re-run.
    captions_preburned: bool = False
    #: Timed non-caption overlays (``{"kind", "text", "start_s", "end_s", "box", ...}``) ingested
    #: from a sibling ``<source stem>.overlays.json``, boxes scaled to the finished frame. None
    #: when the source carried none.
    overlays: list | None = None
    #: The non-cut joins the stitch applied to the source, ingested from a sibling
    #: ``<source stem>.transitions.json``: ``[{"join": k, "kind": "dissolve"|"fade",
    #: "duration_s": s, "into": <segment>}]``, join k being the cut into segment k+1. None when
    #: every join was a hard cut. Recorded because a shot list DECLARES the cut into each shot
    #: (``production.transition_in``) and nothing else in the finished file can say whether that
    #: declaration was honoured — ``gtm_core.shots_coverage``'s finish stage reads it back.
    transitions: list | None = None
    #: The ``vfx-composite`` recipes the finish layer ran per shot: ``[{"shot_id": s, "recipes":
    #: [...]}]``, ingested from the ``shots-vfx/<id>-vfx.json`` sidecars. None when no shot
    #: declared an effect. A shot list DECLARES ``production.vfx``; this is the evidence it ran,
    #: read back by ``gtm_core.shots_coverage``'s finish stage.
    vfx: list | None = None

    def to_json(self) -> dict:
        d = asdict(self)
        d["stages"] = list(self.stages)
        d["lint_suppressions"] = list(self.lint_suppressions)
        d["identity_used"] = list(self.identity_used)
        return d
