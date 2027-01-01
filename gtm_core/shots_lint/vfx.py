from __future__ import annotations

import math
import re

# ── production.vfx — a compositing recipe the finish layer runs on one shot ───────────────────
#
# A shot may carry, under its free-form `production` namespace, a `vfx` entry (one dict, or a list
# of them applied in order): a named 2D compositing recipe from a short-form VFX curriculum —
# a 10% punch-in, a speed ramp, a locked-off clone split, a prop that snaps into a clean plate, a
# line of text sandwiched behind the subject, an additive portal. The finish layer
# (`video_finish vfx-composite`) runs it; `shots_coverage` asks at the finish stage whether it ran.
#
# WHY THE VOCABULARY LIVES HERE. Without a schema-checked structure a declared effect ships as a
# dead note in a JSON file (the failure `overlay.py` documents), and a malformed one (a path that
# climbs out of the run folder, a keyframe list that runs backwards) would surface after the
# render spend, or become a filtergraph. This module is the DEPENDENCY-FREE home for it, because
# the linter has no third-party imports by design; the finish verb imports the vocabulary from
# here, never the other way round.
#
# The recipes are partitioned by how loud they are, so a brand kit can set a ceiling
# (`design_system.vfx_tier`): subtle retention polish, editorial composites, full spectacle.

VFX_SUBTLE_RECIPES: frozenset[str] = frozenset({"fake_camera_zoom_110", "speed_ramp_timelapse"})
VFX_EDITORIAL_RECIPES: frozenset[str] = frozenset(
    {"split_mask_clone", "clean_plate_appear", "occluded_text_sandwich"}
)
VFX_FULL_RECIPES: frozenset[str] = frozenset({"screen_blend_portal"})
VFX_RECIPES: frozenset[str] = VFX_SUBTLE_RECIPES | VFX_EDITORIAL_RECIPES | VFX_FULL_RECIPES

#: Recipes that put two pieces of footage in one frame. On a shoot both must sit on a tripod.
_LOCKOFF_RECIPES: frozenset[str] = VFX_EDITORIAL_RECIPES | VFX_FULL_RECIPES
#: Recipes that need an empty-frame take of the same set.
_PLATE_RECIPES: frozenset[str] = frozenset({"split_mask_clone", "clean_plate_appear"})

_HEX_RE = re.compile(r"^#?[0-9A-Fa-f]{6}\Z")
_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_AXES = ("vertical", "horizontal")
_WIPES = ("left_to_right", "right_to_left", "vertical")
_BLEND_MODES = ("screen", "chromakey")
_FILE_FIELDS: dict[str, tuple[str, ...]] = {
    "split_mask_clone": ("clone_plate_file",),
    "clean_plate_appear": ("clean_plate_file",),
    "occluded_text_sandwich": ("foreground_matte_file", "overlay_file"),
    "screen_blend_portal": ("vfx_asset_file",),
}
_TIMING_TOLERANCE_S = 0.05


def vfx_entries(shot: dict) -> list[object]:
    """Every ``production.vfx`` entry on a shot, as a list — one dict, or the list as given.

    Returns ``[]`` for a shot with no vfx. Shared by the linter, the coverage gate, the brand-tier
    check and the finish verb so they cannot disagree about whether a shot carries an effect.
    """
    production = shot.get("production")
    if not isinstance(production, dict):
        return []
    raw = production.get("vfx")
    if raw is None:
        return []
    return list(raw) if isinstance(raw, list) else [raw]


def vfx_recipes(shot: dict) -> list[str]:
    """The recipe names a shot declares, in order (entries that are not objects are skipped)."""
    return [
        str(e.get("recipe")) for e in vfx_entries(shot) if isinstance(e, dict) and e.get("recipe")
    ]


def is_composite(shot: dict) -> bool:
    """True when a recipe on this shot puts two pieces of footage in one frame."""
    return any(r in _LOCKOFF_RECIPES for r in vfx_recipes(shot))


