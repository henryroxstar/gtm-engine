"""The structured person-name fold, and the tolerant name pattern built from it (PRD-106 ``PC-R7``).

Two homes hold this fold, and they must agree: this module, and the ``IMMUTABLE`` SQL function
``fold_person_search(TEXT)`` that ``V110`` adds. The SQL one drives the indexed ``tenant_people``
lookup (its ``name_folded`` column is the same function's output, kept by a trigger); this one builds
the redaction patterns for the run tables and the on-disk person search. ``V110``'s header states the
pipeline step by step; :func:`fold_structured_person_name` is its Python twin, and
``tests/backend/test_erasure_name_fold_live.py`` runs both over the same inputs against a real
Postgres, because a drift between them is a silent miss: one side finds the person, the other does
not, and the erasure still reports itself complete.

**A deliberate deviation from ``PC-R7``'s prose.** ``PC-R7`` says the invisible characters are
"stripped". They are turned into a SEPARATOR instead, on both sides, because ``PC-T7`` is the oracle
and requires erasing ``"Dana Renner"`` to reach a stored ``"Dana\\u00adRenner\\u2122"``: deletion
folds that to ``"danarenner"``, which never equals ``"dana renner"``. A separator also defeats the
evasion the step exists to defeat — inserting a zero-width space to split a stored name no longer
hides it. ``V110``'s header records the same decision, so the two cannot drift apart in intent.

**What this module is NOT.** It is not the suppression fold. ``gtm_core.suppression.model._fold_name``
built every ``person_hash`` already written to a tombstone and does not change; :func:`fold_for_probe`
spells out the relationship the two folds have where a probe needs both.

Standard library only, and no import of ``backend`` or ``agent``, so the module stays OSS-carvable
(``gtm_core/gating.toml``'s carve boundary).
"""

from __future__ import annotations

import re
import unicodedata

__all__ = [
    "COMBINING_MARKS",
    "NAME_LEAD",
    "fold_structured_person_name",
    "fold_for_probe",
    "fold_for_search",
    "name_search_pattern",
    "probe_spellings",
]

#: ``U+00DF`` -> ``"ss"``, spelled out because nothing else in the pipeline does it: NFKD leaves
#: ``ß`` alone, ``"ß".lower()`` leaves it alone, and only ``"ß".casefold()`` expands it — a fold
#: built on ``casefold`` would also rewrite ``"ﬀ"`` and every other special-casing character, so
#: the one expansion this fold wants is the one it names.
_SHARP_S = "\u00df"

#: ``U+1E9E`` -> ``"ss"`` too, and BOTH have to be replaced before :meth:`str.lower` runs rather
#: than after (PR #961 audit SQL-M5). ``"ẞ".lower()`` is ``"ß"``, so a pipeline that expanded only
#: the small form folded an ALL-CAPS ``"LUKAS WEIẞ"`` — what an uppercase name field or a
#: shout-cased CRM export holds — to ``"lukas weiß"``, while its ``"Lukas Weiß"`` twin folded to
#: ``"lukas weiss"``. Two spellings of one person, two different folds, and the erasure request
#: that named the uppercase one missed the row. A scan of all 1,114,112 code points found exactly
#: two that reach a ``U+00DF`` through ``lower()`` + NFKD + mark-stripping — ``U+00DF`` itself and
#: ``U+1E9E`` — so naming both is complete, and doing it before ``lower()`` also makes the fold
#: independent of whatever the database collation does with case.
_CAPITAL_SHARP_S = "\u1e9e"

