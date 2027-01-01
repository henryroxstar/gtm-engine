"""The erasure's file stores: prospect files, deliverables, private storage (PRD-081 GE-R3 steps 3, 4, 6).

Run by ``gtm_core.erasure``, whose docstring states the order and what is not reached. A parsed row is
removed, never a byte pattern; a Word or PowerPoint file is judged by its extracted text and deleted
whole; every rewrite replaces the file atomically.

**Nothing is skipped silently**: which unreadable file refuses the erasure and which is named in the
receipt as not covered has one home, the ``gtm_core.erasure`` docstring. Why the sweep names rather
than refuses: refusing at the first such file, after the kept rows are written, would leave the
chained ledgers unredacted for good; the person search refuses instead, before any write.
"""

from __future__ import annotations

import csv
import gzip
import html
import io
import json
import logging
import os
import re
import stat
import tempfile
import zipfile
import zlib
from collections.abc import Collection, Iterator
from contextlib import ExitStack
from pathlib import Path
from typing import Any

from gtm_core import keyed_hash, suppression
from gtm_core.append_only import AppendLockTimeout, held
from gtm_core.erasure_subject import (
    ErasureRefused,
    Receipt,
    Storage,
    Subject,
    path_hash,
    row_pair,
)
from gtm_core.fsio import atomic_write_text
from gtm_core.ledger_redaction import REDACTED_SIDE_SUFFIX
from gtm_core.ledgers import jsonl_lines
from gtm_core.paths import workspace_of
from gtm_core.prospect_paths import suppression_ledger

log = logging.getLogger(__name__)

CHAINED = ("dispatch-intents.jsonl", "history.jsonl")
#: Never touched: GE-R3 redacts neither, and a sidecar beside them is itself a break.
NOT_REDACTED = frozenset({"costs.jsonl", "denials.jsonl"})
_OFFICE = {".docx": ("word/",), ".pptx": ("ppt/slides/", "ppt/notesSlides/")}
#: What opening a damaged, encrypted or truncated archive raises (``zipfile``, ``gzip``, ``zlib``).
_UNREADABLE = (zipfile.BadZipFile, zipfile.LargeZipFile, zlib.error, EOFError, OSError)
_UNREADABLE_DOC = (*_UNREADABLE, RuntimeError, NotImplementedError, KeyError)


class NotCovered(Exception):
    """A file this job cannot check or change; the message says why, in plain words."""


def content_folders(root: Path) -> tuple[list[str], list[str]]:
    """``(company folders, underscore folders)`` directly under ``root``, sorted.

    A folder that is a link refuses the erasure, before anything is written, with an ERROR that names
    it (R3.3, verify fix 2026-11-16; the retention sweep's rule). It used to be dropped silently, so
    that company kept the person and got no kept row while the receipt read complete. The erasure
    never follows a link (on a hosted tree a run can swap a folder for one into another workspace), and
    it does not erase around one either: "every company" means every company.
    """
    if not root.is_dir():
        return [], []
    companies: list[str] = []
    extra: list[str] = []
    for p in sorted(root.iterdir()):
        if p.name.startswith("."):
            continue
        if p.is_symlink() and (p.is_dir() or not p.exists()):
            log.error(
                "erasure refused: folder %s of the content root is a link; nothing was erased. "
                "Next: replace the link with the real folder (or remove it) and run the erasure again",
                p.name,
            )
            raise ErasureRefused(
                f"folder {p.name} is a link: the erasure never follows one and does not erase "
                "around it, so nothing was erased; replace it with the real folder and run again"
            )
        if p.is_dir():
            (extra if p.name.startswith("_") else companies).append(p.name)
    return companies, extra


def _write_bytes(path: Path, data: bytes) -> None:
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _drop_person(obj: Any, subject: Subject) -> tuple[Any, int]:
    """``obj`` with every object in a list that is the person's removed, and how many."""
    if isinstance(obj, list):
        out, dropped = [], 0
        for item in obj:
            if isinstance(item, dict) and subject.names_row(item):
                dropped += 1
                continue
            kept, n = _drop_person(item, subject)
            out.append(kept)
            dropped += n
        return out, dropped
    if isinstance(obj, dict):
        total = 0
        for key, value in list(obj.items()):
            obj[key], n = _drop_person(value, subject)
            total += n
        return obj, total
    return obj, 0


def _csv_text(text: str, subject: Subject) -> tuple[str | None, int]:
    reader = csv.DictReader(io.StringIO(text))
    try:
        rows = list(reader)
    except csv.Error:
        raise NotCovered("a CSV file that does not parse") from None
    kept = [r for r in rows if not subject.names_row(r)]
    if len(kept) == len(rows):
        return None, 0
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=list(reader.fieldnames or []), extrasaction="ignore")
    writer.writeheader()
    writer.writerows({c: (r.get(c) or "") for c in reader.fieldnames or []} for r in kept)
    return buf.getvalue(), len(rows) - len(kept)


