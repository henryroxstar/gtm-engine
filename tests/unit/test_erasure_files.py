"""T4c (PRD-081 GE-R3): the erasure removes one person from every listed file store.

Seeded across two companies of one tree: prospect CSVs, three ``.snapshots/`` copies, one
``.archive/*.gz``, the enrolment ledger (``dispatch-intents.jsonl``), a Word document and a PowerPoint
file naming the person, and private storage objects (a fake client). Asserted by parsing rows and by
extracting document text — never a byte search, which could not see inside a document. The kept
suppression row is the owner's hashed shape (081-OD-6 b): nothing readable.
"""

from __future__ import annotations

import csv
import gzip
import io
import json
import os
import subprocess
import sys
import unicodedata
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from gtm_core import keyed_hash
from gtm_core.erasure import ErasureRefused, Subject, erase_files
from gtm_core.ledger_verify import verify_chain
from gtm_core.ledgers import Ledgers
from gtm_core.prospect_paths import suppression_ledger

REPO = Path(__file__).resolve().parents[2]
EMAIL = "dana.renner@forgeworks.example"
NAME = "Dana Renner"
DOMAIN = "forgeworks.example"
OTHER = "sam.renner@halyards.example"
SUBJECT = Subject(email="Dana.Renner@ForgeWorks.example", name=NAME, domain=DOMAIN)


@pytest.fixture(autouse=True)
def _key(monkeypatch):
    monkeypatch.setenv(keyed_hash.MASTER_ENV, "k" * 48)


def _csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=sorted({k for r in rows for k in r}))
        writer.writeheader()
        writer.writerows(rows)


def _rows(data: bytes) -> list[dict]:
    return list(csv.DictReader(io.StringIO(data.decode("utf-8"))))


def _office(path: Path, member: str, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tag = "w:t" if member.startswith("word/") else "a:t"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        # split across two runs, as an editor does: only text extraction sees the whole name
        first, _, rest = text.partition(" ")
        zf.writestr(member, f"<doc><p><{tag}>{first} </{tag}><{tag}>{rest}</{tag}></p></doc>")


class FakeStorage:
    def __init__(self, objects: dict[str, bytes]):
        self.objects = dict(objects)

    def list_keys(self, prefix: str) -> list[str]:
        return sorted(k for k in self.objects if k.startswith(prefix))

    def read(self, key: str) -> bytes:
        return self.objects[key]

    def delete(self, key: str) -> None:
        del self.objects[key]


def _seed(tmp_path: Path) -> tuple[Path, Path, FakeStorage]:
    root = tmp_path / "content"
    person = {"email": EMAIL, "first": "Dana", "last": "Renner", "company_domain": DOMAIN}
    other = {"email": OTHER, "first": "Sam", "last": "Renner", "company_domain": "halyards.example"}
    _csv(root / "acme" / "prospects" / "ready-to-load.csv", [person, other])
    _csv(root / "beta" / "prospects" / "sequences" / ".pool" / "master-list.csv", [other, person])
    snaps = root / "acme" / "prospects" / ".snapshots"
    latest = {
        "items": [{"domain": DOMAIN, "contacts": [{"email": EMAIL.upper()}, {"email": OTHER}]}]
    }
    for n in (1, 2):
        (snaps / f"latest-2026110{n}.json").parent.mkdir(parents=True, exist_ok=True)
        (snaps / f"latest-2026110{n}.json").write_text(json.dumps(latest), encoding="utf-8")
    _csv(snaps / "ready-to-load-20261103.csv", [person, other])
    archive = root / "acme" / "prospects" / ".archive" / "pool-2026-10.csv.gz"
    archive.parent.mkdir(parents=True, exist_ok=True)
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=["email", "first", "last", "company_domain"])
    writer.writeheader()
    writer.writerows([person, other])
    archive.write_bytes(gzip.compress(buf.getvalue().encode("utf-8")))
    led = Ledgers(SimpleNamespace(content_root=root), "acme")
    led.append_dispatch(
        {
            "kind": "claim",
            "batch_id": "b1",
            "scope": "saleshandy:seq-1",
            "tool": "add_leads",
            "recipients": [OTHER, EMAIL],
        }
    )
    led.append_dispatch({"kind": "outcome", "batch_id": "b1", "state": "dispatched"})
    deliverables = root / "acme" / "accounts" / "forgeworks"
    _office(deliverables / "brief.docx", "word/document.xml", f"Call notes for {NAME}")
    _office(deliverables / "deck.pptx", "ppt/slides/slide1.xml", f"Prepared for {NAME}")
    _office(deliverables / "other.docx", "word/document.xml", "Robin Nakamura's notes")
    storage = FakeStorage(
        {
            "w1/content/acme/exports/run-1.csv": f"email\n{EMAIL}\n".encode(),
            f"w1/content/acme/{EMAIL}.json": b"{}",
            "w1/content/acme/exports/run-2.csv": f"email\n{OTHER}\n".encode(),
        }
    )
    log = tmp_path / "data" / "erasure" / "local" / "erasure-log.jsonl"
    return root, log, storage


def _erase(root: Path, log: Path, storage: FakeStorage, **kw):
    return erase_files(
        root,
        SUBJECT,
        workspace_id="local",
        erasure_log=log,
        erasure_id="er-0000000000000001",
        storage=storage,
        storage_prefix="w1/",
        today="2026-11-15",
        **kw,
    )


def _no_person(rows: list[dict]) -> bool:
    return all(EMAIL not in {str(v).strip().lower() for v in r.values()} for r in rows)