#: One-for-one replacements applied BEFORE NFKD. NFKD would rewrite ``U+2122`` into ``"TM"``, and
#: ``PC-T7`` requires ``"Dana\\u00adRenner\\u2122"`` to fold to ``"dana renner"``, not to
#: ``"dana renner tm"`` — so the marks a CRM appends to a name field become a separator first.
#:
#: ``U+0085``, ``U+1680``, ``U+2028``, ``U+2029`` and ``U+001C``..``U+001F`` are here because they
#: are the separators :meth:`str.split` honours that NFKD does NOT decompose and that a Postgres
#: ``\\s`` (locale ``[[:space:]]``) does not match. Listing them on both sides makes the two folds
#: agree by construction instead of by accident of NFKD coverage and database locale — and a
#: disagreement here is a silent miss on an erasure path.
_TRANSLATE = str.maketrans(
    {
        "\u2018": "'",  # left single quotation mark
        "\u2019": "'",  # right single quotation mark — the apostrophe a word processor types
        "\u2011": "-",  # non-breaking hyphen
        "\u00ad": " ",  # soft hyphen
        "\u200b": " ",  # zero-width space
        "\u200c": " ",  # zero-width non-joiner
        "\u200d": " ",  # zero-width joiner
        "\u2060": " ",  # word joiner
        "\ufeff": " ",  # zero-width no-break space / BOM
        "\u2122": " ",  # trade mark sign
        "\u00ae": " ",  # registered sign
        "\u0085": " ",  # next line
        "\u1680": " ",  # ogham space mark
        "\u2028": " ",  # line separator
        "\u2029": " ",  # paragraph separator
        "\u001c": " ",  # file separator
        "\u001d": " ",  # group separator
        "\u001e": " ",  # record separator
        "\u001f": " ",  # unit separator
    }
)

#: The combining-mark ranges a word boundary in :func:`name_search_pattern` counts as part of the
#: word. Public because a caller that writes its own boundary needs the same ranges in it (see
#: :data:`_NAME_TRAIL`). Written as LITERAL characters, not escapes, because this string is spliced
#: into a pattern that a Postgres advanced regular expression has to accept too — and Postgres ARE
#: has no ``\u`` escape, which is why ``V113``'s SQL writes its own list as ``E'...'`` string escapes
#: that the SQL parser turns into characters before the regex engine sees them.
#:
#: This is deliberately NARROWER than the set :func:`_strip_marks` drops (see :data:`_MARK_BLOCKS`).
#: The two answer different questions — "is this character part of the word?" versus "does this
#: character survive the fold?" — and widening this one is a change to the redaction PATTERN, whose
#: consumers are ``backend.services.erasure`` and ``gtm_core.erasure_subject``, not to the fold.
COMBINING_MARKS = "\u0300-\u036f\u1ab0-\u1aff\u1dc0-\u1dff\u20d0-\u20f0\ufe20-\ufe2f"

#: The five contiguous blocks :func:`_strip_marks` drops wholesale, on top of every code point with a
#: non-zero canonical combining class. They are blocks Unicode reserves for combining marks, so they
#: also cover the code points inside them that are still unassigned or that carry a combining class
#: of zero (``U+034F`` COMBINING GRAPHEME JOINER, ``U+20DD``..``U+20E0``, ``U+20E2``..``U+20E4``,
#: ``U+1ABE``, ``U+1ACF``..``U+1AFF``): an invisible character that survives a fold is a way to hide
#: a name from erasure, so the block goes, not just the assigned marks in it.
#:
#: ``V113``'s SQL bracket expression is the union of this and the non-zero-combining-class set —
#: 980 code points in 188 ranges — and ``tests/contracts/test_erasure_fold_sql_parity.py`` recomputes
#: that union and fails if the SQL is not exactly it. Before that, the SQL listed only these five
#: blocks and Python dropped every non-zero-class code point in Unicode, so 675 code points folded
#: away here and survived there: ``fold_person_search('Avi\u0599')`` answered ``'avi\u0599'`` where
#: this answered ``'avi'``, and since ``erasure_sql._PEOPLE_BY_NAME`` binds THIS fold of the needle
#: against the SQL fold stored in ``tenant_people.name_folded``, every such row survived a deletion
#: request while the receipt still said complete.
_MARK_BLOCKS = (
    (0x0300, 0x036F),
    (0x1AB0, 0x1AFF),
    (0x1DC0, 0x1DFF),
    (0x20D0, 0x20F0),
    (0xFE20, 0xFE2F),
)