def _jsonl_text(text: str, subject: Subject) -> tuple[str | None, int, bool]:
    """``(new text or None, rows removed, a line did not parse)``. Lines are split on ``"\\n"`` only
    (``jsonl_lines``): a raw U+2028 in a row's text is that row's. A line that does not parse is kept
    as it is, and its file is ALSO named as not covered, since it may hold the person."""
    lines = jsonl_lines(text)
    kept: list[str] = []
    chained = unparsed = False
    for line in lines:
        try:
            obj = json.loads(line)
        except ValueError:
            unparsed = unparsed or bool(line.strip())
            kept.append(line)
            continue
        chained = chained or (isinstance(obj, dict) and "prev_sha256" in obj)
        if not (isinstance(obj, dict) and subject.names_row(obj)):
            kept.append(line)
    dropped = len(lines) - len(kept)
    if chained and dropped:
        # dropping a line of a chained copy breaks its chain, so the copy is reported, not changed
        raise NotCovered("a copy of a chained ledger that names the person")
    return ("\n".join(kept) + "\n" if kept else "") if dropped else None, dropped, unparsed


def _office_text(data: bytes, prefixes: tuple[str, ...]) -> str:
    """The text of a Word or PowerPoint file: its XML parts, tags removed, entities decoded."""
    parts: list[str] = []
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        for name in zf.namelist():
            if name.startswith(prefixes) and name.endswith(".xml"):
                xml = zf.read(name).decode("utf-8", errors="replace")
                xml = re.sub(r"</(?:w|a):p>", "\n", xml)
                parts.append(html.unescape(re.sub(r"<[^>]+>", "", xml)))
    return "\n".join(parts)


def _object_text(key: str, data: bytes) -> str:
    """A storage object's text. Raises :class:`NotCovered` for one it cannot open."""
    suffix = Path(key).suffix.lower()
    if suffix in _OFFICE:
        try:
            return _office_text(data, _OFFICE[suffix])
        except _UNREADABLE_DOC:
            raise NotCovered("a Word or PowerPoint object that does not open") from None
    if suffix == ".gz":
        try:
            data = gzip.decompress(data)
        except _UNREADABLE:
            raise NotCovered("a compressed object that does not decompress") from None
    return data.decode("utf-8", errors="ignore")


def _not_covered(receipt: Receipt, why: str, *, rel: str = "", key: str = "") -> None:
    """Name one file (``rel``) or storage object (``key``) in the receipt as not covered, and say so
    at ERROR: by company and path hash, never by name (a name can spell the person)."""
    entry = receipt.note_not_covered(why, rel=rel, key=key)
    log.error(
        "erasure %s: %s was not covered (company %s, path hash %s): %s. Next: find it by that hash, "
        "remove the person or delete it, then run the erasure again",
        receipt.erasure_id,
        "a file" if rel else "a storage object",
        entry.get("company") or "-",
        entry["path_hash"],
        why,
    )


def _delete_document(path: Path, receipt: Receipt, root: Path) -> None:
    receipt.note_document(path.relative_to(root).as_posix())  # never its name: GE-R16
    if not receipt.dry_run:
        path.unlink()


def _rewritten(name: str, text: str, subject: Subject) -> tuple[str | None, int, bool, str]:
    """``(new text or None, rows removed, the whole file is the person's, why part of it was not
    covered or "")`` for one parsed file. Raises :class:`NotCovered` for JSON that does not parse
    and for a chained copy naming the person: nothing of either is changed."""
    if name.endswith(".csv"):
        return (*_csv_text(text, subject), False, "")
    if name.endswith(".jsonl"):
        new, n, unparsed = _jsonl_text(text, subject)
        return new, n, False, "a JSONL line that does not parse" if unparsed else ""
    if not name.endswith(".json"):
        return None, 0, False, ""
    try:
        obj = json.loads(text)
    except ValueError:
        raise NotCovered("a JSON file that does not parse") from None
    if isinstance(obj, dict) and subject.names_row(obj):
        return None, 0, True, ""
    obj, n = _drop_person(obj, subject)
    return (json.dumps(obj, indent=2, ensure_ascii=False) if n else None), n, False, ""


def sweep_file(path: Path, subject: Subject, receipt: Receipt, root: Path) -> None:
    """Steps 3 and 4 for one file; one it cannot check or change is named as not covered."""
    try:
        _sweep_one(path, subject, receipt, root)
    except NotCovered as exc:
        _not_covered(receipt, str(exc), rel=path.relative_to(root).as_posix())


