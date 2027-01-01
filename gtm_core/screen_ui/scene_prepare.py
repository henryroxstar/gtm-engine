"""Building the page an HTML library scene renders, and refusing bad input before it is rendered."""

from __future__ import annotations

import html
import json
import os
import re
from pathlib import Path
from typing import Any

from ..brandkit_css import render_tokens_css
from .base import HtmlBackendError, SceneError
from .html_scenes import (
    _HTML_SCENE_PREPARE,
    _HTML_SCENES,
    html_scene_is_external,
    html_scene_template,
)
from .safe_areas import _DIMS_TO_RATIO, _RATIO_DIMS, SAFE_AREAS
from .scene_payload import ScenePayload, apply, check_prepared


def require_html_enabled(scene: str | None) -> None:
    """HTML-only scenes have no Pillow twin to fall back to, so the kill switch refuses them on
    every entry path (CLI, build driver, backend) rather than only in the build driver."""
    if html_scene_is_external(scene) and os.environ.get("GTM_SCREEN_UI_HTML_ENABLED", "1") == "0":
        raise HtmlBackendError(
            f"scene {scene!r} renders through the HTML backend, which is disabled via "
            "GTM_SCREEN_UI_HTML_ENABLED=0"
        )


def _normalize_kit_for_tokens(kit: dict | None) -> dict[str, Any]:
    """Ensure partial brand kit dicts (such as test fixtures) populate default fallback sections."""
    if not isinstance(kit, dict):
        kit = {}
    norm = dict(kit)
    palette = dict(norm.get("palette", {})) if isinstance(norm.get("palette"), dict) else {}
    typography = (
        dict(norm.get("typography", {})) if isinstance(norm.get("typography"), dict) else {}
    )
    motion = dict(norm.get("motion", {})) if isinstance(norm.get("motion"), dict) else {}
    layout = dict(norm.get("layout", {})) if isinstance(norm.get("layout"), dict) else {}

    # Bridge typography.headline -> typography.display if display not set
    if "headline" in typography and "display" not in typography:
        typography["display"] = typography["headline"]

    # Ensure palette status and families dicts exist
    if "status" not in palette or not isinstance(palette["status"], dict):
        palette["status"] = {}
    if "families" not in palette or not isinstance(palette["families"], dict):
        palette["families"] = {}

    norm["palette"] = palette
    norm["typography"] = typography
    norm["motion"] = motion
    norm["layout"] = layout
    return norm


def _get_scene_source(scene: str | None, composition: Path | None) -> Path:
    if scene and scene in _HTML_SCENES:
        template = html_scene_template(scene)
        if not template.is_file():
            raise HtmlBackendError(f"HTML scene template not found: {template}")
        return template
    if composition:
        comp_path = Path(composition).resolve()
        if not comp_path.is_file():
            raise HtmlBackendError(f"One-off composition file not found: {comp_path}")
        return comp_path
    raise HtmlBackendError(
        f"Either a known HTML scene ({sorted(_HTML_SCENES.keys())}) or composition path required"
    )