def test_t4c_the_person_is_gone_from_every_file_store(tmp_path):
    root, log, storage = _seed(tmp_path)
    receipt = _erase(root, log, storage)

    for path in (
        root / "acme" / "prospects" / "ready-to-load.csv",
        root / "beta" / "prospects" / "sequences" / ".pool" / "master-list.csv",
        root / "acme" / "prospects" / ".snapshots" / "ready-to-load-20261103.csv",
    ):
        rows = _rows(path.read_bytes())
        assert _no_person(rows) and len(rows) == 1, path
    archive = root / "acme" / "prospects" / ".archive" / "pool-2026-10.csv.gz"
    rows = _rows(gzip.decompress(archive.read_bytes()))
    assert _no_person(rows) and [r["email"] for r in rows] == [OTHER]
    for n in (1, 2):
        data = json.loads(
            (root / "acme/prospects/.snapshots" / f"latest-2026110{n}.json").read_text()
        )
        assert data["items"][0]["contacts"] == [{"email": OTHER}]

    rows = [
        json.loads(x) for x in (root / "acme" / "dispatch-intents.jsonl").read_text().splitlines()
    ]
    assert rows[0]["recipients"][0] == OTHER, "the rest of the batch keeps its guard"
    assert rows[0]["recipients"][1].startswith("erased:er-0000000000000001:")
    assert verify_chain(root / "acme" / "dispatch-intents.jsonl", erasure_log=log).ok

    deliverables = root / "acme" / "accounts" / "forgeworks"
    assert not (deliverables / "brief.docx").exists()
    assert not (deliverables / "deck.pptx").exists()
    assert (deliverables / "other.docx").exists()
    # the receipt lists each deleted document by company and a keyed hash of its path, never its
    # name (GE-R16, D13 review 2026-11-16: a file name can name the person or somebody else)
    assert sorted(d["path_hash"] for d in receipt.deleted_documents) == sorted(
        keyed_hash.keyed_hash(
            "erasure-receipt-path",
            f"acme/accounts/forgeworks/{n}",
            scope=keyed_hash.SINGLE_TENANT_SCOPE,
        )
        for n in ("brief.docx", "deck.pptx")
    )
    assert {d["company"] for d in receipt.deleted_documents} == {"acme"}
    assert sorted(storage.objects) == ["w1/content/acme/exports/run-2.csv"]
    assert len(receipt.storage_deleted) == 2


def test_t4c_files_are_rewritten_atomically(tmp_path):
    root, log, storage = _seed(tmp_path)
    target = root / "acme" / "prospects" / "ready-to-load.csv"
    before = target.stat().st_ino
    _erase(root, log, storage)
    assert target.stat().st_ino != before, "replaced whole, never edited in place"
    leftovers = [p for p in root.rglob("*") if ".tmp" in p.name or p.name.startswith(".tmp")]
    assert leftovers == []


def test_the_kept_row_is_hashed_and_every_company_gate_matches_it(tmp_path):
    from gtm_core.suppression import ERASED_REASON, load_suppression_index

    root, log, storage = _seed(tmp_path)
    receipt = _erase(root, log, storage)
    for company in ("acme", "beta"):
        ledger = suppression_ledger(company, root)
        text = ledger.read_text(encoding="utf-8").lower()
        assert EMAIL not in text and "renner" not in text and DOMAIN not in text
        index = load_suppression_index(company, root)
        assert index.match({"email": EMAIL}).reason == ERASED_REASON
        assert index.match({"name": NAME, "company_domain": DOMAIN}).reason == ERASED_REASON
    assert "hash" in receipt.kept_row and ERASED_REASON in receipt.kept_row


def test_a_dry_run_counts_and_changes_nothing(tmp_path):
    root, log, storage = _seed(tmp_path)
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    receipt = _erase(root, log, storage, dry_run=True)
    after = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert before == after and not log.exists() and len(storage.objects) == 3
    assert receipt.dry_run and receipt.counts["prospect_rows"] >= 5
    assert receipt.counts["documents"] == 2 and receipt.counts["storage_objects"] == 2


def test_the_erasure_refuses_without_a_key(tmp_path, monkeypatch):
    root, log, storage = _seed(tmp_path)
    monkeypatch.delenv(keyed_hash.MASTER_ENV)
    with pytest.raises(ErasureRefused):
        _erase(root, log, storage)
    assert (
        _rows((root / "acme" / "prospects" / "ready-to-load.csv").read_bytes())[0]["email"] == EMAIL
    )


def test_a_rerun_is_idempotent_and_records_each_line_once(tmp_path):
    root, log, storage = _seed(tmp_path)
    _erase(root, log, storage)
    first = log.read_text(encoding="utf-8")
    _erase(root, log, storage)
    assert log.read_text(encoding="utf-8") == first, "a retry must never append a second record"
    assert verify_chain(root / "acme" / "dispatch-intents.jsonl", erasure_log=log).ok


