"""Font supply chain: kit-declared face resolution (never a bitmap fallback) and the
complex-script shaping guard. Split from captions.py (PRD-101 PI-R4.1 Batch 6.8).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

__all__ = [
    "_UNSHAPEABLE_RANGES",
    "FontMissing",
    "UnshapeableScript",
    "FaceSet",
    "load_faces",
    "load_face",
    "_unshapeable_char",
]


#: Unicode blocks that need complex shaping (bidi reordering / glyph joining) that raqm=False
#: cannot provide. Conservative and named, not exhaustive — extend deliberately, not by guessing.
_UNSHAPEABLE_RANGES: tuple[tuple[int, int, str], ...] = (
    (0x0590, 0x05FF, "Hebrew"),
    (0x0600, 0x06FF, "Arabic"),
    (0x0750, 0x077F, "Arabic Supplement"),
    (0x0900, 0x097F, "Devanagari"),
    (0x0980, 0x09FF, "Bengali"),
    (0x0A00, 0x0A7F, "Gurmukhi"),
    (0x0B80, 0x0BFF, "Tamil"),
    (0x0C00, 0x0C7F, "Telugu"),
    (0x0E00, 0x0E7F, "Thai"),
)


class FontMissing(RuntimeError):
    """The configured caption font path is absent, unreadable, or not configured at all."""


# CLI golden parity: tests/goldens/test_video_finish_cli_golden.py pins the traceback line
# "gtm_core.captions.FontMissing: ..." — the exception keeps reporting its pre-split owner.
FontMissing.__module__ = "gtm_core.captions"


class UnshapeableScript(RuntimeError):
    """Text contains a script raqm=False cannot correctly shape."""


@dataclass(frozen=True)
class FaceSet:
    """One font file per semantic weight role, all from ``[typography.font_files]``.

    ``caption`` is the only role a kit must vendor; every other field falls back to it. So a
    tenant with a single face renders byte-identically to before this existed, and a tenant that
    vendors a ladder gets weight contrast instead of size-and-opacity contrast alone — the
    constraint ``screen_ui``'s ``_LABEL_TRACKING`` was written to work around.
    """

    caption: Path
    body: Path
    label: Path
    heading: Path


def load_faces(kit: dict, *, repo_root: Path | None = None) -> FaceSet:
    """Resolve the weight ladder, falling back to ``caption`` for any role the kit omits.

    An OMITTED role falls back silently — that is the single-face tenant, and it is fine. A role
    that IS declared but names an unreadable file raises, exactly as ``load_face`` would: a typo'd
    path is a config error, and silently substituting another weight would hide it in output
    nobody re-reads.
    """
    base = load_face(kit, role="caption", repo_root=repo_root)
    declared = (
        ((kit.get("typography") or {}).get("font_files") or {}) if isinstance(kit, dict) else {}
    )

    def _role(name: str) -> Path:
        if not declared.get(name):
            return base
        return load_face(kit, role=name, repo_root=repo_root)

    return FaceSet(
        caption=base,
        body=_role("body"),
        label=_role("label"),
        heading=_role("heading"),
    )


def load_face(kit: dict, *, role: str = "caption", repo_root: Path | None = None) -> Path:
    """Resolve the caption font file from a merged brand kit. Raises FontMissing naming the
    configured (or absent) path — never falls back to a bitmap font."""
    typography = kit.get("typography") if isinstance(kit, dict) else None
    raw = (typography or {}).get("font_files", {}).get(role) if typography else None
    if not raw:
        raise FontMissing(
            f"BRAND.toml has no [typography.font_files].{role} entry — captions.py requires an "
            "explicit font-file path and never falls back to a bitmap font. Add the key, e.g. "
            f'[typography.font_files]\\n{role} = "profiles/<tenant>/knowledge/brand/fonts/Inter-Bold.ttf"'
        )
    root = repo_root if repo_root is not None else Path.cwd()
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = root / candidate
    if not candidate.is_file():
        raise FontMissing(
            f"[typography.font_files].{role} names {raw!r}, resolved to {candidate}, but no "
            "readable file exists there"
        )
    return candidate


def _unshapeable_char(text: str) -> tuple[str, str] | None:
    for ch in text:
        cp = ord(ch)
        for lo, hi, name in _UNSHAPEABLE_RANGES:
            if lo <= cp <= hi:
                return ch, name
    return None
