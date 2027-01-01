"""A profile's .rendered_manifest.json holds file digests and nothing else.

.gitleaks.toml path-allowlists these files (a SHA-256 keyed by ``knowledge/brand/tokens.css``
matches the generic-api-key rule). This test is the replacement guard: if anything other than a
path → SHA-256 hex digest ever lands in one, it fails here instead of slipping past gitleaks.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

PROFILES = Path(__file__).resolve().parents[2] / "profiles"
_SHA256 = re.compile(r"[0-9a-f]{64}")
_MANIFESTS = sorted(PROFILES.glob("*/.rendered_manifest.json"))


@pytest.mark.parametrize("manifest", _MANIFESTS, ids=lambda p: p.parent.name)
def test_rendered_manifest_holds_only_sha256_digests(manifest: Path) -> None:
    data = json.loads(manifest.read_text(encoding="utf-8"))
    assert isinstance(data, dict), f"{manifest} is not a JSON object"
    bad = {
        k: v
        for k, v in data.items()
        if not isinstance(k, str) or not isinstance(v, str) or not _SHA256.fullmatch(v)
    }
    assert not bad, f"{manifest} holds non-digest entries: {sorted(bad)}"