def _run_module(*args: str) -> subprocess.CompletedProcess:
    """The command as a person types it: ``python -m`` in a child process, never ``_cli()``."""
    env = {**os.environ, keyed_hash.MASTER_ENV: "k" * 48}
    return subprocess.run(  # noqa: S603 - a fixed interpreter and module, test-controlled args
        [sys.executable, "-m", "gtm_core." + "erasure", *args],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_the_module_command_really_runs_and_refuses_bad_input(tmp_path):
    """Finding 1 of the D8 review: without its ``__main__`` guard the module exited 0 having done
    nothing. A tree with no chained ledger, so no erasure-log record is written under the repo."""
    from gtm_core.suppression import ERASED_REASON, load_suppression_index

    root = tmp_path / "content"
    _csv(root / "acme" / "prospects" / "ready-to-load.csv", [{"email": EMAIL}, {"email": OTHER}])
    ok = _run_module(
        "erase-contact",
        "--workspace",
        "d8-module-test",
        "--email",
        EMAIL,
        "--content-root",
        str(root),
    )
    assert ok.returncode == 0, ok.stderr
    assert json.loads(ok.stdout)["counts"]["prospect_rows"] == 1
    assert load_suppression_index("acme", root).match({"email": EMAIL}).reason == ERASED_REASON
    bad = _run_module(
        "erase-contact",
        "--workspace",
        "d8-module-test",
        "--email",
        "not-an-address",
        "--content-root",
        str(root),
    )
    assert bad.returncode != 0 and "refused" in bad.stderr
    assert _run_module("erase-contact", "--workspace", "w").returncode != 0  # no --email


def test_the_command_erases_a_file_only_tree_and_refuses_a_hosted_one(
    tmp_path, monkeypatch, capsys
):
    from gtm_core import erasure, paths
    from gtm_core.suppression import ERASED_REASON, load_suppression_index

    root, _log, _storage = _seed(tmp_path)
    monkeypatch.setattr(
        paths, "resolve_erasure_log", lambda ws: tmp_path / "erasure" / ws / "log.jsonl"
    )
    argv = ["erase-contact", "--workspace", "local", "--email", EMAIL, "--name", NAME]
    assert erasure._cli([*argv, "--domain", DOMAIN, "--content-root", str(root)]) == 0
    assert json.loads(capsys.readouterr().out)["counts"]["documents"] == 2
    assert load_suppression_index("acme", root).match({"email": EMAIL}).reason == ERASED_REASON
    hosted = tmp_path / "workspaces" / "3f0c1d9e-6a55-4c1e-9f3a-2b7d8e9f0a11" / "content"
    hosted.mkdir(parents=True)
    assert erasure._cli([*argv, "--content-root", str(hosted)]) == 2
    assert "erasure route" in capsys.readouterr().err


def test_a_short_name_is_a_whole_word_match_never_a_substring():
    """D8 re-review, finding 2, on the file side: a document naming "Jo Lin" is somebody else's."""
    short = Subject(email="jo.li@forgeworks.example", name="Jo Li", domain="forgeworks.example")
    assert not short.in_text("Call notes for Jo Lin")
    assert short.in_text("Call notes for Jo Li.")
    assert not short.in_text("cc: xjo.li@forgeworks.example")
    assert short.in_text("cc: jo.li@forgeworks.example, ops")


@pytest.mark.parametrize("sep", ["\n", "\t", "\r"])
def test_a_name_after_a_json_escape_counts_in_raw_json_text(sep):
    """D8 round-4: raw JSON (a storage object read as text) spells a newline ``\\n``; the letter of
    the escape must not hide the person, and "Jo Lin" after the same escape stays somebody else."""
    short = Subject(email="jo.li@forgeworks.example", name="Jo Li", domain="forgeworks.example")
    assert short.in_text(json.dumps({"sig": f"Best,{sep}Jo Li"}))
    assert short.in_text(json.dumps({"sig": f"Best,{sep}jo.li@forgeworks.example"}))
    # an escaped separator (a no-break space, a dash) before the name still counts; an escaped
    # letter is part of the word (RT-I6 review: test_rt_i6_an_escaped_letter_...)
    for mark in ("\N{NO-BREAK SPACE}", "\N{EM DASH}"):
        assert short.in_text(json.dumps({"sig": f"Best,{mark}Jo Li"}, ensure_ascii=True))
    assert not short.in_text(json.dumps({"sig": f"Hi{sep}Jo Lin"}))


# RT-I6 (GE-R3, 2026-11-16): an accented, unaccented, NFD or JSON-escaped spelling of the name is
# the person. The file stores' row match (``names_row``, the person key) already folds case, spacing
# and accents; the text search over documents, storage objects and ledger text compares in the
# compatibility (NFKD) form with accents dropped, keeps every dot, and reads a JSON ``\uXXXX`` escape
# as the character it spells. Never wider: still the full name, still a whole word sequence.
ACCENTED = "Dána Rénner"


def test_rt_i6_a_request_without_accents_finds_the_accented_spelling():
    plain = Subject(email=EMAIL, name=NAME, domain=DOMAIN)
    assert plain.names_row({"name": ACCENTED, "company_domain": DOMAIN}), "the row path agrees"
    assert plain.in_text(f"Meeting notes for {ACCENTED}, VP")
    assert plain.in_text(f"MEETING NOTES FOR {ACCENTED.upper()}")
    assert plain.in_text(json.dumps({"contact": ACCENTED}))


@pytest.mark.parametrize("escape", ["\\u00e9", "\\u00E9", "\\u00C9"])
def test_rt_i6_a_request_with_accents_finds_the_json_escaped_form(escape):
    accented = Subject(email=EMAIL, name=ACCENTED, domain=DOMAIN)
    blob = json.dumps({"contact": ACCENTED})
    assert "\\u00e1" in blob and "\\u00e9" in blob, "ensure_ascii writes the escapes"
    assert accented.in_text(blob)
    assert accented.in_text('{"contact": "Dana R' + escape + 'nner"}')


def test_rt_i6_nfc_and_nfd_spell_one_name():
    nfc, nfd = (unicodedata.normalize(form, ACCENTED) for form in ("NFC", "NFD"))
    assert nfc != nfd
    assert Subject(email=EMAIL, name=nfc, domain=DOMAIN).in_text(f"Notes: {nfd}")
    assert Subject(email=EMAIL, name=nfd, domain=DOMAIN).in_text(f"Notes: {nfc}")


def test_rt_i6_a_surrogate_pair_escape_is_decoded_and_a_lone_half_does_not_crash():
    accented = Subject(email=EMAIL, name=ACCENTED, domain=DOMAIN)
    paired = json.dumps({"sig": f"\U0001f44b {ACCENTED}"})
    assert "\\ud83d\\udc4b" in paired
    assert accented.in_text(paired)
    assert accented.in_text('{"sig": "\\ud83d Dana R\\u00e9nner \\udc4b"}')
    assert not accented.in_text('{"sig": "\\ud83d\\udc4b \\udc4b\\ud83d"}')
    # a character outside the BMP inside the name: only a decoded pair spells it (a mathematical
    # bold capital D, whose compatibility form is a plain D)
    bold = json.dumps({"who": "\N{MATHEMATICAL BOLD CAPITAL D}ana Renner"})
    assert "\\ud835\\udc03ana" in bold
    assert Subject(email=EMAIL, name=NAME, domain=DOMAIN).in_text(bold)


def test_rt_i6_folding_keeps_the_whole_word_rule():
    """Erasing "Jo Li" finds "Jo Lí" (the same person key) and still leaves "Jo Lín", "Jo Lin" and
    "Ájo Li", in any normal form: a dropped accent never makes a word boundary or a substring."""
    short = Subject(email="jo.li@forgeworks.example", name="Jo Li", domain=DOMAIN)
    assert short.in_text("Call notes for Jo Lí.")
    assert short.in_text(json.dumps({"n": "Jo Lí"}))
    for other in ("Jo Lín", "Jo Lin", "Ájo Li"):
        for form in ("NFC", "NFD"):
            assert not short.in_text(unicodedata.normalize(form, f"Call notes for {other}"))
    for other in ("Jo Lín", "Jo Lin"):
        assert not short.in_text(json.dumps({"n": other}))
    assert not Subject(email=EMAIL, name="Dana Ré", domain=DOMAIN).in_text(f"Dear {ACCENTED}")
    # a second "word" the fold removes (a bare accent) leaves a first name alone: it matches nothing
    bare = "Dana \N{COMBINING ACUTE ACCENT}"
    assert not Subject(email=EMAIL, name=bare, domain=DOMAIN).in_text(f"Dear {NAME}")


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("Jo Li", unicodedata.normalize("NFD", "Jo Lín")),
        ("Jo Li", "Ájo Li"),
        ("Jo Li", "Best,éJo Li"),
        ("Casey Ren", "Casey Renée"),
        ("Lan Okafor", "Élan Okafor"),
    ],
)
def test_rt_i6_an_escaped_letter_beside_the_name_is_part_of_the_word(name, text):
    """RT-I6 confirming review: the name is searched only in the decoded text, where an escape that
    spells a letter is that letter. Searched as written, an escaped accent or letter beside the name
    read as a word boundary, so erasing "Jo Li" matched the NFD "Jo Lín" that ``json.dumps`` wrote."""
    subject = Subject(email="x.y@forgeworks.example", name=name, domain=DOMAIN)
    blob = json.dumps({"note": text})
    assert "\\u" in blob
    assert not subject.in_text(blob)
    assert not subject.in_text(text)


