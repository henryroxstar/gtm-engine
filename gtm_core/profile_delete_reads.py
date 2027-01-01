"""The read-only half of a company delete (PRD-075 A1-R9, D18): what is a company called, which
timers run it, what a delete leaves, and the file-side reasons a delete must wait.

Split from :mod:`gtm_core.profile_delete` (the writer, which re-exports every name here) so the writer
stays under the module cap and the part that only reads is plainly separate from the part that removes.
Nothing in this module writes. Standard library plus ``gtm_core`` only: the operator CLI imports it.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .paths import _safe_segment
from .sequencer_admission import RECENT_ENROLLMENT_DAYS

#: How long after its last enrolment a company stays undeletable (D18): replies and opt-outs keep
#: arriving after a sequence is paused. The same window ``optout_poll`` keeps reading a provider for.
RETENTION_DAYS = RECENT_ENROLLMENT_DAYS


#: How a sequencer is written to a founder (``email_tool`` holds the lower-case key).
_VENDOR_NAMES = {
    "saleshandy": "Saleshandy",
    "instantly": "Instantly",
    "smartlead": "Smartlead",
    "lemlist": "lemlist",
}


def vendor_name(email_tool: str) -> str:
    """The sequencer's name for a sentence; ``your email tool`` for one we do not know."""
    return _VENDOR_NAMES.get((email_tool or "").strip().casefold(), "your email tool")


_COMPANY_LINE = re.compile(r"^company:[ \t]*(.+?)[ \t]*$", re.MULTILINE)


def company_name(profiles_root: Path, profile: str) -> str | None:
    """The company's name as ``PROFILE.md`` states it (its ``company:`` key), or ``None`` when the file
    or the key is missing. The name a person types to confirm a delete (same reading as
    ``backend.profile_live.display_name``, held equal by a test)."""
    try:
        _safe_segment(profile, "profile")
        text = (Path(profiles_root) / profile / "PROFILE.md").read_text(encoding="utf-8")
    except (ValueError, OSError, UnicodeDecodeError):
        return None
    match = _COMPANY_LINE.search(text)
    if match is None:
        return None
    value = match.group(1)
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1]
    return value.strip() or None


def timers_naming(profile: str, units_dir: Path) -> list[str]:
    """The systemd units in ``units_dir`` whose text runs the profile (``--profile <p>``, or a unit
    named for it), so an operator box can be told which timers to remove. Read-only: this module never
    runs ``systemctl``; the operator does, from the commands the CLI prints."""
    try:
        _safe_segment(profile, "profile")
    except ValueError:
        return []
    if profile.startswith((".", "_")):
        return []  # never a company folder (see profile_delete._NOT_COMPANIES)
    found: set[str] = set()
    pattern = re.compile(rf"--profile[ =]{re.escape(profile)}(?![\w-])")
    for unit in sorted(Path(units_dir).glob("*.service")) if Path(units_dir).is_dir() else ():
        try:
            text = unit.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if pattern.search(text) or unit.stem.endswith(f"-{profile}"):
            found.add(unit.stem + ".timer")
            found.add(unit.name)
    for unit in sorted(Path(units_dir).glob("*.timer")) if Path(units_dir).is_dir() else ():
        if unit.stem.endswith(f"-{profile}"):
            found.add(unit.name)
    return sorted(found)


def kept_list(email_tool: str, *, hosted: bool = True) -> list[dict[str, str]]:
    """What a delete leaves, in plain words: ``what`` / ``why`` / ``where_to_act`` (A1-R9, A1-R20).

    ``email_tool`` is the company's display name for its email tool. The hosted list also names the
    server-side records an operator box does not hold."""
    kept = [
        {
            "what": "People who opted out",
            "why": "They stay on your exclusion list so nobody in your workspace contacts them again."
            if hosted
            else "They are copied to the exclusion file you named, so nobody contacts them again.",
            "where_to_act": "Exclusions",
        },
    ]
    if hosted:
        kept += [
            {
                "what": "Spend and usage history",
                "why": "It is your billing record. What your tools spent for this company is "
                "copied into your workspace's own history first, so this month's total does not "
                "drop.",
                "where_to_act": "Usage",
            },
            {
                "what": "Posts and media you already published",
                "why": "They are live on other platforms and cannot be recalled from here.",
                "where_to_act": "The platform where you posted them",
            },
        ]
    kept.append(
        {
            "what": f"Contacts already in {email_tool}",
            "why": "We cannot remove people from your email tool's campaigns or lists.",
            "where_to_act": email_tool,
        }
    )
    if hosted:
        kept.append(
            {
                "what": "Records your operator synced into admin tables",
                "why": "They belong to your whole workspace, not to one company.",
                "where_to_act": "Your operator",
            }
        )
    kept.append(
        {
            "what": "Copies on your operator's machines",
            "why": "Deleting a company here does not change them.",
            "where_to_act": "Your operator",
        }
    )
    return kept


