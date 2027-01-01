"""The erased person, the receipt and the refusals (PRD-081 GE-R3) — shared by the erasure modules.

``gtm_core.erasure`` runs the job and states its order; ``gtm_core.erasure_files`` and
``gtm_core.erasure_ledgers`` are its two kinds of store. Split under the §R10 file-length rule.
"""

from __future__ import annotations

import json
import re
import unicodedata
import uuid
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, Protocol

from gtm_core import keyed_hash, suppression
from gtm_core.append_only import append
from gtm_core.erasure_fold import NAME_LEAD, name_search_pattern
from gtm_core.erasure_journal import deletion_journal as deletion_journal  # its callers' name
from gtm_core.erasure_journal import journal_rows
from gtm_core.sequencer_vocab import PROVIDERS, phrase

#: What may come right before a needle (D8 round-4): no word character — so "Jo Li" never matches
#: inside "Jo Lin" — or a JSON escape. Raw JSON (a storage object read as text) spells a newline as
#: the two characters ``\n``, and the ``n`` must not hide the name after it; likewise ``\t \r \b \f``
#: and ``\uXXXX``. (``\" \\ \/`` end in a non-word character already.) The Postgres twin is
#: ``backend.services.erasure._LEAD`` and the one in V075.
_LEAD = r"(?:(?<!\w)|(?<=\\[nrtbf])|(?<=\\u[0-9a-f]{4}))"
#: The same for the full name, less the ``\uXXXX`` alternative (RT-I6 confirming review): the name is
#: searched only in the decoded text, where an escape that spelled a letter is that letter, part of
#: the word; an escaped separator before it is a separator there. Addresses keep :data:`_LEAD`.
_NAME_LEAD = r"(?:(?<!\w)|(?<=\\[nrtbf]))"

#: A JSON ``\uXXXX`` escape, a surrogate pair first: ``json.dumps`` writes a character outside the
#: Basic Multilingual Plane as two (RT-I6). Decoded by this pattern alone, never by parsing the text.
_JSON_ESCAPE = re.compile(
    r"\\u([dD][89abAB][0-9a-fA-F]{2})\\u([dD][c-fC-F][0-9a-fA-F]{2})|\\u([0-9a-fA-F]{4})"
)


def _unescape(match: re.Match[str]) -> str:
    """The character one escape (or one surrogate pair) spells; a lone surrogate stays as written."""
    high, low, single = match.groups()
    if single is None:
        return chr(0x10000 + (int(high, 16) - 0xD800) * 0x400 + (int(low, 16) - 0xDC00))
    code = int(single, 16)
    return match.group(0) if 0xD800 <= code <= 0xDFFF else chr(code)


def _fold_text(text: str) -> str:
    """The text search's fold (RT-I6 invariant review, 2026-11-16): the compatibility (NFKD) form
    with combining marks dropped, case-blind, spacing collapsed, and every dot kept.

    It is the person key's fold (``suppression._fold_name``, left as it is because the kept-row
    hashes are built on it) less one step: that fold reads a dot as a space, which in a name cell is
    right and in prose removes a sentence's end, so erasing "Casey So" deleted "I met Casey. So we
    agreed", a first name alone. The dots NFKD makes from an ellipsis or a fullwidth stop stay
    dots. A dot between two letters stays too: the person's own ``casey.so@`` addresses are found
    as addresses, and reading it as a space would match a namesake's address on the name alone."""
    folded = unicodedata.normalize("NFKD", text)
    return " ".join("".join(c for c in folded if not unicodedata.combining(c)).lower().split())


def _name_words(name: str) -> int:
    """How many words of ``name`` hold a letter or digit. "Casey ." or "Casey -" (a CRM's placeholder
    for a missing surname) is one: a first name alone, which no search may match on."""
    return sum(any(c.isalnum() for c in word) for word in name.split())


