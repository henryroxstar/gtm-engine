"""The card save: ``PATCH /v1/profiles/{p}/structured`` on a promoted company (PRD-075 A1-R2/R3/R14).

Split out of ``staging`` (which stages and promotes a NEW company) so each stays under the §R10
file-length cap. ``staging`` re-exports the public names, so ``agent.onboard.staging`` is still the
import path other code uses. This module imports nothing from ``staging``.
"""

from __future__ import annotations

from collections.abc import Set as AbstractSet
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # annotations only — no runtime import
    from ..config import Config

import hashlib
import json
import re
import stat
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

# The ProfileDraft a staged tree was rendered from — see staging.stage(draft=...).
_DRAFT_FILE = ".draft.json"
# The {path: sha256} of the files promote and every card save rendered (anti-clobber source of truth).
_MANIFEST_FILE = ".rendered_manifest.json"


def read_structured_profile(profile_dir: Path) -> dict:
    """Read .draft.json from a live profile directory.

    Raises:
        FileNotFoundError: If the profile directory or .draft.json does not exist.
    """
    draft_file = profile_dir / _DRAFT_FILE
    if not draft_file.exists():
        raise FileNotFoundError(f"No {_DRAFT_FILE} found in {profile_dir}")
    return json.loads(draft_file.read_text(encoding="utf-8"))


def _deep_merge_dict(base: dict, patch: dict) -> dict:
    """Recursively merge patch into base."""
    merged = dict(base)
    for k, v in patch.items():
        if k in merged and isinstance(merged[k], dict) and isinstance(v, dict):
            merged[k] = _deep_merge_dict(merged[k], v)
        else:
            merged[k] = v
    return merged


class ProfileManifestUnreadableError(ValueError):
    """update_structured_profile() refused: the manifest of rendered files is missing or unreadable.

    Without it a save cannot tell its own files from ones someone else changed, so it writes nothing.
    """


class ProfileUpdateUnverifiedError(ValueError):
    """update_structured_profile() refused: a key-scoped edit could not be proven to change only
    the keys the cards own. Nothing was written."""


class ProfileFileChangedSinceViewError(ValueError):
    """update_structured_profile() refused: a ``replace_files`` hash no longer matches the live file."""

    def __init__(self, message: str, files: list[str]) -> None:
        super().__init__(message)
        self.files = files


class ProductsNotEditableHereError(ValueError):
    """update_structured_profile() refused: products are edited through the products API."""


class CardKeyNotEditableError(ValueError):
    """update_structured_profile() refused: the patch names a key the cards do not own."""


class ReplaceFilesInvalidError(ValueError):
    """update_structured_profile() refused: ``replace_files`` names a file this save would not write."""


@dataclass
class CardSaveResult:
    """What a card save did: the draft it kept, the files it wrote, and the sections it left alone."""

    draft: dict
    written: list[str] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)


#: The draft's top-level keys a card save may change. ``products`` is not one (A1-R4).
_EDITABLE_TOP_LEVEL = frozenset(
    {
        "source",
        "confidence",
        "company",
        "voice",
        "icp",
        "competitors",
        "pillars",
        "brand",
        "buyer_journey",
        "settings",
        "offer_ladder",
        "gaps",
    }
)

#: ``settings`` keys a card owns. The budget keys are not editable here (PRD-075 R5), and the
#: connector plans belong to the settings route.
_EDITABLE_SETTINGS = frozenset({"title", "email_signature", "segment_mix", "language"})

_SHA256 = re.compile(r"[0-9a-f]{64}")


