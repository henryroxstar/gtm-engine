"""HTML motion scenes registry and template digest helpers."""

from __future__ import annotations

import hashlib
import re
import sys
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

#: HTML motion scenes -> template folder. A built-in scene maps to a folder NAME under
#: ``gtm_core/screen_ui/html/``; a scene added through :func:`register_html_scene` maps to the
#: absolute ``Path`` of its own template folder, wherever that lives.
_HTML_SCENES: dict[str, str | Path] = {
    "kinetic-type": "kinetic_type",
    "hero-reveal": "hero_reveal",
    "phone-walkthrough": "phone_walkthrough",
}

#: Extras accepted by HTML scenes (including string copy fields).
_HTML_SCENE_EXTRAS: dict[str, frozenset[str]] = {
    "kinetic-type": frozenset({"headline", "subline", "eyebrow", "badge", "kicker"}),
    "hero-reveal": frozenset({"image", "actions", "headline", "subline"}),
    "phone-walkthrough": frozenset({"image", "stills", "actions", "headline", "subline"}),
}

#: Extras a registered scene cannot render without, and the hook that turns its resolved extras
#: into a ``scene_payload.ScenePayload``. Both stay empty for the built-in scenes.
_HTML_SCENE_REQUIRED: dict[str, frozenset[str]] = {}
_HTML_SCENE_PREPARE: dict[str, Callable[..., Any]] = {}

_HTML_DIR = Path(__file__).resolve().parent / "html"
_SHARED_FILES = ("tokens.css", "animations.css", "motion.js")
_SCENE_NAME_RE = re.compile(r"[a-z][a-z0-9-]*")


def register_html_scene(
    name: str,
    template_dir: Path | str,
    extras: Iterable[str],
    *,
    required: Iterable[str] = (),
    prepare: Callable[..., Any] | None = None,
) -> None:
    """Add an HTML scene whose template folder lives outside ``gtm_core/screen_ui/html/``.

    ``template_dir`` is an absolute folder holding ``index.html``. ``extras`` is the closed set of
    shot keys the scene accepts, ``required`` the subset a shot must carry, and ``prepare`` an
    optional ``(extras, kit, *, content_root, ratio) -> ScenePayload`` hook for scenes whose input is
    structured (see :mod:`gtm_core.screen_ui.scene_payload`). Registering the identical scene
    twice is a no-op, so import order never matters; a different one under a taken name, or a
    name a Pillow scene owns, is refused.
    """
    if not isinstance(name, str) or not _SCENE_NAME_RE.fullmatch(name):
        raise ValueError(f"scene name {name!r} must match [a-z][a-z0-9-]*")
    folder = Path(template_dir)
    if not folder.is_absolute():
        raise ValueError(f"template_dir for {name!r} must be an absolute path, got {folder}")
    if not (folder / "index.html").is_file():
        raise ValueError(f"template_dir for {name!r} has no index.html: {folder}")
    entry = (folder, frozenset(extras), frozenset(required), prepare)
    unknown = entry[2] - entry[1]
    if unknown:
        raise ValueError(f"required extras {sorted(unknown)} of {name!r} are not in its extras")
    if (
        name in _HTML_SCENES
        and (
            _HTML_SCENES[name],
            _HTML_SCENE_EXTRAS[name],
            _HTML_SCENE_REQUIRED.get(name, frozenset()),
            _HTML_SCENE_PREPARE.get(name),
        )
        != entry
    ):
        raise ValueError(f"scene {name!r} is already registered")
    _HTML_SCENES[name] = folder
    _HTML_SCENE_EXTRAS[name] = entry[1]
    _HTML_SCENE_REQUIRED[name] = entry[2]
    if prepare is not None:
        _HTML_SCENE_PREPARE[name] = prepare


def _get_html_dir() -> Path:
    reg = sys.modules.get("gtm_core.screen_ui.registry")
    if reg is not None and hasattr(reg, "_HTML_DIR"):
        return reg._HTML_DIR
    return _HTML_DIR


def html_scene_is_external(scene: str | None) -> bool:
    """True for a scene added by :func:`register_html_scene` (its template is not built in)."""
    return bool(scene) and isinstance(_HTML_SCENES.get(scene), Path)


def html_scene_template(scene: str) -> Path:
    """The ``index.html`` a registered HTML scene renders from (it may not exist: the caller says)."""
    target = _HTML_SCENES[scene]
    folder = target if isinstance(target, Path) else _get_html_dir() / target
    return folder / "index.html"


def html_scene_digest(scene: str | None) -> str | None:
    """sha256 over a library scene's template and the shared motion/token files it inlines.

    Part of the render fingerprint: without it, editing a template leaves the cached frames of
    every shot built from it looking current. ``None`` for a custom composition (its own folder
    hash covers it) or an unknown name.
    """
    if not scene or scene not in _HTML_SCENES:
        return None
    hasher = hashlib.sha256()
    html_dir = _get_html_dir()
    parts = [html_scene_template(scene), *(html_dir / "_shared" / f for f in _SHARED_FILES)]
    for path in parts:
        hasher.update(path.name.encode("utf-8") + b"\0")
        hasher.update(path.read_bytes() if path.is_file() else b"missing")
        hasher.update(b"\0")
    return hasher.hexdigest()