KEPT_ROW = (
    "one suppression row is kept per address of the person, so they are never contacted again: a "
    f"keyed hash of it and of name plus domain, the key's id, the reason {suppression.ERASED_REASON} "
    "and the date, nothing readable (owner decided 2026-11-15: hashed row, 081-OD-6 b); and one more "
    "for each other name and company domain found on a row this erasure removed, so the person stays "
    "held at any address"
)

# ── What the receipt says the platform did NOT do (GE-R16) ─────────────────────────────────────────
# The receipt's job is to stop "erased" reading as "gone everywhere": each line below names what this
# job cannot reach, and none claims more than the code does. When D11 builds the replay after a
# restore, BACKUPS is the line it changes.

#: 081-OD-1 (b): the erasure makes no Do Not Contact add; the tenant removes the person at each tool.
NO_DNC_ADD = (
    "This erasure added nobody to any sequencer's do-not-contact list and removed nothing at any "
    "sequencer: the platform cannot delete a person inside a third-party tool, so take the step "
    "listed for each sequencer yourself."
)
NOT_REACHED = (
    "Not reached by this erasure: a sequencer you have since disconnected, and any other tool you "
    "copied the person into (a CRM, a spreadsheet, an inbox). Remove them there yourself."
)
BACKUPS = (
    "Backups: not covered yet. They are covered once replay ships (D11); until then, restoring a "
    "backup taken before this erasure would bring the person's data back."
)
UNKNOWN_SEQUENCERS = (
    "This run could not tell which sequencers are connected, so every sequencer the platform works "
    "with is listed: take the step at each one you use."
)
NO_SEQUENCERS = "No sequencer is connected to this workspace."


def sequencer_step(provider: str) -> dict[str, str]:
    """The step the tenant takes at one sequencer, in that vendor's own words (``sequencer_vocab``).
    It names the person by role only: the tenant knows the address they asked to erase."""
    noun = phrase(provider, "noun")
    campaign, dnc_list = phrase(provider, "campaign"), phrase(provider, "dnc_list_name")
    return {
        "sequencer": provider,
        "vendor": noun,
        "step": (
            f"In {noun}, search for the address you asked us to erase and delete them from every "
            f"{campaign} and every list there. This erasure removed nothing in {noun} and added "
            f"nothing to its {dnc_list}."
        ),
    }


class ErasureRefused(RuntimeError):
    """The erasure did not start (or stopped) and says why. What it already wrote is safe to re-run."""


class ErasureEscalation(ErasureRefused):
    """A ledger line names the person and is already recorded for another erasure: unrecordable, so a
    person decides. Raised before anything is written."""


class Storage(Protocol):
    """The private-storage operations the job needs (the hosted job passes an R2 adapter)."""

    def list_keys(self, prefix: str) -> Iterable[str]: ...
    def read(self, key: str) -> bytes: ...
    def delete(self, key: str) -> None: ...


