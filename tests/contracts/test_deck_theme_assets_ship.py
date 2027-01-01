"""Every image, font and icon the deck theme names must be a file the theme ships.

A CSS ``url('/logos/...')`` that points at nothing raises no error: Slidev builds, the export
succeeds, and the slide goes out with an empty space where the logo should be. That happened to
one brand's wordmark and symbol when both were re-pointed at a file that was never added to
``deck-theme/public``. The path is a plain string, so nothing but a comparison can catch it.

``public/`` is served from the root, so ``/logos/x.png`` is ``deck-theme/public/logos/x.png``.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

THEME = Path(__file__).resolve().parents[2] / "docker/deck-renderer/deck-theme"
PUBLIC = THEME / "public"

_SOURCE_SUFFIXES = {".css", ".vue", ".ts", ".html"}
_BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/|<!--.*?-->", re.DOTALL)
#: A ``//`` comment starts a line or follows a space, so ``https://`` is left alone.
_LINE_COMMENT_RE = re.compile(r"(?:^|(?<=\s))//.*$", re.MULTILINE)
_ASSET_RE = re.compile(r"""["'`(](/(?:logos|fonts|phosphor)/[^"'`)\s?#]+)""")


def _references() -> list[tuple[str, str]]:
    """``(theme file, asset path)`` for every shipped-asset path outside a comment."""
    found = []
    for path in sorted(THEME.rglob("*")):
        if path.suffix not in _SOURCE_SUFFIXES or PUBLIC in path.parents:
            continue
        text = _LINE_COMMENT_RE.sub("", _BLOCK_COMMENT_RE.sub("", path.read_text("utf-8")))
        found += [(str(path.relative_to(THEME)), asset) for asset in _ASSET_RE.findall(text)]
    return found


def test_every_asset_the_theme_names_is_shipped():
    if not THEME.is_dir():
        pytest.skip("deck theme is not in this tree")
    references = _references()
    assert references, "found no asset paths in the deck theme: the scan is broken, not clean"
    missing = [f"{src}: {asset}" for src, asset in references if not (PUBLIC / asset[1:]).is_file()]
    assert not missing, "deck theme names files it does not ship:\n" + "\n".join(missing)