def as_number(value: object) -> float | None:
    """``value`` as a finite float; ``None`` for a bool, a non-number, NaN, infinity or an int too
    big for a float (``float(10**400)`` raises). The one reader of a number out of a shot list."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


def _safe_rel_path(raw: object) -> bool:
    """A non-empty relative path with no ``..`` segment, no leading slash and no drive letter."""
    if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
        return False
    if raw.startswith(("/", "\\")) or _DRIVE_RE.match(raw):
        return False
    return ".." not in re.split(r"[\\/]", raw)


def _number(
    entry: dict,
    key: str,
    where: str,
    errors: list[str],
    *,
    lo: float | None = None,
    hi: float | None = None,
    lo_open: bool = False,
    required: bool = False,
) -> float | None:
    """The entry's number at ``key`` or ``None``; a bool is not a number, and bounds are inclusive
    unless ``lo_open``."""
    value = entry.get(key)
    if value is None:
        if required:
            errors.append(f"{where}.{key} is required for this recipe")
        return None
    number = as_number(value)
    if number is None:
        errors.append(f"{where}.{key} {str(value)[:40]!r} must be a finite number")
        return None
    below = lo is not None and (number <= lo if lo_open else number < lo)
    if below or (hi is not None and number > hi):
        low = f"{'>' if lo_open else '>='} {lo:g}" if lo is not None else ""
        high = f"<= {hi:g}" if hi is not None else ""
        errors.append(
            f"{where}.{key} {value!r} must be {' and '.join(b for b in (low, high) if b)}"
        )
        return None
    return number


def _choice(entry: dict, key: str, where: str, errors: list[str], options: tuple[str, ...]) -> None:
    value = entry.get(key)
    if value is not None and value not in options:
        errors.append(f"{where}.{key} {value!r} must be one of {list(options)}")


def _hex(entry: dict, key: str, where: str, errors: list[str]) -> None:
    value = entry.get(key)
    if value is not None and not (isinstance(value, str) and _HEX_RE.match(value)):
        errors.append(f"{where}.{key} {value!r} must be a six-digit hex colour like #00FF00")


def _keyframes(entry: dict, where: str, errors: list[str], duration: float | None) -> None:
    """The Middle-Out 5-Keyframe Rule: five strictly increasing times inside the shot."""
    frames = entry.get("keyframes_5")
    if frames is None:
        return
    ok = (
        isinstance(frames, list)
        and len(frames) == 5
        and all(as_number(t) is not None for t in frames)
    )
    if not ok:
        errors.append(
            f"{where}.keyframes_5 must be a list of exactly five numbers "
            "[start, in, mid, out, end], none of them true/false"
        )
        return
    increasing = all(a < b for a, b in zip(frames, frames[1:], strict=False))
    if frames[0] < 0 or not increasing:
        errors.append(
            f"{where}.keyframes_5 {frames!r} must start at 0 or later and strictly increase"
        )
    elif duration is not None and frames[-1] > duration:
        errors.append(f"{where}.keyframes_5 ends at {frames[-1]:g}s, past the {duration:g}s shot")


def _check_recipe(
    recipe: str, entry: dict, where: str, errors: list[str], duration: float | None
) -> None:
    for key in _FILE_FIELDS.get(recipe, ()):
        value = entry.get(key)
        if value is None:
            errors.append(f"{where}.{key} is required for this recipe")
        elif not _safe_rel_path(value):
            errors.append(
                f"{where}.{key} {value!r} must be a relative path inside the run folder "
                "(no '..', no leading slash, no drive letter)"
            )
    if recipe == "fake_camera_zoom_110":
        _number(entry, "start_scale", where, errors, lo=1.0, hi=1.25)
        _number(entry, "end_scale", where, errors, lo=1.05, hi=1.25)
        _number(entry, "anchor_x_frac", where, errors, lo=0.0, hi=1.0)
        _number(entry, "anchor_y_frac", where, errors, lo=0.0, hi=1.0)
    elif recipe == "speed_ramp_timelapse":
        _number(entry, "speed_factor", where, errors, lo=1.5, hi=16.0, required=True)
        _number(entry, "ramp_in_s", where, errors, lo=0.0)
        _number(entry, "ramp_out_s", where, errors, lo=0.0)
    elif recipe == "split_mask_clone":
        _choice(entry, "split_axis", where, errors, _AXES)
        _number(entry, "split_frac", where, errors, lo=0.2, hi=0.8)
        _number(entry, "feather_px", where, errors, lo=0, hi=64)
    elif recipe == "clean_plate_appear":
        trigger = _number(entry, "trigger_at_s", where, errors, lo=0, lo_open=True, required=True)
        if trigger is not None and duration is not None and trigger >= duration:
            errors.append(
                f"{where}.trigger_at_s {trigger:g}s must land before the {duration:g}s shot ends"
            )
        _number(entry, "feather_px", where, errors, lo=0, hi=64)
    elif recipe == "occluded_text_sandwich":
        _hex(entry, "foreground_key_color", where, errors)
        _choice(entry, "wipe_axis", where, errors, _WIPES)
    elif recipe == "screen_blend_portal":
        _choice(entry, "blend_mode", where, errors, _BLEND_MODES)
        at = _number(entry, "at_s", where, errors, lo=0, required=True)
        span = _number(entry, "duration_s", where, errors, lo=0, lo_open=True, required=True)
        if at is not None and span is not None and duration is not None:
            if at + span > duration + _TIMING_TOLERANCE_S:
                errors.append(
                    f"{where}.at_s + duration_s ({at + span:g}s) runs past the {duration:g}s shot"
                )
        if entry.get("blend_mode") == "chromakey":
            _hex(entry, "key_color", where, errors)
            _number(entry, "similarity", where, errors, lo=0.01, hi=0.50)
            _number(entry, "blend", where, errors, lo=0.0, hi=0.30)


def vfx_errors(entry: object, where: str, *, shot_duration_s: float | None = None) -> list[str]:
    """Every structural problem with one ``production.vfx`` entry; ``[]`` when it is well-formed.

    ``where`` prefixes each message (``shot[1].production.vfx``). Shared with ``shots_coverage``
    so the plan/render stages and the linter judge the same declaration the same way.
    """
    if not isinstance(entry, dict):
        return [f"{where} is not an object"]
    errors: list[str] = []
    recipe = entry.get("recipe")
    if not isinstance(recipe, str) or recipe not in VFX_RECIPES:
        errors.append(f"{where}.recipe {recipe!r} is not one of {sorted(VFX_RECIPES)}")
        return errors
    _check_recipe(recipe, entry, where, errors, shot_duration_s)
    _keyframes(entry, where, errors, shot_duration_s)
    return errors


def _plate_declared(shot: dict) -> bool:
    coverage = shot.get("coverage")
    if isinstance(coverage, dict):
        return coverage.get("plate") is True
    return isinstance(coverage, str) and "clean plate" in coverage.lower()


def describe_for_set(entry: dict, shot: dict) -> str:
    """One plain-English line for the on-set shot list: what to film so the effect can be made."""
    recipe = str(entry.get("recipe"))
    duration = as_number(shot.get("duration_s"))
    if recipe == "split_mask_clone":
        frac = as_number(entry.get("split_frac", 0.5))
        pct = f"{round(frac * 100, 1):g}%" if frac is not None else "50%"
        return (
            f"{recipe} — {entry.get('split_axis', 'vertical')} split at {pct}. Film both takes "
            f"from the same locked-off frame; the second take is the file "
            f"{entry.get('clone_plate_file', '(missing)')}."
        )
    if recipe == "clean_plate_appear":
        return (
            f"{recipe} — the subject appears at {entry.get('trigger_at_s', '?')}s. Film the empty "
            f"set first as {entry.get('clean_plate_file', '(missing)')}, then the subject take, "
            "from the same locked-off frame."
        )
    if recipe == "occluded_text_sandwich":
        return (
            f"{recipe} — text sits behind the subject. Film the subject take for the matte "
            f"{entry.get('foreground_matte_file', '(missing)')}; the text card is "
            f"{entry.get('overlay_file', '(missing)')}."
        )
    if recipe == "screen_blend_portal":
        return (
            f"{recipe} — {entry.get('vfx_asset_file', '(missing)')} blends in at "
            f"{entry.get('at_s', '?')}s for {entry.get('duration_s', '?')}s. Leave the "
            "frame clear where the effect lands."
        )
    if recipe == "speed_ramp_timelapse":
        factor = entry.get("speed_factor")
        number = as_number(factor)
        need = (
            f" Film at least {duration * number:g}s of raw footage."
            if duration is not None and number is not None
            else ""
        )
        return f"{recipe} — sped up {str(factor)[:12]}x in post.{need}"
    return f"{recipe} — a 100% to 110% punch-in in post. Frame loose so 10% can be cropped away."


def _lint_vfx(
    shot: dict, prefix: str, errors: list[str], warnings: list[str], *, live_action: bool = False
) -> None:
    """Check a shot's ``production.vfx`` recipe, and on a shoot its tripod and clean-plate needs."""
    entries = vfx_entries(shot)
    if not entries:
        return
    listed = isinstance(shot["production"]["vfx"], list)
    duration = as_number(shot.get("duration_s"))
    for n, entry in enumerate(entries):
        where = f"{prefix}.production.vfx" + (f"[{n}]" if listed else "")
        errors.extend(vfx_errors(entry, where, shot_duration_s=duration))
        recipe = entry.get("recipe") if isinstance(entry, dict) else None
        if not live_action or not isinstance(recipe, str) or recipe not in VFX_RECIPES:
            continue
        if recipe in _LOCKOFF_RECIPES and shot.get("lockoff") is not True:
            errors.append(
                f"{prefix} declares production.vfx recipe {recipe!r} without `lockoff: true`. "
                "Two takes only line up in one frame if the camera never moved; stabilising "
                "afterwards crops and warps the very geometry the effect depends on"
            )
        if recipe in _PLATE_RECIPES and not _plate_declared(shot):
            errors.append(
                f"{prefix} declares production.vfx recipe {recipe!r} without a clean plate. Set "
                '`coverage: {"takes": N, "plate": true}` and film the empty frame on the day'
            )
        if recipe == "fake_camera_zoom_110" and not shot.get("frame_margin"):
            warnings.append(
                f"{prefix} declares production.vfx recipe {recipe!r} without a `frame_margin`. "
                'The punch-in crops 10% of the frame; set `frame_margin: "10%"` so nothing '
                "important sits at the edge"
            )