@dataclass(frozen=True)
class Subject:
    """The person: an address (required), and optionally a name, the company domain, a profile URL.
    Inputs are data — compared, never interpolated into a shell or a query.

    ``aliases`` are the person's other addresses, found by the job on rows it removes because they
    carry the person's name and domain (``gtm_core.erasure.discover``). Every one of them is erased,
    redacted and kept as its own hashed row, like the address the request named.

    ``pairs`` are the ``(name, company domain)`` pairs on the rows the job removes (verify finding C2,
    2026-11-16). A readable row held by name and domain covers the person at ANY address; an erasure
    named by the address alone removed that row and kept only the address's digest, so the person's
    other address passed every gate. Each distinct pair is kept as a person digest
    (:meth:`kept_rows`). Matching stays on the request's own pair: a pair found on a row widens what is
    KEPT, never what is erased.
    """

    email: str
    name: str = ""
    domain: str = ""
    profile_url: str = ""
    aliases: frozenset[str] = frozenset()
    pairs: frozenset[tuple[str, str]] = frozenset()

    def __post_init__(self) -> None:
        if "@" not in suppression.email_key(self.email):
            raise ValueError("an erasure needs the person's email address")

    @property
    def mailbox(self) -> str:
        return suppression.email_key(self.email)[2:]

    @property
    def addresses(self) -> frozenset[str]:
        """Every mailbox of the person this job knows: the one named, and each alias found."""
        return frozenset({self.mailbox, *(suppression.email_key(a)[2:] for a in self.aliases)}) - {
            ""
        }

    def with_aliases(self, found: Iterable[str], pairs: Iterable[tuple[str, str]] = ()) -> Subject:
        return replace(
            self,
            aliases=self.aliases | (frozenset(found) - {self.mailbox}),
            pairs=self.pairs | frozenset(pairs),
        )

    @property
    def person_pairs(self) -> list[tuple[str, str]]:
        """Each distinct person key of the person, the request's own first, as ``(name, domain)``."""
        out: dict[str, tuple[str, str]] = {}
        for pair in [(self.name, self.domain), *sorted(self.pairs)]:
            out.setdefault(suppression.person_key(*pair), pair)
        out.pop("", None)
        return list(out.values())

    def kept_rows(self, *, scope: str, date: str) -> list[suppression.Suppression]:
        """The kept rows (``081-OD-6`` b): one per address, carrying the first name-and-domain digest,
        then one per name-and-domain pair with no address. A writer skips a row whose digest (the
        address's, or the pair's for a row with no address) it already holds, so the first pair's own
        row is written only when the address rows that carry it were already there without it."""
        pairs = self.person_pairs or [("", "")]
        rows = [
            suppression.erased_row(a, *pairs[0], scope=scope, date=date)
            for a in sorted(self.addresses)
        ]
        return rows + [
            suppression.erased_row("", *p, scope=scope, date=date) for p in self.person_pairs
        ]

    @property
    def kept_row_count(self) -> int:
        """How many kept rows the person has: one per address, one per further pair."""
        return len(self.addresses) + max(0, len(self.person_pairs) - 1)

    @property
    def full_name(self) -> str:
        """The name to search text for, or "" when it is not a full name: fewer than two words that
        hold a letter or digit (:func:`_name_words`). The hosted run-table search reads it too."""
        words = self.name.split()
        return " ".join(words).lower() if _name_words(self.name) >= 2 else ""

    def is_address(self, value: object) -> bool:
        return isinstance(value, str) and suppression.email_key(value)[2:] in self.addresses

    def names_row(self, row: Mapping[str, Any]) -> bool:
        """A parsed row (a CSV row, a JSON object) is this person's: a cell holds the address, or its
        name and domain make one of the person's keys under EITHER fold (PRD-106 ``PC-R7`` item 3), or
        a cell is the profile URL."""
        if any(self.is_address(v) for v in row.values()):
            return True
        mine = suppression.person_probe_keys(self.name, self.domain)
        if mine and set(mine) & set(suppression.person_probe_keys(*row_pair(row))):
            return True
        url = _norm_url(self.profile_url)
        return bool(url) and any(isinstance(v, str) and _norm_url(v) == url for v in row.values())

    def owns_address_of(self, row: Mapping[str, Any]) -> bool:
        """One of the person's addresses is in an own-address field of ``row`` (:data:`ADDRESS_KEYS`),
        so the row is theirs and its name and domain are theirs (review of 9a7987ad, finding 4)."""
        return any(str(k).lower() in ADDRESS_KEYS and self.is_address(v) for k, v in row.items())

    def owns_row(self, row: Mapping[str, Any]) -> bool:
        """``row`` is the person's own, so its other addresses are theirs: an own-address field holds
        theirs, its name and domain are the request's, or a cell is the profile URL. Not a row that
        only mentions them, such as a colleague's whose ``manager_email`` is theirs: :meth:`names_row`
        removes that row, but its address and its name are somebody else's."""
        if self.owns_address_of(row):
            return True
        return self.names_row({k: v for k, v in row.items() if not self.is_address(v)})

    def own_addresses(self, row: Mapping[str, Any]) -> set[str]:
        """The addresses in the own-address fields of ``row`` when it is the person's own row
        (:meth:`owns_row`), else none: how both the file and the database search find their other
        addresses."""
        if not self.owns_row(row):
            return set()
        return {
            suppression.email_key(v)[2:]
            for k, v in row.items()
            if str(k).lower() in ADDRESS_KEYS and isinstance(v, str) and "@" in v
        } - {""}

    def in_text(self, text: str) -> bool:
        """Whether ``text`` names the person: an address or the full name as a whole word sequence,
        never a substring, so erasing "Jo Li" leaves a document about "Jo Lin" (D8 re-review, 2).

        Finding RT-I6 (2026-11-16): the name and the text are compared in their compatibility
        (NFKD) form with combining marks dropped, case-blind (:func:`_fold_text`), so an accented,
        unaccented or NFD spelling of the name is found, as :meth:`names_row` finds it in a row; a
        dot still ends a word. The name is searched only in the text with each JSON ``\\uXXXX``
        escape decoded, so a name ``json.dumps`` wrote is found and an escaped letter beside it is
        part of the word ("Jo Lín" is not "Jo Li"). An address is searched in both, as before
        (D8 round-4), and never folded. A name with fewer than two words holding a letter or digit
        matches nothing.

        PRD-106 PC-R7 closed the spellings :func:`_fold_text` did not join (a curly apostrophe, a
        soft/zero-width character, "ß", an initial's dot, a trailing "™"): the decoded text is also
        searched with ``gtm_core.erasure_fold.name_search_pattern``, which matches a character by
        every raw spelling that folds the same way and reads a dot as a separator only after a
        single letter, so the prose negative above still holds."""
        decoded = _JSON_ESCAPE.sub(_unescape, text)
        addrs = [re.escape(a) for a in self.addresses]
        found = [(_LEAD, " ".join(f.lower().split()), a) for f in {text, decoded} for a in addrs]
        name = _fold_text(self.full_name)
        if _name_words(name) > 1:
            found.append((_NAME_LEAD, _fold_text(decoded), re.escape(name)))
            if tolerant := name_search_pattern(self.full_name):
                found.append((NAME_LEAD, decoded, tolerant))
        return any(
            re.search(rf"{lead}(?:{needle})(?!\w)", flat, re.IGNORECASE)
            for lead, flat, needle in found
        )