#: The trailing word boundary :func:`name_search_pattern` ends with, written in the subset both
#: engines accept (``\w`` is a Postgres advanced regular expression too, and inside a bracket
#: expression it loses its outer brackets there, exactly as it does in Python).
#:
#: A combining mark counts as a word character here and nowhere else, because the pattern lets a
#: base letter be followed by marks: without them in the boundary, a decomposed spelling would read
#: its own accent as the end of the name, and erasing "Jo Li" would redact the "Jo Li" inside
#: "Jo Li\\u0301n" — a different person (RT-I6).
_NAME_TRAIL = rf"(?![\w{COMBINING_MARKS}])"

#: The leading word boundary :func:`name_search_pattern`'s callers put in front of it, in the same
#: shared subset. A combining mark counts as a word character here for the same reason it does in
#: :data:`_NAME_TRAIL`: NFD spells "Ájo Li" as ``A`` + ``U+0301`` + ``jo Li``, and a lead that saw
#: only ``\w`` would read that accent as a word boundary and let erasing "Jo Li" redact a stranger
#: (RT-I6). The two JSON-escape alternatives are ``gtm_core.erasure_subject._LEAD``'s: raw JSON text
#: spells a newline as the two characters ``\n``, and the ``n`` must not hide the person's own name.
NAME_LEAD = rf"(?:(?<![\w{COMBINING_MARKS}])|(?<=\\[nrtbf])|(?<=\\u[0-9A-Fa-f]{{4}}))"


def _is_mark(char: str) -> bool:
    """Whether ``char`` is a combining mark this fold drops: non-zero combining class, or in a block."""
    if unicodedata.combining(char):
        return True
    codepoint = ord(char)
    return any(low <= codepoint <= high for low, high in _MARK_BLOCKS)


def _strip_marks(text: str) -> str:
    """NFKD, then every combining mark dropped: ``"Siobhán"`` and ``"Siobha\\u0301n"`` both -> ``"Siobhan"``."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not _is_mark(c))


def _pre_fold(text: str | None) -> str:
    """The pipeline's first two steps, shared by every fold here so they cannot drift apart."""
    return (
        (text or "").replace(_CAPITAL_SHARP_S, "ss").replace(_SHARP_S, "ss").translate(_TRANSLATE)
    )


def fold_structured_person_name(text: str | None) -> str:
    """The structured form of one person's name: what ``V110``'s ``fold_person_search`` returns.

    A NAME CELL, not prose — see :func:`fold_for_search` for the difference. Case-, spacing-,
    diacritic- and punctuation-insensitive, so the four spellings ``PC-T7`` names all reach the one
    value: ``"Siobhán O’Brien"`` and ``"Siobhan O'Brien"`` -> ``"siobhan o'brien"``, ``"Lukas Weiß"``
    and ``"Lukas Weiss"`` -> ``"lukas weiss"``, ``"Dana\\u00adRenner\\u2122"`` -> ``"dana renner"``,
    ``"Dana M. Renner"`` and ``"Dana M Renner"`` -> ``"dana m renner"``. ``None`` and ``""`` -> ``""``.

    Order matters and is ``V110``'s: ``ß`` first (nothing later expands it), then the punctuation and
    invisible-character replacements (before NFKD, which would spell ``™`` as ``TM``), then NFKD with
    combining marks dropped, then case, then a dot becomes a space, then whitespace runs collapse.
    """
    folded = _strip_marks(_pre_fold(text)).lower()
    return " ".join(folded.replace(".", " ").split())


def fold_for_search(text: str | None) -> str:
    """:func:`fold_structured_person_name` with the dot step left out, for searching PROSE.

    ``gtm_core.erasure_subject._fold_text`` keeps every dot on purpose: reading a dot as a space
    removed a sentence's end, so erasing ``"Casey So"`` redacted ``"I met Casey. So we agreed"`` —
    a first name alone, in somebody else's sentence. ``PC-T7`` still asserts that negative, so a
    search pattern may treat a dot as a separator only where a name actually puts one: after a
    single letter, which is an initial's dot (``"Dana M. Renner"``), never after a whole word.
    :func:`name_search_pattern` is where that rule lives.
    """
    return " ".join(_strip_marks(_pre_fold(text)).lower().split())


