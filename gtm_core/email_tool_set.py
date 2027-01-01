"""Set which sequencer a profile uses — change ONE key, ``email_tool:``, in ``PROFILE.md``.

The tenth writer for ``profiles/`` (see ``docs/RULES.md``, "The writer set for ``profiles/``,
stated once"). ``email_tool`` is the single selector the engine reads to decide which sequencer a
profile stages and enrolls into, so a person who switches vendor in Settings writes it here — through
the onboarding CLI's ``set-email-tool`` — rather than editing a file by hand.

* **Key-scoped.** It replaces the value on the existing top-level ``email_tool:`` line, or appends
  the line when the key is absent. No other byte of the file moves (line endings, comments, key order
  and a missing final newline survive).
* **Closed set.** The value must be one of :data:`gtm_core.sequencer_vocab.PROVIDERS`; anything else
  is refused, so this cannot be used to write free text into ``PROFILE.md``.
* **Verified by re-parse.** The edited text is read back with the SAME reader a run uses
  (``capability_preflight.read_email_tool`` logic); it must yield exactly the requested provider,
  or the file is left untouched (``set-unverified``).
* **Atomic and serialised.** A temp file in the same folder, ``fsync``, ``os.replace``, under
  ``profile_lock``. For operator and API use, never inside a run (a run holds the lock for its whole
  life).

It does not check that the new vendor is connected, verified or admitted — that is the caller's job
(``sequencer_admitted``) — and it never touches a vendor, a campaign or a do-not-contact list.

CLI::

    python -m gtm_core.email_tool_set set --profile P --provider instantly --profiles-root R \\
        --content-root C

Exit 0 = set, 2 = refused (a code and a plain sentence on stderr), 64 = bad usage, 1 = not written.
"""

from __future__ import annotations

import argparse
import os
import re
import stat
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from gtm_core.ledgers import Ledgers

from .locks import profile_lock
from .paths import _safe_segment
from .sequencer_vocab import PROVIDERS