@pytest.mark.parametrize("placeholder", ["Casey .", "Casey -"])
def test_rt_i6_a_word_with_no_letter_is_not_a_surname(placeholder):
    """A CRM's placeholder for a missing surname leaves a first name alone, which matches nothing;
    ``full_name`` is empty, so the hosted run-table search (which reads it) gets no name either."""
    subject = Subject(email="casey@forgeworks.example", name=placeholder, domain=DOMAIN)
    assert subject.full_name == ""
    assert not subject.in_text(f"Thanks {placeholder} See you on Friday.")


#: A fictional person whose surname opens a sentence (RT-I6 invariant review, 2026-11-16).
OPENER = Subject(email="casey.so@forgeworks.example", name="Casey So", domain=DOMAIN)
#: A first name, a dot, then a sentence that opens with the surname: never the person. The dots
#: compatibility folding makes (an ellipsis, a one-dot leader, a fullwidth stop) end a word too.
SENTENCES = (
    "I met Casey. So we agreed to wait.",
    "Casey\N{HORIZONTAL ELLIPSIS} So it goes.",
    "Thanks, Casey. So, see you on Friday.",
    "Casey\N{ONE DOT LEADER} So we wait.",
    "Casey\N{FULLWIDTH FULL STOP} So we wait.",
)


@pytest.mark.parametrize("text", SENTENCES)
def test_rt_i6_a_dot_still_ends_a_word(text):
    """The person key's fold reads a dot as a space (a name cell holds no sentence); in prose a dot
    ends one, so "Casey. So" is a first name alone, which the erasure never deletes on."""
    assert not OPENER.in_text(text)
    assert not OPENER.in_text(json.dumps({"note": text}))
    assert OPENER.in_text(f"Notes for Casey So. {text}")


def test_rt_i6_a_document_naming_a_first_name_before_a_sentence_is_kept(tmp_path):
    root, log, _storage = _seed(tmp_path)
    folder = root / "acme" / "accounts" / "forgeworks"
    for n, text in enumerate(SENTENCES):
        _office(folder / f"minutes-{n}.docx", "word/document.xml", text)
    _office(folder / "about.docx", "word/document.xml", "Notes for Casey So, VP")
    receipt = erase_files(
        root,
        OPENER,
        workspace_id="local",
        erasure_log=log,
        erasure_id="er-0000000000000002",
        storage=FakeStorage({}),
        storage_prefix="w1/",
        today="2026-11-16",
    )
    assert all((folder / f"minutes-{n}.docx").exists() for n in range(len(SENTENCES)))
    assert not (folder / "about.docx").exists()
    assert len(receipt.deleted_documents) == 1


def test_rt_i6_an_accented_document_and_an_escaped_object_are_deleted_and_listed(tmp_path):
    """Through the real file and storage search: the request has no accents, the document and the
    stored JSON spell the name with them. Both go and the receipt lists both; a document about
    somebody whose surname only starts the same stays."""
    root, log, _storage = _seed(tmp_path)
    deliverables = root / "acme" / "accounts" / "forgeworks"
    _office(deliverables / "accented.docx", "word/document.xml", f"Agenda: {ACCENTED}, VP")
    _office(deliverables / "namesake.docx", "word/document.xml", "Agenda: Dana Rénnerová")
    storage = FakeStorage(
        {"w1/content/acme/exports/attendees.json": json.dumps({"who": ACCENTED}).encode()}
    )
    receipt = _erase(root, log, storage)
    assert not (deliverables / "accented.docx").exists()
    assert (deliverables / "namesake.docx").exists()
    assert keyed_hash.keyed_hash(
        "erasure-receipt-path",
        "acme/accounts/forgeworks/accented.docx",
        scope=keyed_hash.SINGLE_TENANT_SCOPE,
    ) in {d["path_hash"] for d in receipt.deleted_documents}
    assert storage.objects == {} and len(receipt.storage_deleted) == 1
    assert receipt.complete


def test_a_storage_json_object_signed_after_a_newline_is_deleted(tmp_path):
    root, log, _storage = _seed(tmp_path)
    signed = json.dumps({"sig": f"Best,\n{NAME}\n{EMAIL}"}).encode()
    storage = FakeStorage({"w1/content/acme/exports/notes.json": signed})
    receipt = _erase(root, log, storage)
    assert storage.objects == {} and len(receipt.storage_deleted) == 1


ALT = "d.renner@forgeworks.example"


def _alt_ledger_row(root: Path, reason: str) -> None:
    from gtm_core import suppression

    suppression.record(
        suppression_ledger("acme", root),
        [suppression.Suppression(email=ALT, name=NAME, company_domain=DOMAIN, reason=reason)],
    )