def _read_manifest(profile_dir: Path) -> dict[str, str]:
    """The ``{path: sha256}`` manifest promote and every save write. Missing or malformed: refuse."""
    try:
        manifest = json.loads((profile_dir / _MANIFEST_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ProfileManifestUnreadableError(
            f"{_MANIFEST_FILE} is missing or unreadable in {profile_dir.name}"
        ) from exc
    if not isinstance(manifest, dict) or not all(
        isinstance(k, str) and isinstance(v, str) and _SHA256.fullmatch(v)
        for k, v in manifest.items()
    ):
        raise ProfileManifestUnreadableError(f"{_MANIFEST_FILE} is malformed in {profile_dir.name}")
    return manifest


def _content_root_for(profile_dir: Path, cfg: Config, content_root: Path | None) -> Path:
    """The workspace-scoped content root that holds this company's lock and audit ledger."""
    if content_root is not None:
        return content_root
    if "workspaces" in profile_dir.parts:
        ws_idx = profile_dir.parts.index("workspaces")
        if ws_idx + 1 < len(profile_dir.parts):
            return Path(*profile_dir.parts[: ws_idx + 2]) / "content"
    root = getattr(cfg, "content_root", None)
    if root is None:
        raise RuntimeError("no content root to take the company lock under")
    return Path(root)


def _record_update_history(
    profile_dir: Path, patch: dict, skipped: list[dict], cfg: Config, content_root: Path
) -> None:
    try:
        from types import SimpleNamespace

        from agent.ledgers import Ledgers

        ledger_cfg = SimpleNamespace(
            repo_root=getattr(cfg, "repo_root", None),
            content_root=content_root,
            profiles_root=getattr(cfg, "profiles_root", None),
        )
        Ledgers(ledger_cfg, "_system").append_history(
            {
                "event": "profile.structured_update",
                "slug": profile_dir.name,
                "patch_keys": sorted(patch.keys()),
                "skipped_sections": sorted(s["section"] for s in skipped),
            }
        )
    except Exception as exc:  # noqa: BLE001 — audit history recording is best-effort
        from gtm_core.observability import audit_write_failed

        audit_write_failed(exc, "onboard.card_save._record_update_history")


def _refuse_uneditable(patch: dict) -> None:
    if "products" in patch:
        raise ProductsNotEditableHereError("products are edited through the products API")
    unknown = sorted(set(patch) - _EDITABLE_TOP_LEVEL)
    if unknown:
        raise CardKeyNotEditableError(f"the cards do not own: {', '.join(unknown)}")


def _refuse_slug_change(before: dict, after: dict) -> None:
    """D5: the slug keys every folder and row and never changes. A client that sends the whole company
    object back with the same slug is fine; a different one is refused (rename is its own route)."""
    if (before.get("company") or {}).get("slug") != (after.get("company") or {}).get("slug"):
        raise CardKeyNotEditableError("the cards do not own company.slug; rename is its own route")


def _refuse_uneditable_settings(before: dict, after: dict) -> None:
    old, new = before.get("settings") or {}, after.get("settings") or {}
    moved = sorted(
        k for k in set(old) | set(new) if k not in _EDITABLE_SETTINGS and old.get(k) != new.get(k)
    )
    if moved:
        raise CardKeyNotEditableError(f"the cards do not own settings: {', '.join(moved)}")


#: Every character a line reader may split on (``str.splitlines`` and a YAML/TOML reader between
#: them): C0 and C1 controls, DEL, and the Unicode line and paragraph separators.
_LINE_BREAK = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029]")


def _single_line_values(draft: dict) -> None:
    """The draft values a ``PROFILE.md`` line is built from must each fit on one line."""
    company, settings, brand = (
        draft.get("company") or {},
        draft.get("settings") or {},
        draft.get("brand") or {},
    )
    values = [
        *(company.get(k) for k in ("name", "brand_name", "social_handle")),
        *(company.get("markets") or []),
        *(settings.get(k) for k in _EDITABLE_SETTINGS),
        *(draft.get("pillars") or []),
        *(brand.get("palette") or []),
        brand.get("disclosure_line"),
    ]
    if any(isinstance(v, str) and _LINE_BREAK.search(v) for v in values):
        raise ProfileUpdateUnverifiedError("a company value spans more than one line")


def _check_replace_files(
    replace_files: dict[str, str] | None, replaceable: set[str]
) -> dict[str, str]:
    """``replace_files`` keys must be plain relative paths of card files this save renders."""
    out: dict[str, str] = {}
    for key, sha in (replace_files or {}).items():
        parts = key.split("/")
        if (
            not isinstance(key, str)
            or key.startswith("/")
            or ".." in parts
            or "" in parts
            or "\\" in key
            or key not in replaceable
            or not isinstance(sha, str)
            or not _SHA256.fullmatch(sha)
        ):
            raise ReplaceFilesInvalidError("that file is not part of this save")
        out[key] = sha
    return out


def _confined_live(profile_dir: Path, rel: str) -> Path | None:
    """``profile_dir / rel`` resolved, or None when it (or a symlink in it) leaves the company folder."""
    resolved = (profile_dir / rel).resolve()
    try:
        resolved.relative_to(profile_dir.resolve())
    except ValueError:
        return None
    return resolved


def _sha_of(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _write_text(path: Path, text: str) -> None:
    """Atomic write that keeps the file's permission bits (a reader may run as another user)."""
    from gtm_core import fsio

    try:
        mode = stat.S_IMODE(path.stat().st_mode)
    except OSError:
        mode = 0o644
    fsio.atomic_write_text(path, text, mode=mode)


def update_structured_profile(
    profile_dir: Path,
    patch: dict,
    cfg: Config,
    *,
    replace_files: dict[str, str] | None = None,
    content_root: Path | None = None,
    today: date | None = None,
) -> CardSaveResult:
    """Apply a card edit to a live company, changing only what the edit changes (PRD-075 A1-R2).

    Renders the draft before and after the patch with the same ``today`` and without template
    starters, and writes only the files whose rendered bytes differ AND whose live bytes still match
    the manifest. A file someone else changed (the client app's own editors, an operator, a knowledge
    refresh) is skipped and reported by section, never overwritten and never a conflict;
    ``replace_files`` ({path: sha256 the user saw}) is the one way to replace it. ``PROFILE.md`` and
    ``knowledge/BRAND.toml`` are edited key by key (``gtm_core.profile_keys``), and the stubs a
    founder fills in by hand are never rewritten. The whole read-check-write runs under the company
    lock (``LockBusy`` when a run holds it), every write is atomic, and the manifest is written last.

    Raises:
        LockBusy: A run holds the company lock.
        ProfileManifestUnreadableError: The manifest is missing or malformed.
        ProfileUpdateUnverifiedError: A key-scoped edit could not be verified.
        ProfileFileChangedSinceViewError: A ``replace_files`` hash is stale.
        ProductsNotEditableHereError / CardKeyNotEditableError / ReplaceFilesInvalidError: bad patch.
        OnboardingExtractError: The updated draft fails the draft schema.
    """
    from gtm_core.locks import profile_lock

    from .extract import _validate_draft
    from .render import KEY_SCOPED_FILES, SECTION_LABELS, SEED_ONCE_FILES, render, section_of

    _refuse_uneditable(patch)
    root = _content_root_for(profile_dir, cfg, content_root)
    is_ws = "workspaces" in profile_dir.parts or getattr(cfg, "is_workspace", False)
    stamp = today or date.today()

    with profile_lock(root, profile_dir.name, blocking=False):
        draft = read_structured_profile(profile_dir)
        manifest = _read_manifest(profile_dir)

        updated = _deep_merge_dict(draft, patch)
        _refuse_slug_change(draft, updated)
        _refuse_uneditable_settings(draft, updated)
        _validate_draft(updated)
        _single_line_values(updated)

        old_r = render(draft, today=stamp, workspace_mode=is_ws)
        new_r = render(updated, today=stamp, workspace_mode=is_ws)
        changed = {p for p in new_r if old_r.get(p) != new_r[p]}
        footprint = {p for p in changed if p not in KEY_SCOPED_FILES and p not in SEED_ONCE_FILES}
        # "Use my card values again" resends a card whose values are already in the draft, so the
        # file may not differ between the two renders: any card file the draft renders can be replaced.
        replaceable = {
            p
            for p in new_r
            if p not in KEY_SCOPED_FILES
            and p not in SEED_ONCE_FILES
            and section_of(p) not in (None, "products")
        }
        replace = _check_replace_files(replace_files, replaceable)

        plan, skipped_files = _split_footprint(
            profile_dir, footprint | set(replace), new_r, manifest, replace
        )
        plan.update(_key_scoped_edits(profile_dir, KEY_SCOPED_FILES & changed, old_r, new_r))
        written = _commit(profile_dir, plan, draft, updated, manifest)

    skipped = [
        {"section": key, "label": SECTION_LABELS.get(key, "Other files"), "files": files}
        for key, files in skipped_files.items()
    ]
    _record_update_history(profile_dir, patch, skipped, cfg, root)
    return CardSaveResult(draft=updated, written=written, skipped=skipped)


def _split_footprint(
    profile_dir: Path,
    footprint: set[str],
    new_r: dict[str, str],
    manifest: dict[str, str],
    replace: dict[str, str],
) -> tuple[dict[str, str], dict[str, list[str]]]:
    """Split the changed files into those still ours to write and those someone else changed.

    A file is ours when its live bytes match the manifest (or it is new and unrecorded). A file
    named in ``replace`` is written only if it still hashes to what the user saw.
    """
    from .render import section_of

    plan: dict[str, str] = {}
    skipped: dict[str, list[str]] = {}
    stale: list[str] = []
    for rel in sorted(footprint):
        live_sha = _sha_of(profile_dir / rel)
        if rel in replace:
            if live_sha == replace[rel]:
                plan[rel] = new_r[rel]
            else:
                stale.append(rel)
        elif (live_sha is None and rel not in manifest) or (
            live_sha is not None and manifest.get(rel) == live_sha
        ):
            plan[rel] = new_r[rel]
        else:
            skipped.setdefault(section_of(rel) or "other", []).append(rel)
    if stale:
        raise ProfileFileChangedSinceViewError("a file changed while it was on screen", files=stale)
    return plan, skipped


def _key_scoped_edits(
    profile_dir: Path, rels: AbstractSet[str], old_r: dict[str, str], new_r: dict[str, str]
) -> dict[str, str]:
    """New text for the key-scoped files, each verified in memory before anything is written."""
    from gtm_core import profile_keys

    out: dict[str, str] = {}
    for rel in sorted(rels):
        try:
            live_text = (profile_dir / rel).read_text(encoding="utf-8")
        except FileNotFoundError:
            if rel == "PROFILE.md":
                raise ProfileUpdateUnverifiedError("PROFILE.md is missing") from None
            out[rel] = new_r[rel]
            continue
        except (OSError, UnicodeDecodeError) as exc:
            raise ProfileUpdateUnverifiedError(f"{rel} could not be read") from exc
        edit = profile_keys.edit_profile_md if rel == "PROFILE.md" else profile_keys.edit_brand_toml
        try:
            edited = edit(live_text, old_r[rel], new_r[rel])
        except profile_keys.KeyEditUnverified as exc:
            raise ProfileUpdateUnverifiedError(str(exc)) from exc
        if edited != live_text:
            out[rel] = edited
    return out


def _commit(
    profile_dir: Path, plan: dict[str, str], draft: dict, updated: dict, manifest: dict[str, str]
) -> list[str]:
    """Write the planned files, then ``.draft.json``, then the manifest. Each write is atomic, and a
    failure part-way puts back what was already written, so a reader sees old or new, never a mix."""
    from gtm_core.confine import confined_output_path

    targets = {
        rel: confined_output_path(profile_dir / rel, content_root=profile_dir) for rel in plan
    }
    originals: dict[str, str | None] = {}
    written: list[str] = []
    draft_written = False
    try:
        for rel, text in plan.items():
            dest = targets[rel]
            originals[rel] = dest.read_text(encoding="utf-8") if dest.exists() else None
            dest.parent.mkdir(parents=True, exist_ok=True)
            _write_text(dest, text)
            written.append(rel)
        _write_text(profile_dir / _DRAFT_FILE, json.dumps(updated, indent=2))
        draft_written = True
        new_manifest = dict(manifest)
        for rel in written:
            new_manifest[rel] = _sha_of(targets[rel]) or ""
        if new_manifest != manifest:
            _write_text(
                profile_dir / _MANIFEST_FILE, json.dumps(new_manifest, indent=2, sort_keys=True)
            )
    except BaseException:
        for rel in written:
            original = originals[rel]
            try:
                if original is None:
                    targets[rel].unlink(missing_ok=True)
                else:
                    _write_text(targets[rel], original)
            except OSError:  # nosec B110 — best effort; the error being raised is the one that matters
                pass
        if draft_written:
            try:
                _write_text(profile_dir / _DRAFT_FILE, json.dumps(draft, indent=2))
            except OSError:  # nosec B110
                pass
        raise
    return written