class EmailToolError(Exception):
    """A refusal with a stable code and a plain sentence."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


_KEY_LINE_RE = re.compile(r"email_tool[ \t]*:.*")


def _edit(text: str, provider: str) -> str:
    """``text`` with the ``email_tool:`` value replaced (or the line appended). Pure."""
    lines = text.splitlines(keepends=True)
    hits = [i for i, line in enumerate(lines) if _KEY_LINE_RE.fullmatch(line.rstrip("\r\n"))]
    if len(hits) > 1:
        raise EmailToolError(
            "email-tool-ambiguous", "PROFILE.md names email_tool more than once; fix it by hand."
        )
    if hits:
        i = hits[0]
        eol = lines[i][len(lines[i].rstrip("\r\n")) :] or "\n"
        lines[i] = f"email_tool: {provider}{eol}"
        return "".join(lines)
    sep = "" if (not text or text.endswith(("\n", "\r"))) else "\n"
    return f"{text}{sep}email_tool: {provider}\n"


def _read_back(text: str) -> str | None:
    for line in text.splitlines():
        if line.startswith("email_tool:"):
            value = line.split(":", 1)[1].split("#", 1)[0].strip().strip("\"'")
            return value.lower() or None
    return None


def read_email_tool(
    profile: str, *, profiles_root: Path | None = None, content_root: Path | None = None
) -> str:
    """Read the active email_tool for profile (default: saleshandy)."""
    if profiles_root is None:
        from .paths import resolve_profiles_root

        profiles_root = resolve_profiles_root()
    path = Path(profiles_root) / profile / "PROFILE.md"
    if not path.is_file():
        return "saleshandy"
    try:
        text = path.read_text(encoding="utf-8")
        return _read_back(text) or "saleshandy"
    except Exception:
        return "saleshandy"


def active_campaigns_on_previous_provider(
    content_root: Path,
    profile: str,
    previous_provider: str,
    *,
    active_campaigns: list[str] | None = None,
) -> list[str]:
    """Find campaign/sequence IDs on previous_provider that are still active in history."""
    if active_campaigns is not None:
        return list(active_campaigns)
    from gtm_core.load_preconditions import HistoryUnreadable, read_history
    from gtm_core.sequencer_history import ACTIVATED, index_history

    try:
        rows = read_history(Path(content_root), profile)
    except (HistoryUnreadable, FileNotFoundError, OSError):
        return []
    index = index_history(rows)
    active: list[str] = []
    for sid, hist in index.items():
        if hist.lifecycle and hist.lifecycle[-1][1] == ACTIVATED:
            active.append(sid)
    return sorted(active)


def open_optout_emails(
    content_root: Path, profile: str, *, ledgers: Ledgers | None = None
) -> list[str]:
    """Find all addresses with open opt-outs or unmirrored suppressions for profile.

    History that cannot be read raises (``HistoryUnreadable``): it may hold the opt-out this exists to
    find. ``ledgers`` is read where the deployment keeps history in the database.
    """
    from gtm_core.load_preconditions import ledger_rows
    from gtm_core.optout_sets import optout_key, optout_sets

    detected, unreadable, added, _ = optout_sets(ledger_rows(ledgers, Path(content_root), profile))
    emails = {e for e in (detected | unreadable | added) if e}
    # Saved through the API on a deployment whose list is in the database: in no file, and the
    # history row for it holds counts only.
    emails |= {k for e in getattr(ledgers, "saved_optouts", ()) if "@" in (k := optout_key(e))}

    from .prospect_paths import legacy_suppression_ledgers, misplaced_suppression_ledgers
    from .suppression import PROVIDER_DNC_REASONS, load, load_suppression_entries

    # The one loader (company ∪ workspace on C1; it refuses on C1 rather than read the company alone),
    # plus the two old spellings until the fold has run. An unreadable ledger raises: a skipped file may
    # hold the opt-out this check exists to find.
    root = Path(content_root)
    held = load_suppression_entries(profile, root)
    for old in (
        *legacy_suppression_ledgers(profile, root),
        *misplaced_suppression_ledgers(profile, root),
    ):
        held += load(old).values()
    # Only a real opt-out is "open": the ledger also holds customers, competitors and wrong-buyer
    # judgments, which are local exclusions that never go to the provider's global list.
    for entry in held:
        if entry.reason in PROVIDER_DNC_REASONS:
            k = optout_key(entry.email)
            if k and "@" in k:
                emails.add(k)

    return sorted(emails)


def set_email_tool(
    profile: str,
    provider: str,
    *,
    profiles_root: Path,
    content_root: Path,
    check_only: bool = False,
    confirm_active_campaigns: bool = False,
    active_campaigns: list[str] | None = None,
    wait: bool = True,
) -> Path:
    """Set ``profile``'s sequencer to ``provider``. Raises :class:`EmailToolError` on a refusal.

    ``wait=False`` raises :class:`~gtm_core.locks.LockBusy` instead of waiting for a running pipeline
    (the API tells the person to try again)."""
    name = (provider or "").strip().casefold()
    if name not in PROVIDERS:
        raise EmailToolError(
            "email-tool-unknown",
            f"{provider!r} is not a sequencer this engine can drive. Choose one of: "
            + ", ".join(PROVIDERS)
            + ".",
        )
    try:
        _safe_segment(profile, "profile")
    except ValueError as exc:
        raise EmailToolError("profile-name-invalid", "Use the company's folder name.") from exc
    path = Path(profiles_root) / profile / "PROFILE.md"
    with profile_lock(Path(content_root), profile, blocking=wait):
        try:
            original = path.read_text(encoding="utf-8")
        except (FileNotFoundError, OSError, UnicodeDecodeError) as exc:
            raise EmailToolError(
                "profile-unreadable", "Fix PROFILE.md so it can be read, then try again."
            ) from exc
        current_tool = _read_back(original) or "saleshandy"
        if current_tool != name:
            active = active_campaigns_on_previous_provider(
                Path(content_root),
                profile,
                current_tool,
                active_campaigns=active_campaigns,
            )
            if active and not confirm_active_campaigns:
                raise EmailToolError(
                    "active_campaigns_on_previous_vendor",
                    f"Cannot switch from {current_tool} to {name} while campaigns {active} "
                    "are still active; pause them or pass --confirm-active-campaigns.",
                )
        if check_only:
            return path
        edited = _edit(original, name)
        if _read_back(edited) != name:
            raise EmailToolError(
                "set-unverified", "Nothing was changed. Check PROFILE.md and retry."
            )
        _atomic_write(path, edited)
    return path


def _atomic_write(path: Path, text: str) -> None:
    mode = stat.S_IMODE(path.stat().st_mode)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".PROFILE.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m gtm_core.email_tool_set")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("set", help="Set the profile's sequencer (email_tool).")
    s.add_argument("--profile", required=True)
    s.add_argument("--provider", required=True)
    s.add_argument("--profiles-root", required=True, type=Path)
    s.add_argument("--content-root", required=True, type=Path)
    s.add_argument("--check", action="store_true", default=False)
    s.add_argument("--confirm-active-campaigns", action="store_true", default=False)
    try:
        args = ap.parse_args(argv)
    except SystemExit as exc:
        return 64 if exc.code else 0
    try:
        set_email_tool(
            args.profile,
            args.provider,
            profiles_root=args.profiles_root,
            content_root=args.content_root,
            check_only=args.check,
            confirm_active_campaigns=args.confirm_active_campaigns,
        )
    except EmailToolError as exc:
        print(f"{exc.code}: {exc.message}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"could not write PROFILE.md: {type(exc).__name__}", file=sys.stderr)
        return 1
    print(f"email_tool set to {args.provider.strip().casefold()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