def test_every_address_the_erasure_removes_keeps_its_own_hashed_row(tmp_path):
    """Finding 2 of the D8 review: a row removed by name plus domain may hold another address; that
    address must stay suppressed too, on its own, with no name beside it."""
    from gtm_core.suppression import ERASED_REASON, load_suppression_index

    root, log, storage = _seed(tmp_path)
    _csv(
        root / "beta" / "prospects" / "alt.csv",
        [{"email": ALT, "first": "Dana", "last": "Renner", "company_domain": DOMAIN}],
    )
    _alt_ledger_row(root, "contacted-no-reply")
    led = Ledgers(SimpleNamespace(content_root=root), "acme")
    led.append_history({"event": "enrolled", "email": ALT})
    led.append_history({"event": "note"})
    _erase(root, log, storage)
    for company in ("acme", "beta"):
        index = load_suppression_index(company, root)
        assert index.match({"email": ALT}).reason == ERASED_REASON, company
        assert index.match({"email": EMAIL}).reason == ERASED_REASON, company
    assert _no_person(_rows((root / "beta" / "prospects" / "alt.csv").read_bytes()))
    assert all(r.get("email") != ALT for r in led.iter_history())
    text = suppression_ledger("acme", root).read_text(encoding="utf-8").lower()
    assert ALT not in text and EMAIL not in text


def test_an_open_optout_of_another_address_of_the_person_stays_readable(tmp_path):
    from gtm_core.suppression import load_suppression_index

    root, log, storage = _seed(tmp_path)
    _alt_ledger_row(root, "dnc-optout")
    led = Ledgers(SimpleNamespace(content_root=root), "acme")
    led.append_history({"event": "optout_detected", "email": ALT, "snippet": "stop"})
    receipt = _erase(root, log, storage)
    assert [r.get("email") for r in led.iter_history()] == [ALT]
    assert receipt.optouts_left_readable == 1
    held = set(load_suppression_index("acme", root).by_email)
    assert f"e:{ALT}" in held, "the unmirrored opt-out's readable row stays until the mirror lands"


# ── Verify fixes (2026-11-16): nothing is skipped silently ─────────────────────────────────────────


def test_r3_3_a_linked_company_folder_refuses_the_erasure_and_names_it(tmp_path, caplog):
    """R3.3 (A-F3): ``_companies`` dropped a company folder that is a link, so that company kept the
    person and got no kept row while the receipt read complete. The erasure never follows a link;
    it refuses before writing anything, says which folder, and logs an ERROR (the retention sweep's
    rule)."""
    root, log, storage = _seed(tmp_path)
    elsewhere = tmp_path / "drive" / "gamma"
    _csv(elsewhere / "prospects" / "pool.csv", [{"email": EMAIL, "company_domain": DOMAIN}])
    (root / "gamma").symlink_to(elsewhere, target_is_directory=True)
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    with caplog.at_level("ERROR"), pytest.raises(ErasureRefused, match="gamma"):
        _erase(root, log, storage)
    with pytest.raises(ErasureRefused, match="gamma"):
        _erase(root, log, storage, dry_run=True)
    assert {p: p.read_bytes() for p in root.rglob("*") if p.is_file()} == before
    assert not log.exists() and len(storage.objects) == 3
    assert any("gamma" in r.getMessage() for r in caplog.records if r.levelname == "ERROR")


def _not_covered_tree(tmp_path: Path) -> tuple[Path, Path, FakeStorage]:
    root, log, storage = _seed(tmp_path)
    acme = root / "acme"
    (acme / "accounts" / "corrupt.docx").write_bytes(b"PK\x03\x04 not a zip " + EMAIL.encode())
    # an encrypted Office file is an OLE container, not a zip: its text cannot be extracted
    (acme / "accounts" / "locked.pptx").write_bytes(
        b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 64
    )
    copy = acme / "prospects" / ".snapshots" / "history-copy.jsonl"
    copy.write_text(
        json.dumps({"event": "enrolled", "email": EMAIL, "prev_sha256": "0" * 64}) + "\n", "utf-8"
    )
    # a chained copy that does not name the person needs nothing: it is covered
    (acme / "prospects" / ".snapshots" / "other-copy.jsonl").write_text(
        json.dumps({"event": "enrolled", "email": OTHER, "prev_sha256": "0" * 64}) + "\n", "utf-8"
    )
    # a link inside a company folder is never followed, so never checked
    (tmp_path / "elsewhere.csv").write_text(f"email\n{OTHER}\n", "utf-8")
    (acme / "accounts" / "linked.csv").symlink_to(tmp_path / "elsewhere.csv")
    storage.objects["w1/content/acme/exports/broken.docx"] = b"PK\x03\x04 truncated"
    return root, log, storage


def test_r3_15_files_the_erasure_cannot_check_are_reported_not_covered(tmp_path, caplog):
    """R3.15: a corrupt or encrypted document, a chained JSONL copy naming the person, a link and an
    unreadable storage object were skipped silently and the receipt still read complete. Each is now
    named in the receipt as not covered (its company and a keyed hash of its path, never its name),
    with an ERROR, and the receipt does not claim completeness. (A data file the person search cannot
    read refuses the erasure before any write instead: the next test.)"""
    root, log, storage = _not_covered_tree(tmp_path)
    with caplog.at_level("ERROR"):
        receipt = _erase(root, log, storage)
    out = receipt.to_dict()
    scope = keyed_hash.SINGLE_TENANT_SCOPE
    files = (
        "acme/accounts/corrupt.docx",
        "acme/accounts/locked.pptx",
        "acme/accounts/linked.csv",
        "acme/prospects/.snapshots/history-copy.jsonl",
    )
    hashes = {keyed_hash.keyed_hash("erasure-receipt-path", p, scope=scope) for p in files}
    listed = {e["path_hash"] for e in out["not_covered"] if e.get("company") == "acme"}
    assert listed == hashes
    stored = [e for e in out["not_covered"] if "company" not in e]
    assert [e["path_hash"] for e in stored] == [
        keyed_hash.keyed_hash(
            "erasure-receipt-path", "w1/content/acme/exports/broken.docx", scope=scope
        )
    ]
    assert all(e["why"] for e in out["not_covered"])
    assert out["complete"] is False and "not covered" in out["not_covered_note"]
    text = json.dumps(out).lower()
    assert "corrupt" not in text and "broken" not in text and "renner" not in text
    errors = [r for r in caplog.records if r.levelname == "ERROR"]
    assert len(errors) == 5
    assert all(EMAIL not in r.getMessage() and "broken" not in r.getMessage() for r in errors)
    # the rest of the erasure still finished, and a clean tree reads complete
    assert receipt.counts["documents"] == 2
    clean_root, clean_log, _storage = _seed(tmp_path / "clean")
    clean = _erase(clean_root, clean_log, FakeStorage({}))
    assert clean.to_dict()["complete"] is True and clean.not_covered == []