def _acquire_sweep_lock(stack: ExitStack, path: Path) -> bool:
    """Take a `.jsonl` file's read-only append lock without creating it; False if it vanished."""
    try:
        stack.enter_context(held(path, create=False, nofollow=True))
        return True
    except FileNotFoundError:
        if not path.exists():
            return False
        raise NotCovered("a file that could not be locked") from None
    except (AppendLockTimeout, OSError):
        raise NotCovered("a file that could not be locked") from None


def _sweep_one(path: Path, subject: Subject, receipt: Receipt, root: Path) -> None:
    """A document is deleted whole, a parsed file loses the person's rows."""
    suffixes = "".join(path.suffixes[-2:]).lower()
    if suffixes.endswith((".docx", ".pptx")):
        try:
            text = _office_text(path.read_bytes(), _OFFICE[path.suffix.lower()])
        except _UNREADABLE_DOC:
            raise NotCovered(
                "a Word or PowerPoint file that does not open (damaged or encrypted)"
            ) from None
        if subject.in_text(text):
            _delete_document(path, receipt, root)
        return
    with ExitStack() as stack:
        if path.suffix.lower() == ".jsonl" and not receipt.dry_run:
            if not _acquire_sweep_lock(stack, path):
                return
        try:
            data, zipped = path.read_bytes(), suffixes.endswith(".gz")
        except OSError:  # readable to the person search a moment ago: named, never a crash
            raise NotCovered("a file that cannot be read") from None
        if zipped:
            try:
                data = gzip.decompress(data)
            except _UNREADABLE:
                raise NotCovered("a compressed file that does not decompress") from None
        name = path.name[:-3] if zipped else path.name
        new, n, whole, partly = _rewritten(
            name, data.decode("utf-8-sig", errors="replace"), subject
        )
        if whole:
            _delete_document(path, receipt, root)
        if new is not None:
            receipt.add("prospect_rows", n)
            receipt.add("prospect_files")
            if not receipt.dry_run:
                mode = stat.S_IMODE(path.stat().st_mode)
                if zipped:
                    _write_bytes(path, gzip.compress(new.encode("utf-8")))
                else:
                    atomic_write_text(path, new, mode=mode)
        if partly:  # the rows it could read were handled; the rest is named, never passed over
            raise NotCovered(partly)


def _walk(folder: Path, links: list[Path] | None = None) -> Iterator[Path]:
    """Every file under ``folder`` the file stores cover: no link followed, the chained ledgers (their
    own step) and the verifier's side files left out. Each link met is added to ``links``."""
    for dirpath, dirnames, filenames in os.walk(folder, followlinks=False):
        here = Path(dirpath)
        found = [here / d for d in dirnames if (here / d).is_symlink()]
        found += [here / n for n in filenames if (here / n).is_symlink()]
        if links is not None:
            links += found
        dirnames[:] = [d for d in dirnames if here / d not in found]
        for name in sorted(filenames):
            path = here / name
            if not (
                path in found
                or name in CHAINED
                or name in NOT_REDACTED
                or name.endswith((REDACTED_SIDE_SUFFIX, ".accepted-gaps.json"))
            ):
                yield path


def _is_suppression_ledger(folder: Path, path: Path, root: Path) -> bool:
    if folder.name == "_workspace":
        return path.name == "suppression.csv"
    company = folder.parent == root and not folder.name.startswith("_")
    return company and path.resolve() == suppression_ledger(folder.name, root).resolve()


def sweep_tree(
    folder: Path, subject: Subject, receipt: Receipt, root: Path, skip: Collection[Path] = ()
) -> None:
    """Every file of ``folder`` but its suppression ledger (step 2's) and those in ``skip``."""
    links: list[Path] = []
    for path in _walk(folder, links):
        if path not in skip and not _is_suppression_ledger(folder, path, root):
            sweep_file(path, subject, receipt, root)
    for link in sorted(links):  # never followed, so never checked: said so, never skipped silently
        _not_covered(
            receipt, "a link the erasure never follows", rel=link.relative_to(root).as_posix()
        )


def _objects(path: Path) -> list[dict]:
    """Every row of a CSV, JSONL or JSON file (gzipped or not), and every object nested in JSON.
    Raises :class:`NotCovered` for a file it cannot read in full (the person search then refuses)."""
    try:
        data = path.read_bytes()
    except OSError:
        raise NotCovered("a file that cannot be read") from None
    name = path.name
    if name.endswith(".gz"):
        try:
            data, name = gzip.decompress(data), name[:-3]
        except _UNREADABLE:
            raise NotCovered("a compressed file that does not decompress") from None
    text = data.decode("utf-8-sig", errors="replace")
    if name.endswith(".csv"):
        try:
            return list(csv.DictReader(io.StringIO(text)))
        except csv.Error:
            raise NotCovered("a CSV file that does not parse") from None
    found: list[dict] = []
    if name.endswith((".json", ".jsonl")):
        for line in jsonl_lines(text) if name.endswith(".jsonl") else [text]:
            if not line.strip():
                continue
            try:
                stack = [json.loads(line)]
            except ValueError:
                raise NotCovered("a JSON file, or a JSONL line, that does not parse") from None
            while stack:
                item = stack.pop()
                if isinstance(item, dict):
                    found.append(item)
                    stack += list(item.values())
                elif isinstance(item, list):
                    stack += item
    return found