#: The keyed-hash label of a deleted file's path in the receipt (``gtm_core.keyed_hash``): one use,
#: so this digest never equals the same text hashed for a kept suppression row.
PATH_LABEL = "erasure-receipt-path"
#: The fields the chained-ledger rewrite treats as a row's own address (``gtm_core.erasure_ledgers``
#: redacts each as the person's). Stated once here, so discovery and the rewrite agree.
LEDGER_ADDRESS_KEYS = ("email", "replied_from", "recipient_key")
#: The keys whose value is a row's own address. A row found by the person's name and domain may hold
#: another address of theirs, and that address is erased and kept as its own hashed row (D8 review,
#: finding 2). A closed set on purpose: a row's ``manager_email`` is somebody else. It holds every
#: field the ledger rewrite treats as the row's own (re-review of ca257a85, item 4): asked by the
#: address they replied from, the job must still find the work address on their reply row.
ADDRESS_KEYS = frozenset(
    {
        "work_email",
        "personal_email",
        "email_address",
        "alt_email",
        "secondary_email",
        *LEDGER_ADDRESS_KEYS,
    }
)


def path_hash(rel: str, scope: str | None) -> str | None:
    """The keyed hash a receipt names a file or object by, or ``None`` without the key."""
    if scope is None or not keyed_hash.available(scope):
        return None  # a preview without the key: counted, not identified
    return keyed_hash.keyed_hash(PATH_LABEL, rel, scope=scope)