def test_r3_15_the_command_says_so_and_exits_non_zero(tmp_path, monkeypatch, capsys):
    from gtm_core import erasure, paths

    root, _log, _storage = _not_covered_tree(tmp_path)
    monkeypatch.setattr(paths, "resolve_erasure_log", lambda ws: tmp_path / "e" / ws / "log.jsonl")
    argv = ["erase-contact", "--workspace", "local", "--email", EMAIL, "--content-root", str(root)]
    assert erasure._cli(argv) == 2
    captured = capsys.readouterr()
    assert json.loads(captured.out)["complete"] is False
    assert "not covered" in captured.err and "er-" in captured.err


UNREADABLE_DATA = {
    "bad-gz": ("acme/prospects/.archive/broken.csv.gz", b"\x1f\x8b not gzip"),
    "bad-json": ("acme/prospects/broken.json", b'{"email": "x@quarry.example", '),
    "torn-jsonl-line": ("acme/prospects/partly.jsonl", b'{"email": "x@quarry.example"}\n{torn\n'),
}


@pytest.mark.parametrize("kind", sorted(UNREADABLE_DATA))
def test_a_data_file_the_person_search_cannot_read_refuses_before_any_write(tmp_path, caplog, kind):
    """Review of 9a7987ad, finding 1: the search for the person's other addresses skipped a file it
    could not read, so an address in it got no kept row, and the sweep then failed on it after the
    kept rows were written. The search now refuses the erasure first, naming the file by its company
    and a keyed hash of its path (never its name), and nothing is written."""
    root, log, storage = _seed(tmp_path)
    rel, data = UNREADABLE_DATA[kind]
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_bytes(data)
    digest = keyed_hash.keyed_hash(
        "erasure-receipt-path", rel, scope=keyed_hash.SINGLE_TENANT_SCOPE
    )
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    with caplog.at_level("ERROR"), pytest.raises(ErasureRefused) as refused:
        _erase(root, log, storage)
    assert "acme" in str(refused.value) and digest in str(refused.value)
    assert Path(rel).name not in str(refused.value)
    assert {p: p.read_bytes() for p in root.rglob("*") if p.is_file()} == before
    assert not log.exists() and len(storage.objects) == 3
    assert any(digest in r.getMessage() for r in caplog.records if r.levelname == "ERROR")


def test_every_error_path_of_the_command_prints_the_erasure_id(tmp_path, monkeypatch, capsys):
    """A refusal, and a failure the job did not foresee, both print the id to resume with."""
    import re

    from gtm_core import erasure, paths

    root, _log, _storage = _seed(tmp_path)
    monkeypatch.setattr(paths, "resolve_erasure_log", lambda ws: tmp_path / "e" / ws / "log.jsonl")
    argv = ["erase-contact", "--workspace", "local", "--email", EMAIL, "--content-root", str(root)]
    rel, data = UNREADABLE_DATA["bad-gz"]
    (root / rel).write_bytes(data)
    assert erasure._cli(argv) == 2
    assert re.search(r"erasure id: er-[0-9a-f]{16}", capsys.readouterr().err)
    (root / rel).unlink()

    def _boom(*_a, **_k):
        raise OSError("disk went away")

    monkeypatch.setattr(erasure, "sweep_tree", _boom)
    assert erasure._cli(argv) == 1
    err = capsys.readouterr().err
    assert re.search(r"erasure id: er-[0-9a-f]{16}", err) and "OSError" in err


def _run_concurrent_write_during_rewritten(monkeypatch, target_name: str, writer_fn):
    import threading

    from gtm_core import erasure_files

    orig = erasure_files._rewritten
    done = threading.Event()
    errors: list[BaseException] = []
    started = False
    threads: list[threading.Thread] = []

    def _run():
        try:
            writer_fn()
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            done.set()

    def _hook(name: str, text: str, subject: Subject):
        nonlocal started
        res = orig(name, text, subject)
        if not started and name == target_name:
            started = True
            t = threading.Thread(target=_run)
            threads.append(t)
            t.start()
            done.wait(timeout=0.5)
        return res

    monkeypatch.setattr(erasure_files, "_rewritten", _hook)
    return errors, threads


