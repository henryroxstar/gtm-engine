"""Page refresh operations for email campaign dashboard."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from ..page_inputs_guard import RefusedWrite
from ..page_inputs_io import printable
from ..prospects_consolidate import _prospects_dir
from . import pages, render
from .config import PAGE_NAME


@dataclass
class Refreshed:
    """What :func:`refresh_pages` did. ``failures`` fail the routine (it exits non-zero);
    ``retired`` are listed only — a retired page is not re-rendered and is not a failure."""

    written: list[Path]
    failures: list[tuple[str, str]] = field(default_factory=list)
    retired: list[tuple[str, str]] = field(default_factory=list)


def _why(exc: BaseException) -> str:
    """A failure as one printable line. A refusal carries finished text; anything else is named by
    its type, because "No such file" alone does not say whose."""
    if isinstance(exc, RefusedWrite):
        return str(exc)
    return f"{type(exc).__name__}: {printable(exc)}"


def refresh_pages(
    profile: str, content_root: Path | None = None, *, stubs: bool = True
) -> Refreshed:
    """Re-render **every page that already exists**, each under its own recorded scope."""
    render._validate_profile(profile, content_root=content_root)
    base = _prospects_dir(profile, content_root).parent
    found = pages.walk(base, pages.read_manifests(profile, content_root))
    out = Refreshed([])
    try:
        out.written.append(render.render_dashboard(profile, content_root, stubs=stubs))
    except (OSError, RefusedWrite, SystemExit) as exc:
        out.failures.append((PAGE_NAME, _why(exc)))
    for f in found:
        if f.page == PAGE_NAME:
            continue
        if f.kind == pages.RETIRED:
            out.retired.append((f.shown, f.why))
        elif f.kind != pages.LIVE:
            out.failures.append((f.shown, pages.cannot_refresh(f, profile)))
        else:
            try:
                out.written.append(
                    render.render_dashboard(
                        profile,
                        content_root,
                        stubs=False,
                        campaign=",".join(f.slugs) if f.scope == "campaign" else None,
                        scope=f.scope,
                    )
                )
            except (Exception, SystemExit) as exc:  # noqa: BLE001
                out.failures.append((f.shown, _why(exc)))
    return out


def refresh_all_reporting(
    profile: str, content_root: Path | None = None, *, stubs: bool = True
) -> tuple[list[Path], list[tuple[str, str]]]:
    """:func:`refresh_pages` as ``(written, [(page, why), ...])`` — the two-part shape callers
    and tests have always unpacked. The retired pages are on :func:`refresh_pages`."""
    done = refresh_pages(profile, content_root, stubs=stubs)
    return done.written, done.failures


def refresh_all(
    profile: str, content_root: Path | None = None, *, stubs: bool = True
) -> list[Path]:
    """The paths :func:`refresh_pages` wrote. Failures are DROPPED from this return shape."""
    return refresh_all_reporting(profile, content_root, stubs=stubs)[0]