@dataclass
class Receipt:
    """What one run did, and what the tenant must still do (GE-R16).

    It holds no readable copy of the person, nor of anyone else, by construction (D13 review,
    2026-11-16): a deleted document is its company folder and a keyed hash of its path relative to the
    content root, a deleted storage object a keyed hash of its key — never a name, because a file name
    can spell the person in any form or name somebody else, and no mask finds every spelling. With the
    key, an operator can still tell whether one given path was deleted. ``connected_sequencers`` is
    ``None`` when the run could not tell, and then every sequencer the engine drives is listed.
    ``kept_record`` is filled by the job: ``rows`` (one per address of the person, and one per further
    name-and-domain pair, :meth:`Subject.kept_rows`), ``key_id``, ``reason``, ``date``. ``saved_as`` is where the job kept it (relative to the content root), and
    ``save_error`` says why it was not kept, for a finished erasure whose receipt is returned anyway.

    Verify fixes (2026-11-16; the rule they serve has one home, the ``gtm_core.erasure`` docstring):
    ``not_covered`` names, the same way, each file or object the job could not check or change;
    ``ledger_verification`` is the chain verifier's result for each chained ledger (PRD §6); and
    :attr:`complete` is false when either holds a failure — never a completeness it does not have.
    ``journal`` records each deletion BEFORE it happens, beside the erasure log, so a re-run's receipt
    covers the whole erasure id (R16), less a recorded file the run finds still there
    (:meth:`forget_still_present`).
    """

    erasure_id: str
    workspace_id: str
    dry_run: bool
    counts: dict[str, int] = field(default_factory=dict)
    deleted_documents: list[dict[str, str | None]] = field(default_factory=list)
    storage_deleted: list[dict[str, str | None]] = field(default_factory=list)
    optouts_left_readable: int = 0
    kept_row: str = KEPT_ROW
    connected_sequencers: list[str] | None = None
    kept_record: dict[str, Any] = field(default_factory=dict)
    not_covered: list[dict[str, str | None]] = field(default_factory=list)
    ledger_verification: list[dict[str, Any]] = field(default_factory=list)
    saved_as: str | None = None
    save_error: str = ""
    #: The keyed-hash scope of the tree (set by the job); not part of the receipt.
    hash_scope: str | None = None
    #: Where each deletion is recorded before it happens (set by the job); not part of the receipt.
    journal: Path | None = None
    #: The deletions read back from the journal (``kind``, entry); not part of the receipt. One was
    #: recorded before its delete, so a stopped run may have recorded a file it never removed.
    resumed: list[tuple[str, dict[str, str | None]]] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        """Every store finished and every ledger the job verified holds its chain."""
        return not self.not_covered and all(v["ok"] for v in self.ledger_verification)

    def add(self, key: str, n: int = 1) -> None:
        self.counts[key] = self.counts.get(key, 0) + n

    def _path_hash(self, path: str) -> str | None:
        return path_hash(path, self.hash_scope)

    def _deleted(self, kind: str, entry: dict[str, str | None], *, record: bool = True) -> None:
        """One deletion, recorded in the journal first (a real run), counted once per path."""
        held = self.deleted_documents if kind == "document" else self.storage_deleted
        if entry["path_hash"] is not None and entry in held:
            return  # a stopped run recorded it and then did not get to delete it: listed once
        if record and self.journal is not None and not self.dry_run:
            self.journal.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            append(
                self.journal,
                json.dumps({"kind": kind, **entry}, sort_keys=True) + "\n",
                torn="refuse",
                fsync=True,
                create_mode=0o600,
                nofollow=True,
            )
        self.add("documents" if kind == "document" else "storage_objects")
        held.append(entry)

    def resume(self, journal: Path) -> None:
        """List what earlier runs of this erasure id deleted, and record this run's deletions there.
        A line that cannot be read stops the run: listing less than was deleted is a false receipt."""
        self.journal = journal
        for kind, entry in journal_rows(journal):
            self._deleted(kind, entry, record=False)
            self.resumed.append((kind, entry))

    def forget_still_present(self, present: set[str]) -> None:
        """Drop each deletion read back from the journal whose file or object is still there after
        this run (review of 9a7987ad, finding 3): it was recorded before a delete that never
        happened, and this run did not delete it either, so listing it would be false."""
        for kind, entry in self.resumed:
            held = self.deleted_documents if kind == "document" else self.storage_deleted
            if entry["path_hash"] in present and entry in held:
                held.remove(entry)
                self.add("documents" if kind == "document" else "storage_objects", -1)

    def note_document(self, rel: str) -> None:
        """One deleted document, ``rel`` relative to the content root: its company and a hash."""
        self._deleted(
            "document", {"company": rel.split("/", 1)[0], "path_hash": self._path_hash(rel)}
        )

    def note_object(self, key: str) -> None:
        """One deleted private storage object: a hash of its key only."""
        self._deleted("object", {"path_hash": self._path_hash(key)})

    def note_not_covered(self, why: str, *, rel: str = "", key: str = "") -> dict[str, str | None]:
        """A file (``rel``, relative to the content root) or a storage object (``key``) this job could
        not check or change: named like a deletion, with why. Returns the entry, for the caller's log."""
        entry: dict[str, str | None] = {"company": rel.split("/", 1)[0]} if rel else {}
        entry |= {"path_hash": self._path_hash(rel or key), "why": why}
        self.not_covered.append(entry)
        return entry

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        del out["hash_scope"], out["journal"], out["resumed"]
        out["documents_deleted_per_company"] = dict(
            sorted(Counter(str(d["company"]) for d in self.deleted_documents).items())
        )
        out["optouts_left_readable_note"] = (
            f"{self.optouts_left_readable} opt-out row(s) are left readable until the provider's Do "
            "Not Contact list holds them; run the erasure again after the mirror lands"
        )
        out["complete"] = self.complete
        broken = [v["ledger"] for v in self.ledger_verification if not v["ok"]]
        out["not_covered_note"] = " ".join(
            note
            for note in (
                f"{len(self.not_covered)} file(s) or stored object(s) were not covered by this "
                "erasure: it could not read or change them, so each may still hold the person. Find "
                "each one by its company and the hash of its path, remove the person or delete it, "
                "then run the erasure again."
                if self.not_covered
                else "",
                f"{len(broken)} ledger(s) do not verify after this erasure ({', '.join(broken)}): "
                "run python -m gtm_core.ledger_verify on each with this workspace's erasure log."
                if broken
                else "",
            )
            if note
        )
        known = self.connected_sequencers
        listed = list(PROVIDERS) if known is None else sorted(set(known))
        out["sequencer_steps"] = [sequencer_step(p) for p in listed]
        out["sequencers_note"] = (
            UNKNOWN_SEQUENCERS if known is None else ("" if listed else NO_SEQUENCERS)
        )
        out["do_not_contact_add"] = NO_DNC_ADD
        out["not_reached"] = NOT_REACHED
        out["backups"] = BACKUPS
        return out


def _norm_url(value: str) -> str:
    return (value or "").strip().lower().rstrip("/")


def row_pair(row: Mapping[str, Any]) -> tuple[str, str]:
    """A parsed row's ``(name, company domain)``, read as :meth:`Subject.names_row` reads it: ``name``
    or ``first``/``last`` (or ``first_name``/``last_name``), and ``company_domain`` or ``domain``."""
    first = row.get("first") or row.get("first_name") or ""
    last = row.get("last") or row.get("last_name") or ""
    name = str(row.get("name") or f"{first} {last}".strip())
    return name, str(row.get("company_domain") or row.get("domain") or "")


def new_erasure_id() -> str:
    return f"er-{uuid.uuid4().hex[:16]}"
