from __future__ import annotations

from pathlib import Path

from ..paths import _safe_segment, resolve_content_root

# --- IO -----------------------------------------------------------------


def _prospects_dir(profile: str, content_root: Path | None = None) -> Path:
    root = content_root or resolve_content_root()
    # ``profile`` reaches here straight from --profile; guard it as a bare segment
    # before it is joined (CLAUDE.md tenant boundary).
    return root / _safe_segment(profile, "profile") / "prospects"


def _sequences_dir(profile: str, content_root: Path | None = None) -> Path:
    return _prospects_dir(profile, content_root) / "sequences"


def _pool_subdir(seq_dir: Path) -> Path:
    """The single source of truth for where the hidden pool sits, given an already-resolved
    ``sequences/`` directory. ``_pool_dir`` below is this same convention keyed by profile;
    ``gtm_core.lanes.router.write_lanes`` builds on this directly (it is handed a ``seq_dir``
    that may be a ``--out-dir`` override rather than ``_sequences_dir(profile, ...)``, so it
    cannot re-derive one from a profile) — kept here rather than duplicated as a literal
    ``seq_dir / ".pool"`` in both places."""
    return seq_dir / ".pool"


def _pool_dir(profile: str, content_root: Path | None = None) -> Path:
    """Hidden home for everything that isn't the one human-facing load file:
    the full master-list audit, the needs-verification hold queue, snapshots,
    and the blocked log. Keeps ``sequences/`` down to a single visible CSV."""
    return _pool_subdir(_sequences_dir(profile, content_root))


def ready_to_load_path(profile: str, content_root: Path | None = None) -> Path:
    """The ONE file a human (or the email-sequence skill) loads from."""
    return _sequences_dir(profile, content_root) / "ready-to-load.csv"


def hand_send_path(profile: str, content_root: Path | None = None) -> Path:
    """The rows a PERSON sends by hand, already filtered to what may be sent.

    Visible beside ``ready-to-load.csv`` rather than hidden in ``.pool``, because it is the
    other file a human acts on. It holds the rows the merge-field gate refuses — a role
    inbox with no first name cannot render ``Hi {{First Name}},`` — which therefore never
    reach a sequencer and never pass through ``account_integrity`` on the way in.

    That is the whole reason this file exists. The enrollment gate is a LOAD-TIME filter,
    so a list that is never loaded is never filtered. On 2026-09-04 a hand-assembled
    role-inbox CSV carried 8 rows of which 5 were Gate-B ``drop`` verdicts — accounts
    research had already refused — and the only thing standing between them and a real
    send was the operator remembering which 3 of the 8 to copy. Writing the list here, at
    consolidation time, with the drops already removed, replaces that memory with a file
    that cannot express the mistake.
    """
    return _sequences_dir(profile, content_root) / "hand-send.csv"


def needs_verification_path(profile: str, content_root: Path | None = None) -> Path:
    return _pool_dir(profile, content_root) / "needs-verification.csv"


def dnc_cache_path(profile: str, content_root: Path | None = None) -> Path:
    """Where the skill/agent layer should dump the live Saleshandy DNC entries
    before calling :func:`consolidate` — this module never calls the Saleshandy MCP
    itself (plumbing vs. judgment split).

    Two accepted shapes. Preferred::

        {"emails": [...], "domains": [...], "fetched_at": "<ISO-8601 UTC>"}

    Legacy (still read, for caches written before domains were supported)::

        ["addr@example.com", ...]

    An empty list also needs a ``source`` that says why it is empty
    (:func:`gtm_core.suppression.dnc.is_empty_by_fact`). An optional ``provider`` names the
    sequencer the whole list was read from.

    A legacy bare list carries no ``fetched_at``, so it can never satisfy a staleness
    check — under ``require_dnc`` it is rejected as un-datable rather than trusted.
    """
    return _prospects_dir(profile, content_root) / ".cache" / "dnc-emails.json"


def _accounts_dir(profile: str, content_root: Path | None = None) -> Path:
    root = content_root or resolve_content_root()
    return root / _safe_segment(profile, "profile") / "accounts"
