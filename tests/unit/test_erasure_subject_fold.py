"""The structured person-name fold (PRD-106 ``PC-R7``, test plan ``PC-T7``).

``gtm_core.erasure_fold.fold_structured_person_name`` is the Python twin of ``V113``'s
``IMMUTABLE`` SQL function ``fold_person_search(TEXT)``. These are the pure-Python cases; the
agreement between the two folds — the only real proof that the indexed ``tenant_people`` lookup and
the Python-built redaction patterns are looking for the same person — is
``tests/backend/test_erasure_name_fold_live.py``, which calls the SQL function over every input
below.

Every name here is fictional (``.example``), as ``tests/lint/pii_check.py`` requires: this suite
handles the names of people, so a real one in a test would be third-party PII outside ``profiles/``
and ``content/`` (§R9).
"""

from __future__ import annotations

import pytest

from gtm_core.erasure_fold import (
    NAME_LEAD,
    fold_for_search,
    fold_structured_person_name,
    name_search_pattern,
    probe_spellings,
)
from gtm_core.erasure_subject import Subject, _fold_text

# (raw spelling, the one folded value every spelling of this person reaches)
ORACLE: tuple[tuple[str | None, str], ...] = (
    ("Siobhan O'Brien", "siobhan o'brien"),
    ("Siobhán O’Brien", "siobhan o'brien"),  # curly apostrophe, precomposed á
    ("Siobha\u0301n O'Brien", "siobhan o'brien"),  # the same á decomposed
    ("Dana Renner", "dana renner"),
    ("Dana\u00adRenner\u2122", "dana renner"),  # soft hyphen + trade mark
    ("Dana\u200bRenner", "dana renner"),  # zero-width space
    ("Lukas Weiss", "lukas weiss"),
    ("Lukas Weiß", "lukas weiss"),  # ß -> ss
    ("Lukas\u1e9e", "lukasss"),  # capital sharp s (U+1E9E) -> ss too (SQL-M5)
    ("LUKAS WEI\u1e9e", "lukas weiss"),  # all-caps sharp s matches lowercase fold (SQL-M5)
    ("Dana M Renner", "dana m renner"),
    ("Dana M. Renner", "dana m renner"),  # an initial's dot
    ("  Lukas   Weiss  ", "lukas weiss"),  # whitespace runs
    ("Anna\u2011Marie Hof", "anna-marie hof"),  # non-breaking hyphen -> hyphen
    ("Ｄａｎａ Ｒｅｎｎｅｒ", "dana renner"),  # fullwidth, NFKD's job
    (None, ""),
    ("", ""),
)


@pytest.mark.parametrize(("raw", "want"), ORACLE)
def test_the_fold_reaches_one_value_from_every_spelling(raw: str | None, want: str) -> None:
    assert fold_structured_person_name(raw) == want


def test_the_invisible_characters_become_a_separator_not_nothing() -> None:
    """The deliberate deviation from ``PC-R7``'s prose, recorded in ``V113``'s header.

    ``PC-T7`` requires erasing ``"Dana Renner"`` to reach a stored ``"Dana\\u00adRenner\\u2122"``.
    Deleting the invisible characters folds that to ``"danarenner"``, which never equals
    ``"dana renner"``, so the row survives the deletion request — the evasion the step exists to
    defeat would still work."""
    assert fold_structured_person_name("Dana\u00adRenner\u2122") == "dana renner"
    assert fold_structured_person_name("Dana\u200cRenner") == "dana renner"
    assert fold_structured_person_name("Dana\u200dRenner") == "dana renner"
    assert fold_structured_person_name("Dana\u2060Renner") == "dana renner"
    assert fold_structured_person_name("Dana\ufeffRenner") == "dana renner"
    assert fold_structured_person_name("Dana\u00aeRenner") == "dana renner"


def test_a_null_or_empty_name_folds_to_the_empty_string_not_to_none() -> None:
    """``tenant_people.name`` is nullable, and the SQL fold coalesces; the Python one must too, or a
    ``NULL`` name would compare against ``None`` and match nothing."""
    assert fold_structured_person_name(None) == ""
    assert fold_structured_person_name("") == ""
    assert fold_structured_person_name("   \u200b\u00ad  ") == ""


def test_the_search_fold_keeps_every_dot_the_name_fold_does_not() -> None:
    """``fold_for_search`` is the fold behind a redaction pattern, which runs over PROSE."""
    assert fold_structured_person_name("Dana M. Renner") == "dana m renner"
    assert fold_for_search("Dana M. Renner") == "dana m. renner"
    assert fold_for_search("Casey. So") == "casey. so"


# ── the tolerant search pattern ────────────────────────────────────────────────────────────────────


def test_the_pattern_is_empty_for_anything_that_is_not_a_full_name() -> None:
    """A first name alone is no identity: searching prose for it redacts strangers."""
    assert name_search_pattern("Dana") == ""
    assert name_search_pattern("") == ""
    assert name_search_pattern(None) == ""


@pytest.mark.parametrize(
    ("erased", "stored"),
    [
        ("Siobhan O'Brien", "Siobhan O'Brien"),
        ("Siobhan O'Brien", "Siobhán O’Brien"),  # PC-T7: the accented, curly-apostrophe spelling
        ("Siobhan O'Brien", "met Siobha\u0301n O\u2019Brien at the pilot review"),
        ("Dana Renner", "Dana\u00adRenner\u2122"),  # PC-T7: soft hyphen and trade mark
        ("Dana Renner", "Dana\u200bRenner"),
        ("Lukas Weiss", "Lukas Weiß"),  # PC-T7: ß
        ("Lukas Weiß", "Lukas Weiss"),  # and the other way round
        ("Dana M Renner", "Dana M. Renner"),  # PC-T7: the initial's dot
        ("Dana M Renner", "Dana M.Renner"),
        ("Anna-Marie Hof", "Anna\u2011Marie Hof"),
        ("Dana Renner", "dana   renner"),
    ],
)
def test_the_pattern_finds_a_stored_spelling_of_the_name_being_erased(
    erased: str, stored: str
) -> None:
    assert _finds(erased, stored), (erased, stored)