@pytest.mark.parametrize("writer_kind", ["outcomes", "signal_obs", "signal_sources"])
def test_a_row_appended_during_the_sweep_is_kept(tmp_path, monkeypatch, writer_kind):
    """LW-T6a (PRD-091 LW-R6): concurrent append during sweep waits and lands in rewritten file."""
    root, log, storage = _seed(tmp_path)
    profile_url = f"https://{DOMAIN}/people/dana"
    subject = Subject(email=EMAIL, name=NAME, domain=DOMAIN, profile_url=profile_url)

    if writer_kind == "outcomes":
        from gtm_core import outcomes

        path = outcomes.outcomes_path(root, "acme")
        outcomes.append_outcome(
            root, "acme", {"channel": "email", "outcome": "reply", "ref": EMAIL}
        )
        outcomes.append_outcome(root, "acme", {"channel": "email", "outcome": "sent", "ref": OTHER})
        errors, threads = _run_concurrent_write_during_rewritten(
            monkeypatch,
            "outcomes.jsonl",
            lambda: outcomes.append_outcome(
                root,
                "acme",
                {"channel": "email", "outcome": "reply", "ref": "fresh@halyards.example"},
            ),
        )
        erase_files(
            root,
            subject,
            workspace_id="local",
            erasure_log=log,
            erasure_id="er-0000000000000001",
            storage=storage,
            storage_prefix="w1/",
            today="2026-11-15",
        )
        for t in threads:
            t.join(timeout=5.0)
        assert not errors
        refs = [json.loads(line)["ref"] for line in path.read_text(encoding="utf-8").splitlines()]
        assert refs == [OTHER, "fresh@halyards.example"]
    elif writer_kind == "signal_obs":
        from gtm_core.signal_obs import observations as obs

        monkeypatch.setenv("GTM_SIGNAL_SOURCES_ENABLED", "1")
        shard_dir = root / "acme" / "prospects" / "observations"
        shard_name = "pat.r1-2026-11.jsonl"
        rec_dana = obs.make_observation(
            kind="source_member",
            product="alpha",
            source_id="src-1",
            source_url=profile_url,
            capture_sha256="a" * 64,
            account_key=DOMAIN,
            observed="2026-11-15",
            observed_basis="first_seen_in_capture",
            role="buyer",
            premise_at_write="listed",
            writer="pat.r1",
        )
        rec_other = obs.make_observation(
            kind="source_member",
            product="alpha",
            source_id="src-1",
            source_url="https://halyards.example/other",
            capture_sha256="b" * 64,
            account_key="halyards.example",
            observed="2026-11-15",
            observed_basis="first_seen_in_capture",
            role="buyer",
            premise_at_write="listed",
            writer="pat.r1",
        )
        rec_new = obs.make_observation(
            kind="source_member",
            product="alpha",
            source_id="src-1",
            source_url="https://halyards.example/concurrent",
            capture_sha256="c" * 64,
            account_key="halyards.example",
            observed="2026-11-15",
            observed_basis="first_seen_in_capture",
            role="buyer",
            premise_at_write="listed",
            writer="pat.r1",
        )
        shard = obs.append(shard_dir, shard_name, [rec_dana, rec_other])
        new_line = json.dumps(rec_new, ensure_ascii=False, sort_keys=True) + "\n"
        errors, threads = _run_concurrent_write_during_rewritten(
            monkeypatch,
            shard_name,
            lambda: obs.append_lines(shard, new_line),
        )
        erase_files(
            root,
            subject,
            workspace_id="local",
            erasure_log=log,
            erasure_id="er-0000000000000001",
            storage=storage,
            storage_prefix="w1/",
            today="2026-11-15",
        )
        for t in threads:
            t.join(timeout=5.0)
        assert not errors
        urls = [
            json.loads(line)["source_url"]
            for line in shard.read_text(encoding="utf-8").splitlines()
        ]
        assert urls == ["https://halyards.example/other", "https://halyards.example/concurrent"]
    else:
        from gtm_core import signal_sources

        sources_dir = root / "acme" / "sources"
        signal_sources.store_capture(
            profile_url,
            "Dana capture",
            sources_dir=sources_dir,
            tool="firecrawl",
            fetched_at="2026-11-18T10:00:00Z",
        )
        signal_sources.store_capture(
            "https://halyards.example/old",
            "Old bystander",
            sources_dir=sources_dir,
            tool="firecrawl",
            fetched_at="2026-11-18T10:00:01Z",
        )
        errors, threads = _run_concurrent_write_during_rewritten(
            monkeypatch,
            "sources.jsonl",
            lambda: signal_sources.store_capture(
                "https://halyards.example/new-capture",
                "New capture during sweep",
                sources_dir=sources_dir,
                tool="firecrawl",
                fetched_at="2026-11-18T10:05:00Z",
            ),
        )
        erase_files(
            root,
            subject,
            workspace_id="local",
            erasure_log=log,
            erasure_id="er-0000000000000001",
            storage=storage,
            storage_prefix="w1/",
            today="2026-11-15",
        )
        for t in threads:
            t.join(timeout=5.0)
        assert not errors
        for fname in ("index.jsonl", "sources.jsonl"):
            urls = [
                json.loads(line)["url_norm"]
                for line in (sources_dir / fname).read_text(encoding="utf-8").splitlines()
            ]
            assert "https://halyards.example/old" in urls
            assert "https://halyards.example/new-capture" in urls
            assert profile_url not in urls


