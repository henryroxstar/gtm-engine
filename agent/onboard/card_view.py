"""What ``GET /v1/profiles/{p}/structured`` shows (PRD-075 A1-R4, A1-R14).

Read-only: the draft with its products read from ``PROFILE.md`` and each card section's state,
derived from bytes on every call. The save that acts on this state is in ``card_save``.
"""

from __future__ import annotations

from pathlib import Path

from .card_save import (
    ProfileManifestUnreadableError,
    _confined_live,
    _read_manifest,
    _sha_of,
    read_structured_profile,
)


def describe_structured_profile(profile_dir: Path) -> dict:
    """What ``GET /structured`` shows: the draft with products read from ``PROFILE.md``, the
    manifest, and each card section's derived state (A1-R14).

    A section is ``changed_outside`` when any of its files' live bytes differ from the manifest,
    whoever changed them; the current text and hash of each such file are returned so the client
    can show it and later send the hash back in ``replace_files``. Nothing is stored for this:
    the state is read from bytes every time. An unreadable manifest answers every section
    ``cards`` with no files: the save, not this read, refuses on it.
    """
    from gtm_core import run_scope

    from .card_fields import SECTION_HELP
    from .render import CARD_SECTIONS, CHANGED_IN, KEY_SCOPED_FILES, SEED_ONCE_FILES, section_of

    draft = read_structured_profile(profile_dir)
    try:
        block = run_scope._products_block((profile_dir / "PROFILE.md").read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, run_scope.ScopeError):
        block = {}
    if isinstance(block.get("products"), list):
        stale = {p.get("slug"): p for p in draft.get("products", [])}
        draft = {
            **draft,
            "products": [
                {
                    **stale.get(e["slug"], {}),
                    "slug": e["slug"],
                    "name": e.get("name") or e["slug"],
                    "capabilities": list(e.get("capabilities") or []),
                    "flagship": bool(e.get("flagship", False)),
                }
                for e in block["products"]
            ],
        }
        if block.get("default_product"):
            draft["default_product"] = block["default_product"]

    try:
        manifest = _read_manifest(profile_dir)
    except ProfileManifestUnreadableError:
        manifest = {}

    changed: dict[str, list[dict]] = {}
    for rel, expected in sorted(manifest.items()):
        key = section_of(rel)
        if key is None or rel in KEY_SCOPED_FILES or rel in SEED_ONCE_FILES:
            continue
        live = _confined_live(profile_dir, rel)
        if live is None:  # a manifest key that leaves the company folder is never read
            continue
        live_sha = _sha_of(live)
        if live_sha == expected:
            continue
        try:
            text = live.read_text(encoding="utf-8") if live_sha else None
        except (OSError, UnicodeDecodeError):
            text = None
        changed.setdefault(key, []).append(
            {"path": rel, "sha256": live_sha, "content": text, "changed_in": CHANGED_IN.get(rel)}
        )
    sections = {
        key: {
            "label": label,
            "help": SECTION_HELP[key],
            "state": "changed_outside" if changed.get(key) else "cards",
            "changed_files": changed.get(key, []),
        }
        for key, label, _ in CARD_SECTIONS
        if key != "products"
    }
    return {"draft": draft, "manifest": manifest, "sections": sections}