@pytest.mark.parametrize(
    ("erased", "stored"),
    [
        ("Casey So", "I met Casey. So we agreed"),  # PC-T7's negative: a sentence's full stop
        ("Casey So", "Casey. So"),
        ("Casey So", "Casey Soren"),  # a longer surname is somebody else
        ("Dana Renner", "Dana R. Sterling"),  # PC-T7's negative: a different person
        ("Dana Renner", "Dana Renners"),
        ("Jo Li", "Jo Lin"),  # D8 re-review finding 2, still holding under the tolerant pattern
        ("Siobhan O'Brien", "Siobhan Obrien"),  # an apostrophe is not optional
        ("Anna-Marie Hof", "Anna Marie Hof"),  # a hyphen is not a separator
        ("Lukas Weiss", "Lukas Weis"),
    ],
)
def test_the_pattern_leaves_a_different_person_or_a_sentence_alone(
    erased: str, stored: str
) -> None:
    assert not _finds(erased, stored), (erased, stored)


def _finds(erased: str, stored: str) -> bool:
    """What both callers do with the pattern: :data:`NAME_LEAD` in front of it, case-blind.

    The pattern carries its own trailing word boundary, because that one has to know about
    combining marks and is therefore the same in both engines; the lead is a separate name so a
    caller that also searches addresses can keep its own."""
    import re

    pattern = name_search_pattern(erased)
    if not pattern:
        return False
    return re.search(f"{NAME_LEAD}{pattern}", stored, re.IGNORECASE) is not None


def test_the_pattern_is_the_same_syntax_both_engines_accept() -> None:
    """One builder serves ``backend.services.erasure``'s ``regexp_replace`` and
    ``Subject.in_text``. A construct Postgres' advanced regular expressions do not have — a
    capturing group, a possessive quantifier, a Python-only escape — would break one of the two,
    and the database and the files would then disagree about who was erased. ``re`` compiling it is
    the Python half of that; the live tier's ``regexp_matches`` call is the Postgres half."""
    import re

    pattern = name_search_pattern("Dana M. Renner")
    assert re.compile(pattern)
    groups = [at for at in range(len(pattern)) if pattern.startswith("(", at)]
    assert all(pattern[at : at + 3] in ("(?:", "(?!") for at in groups), "no capturing group"
    assert "(?<" not in pattern.replace(NAME_LEAD, ""), "no lookbehind but the shared lead"
    assert "{" not in pattern.replace("]{", "").replace("{2}", "").replace("{4}", "")


def test_the_word_boundaries_count_a_combining_mark_as_part_of_a_word() -> None:
    """RT-I6, still holding under the tolerant pattern: NFD spells "Ájo Li" as ``A`` + ``U+0301`` +
    ``jo Li``, and a boundary that saw only ``\\w`` would read that accent as a word edge and let
    erasing "Jo Li" redact a stranger's name."""
    import unicodedata

    nfd = unicodedata.normalize("NFD", "Call notes for Ájo Li")
    assert not _finds("Jo Li", nfd)
    assert not _finds("Jo Li", unicodedata.normalize("NFD", "Call notes for Jo Lín"))
    assert _finds("Jo Li", unicodedata.normalize("NFD", "Call notes for Jo Lí."))


def test_probe_spellings_reverses_the_one_expansion_the_fold_performs() -> None:
    """A tombstone holds a digest and no name, so a pre-``PRD-106`` digest of ``"Lukas Weiß"`` is
    only reachable from ``"Lukas Weiss"`` by enumerating the ``ss`` -> ``ß`` the fold did."""
    assert probe_spellings("Lukas Weiss") == ["Lukas Weiss", "Lukas Weiß"]
    assert probe_spellings("Lukas Weiß") == ["Lukas Weiß"]
    assert probe_spellings("Dana Renner") == ["Dana Renner"]
    assert len(probe_spellings("ss " * 12)) <= 2**4 + 1, "the enumeration is bounded"


# ── the prose-safety invariant the tolerant pattern must not undo ─────────────────────────────────


def test_fold_text_still_keeps_a_sentence_dot() -> None:
    """``PC-T7``'s negative rests on this, and it is the reason the tolerant pattern puts its
    dot-as-separator rule in :func:`gtm_core.erasure_fold._separator_pattern` (between name tokens,
    after a single letter) rather than in the fold (which would erase every sentence end)."""
    assert _fold_text("I met Casey. So we agreed") == "i met casey. so we agreed"
    assert _fold_text("Dana M. Renner") == "dana m. renner"


def test_the_subject_search_finds_the_spellings_pc_t7_names() -> None:
    subject = Subject(email="dana.renner@forgeworks.example", name="Dana Renner")
    for stored in ("Dana Renner", "Dana\u00adRenner\u2122", "Dana\u200bRenner", "DANA  RENNER"):
        assert subject.in_text(f"a note about {stored} from the pilot"), stored


def test_the_subject_search_leaves_a_sentence_and_a_namesake_alone() -> None:
    casey = Subject(email="casey.so@forgeworks.example", name="Casey So")
    assert not casey.in_text("I met Casey. So we agreed")
    dana = Subject(email="dana.renner@forgeworks.example", name="Dana Renner")
    assert not dana.in_text("Dana R. Sterling replied to the sequence")
    assert not dana.in_text("Dana Renners is a different person entirely")