def fold_for_probe(text: str | None) -> str:
    """The fold a suppression probe hashes a name with, when it hashes this fold at all.

    Same value as :func:`fold_structured_person_name`. Named apart because ``person_hash`` has two
    versions and a reader that probes both must be able to say which fold made which digest:
    ``gtm_core.suppression.model._fold_name`` made every digest written before ``PRD-106`` and is
    unchanged, this one makes the ``v2`` digest. Both are probed (``PC-R7`` item 3) so a tombstone
    written under either still holds the person.
    """
    return fold_structured_person_name(text)


# ── The tolerant search pattern ────────────────────────────────────────────────────────────────────
#
# A redaction pattern runs over text as it was STORED, which is the raw spelling, not its fold: the
# replacement has to land on the bytes that are there. So every folded character has to be matched by
# the set of raw characters that fold to it, and every folded separator by the set that folds to one.
#
# The pattern is emitted in the subset of syntax Python's ``re`` and a Postgres advanced regular
# expression share — non-capturing groups, bracket expressions, ``+``/``*``, and nothing else — so
# ONE builder serves ``backend.services.erasure``'s ``regexp_replace`` and
# ``gtm_core.erasure_subject.Subject.in_text``. A drift between two builders would mean the database
# and the files disagree about who was erased.

#: The blocks scanned once, at import, to learn which raw characters fold to which folded one. A full
#: ``0..0x10FFFF`` scan would cost seconds and buy nothing: these are the blocks a person's name is
#: spelled from, plus the fullwidth ASCII forms NFKD folds back to plain ASCII.
_SCAN = (
    range(0x00C0, 0x0250),  # Latin-1 Supplement, Latin Extended-A and -B, IPA Extensions
    range(0x0370, 0x0530),  # Greek and Coptic, Cyrillic
    range(0x1E00, 0x1F00),  # Latin Extended Additional
    range(0x2000, 0x2070),  # General Punctuation: quotes, dashes, spaces, ™
    range(0xFF01, 0xFF5F),  # Fullwidth ASCII forms
)

#: Every character that folds to a separator: ASCII and Unicode whitespace, the invisible format
#: characters :data:`_TRANSLATE` turns into a space, and the two marks (``™``, ``®``) a CRM appends
#: to a name field. Written as a bracket-expression body, so ``-`` appears only as a real range.
_SEPARATORS = (
    "\\s\u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000"
    "\u001c-\u001f\u00ad\u200b\u200c\u200d\u2060\ufeff\u2122\u00ae"
)

#: What has to be escaped inside a bracket expression, in both engines.
_CLASS_ESCAPES = str.maketrans({"\\": "\\\\", "]": "\\]", "^": "\\^", "-": "\\-"})


def _escape_class(characters: str) -> str:
    return characters.translate(_CLASS_ESCAPES)


def _raw_classes() -> dict[str, str]:
    """``folded character -> bracket body`` of every scanned raw character that folds to it.

    A character whose fold is not exactly one character is skipped and handled by name: ``ß`` (two
    characters, ``"ss"``) and the separators (folded away into the space run between tokens)."""
    groups: dict[str, list[str]] = {}
    for block in (*_SCAN, range(0x21, 0x7F)):
        for codepoint in block:
            character = chr(codepoint)
            folded = fold_for_search(character)
            if len(folded) == 1:
                groups.setdefault(folded, []).append(character)
    # ``ẞ`` folds to ``ß``; ``ß`` itself folds to ``"ss"`` and so is not in any class of its own.
    # Both are offered for a folded ``ß`` because a reader cannot tell which one a store holds.
    groups.setdefault("\u00df", []).extend(["\u00df", "\u1e9e"])
    return {folded: _escape_class("".join(dict.fromkeys(raw))) for folded, raw in groups.items()}


_CLASSES = _raw_classes()

#: A run of combining marks, allowed after any base character so a decomposed spelling
#: (``"a"`` + ``U+0301``) matches where its precomposed twin (``"á"``) does.
_MARKS = f"[{COMBINING_MARKS}]*"