#: The reason kind a free-text reason is counted under: the text is the company's own words and may
#: name a person, so it never leaves the company's ledger.
FREE_TEXT_KIND = "free-text"


def people_not_kept(profile: str, *, content_root: Path) -> dict[str, int] | None:
    """The company's person rows a delete does not keep (D19: a company-scoped reason goes with the
    company), counted by reason kind: the reason code, or :data:`FREE_TEXT_KIND` for free text. One
    count per person across the ledger and its old spellings. No address, name or free text.

    ``None`` when the ledger cannot be read: the answer cannot say, and a delete refuses at retention."""
    import csv

    from . import suppression as sup

    _safe_segment(profile, "profile")
    root = Path(content_root)
    try:
        sources = sup._company_sources(profile, root)  # noqa: SLF001 — same package
        sup._refuse_outside(root / profile, sources, root)  # noqa: SLF001
        entries = [e for src in sources for e in sup._readable_if_any(src)]  # noqa: SLF001
    # LedgerFormatError is a ValueError
    except (ValueError, OSError, UnicodeDecodeError, csv.Error):
        return None
    seen: set[str] = set()
    counts: dict[str, int] = {}
    for entry in entries:
        key = sup.email_key(entry.email) or entry.person
        if not key or key in seen or sup.is_workspace_wide(entry.reason):
            continue
        seen.add(key)
        reason = (entry.reason or "").strip()
        kind = FREE_TEXT_KIND if any(c.isspace() for c in reason) else reason.lower()
        counts[kind] = counts.get(kind, 0) + 1
    return dict(sorted(counts.items()))


def _stamp(value: object) -> datetime | None:
    try:
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=UTC)


def last_enrolled(profile: str, content_root: Path) -> datetime | None:
    """The newest enrolment on any provider, from the two records of one: the company's history
    (``enrolled``/``enroll_failed``, the signal ``optout_poll`` reads) and its enrolment ledger.
    ``None`` when it never enrolled anyone.

    An enrolment record whose time cannot be read still says someone may have been emailed, and a
    delete must not guess about that: it counts as an enrolment now, so the block holds."""
    from .enrolments import path_for
    from .ledgers import Ledgers

    seen: list[datetime] = []
    unreadable = datetime.now(UTC)
    cfg = _Cfg(Path(content_root))
    for row in Ledgers(cfg, profile).iter_history():
        if row.get("event") in _ENROL_EVENTS:
            seen.append(_stamp(row.get("ts", "")) or unreadable)
    try:
        lines = path_for(Path(content_root), profile).read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        lines = []  # it never enrolled anyone through the ledger
    except OSError:
        lines = []
        seen.append(unreadable)  # a ledger that exists and cannot be read may hold an enrolment
    for line in filter(str.strip, lines):
        try:
            row = json.loads(line)
        except ValueError:
            row = None
        stamp = _stamp(row.get("dispatched_at", "")) if isinstance(row, dict) else None
        seen.append(stamp or unreadable)
    return max(seen) if seen else None


@dataclass(frozen=True)
class _Cfg:
    content_root: Path


def enrolment_block(
    profile: str, content_root: Path, *, now: datetime | None = None
) -> tuple[datetime, datetime] | None:
    """``(last_enrolled, deletable_after)`` while the company enrolled anyone in the last
    :data:`RETENTION_DAYS` days (D18), else ``None``. ``deletable_after`` is the last enrolment plus
    that window: the first day the delete is allowed. Pausing the sequences does not clear it."""
    last = last_enrolled(profile, content_root)
    if last is None:
        return None
    after = last + timedelta(days=RETENTION_DAYS)
    return (last, after) if (now or datetime.now(UTC)) < after else None


async def open_send_batches(profile: str, content_root: Path) -> list[Any]:
    """The company's file send-intent batches nobody has settled (``intent`` or ``unknown``). A ledger
    that cannot be read raises :class:`gtm_core.dispatch_intents.IntentLedgerUnreadable`: a delete
    must not guess about a send."""
    from .dispatch_intents import FileIntentStore
    from .ledgers import Ledgers

    store = FileIntentStore(Ledgers(_Cfg(Path(content_root)), profile))
    return list(await store.unresolved())


#: The history events that mean "an enrolment was attempted" (a failed one may have sent).
_ENROL_EVENTS = frozenset({"enrolled", "enroll_failed"})
