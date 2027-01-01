"""The manifest readers as they were BEFORE PRD-075 A1, pinned for the T31 rollback test.

A rollback to pre-A1 code must still read a manifest an A1 card save wrote. ``_read_manifest``
(``agent/onboard/card_save.py``) is A1 code and did not exist then. The pre-A1 readers were:

* ``ProfileModifiedOutOfBandError`` and ``_check_manifest_out_of_band``: copied verbatim from
  ``agent/onboard/staging.py`` at commit ``0263c41a`` (lines 28-33 and 316-344).
* The inline manifest read in ``get_structured_profile``: copied verbatim from
  ``backend/routers/profiles.py`` at commit ``0263c41a`` (lines 267-273). It was inline in an async
  route, so it is wrapped in ``read_route_manifest`` here; the body lines are unchanged.
* ``StructuredProfileResponse.rendered_files``'s type, from ``backend/schemas_onboard_profile.py`` at
  ``0263c41a`` (line 30): ``dict[str, str]``, which the route's response validated the manifest as.

Nothing was stubbed: the pinned code needs only ``json``, ``hashlib`` and ``pathlib``. Do not edit the
pinned bodies; they are the old code's behaviour, not ours.
"""

from __future__ import annotations

import json
from pathlib import Path


# --- agent/onboard/staging.py @ 0263c41a, lines 28-33 (verbatim) ---
class ProfileModifiedOutOfBandError(ValueError):
    """promote() or update_structured_profile() refused: profile files modified out-of-band."""

    def __init__(self, message: str, file: str | None = None) -> None:
        super().__init__(message)
        self.file = file


# --- agent/onboard/staging.py @ 0263c41a, lines 316-344 (verbatim) ---
def _check_manifest_out_of_band(
    profile_dir: Path,
    manifest_path: Path,
    rendered_files: dict[str, str],
    force_overwrite: bool,
) -> None:
    import hashlib

    if not manifest_path.exists() or force_overwrite:
        return
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception:
        manifest = {}
    for rel_path, expected_sha in manifest.items():
        if rel_path == "packs.toml" or rel_path not in rendered_files:
            continue
        target_file = profile_dir / rel_path
        if not target_file.exists():
            raise ProfileModifiedOutOfBandError(
                f"File {rel_path} was modified or removed out of band",
                file=rel_path,
            )
        current_sha = hashlib.sha256(target_file.read_bytes()).hexdigest()
        if current_sha != expected_sha:
            raise ProfileModifiedOutOfBandError(
                f"File {rel_path} was modified out of band",
                file=rel_path,
            )


def read_route_manifest(profile_dir: Path) -> dict[str, str]:
    # --- backend/routers/profiles.py @ 0263c41a, lines 267-273 (verbatim body) ---
    manifest: dict[str, str] = {}
    manifest_path = profile_dir / ".rendered_manifest.json"
    if manifest_path.exists():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            manifest = {}
    # --- end of the pinned body ---
    return manifest