def test_the_sweep_takes_the_append_lock_inside_the_profile_lock(tmp_path, monkeypatch):
    """LW-T6b (PRD-091 LW-R6, §2.1): profile_lock wraps held(path); append_only never imports locks."""
    import ast
    import contextlib

    from gtm_core import append_only, erasure_files, locks, outcomes

    for mod_rel in ("gtm_core/append_only.py", "gtm_core/ledger_lock.py"):
        tree = ast.parse((REPO / mod_rel).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                assert all("locks" not in a.name for a in node.names), mod_rel
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert "locks" not in node.module, mod_rel

    root, log, storage = _seed(tmp_path)
    outcomes.append_outcome(root, "acme", {"channel": "email", "outcome": "reply", "ref": EMAIL})
    events: list[tuple[str, str]] = []
    orig_profile_lock = locks.profile_lock
    orig_held = append_only.held

    @contextlib.contextmanager
    def _spy_profile(content_root, profile, **kw):
        events.append(("enter_profile", profile))
        try:
            with orig_profile_lock(content_root, profile, **kw) as p:
                yield p
        finally:
            events.append(("exit_profile", profile))

    @contextlib.contextmanager
    def _spy_held(path, **kw):
        events.append(("enter_held", Path(path).name))
        try:
            with orig_held(path, **kw) as w:
                yield w
        finally:
            events.append(("exit_held", Path(path).name))

    monkeypatch.setattr(locks, "profile_lock", _spy_profile)
    monkeypatch.setattr(append_only, "held", _spy_held)
    if hasattr(erasure_files, "held"):
        monkeypatch.setattr(erasure_files, "held", _spy_held)

    _erase(root, log, storage)

    assert ("enter_held", "outcomes.jsonl") in events
    p_enter = events.index(("enter_profile", "acme"))
    h_enter = events.index(("enter_held", "outcomes.jsonl"))
    h_exit = events.index(("exit_held", "outcomes.jsonl"))
    p_exit = events.index(("exit_profile", "acme"))
    assert p_enter < h_enter < h_exit < p_exit


def test_data_file_locks_are_taken_in_the_stated_order(tmp_path, monkeypatch):
    """LW-T6c (PRD-091 §2.1): only chained->erasure-log nests; sources.jsonl locks index.jsonl."""
    import contextlib
    import threading

    from gtm_core import append_only, erasure_ledgers, ledger_lock, outcomes, signal_sources

    root, log, storage = _seed(tmp_path)
    outcomes.append_outcome(root, "acme", {"channel": "email", "outcome": "reply", "ref": EMAIL})
    sources_dir = root / "acme" / "sources"
    signal_sources.store_capture(
        f"https://{DOMAIN}/people/dana",
        "Dana capture",
        sources_dir=sources_dir,
        tool="firecrawl",
        fetched_at="2026-11-18T10:00:00Z",
    )

    state = threading.local()
    nested_pairs: list[tuple[str, str]] = []
    locked_names: list[str] = []
    orig_locked = ledger_lock.locked_ledger

    @contextlib.contextmanager
    def _spy_locked(path, **kw):
        stack: list[str] = getattr(state, "stack", [])
        state.stack = stack
        name = Path(path).name
        locked_names.append(name)
        for outer in stack:
            nested_pairs.append((outer, name))
        stack.append(name)
        try:
            with orig_locked(path, **kw) as fh:
                yield fh
        finally:
            stack.pop()

    monkeypatch.setattr(ledger_lock, "locked_ledger", _spy_locked)
    monkeypatch.setattr(append_only, "locked_ledger", _spy_locked)
    monkeypatch.setattr(erasure_ledgers, "locked_ledger", _spy_locked)

    _erase(root, log, storage)
    signal_sources.store_capture(
        "https://halyards.example/post",
        "Post capture",
        sources_dir=sources_dir,
        tool="firecrawl",
        fetched_at="2026-11-18T10:05:00Z",
    )
    signal_sources.prune(sources_dir, older_than_days=0, apply=True)

    assert ("dispatch-intents.jsonl", "erasure-log.jsonl") in nested_pairs
    assert all(
        outer in {"dispatch-intents.jsonl", "history.jsonl"} and inner == "erasure-log.jsonl"
        for outer, inner in nested_pairs
    ), nested_pairs
    assert "index.jsonl" in locked_names
    assert "sources.jsonl" not in locked_names


def test_the_sweep_lock_reads_only_never_creates_and_names_what_it_cannot_lock(
    tmp_path, monkeypatch
):
    """LW-T6d (PRD-091 LW-R6): 0444 .jsonl rewritten, vanished not recreated, timed-out not_covered."""
    import stat

    from gtm_core import erasure_files, ledger_lock

    # 1 & 2: 0444 .jsonl is rewritten cleanly, and a file unlinked mid-walk is never recreated.
    root, log, storage = _seed(tmp_path / "ro_and_vanished")
    ro = root / "acme" / "prospects" / "readonly.jsonl"
    ro.write_text(
        json.dumps({"email": EMAIL}) + "\n" + json.dumps({"email": OTHER}) + "\n",
        encoding="utf-8",
    )
    ro.chmod(0o444)
    vanished = root / "acme" / "prospects" / "vanished.jsonl"
    vanished.write_text(json.dumps({"email": OTHER}) + "\n", encoding="utf-8")

    orig_walk = erasure_files._walk

    def _unlink_after_walk(folder, links=None):
        for p in orig_walk(folder, links):
            if links is not None and p == vanished and vanished.exists():
                vanished.unlink()
            yield p

    monkeypatch.setattr(erasure_files, "_walk", _unlink_after_walk)
    receipt1 = _erase(root, log, storage)
    assert [json.loads(x)["email"] for x in ro.read_text(encoding="utf-8").splitlines()] == [OTHER]
    assert stat.S_IMODE(ro.stat().st_mode) == 0o444
    assert not vanished.exists()
    assert receipt1.to_dict()["complete"] is True

    # 3: timed-out lock names busy.jsonl in not_covered and still erases subsequent files.
    monkeypatch.undo()
    monkeypatch.setenv(keyed_hash.MASTER_ENV, "k" * 48)
    root2, log2, storage2 = _seed(tmp_path / "busy")
    busy = root2 / "acme" / "prospects" / "a-busy.jsonl"
    busy.write_text(json.dumps({"email": OTHER}) + "\n", encoding="utf-8")
    also = root2 / "acme" / "prospects" / "z-also.jsonl"
    also.write_text(
        json.dumps({"email": EMAIL}) + "\n" + json.dumps({"email": OTHER}) + "\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(ledger_lock, "LOCK_WAIT_SECONDS", 0.1)

    holder = subprocess.Popen(
        [
            sys.executable,
            "-c",
            (
                "import fcntl, sys; "
                "fh = open(sys.argv[1], 'rb'); "
                "fcntl.flock(fh.fileno(), fcntl.LOCK_EX); "
                "print('LOCKED', flush=True); "
                "sys.stdin.read()"
            ),
            str(busy),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout is not None and holder.stdout.readline().strip() == "LOCKED"
        receipt2 = _erase(root2, log2, storage2)
    finally:
        if holder.stdin is not None:
            holder.stdin.close()
        holder.wait(timeout=5)

    out2 = receipt2.to_dict()
    busy_hash = keyed_hash.keyed_hash(
        "erasure-receipt-path",
        "acme/prospects/a-busy.jsonl",
        scope=keyed_hash.SINGLE_TENANT_SCOPE,
    )
    assert out2["complete"] is False
    assert [e["path_hash"] for e in out2["not_covered"]] == [busy_hash]
    assert "locked" in out2["not_covered"][0]["why"].lower()
    assert [json.loads(x)["email"] for x in also.read_text(encoding="utf-8").splitlines()] == [
        OTHER
    ]


def test_sweep_tree_erases_legacy_sources_jsonl_without_index(tmp_path):
    """Legacy sources.jsonl-only dir (no index.jsonl) falls back to locking sources.jsonl."""
    from gtm_core.erasure_files import sweep_tree
    from gtm_core.erasure_subject import Receipt

    root = tmp_path / "content"
    sources_dir = root / "acme" / "sources"
    sources_dir.mkdir(parents=True)
    sources_file = sources_dir / "sources.jsonl"
    profile_url = f"https://{DOMAIN}/people/dana"
    bystander_url = "https://halyards.example/other"
    rows = [
        {"url_norm": profile_url, "email": EMAIL, "sha256": "a" * 64, "tool": "firecrawl"},
        {"url_norm": bystander_url, "email": OTHER, "sha256": "b" * 64, "tool": "firecrawl"},
    ]
    sources_file.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
        encoding="utf-8",
    )
    assert not (sources_dir / "index.jsonl").exists()

    subject = Subject(email=EMAIL, name=NAME, domain=DOMAIN, profile_url=profile_url)
    receipt = Receipt(
        erasure_id="er-0000000000000001",
        workspace_id="local",
        dry_run=False,
        hash_scope=keyed_hash.SINGLE_TENANT_SCOPE,
    )
    sweep_tree(root / "acme", subject, receipt, root)

    assert receipt.not_covered == []
    remaining = [json.loads(line) for line in sources_file.read_text(encoding="utf-8").splitlines()]
    assert [r["url_norm"] for r in remaining] == [bystander_url]
    assert not (sources_dir / "index.jsonl").exists()
