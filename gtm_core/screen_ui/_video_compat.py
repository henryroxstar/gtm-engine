"""Optional video_finish / video_lint imports for ``gtm_core.screen_ui.build``.

Keeps ``gtm_core.screen_ui.build`` cold-importable in the carved OSS cut (where ``video_*``
mechanics are withheld) while preserving module-level bindings for monkeypatching and raising
``ModuleNotFoundError`` fail-closed if a build step requiring ``video_finish`` is invoked.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import NoReturn, Protocol


class _FinishResult(Protocol):
    @property
    def out_path(self) -> Path: ...

    @property
    def sidecar_path(self) -> Path: ...


class _CaptionScreen(Protocol):
    @property
    def text(self) -> str: ...


class _ProbedClip(Protocol):
    @property
    def duration_s(self) -> float: ...


class _VideoLintCli(Protocol):
    def main(self, argv: list[str] | None = None) -> int: ...


def _vf_missing(*_a: object, **_k: object) -> NoReturn:
    raise ModuleNotFoundError(
        "gtm_core.video_finish is not installed", name="gtm_core.video_finish"
    )


class ShotSegment:
    def __init__(self, *_a: object, **_k: object) -> None:
        raise ModuleNotFoundError(
            "gtm_core.video_finish is not installed", name="gtm_core.video_finish"
        )


_confined_dir: Callable[..., Path] = _vf_missing
execute: Callable[..., _FinishResult] = _vf_missing
frames_to_video: Callable[..., object] = _vf_missing
mux: Callable[..., object] = _vf_missing
_plan_finish: Callable[..., object] = _vf_missing
stitch: Callable[..., object] = _vf_missing
_screens_for_caption_stage: Callable[..., Sequence[_CaptionScreen]] = _vf_missing
sidecar_path: Callable[..., Path] = _vf_missing
transitions_from_shots: Callable[..., list[tuple[str, float]]] = _vf_missing
FfmpegUnavailable: type[Exception] = Exception
PlanError: type[Exception] = Exception
PolishError: type[Exception] = Exception
SIDECAR_KINDS: dict[str, str] = {}
TRANSITIONS_KIND: str = ""
video_lint_cli: _VideoLintCli | None = None
_probe_clip: Callable[..., _ProbedClip] | None = None
ProbeFailed: type[Exception] = Exception
ProbeUnavailable: type[Exception] = Exception

try:
    from ..video_finish.confine import _confined_dir as _confined_dir
    from ..video_finish.errors import (
        FfmpegUnavailable as FfmpegUnavailable,
    )
    from ..video_finish.errors import (
        PlanError as PlanError,
    )
    from ..video_finish.errors import (
        PolishError as PolishError,
    )
    from ..video_finish.execute import execute as execute
    from ..video_finish.mux import frames_to_video as frames_to_video
    from ..video_finish.mux import mux as mux
    from ..video_finish.plan import SIDECAR_KINDS as SIDECAR_KINDS
    from ..video_finish.plan import TRANSITIONS_KIND as TRANSITIONS_KIND
    from ..video_finish.plan import _screens_for_caption_stage as _screens_for_caption_stage
    from ..video_finish.plan import plan as _plan_finish
    from ..video_finish.plan import sidecar_path as sidecar_path
    from ..video_finish.shots import ShotSegment as ShotSegment  # type: ignore[assignment,misc]
    from ..video_finish.shots import transitions_from_shots as transitions_from_shots
    from ..video_finish.stitch import stitch as stitch
except ModuleNotFoundError as exc:
    if exc.name and not exc.name.startswith("gtm_core.video_finish"):
        raise

try:
    from ..video_lint import cli as video_lint_cli
    from ..video_lint.probe import ProbeFailed as ProbeFailed
    from ..video_lint.probe import ProbeUnavailable as ProbeUnavailable
    from ..video_lint.probe import probe as _probe_clip
except ModuleNotFoundError as exc:
    if exc.name and not exc.name.startswith("gtm_core.video_lint"):
        raise

__all__ = [
    "FfmpegUnavailable",
    "PlanError",
    "PolishError",
    "ProbeFailed",
    "ProbeUnavailable",
    "SIDECAR_KINDS",
    "ShotSegment",
    "TRANSITIONS_KIND",
    "_confined_dir",
    "_plan_finish",
    "_probe_clip",
    "_screens_for_caption_stage",
    "execute",
    "frames_to_video",
    "mux",
    "sidecar_path",
    "stitch",
    "transitions_from_shots",
    "video_lint_cli",
]