def found_in(folder: Path, subject: Subject) -> tuple[set[str], set[tuple[str, str]]]:
    """The addresses, and the ``(name, company domain)`` pairs (verify finding C2), on the rows under
    ``folder`` that are the person's own (suppression ledgers too): addresses from a row the person
    owns (``Subject.owns_row``), pairs only from a row holding their address in an own-address field
    (``Subject.owns_address_of``), so a colleague's row that only mentions them gives up nothing
    (review of 9a7987ad, finding 4).

    Refuses (:class:`ErasureRefused`), before the job writes anything, for a file it cannot read in
    full: an address of the person in it would never be found, so it would keep no row (review of
    9a7987ad, finding 1). The file is named by its company and a keyed hash of its path, never its
    name, at ERROR."""
    found: set[str] = set()
    pairs: set[tuple[str, str]] = set()
    root = folder.parent
    for path in _walk(folder):
        try:
            rows = _objects(path)
        except NotCovered as exc:
            rel = path.relative_to(root).as_posix()
            company = rel.split("/", 1)[0]
            digest = path_hash(rel, workspace_of(root) or keyed_hash.SINGLE_TENANT_SCOPE)
            log.error(
                "erasure refused, nothing erased: %s (company %s, path hash %s), so the person's "
                "other addresses in it cannot be found. Next: repair or remove it and run again",
                exc,
                company,
                digest,
            )
            raise ErasureRefused(
                f"{exc} (company {company}, path hash {digest}): the person's other addresses in "
                "it cannot be found, so nothing was erased; repair or remove it and run again"
            ) from None
        for row in rows:
            found |= subject.own_addresses(row)
            if subject.owns_address_of(row) and suppression.person_key(*(pair := row_pair(row))):
                pairs.add(pair)
    return found - {""}, pairs


def linking_files(folders: list[Path], request: Subject, subject: Subject) -> dict[Path, int]:
    """The files that link one address of the person to another, each with how far from the request
    it does: 1 when the request's own identifiers reach the new address through it, 2 through an
    address found there, and so on. A file holding two of the person's addresses that no round
    reaches (the database named one) ranks deepest. ``subject`` carries every address the job found.
    """
    rows: dict[Path, list[dict]] = {}
    for folder in folders:
        for path in _walk(folder):
            if not _is_suppression_ledger(folder, path, folder.parent):
                try:  # only a row holding an address can link one, so only those are held
                    rows[path] = [
                        r for r in _objects(path) if any("@" in str(v) for v in r.values())
                    ]
                except NotCovered:  # named by the sweep itself
                    continue
    ranks: dict[Path, int] = {}
    known = request
    for round_ in range(1, 5):
        found: set[str] = set()
        for path, mine in rows.items():
            new = set().union(*(known.own_addresses(r) for r in mine)) - known.addresses
            if new:
                ranks.setdefault(path, round_)
                found |= new
        if not found:
            break
        known = known.with_aliases(found)
    for path, mine in rows.items():
        if any(len(subject.own_addresses(r)) > 1 for r in mine):
            ranks.setdefault(path, 99)
    return ranks


def sweep_storage(storage: Storage, prefix: str, subject: Subject, receipt: Receipt) -> None:
    for key in list(storage.list_keys(prefix)):
        hit = subject.in_text(key)
        if not hit:
            try:
                hit = subject.in_text(_object_text(key, storage.read(key)))
            except NotCovered as exc:
                _not_covered(receipt, str(exc), key=key)
                continue
        if hit:
            receipt.note_object(key)
            if not receipt.dry_run:
                storage.delete(key)


def still_present(root: Path, storage: Storage | None, prefix: str, receipt: Receipt) -> set[str]:
    """The path hashes of every file under ``root`` (no link followed) and every storage object under
    ``prefix``, as a receipt names them: what a resumed run checks its journal against."""
    scope = receipt.hash_scope
    hashes = {
        path_hash((Path(d) / name).relative_to(root).as_posix(), scope)
        for d, _dirs, names in os.walk(root, followlinks=False)
        for name in names
    }
    if storage is not None:
        hashes |= {path_hash(key, scope) for key in storage.list_keys(prefix)}
    return {h for h in hashes if h is not None}