def _prepare_wrapper(  # noqa: C901
    html_src: str,
    *,
    kit: dict,
    width: int,
    height: int,
    fps: int,
    duration_s: float,
    extras: dict[str, Any] | None = None,
    ratio: str | None = None,
    payload: ScenePayload | None = None,
) -> str:
    if ratio is None:
        ratio = _DIMS_TO_RATIO.get((width, height), "9:16")
    area = SAFE_AREAS.get(ratio, SAFE_AREAS["9:16"])
    safe_top = round(height * area.top)
    safe_bottom = round(height * area.bottom)
    safe_left = round(width * area.left)
    safe_right = round(width * area.right)
    caption_band_top = round(height * (1.0 - area.bottom))

    norm_kit = _normalize_kit_for_tokens(kit)
    brand_css = render_tokens_css(norm_kit, width=width, height=height)
    total_frames = int(round(fps * duration_s))
    extra_tokens = (
        f"  --safe-top: {safe_top}px;\n"
        f"  --safe-bottom: {safe_bottom}px;\n"
        f"  --safe-left: {safe_left}px;\n"
        f"  --safe-right: {safe_right}px;\n"
        f"  --caption-band-top: {caption_band_top}px;\n"
        f"  --shot-width: {width}px;\n"
        f"  --shot-height: {height}px;\n"
        f"  --shot-fps: {fps};\n"
        f"  --shot-duration-s: {duration_s}s;\n"
        f"  --shot-total-frames: {total_frames};\n"
    )
    last_brace_idx = brand_css.rfind("}")
    if last_brace_idx != -1:
        brand_css = brand_css[:last_brace_idx] + extra_tokens + brand_css[last_brace_idx:]
    tokens_style = f'<style id="gtm-brand-tokens">\n{brand_css}\n</style>'

    csp_meta = (
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
        "style-src 'unsafe-inline' file:; img-src data: file: 'self'; font-src data: file:; "
        "script-src 'unsafe-inline' file:; connect-src 'none'; object-src 'none'; frame-src 'none';\">"
    )
    dim_meta = f'<meta name="viewport" content="width={width}, height={height}, initial-scale=1">'

    text = html_src

    # 1. Inline shared styles and scripts BEFORE tokens_style so tenant tokens win cascade
    shared_dir = Path(__file__).resolve().parent / "html" / "_shared"
    for fname in ("tokens.css", "animations.css"):
        fp = shared_dir / fname
        if fp.is_file():
            c = fp.read_text(encoding="utf-8")
            text = re.sub(
                rf'<link\s+rel=["\']stylesheet["\']\s+href=["\'][^"\']*_shared/{fname}["\']\s*/?>',
                lambda _m, c=c, fn=fname: f"<style>/* {fn} */\n{c}\n</style>",
                text,
            )
    mp = shared_dir / "motion.js"
    if mp.is_file():
        mc = mp.read_text(encoding="utf-8")
        text = re.sub(
            r'<script\s+src=["\'][^"\']*_shared/motion\.js["\']\s*></script>',
            lambda _m, mc=mc: f"<script>/* motion.js */\n{mc}\n</script>",
            text,
        )
    text = text.replace("../_shared/", "./_shared/").replace("/_shared/", "./_shared/")

    # 2. Inject CSP and viewport meta into head
    head_top = f"\n  {csp_meta}\n  {dim_meta}\n"
    if "<head>" in text:
        text = text.replace("<head>", f"<head>{head_top}", 1)
    else:
        text = head_top + text

    # 3. Inject tokens_style immediately before </head> to guarantee cascade dominance
    if "</head>" in text:
        text = text.replace("</head>", f"  {tokens_style}\n</head>", 1)
    else:
        text = text + f"\n{tokens_style}\n"

    # Stamp root element with dimensions and data-no-timeline
    def _stamp_root(match: re.Match[str]) -> str:
        tag = match.group(0)
        if 'data-no-timeline="true"' not in tag and "data-no-timeline" not in tag:
            tag = tag[:-1] + ' data-no-timeline="true">'
        if "data-width=" in tag:
            tag = re.sub(r'data-width="[^"]*"', f'data-width="{width}"', tag)
        else:
            tag = tag[:-1] + f' data-width="{width}">'
        if "data-height=" in tag:
            tag = re.sub(r'data-height="[^"]*"', f'data-height="{height}"', tag)
        else:
            tag = tag[:-1] + f' data-height="{height}">'
        if "data-duration=" in tag:
            tag = re.sub(r'data-duration="[^"]*"', f'data-duration="{duration_s}"', tag)
        else:
            tag = tag[:-1] + f' data-duration="{duration_s}">'
        if "data-ratio=" in tag:
            tag = re.sub(r'data-ratio="[^"]*"', f'data-ratio="{ratio}"', tag)
        else:
            tag = tag[:-1] + f' data-ratio="{ratio}">'
        return tag

    text = re.sub(r'<div[^>]*id=["\']root["\'][^>]*>', _stamp_root, text, count=1)

    # Inject string-copy extras into matching element IDs using lambda to prevent backslash issues
    if extras:
        for key in ("headline", "subline", "eyebrow", "badge", "kicker"):
            val = extras.get(key)
            if isinstance(val, str) and val.strip():
                safe_val = html.escape(val.strip())
                pattern = (
                    rf'(<(?P<tag>[a-zA-Z0-9]+)[^>]*id=["\']{key}["\'][^>]*>)(.*?)(</(?P=tag)>)'
                )
                text = re.sub(
                    pattern,
                    lambda m, repl=safe_val: f"{m.group(1)}{repl}{m.group(4)}",
                    text,
                    flags=re.DOTALL,
                )
        clean_extras = {k: v for k, v in extras.items() if isinstance(v, (str, int, float, bool))}
        props_json = json.dumps(clean_extras).replace("</", "<\\/")
        props_script = (
            f'<script id="gtm-scene-props" type="application/json">{props_json}</script>\n'
        )
        if "</head>" in text:
            text = text.replace("</head>", f"{props_script}</head>", 1)
        elif "<body>" in text:
            text = text.replace("<body>", f"<body>\n{props_script}", 1)

    # Structured input goes in LAST so none of the substitutions above can reach it.
    return apply(text, payload) if payload is not None else text


def prepare_page(
    scene: str | None,
    raw_html: str,
    *,
    kit: dict,
    ratio: str,
    fps: int,
    duration_s: float,
    extras: dict[str, Any] | None,
    content_root: Path,
) -> str:
    """The page the renderer loads: tokens, safe areas, string copy and, for a scene with a
    ``prepare`` hook, its structured payload, which then gets the lint the raw template cannot."""
    width, height = _RATIO_DIMS[ratio]
    prepare = _HTML_SCENE_PREPARE.get(scene or "")
    payload = (
        prepare(extras or {}, kit, content_root=content_root, ratio=ratio) if prepare else None
    )
    page = _prepare_wrapper(
        raw_html,
        kit=kit,
        width=width,
        height=height,
        fps=fps,
        duration_s=duration_s,
        extras=extras,
        ratio=ratio,
        payload=payload,
    )
    if payload is not None:
        check_prepared(page, kit=kit, ratio=ratio, fps=fps, duration_s=duration_s)
    return page


def preflight_shots(
    shots: list[Any], *, kit: dict, ratio: str, fps: int, content_root: Path
) -> None:
    """Prepare, never render, every HTML shot whose scene has a prepare hook, so a malformed
    diagram, an unknown build id or a denied font is refused before the first shot spends.

    Raises ``SceneError`` naming the shot.
    """
    for shot in shots:
        if getattr(shot, "backend", None) != "html" or shot.scene not in _HTML_SCENE_PREPARE:
            continue
        raw = _get_scene_source(shot.scene, None).read_text(encoding="utf-8")
        try:
            prepare_page(
                shot.scene,
                raw,
                kit=kit,
                ratio=ratio,
                fps=fps,
                duration_s=shot.duration_s,
                extras=shot.extras,
                content_root=content_root,
            )
        except SceneError as exc:
            raise SceneError(f"shot {shot.id}: {exc}") from exc