def _token_pattern(token: str) -> str:
    """One folded name token as a raw-text pattern.

    ``"ss"`` also matches ``ß``/``ẞ``: the fold expands ``ß`` to ``"ss"`` on the way in, so the
    pattern has to accept it on the way back, or erasing ``"Lukas Weiss"`` would leave every stored
    ``"Lukas Weiß"`` in place."""
    out: list[str] = []
    at = 0
    while at < len(token):
        if token.startswith("ss", at):
            out.append(f"(?:[{_CLASSES['s']}]{{2}}|[\u00df\u1e9e])")
            at += 2
            continue
        body = _CLASSES.get(token[at])
        out.append(f"[{body}]{_MARKS}" if body is not None else re.escape(token[at]))
        at += 1
    return "".join(out)


def _separator_pattern(previous_token: str) -> str:
    """The pattern for the space between two name tokens.

    A dot is a separator only after a SINGLE letter, which is where a name puts one — an initial's
    dot, ``"Dana M. Renner"``. After a whole word a dot ends a sentence, and treating it as a
    separator is exactly the bug ``_fold_text``'s dots-kept rule exists to prevent: erasing
    ``"Casey So"`` must not touch ``"I met Casey. So we agreed"`` (``PC-T7``'s negative)."""
    if len(previous_token) == 1:
        return f"[{_SEPARATORS}.]+"
    return f"[{_SEPARATORS}]+"


def name_search_pattern(name: str | None) -> str:
    """A pattern matching every raw spelling of ``name`` that folds to the same structured name.

    ``""`` for anything that is not a full name of two or more tokens: a first name alone is no
    identity, and searching prose for it redacts strangers (``Subject.full_name``'s rule, and the
    reason the caller checks ``_name_words`` before asking).

    The pattern ends with its own trailing word boundary (:data:`_NAME_TRAIL`) and the CALLER adds
    :data:`NAME_LEAD` in front: both are written in the shared subset, but the lead is a separate
    name so a caller that also searches addresses and folded text can keep using its own. A
    boundary that forgot the combining marks would let a decomposed spelling end the match early,
    or start it inside somebody else's word (RT-I6).
    """
    tokens = fold_for_search(name).split()
    if len(tokens) < 2:
        return ""
    parts: list[str] = []
    for index, token in enumerate(tokens):
        if index:
            parts.append(_separator_pattern(tokens[index - 1]))
        parts.append(_token_pattern(token))
    return "".join(parts) + _NAME_TRAIL


def probe_spellings(name: str) -> list[str]:
    """``name`` plus each spelling of it that replaces one or more ``"ss"`` with ``ß``.

    The suppression probe needs this because a tombstone holds only a digest, never the name: one
    written before ``PRD-106`` over ``"Lukas Weiß"`` digested ``"lukas weiß"``, and a lookup that
    only ever sees the ASCII ``"Lukas Weiss"`` cannot reach that digest by folding — the fold went
    the other way. Enumerating the reverse of the one expansion this fold performs is bounded (a
    name holds a handful of ``"ss"`` at most) and is what keeps ``PC-T7``'s pre-``PRD-106``
    tombstone blocking both spellings of the name.
    """
    out: list[str] = []
    _expand(name, 0, out)
    return list(dict.fromkeys(out))


#: How many ``ss`` substitutions one name may carry before the probe stops enumerating. A bound
#: rather than ``2**n``: a pathological string of ``s`` characters is data, not a person, and the
#: probe runs on every suppression check.
_MAX_SUBSTITUTIONS = 4


def _expand(name: str, at: int, out: list[str]) -> None:
    """Depth-first over the ``ss`` positions of ``name`` from ``at``, appending each spelling."""
    out.append(name)
    if len(out) > 2**_MAX_SUBSTITUTIONS:
        return
    found = name.find("ss", at)
    if found < 0:
        return
    _expand(f"{name[:found]}\u00df{name[found + 2 :]}", found + 1, out)
    _expand(name, found + 2, out)
