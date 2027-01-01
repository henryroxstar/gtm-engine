"""P0 golden set: label-field declarations, GoldenRow, sampling and the blind sheet render.

PI-R4.1 Batch 6.5: moved verbatim from gtm_core/eval_calibration.py (P0 section).
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from ..adjudication import DEFAULT_STRATA, sample
from ..messaging import card
from ..paths import resolve_content_root

__all__ = [
    "HOLISTIC_FIELD",
    "LABEL_FIELDS",
    "PER_ROW_MARKER",
    "BodyGroup",
    "GoldenRow",
    "_MERGED_LABEL_FIELDS",
    "_MERGED_SURVIVORS",
    "_RETIRED_LABEL_FIELDS",
    "_dewrap",
    "_fmt",
    "_norm_path",
    "_row_id",
    "build_golden_row",
    "group_rows_by_body",
    "render_labeling_sheet",
    "sample_golden_set",
]


# --------------------------------------------------------------------------- P0: golden set

#: The binary sub-checks every label may carry, per schemas/email-eval-label.schema.json.
#: `send_it` (not in this tuple) is the only field that is never null — it is what the
#: judge is validated against and what seals the holdout.
#:
#: Every field but one is scoped to the ROW's fact and copy. `account_fit` is the one
#: account-scoped question, added 2026-08-23 because nothing else here can express
#: "the email is fine, the company is wrong" — see
#: :func:`gtm_core.eval_writeback._is_disqualifying` for the defect that required it.
#:
#: `fact_creates_problem`, `fact_supports_pitch`, and `bridge_depends_on_fact` were three
#: separate questions about the row's opening fact through 2026-09-01, added one at a time
#: as each prior pair turned out not to cover some way a fact could fail. Measured over the
#: 28 labels from the second 2026-09-01 round, Cohen's kappa between them was 1.00 / 0.84 /
#: 0.84 — three questions, one answer, on real data. Merged into `fact_earns_its_place`:
#: "does the opening fact earn its place — does this email need THIS fact, or would it read
#: the same under a different one?" Across all 121 label records on disk at merge time,
#: exactly 1 had the three fields disagreeing, so the merge is lossless to a rounding error
#: on the corpus that motivated it. See `_MERGED_LABEL_FIELDS` for how old records still
#: carry the pre-merge keys and load correctly without being rewritten.
#:
#: DERIVED since 2026-09-24 from the one quality card
#: (:data:`gtm_core.messaging.card.LABEL_QUESTIONS`, spelled for this surface by
#: :func:`~gtm_core.messaging.card.label_fields`), so the sheet, the judge rubric and this
#: schema are three declared subsets of one question set rather than three lists. The
#: card's derivation already honours the kappa merge above — it does not re-split it.
LABEL_FIELDS = card.label_fields(card.LABEL_QUESTIONS)

#: Renamed 2026-08-21, and the VALUES are inverted with it. It was
#: ``fact_refutes_pitch``, the one sub-check where Y meant BAD while the other three
#: meant good — a labeler answering four questions in a row had to reverse polarity on
#: the second one. Renaming rather than re-labelling in place is deliberate: a consumer
#: still reading the old key now raises instead of silently scoring True as its opposite.
#: That field was itself later merged into `fact_earns_its_place` — see
#: `_MERGED_LABEL_FIELDS` — but this entry keeps raising on its OWN old name regardless,
#: because a value under `fact_refutes_pitch` has inverted polarity and merging it forward
#: would silently score a value as its own opposite.
_RETIRED_LABEL_FIELDS = {"fact_refutes_pitch": "fact_supports_pitch"}

#: Merged, NOT renamed: polarity is preserved on every one of these three, unlike
#: `_RETIRED_LABEL_FIELDS`, which is why a record carrying an old key here migrates
#: forward at load instead of raising. See `label_from_dict` for the derivation rule and
#: `validate_label_dict` for why a record cannot carry both an old key and the survivor.
_MERGED_LABEL_FIELDS = {
    "fact_creates_problem": "fact_earns_its_place",
    "fact_supports_pitch": "fact_earns_its_place",
    "bridge_depends_on_fact": "fact_earns_its_place",
}
_MERGED_SURVIVORS = frozenset(_MERGED_LABEL_FIELDS.values())
HOLISTIC_FIELD = "send_it"


@dataclass(frozen=True)
class GoldenRow:
    """One rendered email, ready for the blind labeling sheet.

    ``email``/``injected``/``injected_rule`` are internal bookkeeping — the sheet renderer
    (:func:`render_labeling_sheet`) never prints them. A labeler who can see which rows are
    planted relearns the plant, not the defect.
    """

    row_id: str
    spec: str
    csv: str
    touch: int
    email: str
    subject: str
    body: str
    context: dict  # {"title": ..., "company": ..., "segment": ...}
    injected: bool = False
    injected_rule: str | None = None


def _norm_path(p: str) -> str:
    """A path in the one form ``_row_id`` may hash: relative to the content root.

    The row id is the join key between the labeling sheet and the judge's adjudication
    records, and it is derived from the spec and CSV paths. Hashing the caller's raw
    string made the id depend on how the caller happened to spell the path: the sheet
    builder resolves ``content_root`` to an absolute path, while a caller invoking the
    judge with ``content/<profile>/...`` passes a relative one. Same spec, same CSV, same
    recipient, two different ids — so on 2026-08-23 a full judge pass over the drawn cells
    joined to **0 of 30** sheet rows, and nothing errored, because a mismatched key is
    indistinguishable from a row nobody judged.

    Relative-to-content-root rather than absolute on purpose: an absolute id would change
    with the checkout directory, so the same sheet would not survive being read on another
    machine. A path outside the root keeps its resolved form — it has no root-relative
    spelling, and silently truncating it would collide two different files.
    """
    try:
        resolved = Path(p).resolve()
    except OSError:  # pragma: no cover - unresolvable path, hash what we were given
        return p
    try:
        return resolved.relative_to(resolve_content_root().resolve()).as_posix()
    except (ValueError, OSError):
        return resolved.as_posix()


def _row_id(spec: str, csv: str, email: str, touch: int) -> str:
    key = f"{_norm_path(spec)}|{_norm_path(csv)}|{email.strip().lower()}|{touch}"
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def build_golden_row(
    *,
    spec: str,
    csv: str,
    touch: int,
    email: str,
    subject: str,
    body: str,
    context: dict,
    injected: bool = False,
    injected_rule: str | None = None,
) -> GoldenRow:
    """Construct one already-rendered row. The caller (which has render/parse access,
    this module deliberately does not) supplies the rendered subject/body directly."""
    return GoldenRow(
        row_id=_row_id(spec, csv, email, touch),
        spec=spec,
        csv=csv,
        touch=touch,
        email=email,
        subject=subject,
        body=body,
        context=dict(context),
        injected=injected,
        injected_rule=injected_rule,
    )


def sample_golden_set(
    real_rows: Sequence[dict],
    *,
    n_real: int = 80,
    axes: Sequence[str] = DEFAULT_STRATA,
    seed: str = "",
) -> list[dict]:
    """The real-row half of the golden set: a stratified draw over ``real_rows`` (raw CSV
    dicts, pre-render) via :func:`gtm_core.adjudication.sample` — the same stable-hash,
    round-robin sampler the reading pass uses, so a rerun draws the same rows and two
    reviewers are comparable.

    Returns raw rows, not :class:`GoldenRow` — rendering happens in the caller, which has
    access to the spec/CSV render machinery this module does not import.
    """
    return sample(real_rows, n_real, axes, seed=seed)


def _fmt(value: bool | None) -> str:
    """``True``/``False``/``None`` -> ``Y``/``N``/``-``.

    Refuses anything else rather than coercing it. The old body was
    ``"Y" if value else "N"``, so a suggestions file written with the sheet's OWN vocabulary
    (``"N"``) rendered as ``Y`` — truthy string — and every negative sub-check silently
    flipped positive on the page the operator then corrects. Found 2026-09-22 building the
    first pre-filled round. A formatter that inverts an answer is worse than one that stops.
    """
    if value is None:
        return "-"
    if not isinstance(value, bool):
        raise TypeError(
            f"prefill answers are True/False/None, got {value!r} ({type(value).__name__}). "
            'Map the sheet\'s "Y"/"N"/"-" before passing them in.'
        )
    return "Y" if value else "N"


def _dewrap(body: str) -> str:
    """Join each paragraph's hard-wrapped lines into one, for display.

    A sequence spec wraps prose at ~90 chars so the ``.md`` source is readable. That wrap is
    an AUTHORING artifact and does not survive staging: the live sequencer payload stores one
    unbroken line per paragraph (verified 2026-08-23 against the staged sequences), so the
    recipient never sees it.

    A sheet that shows the wrapped form asks the labeler to judge something that will not
    exist, and it has already cost a label — a row was marked down for a "formatting error"
    that was a 102-char line in the sheet's own render, on copy that ships re-flowed. Findings
    have to be about the email, not about the instrument.
    """
    return "\n\n".join(
        " ".join(line.strip() for line in para.splitlines() if line.strip())
        for para in (body or "").split("\n\n")
    )


#: Printed once per group where each row's own paragraphs go. A literal both the renderer
#: and every sheet parser key on — change it and old sheets stop parsing.
PER_ROW_MARKER = "⟨ this part is different on every row below ⟩"


@dataclass(frozen=True)
class BodyGroup:
    """Rows sharing one rendered template — `(spec, touch)` — and the part of it they
    share. Built by :func:`group_rows_by_body`, consumed by :func:`render_labeling_sheet`.
    """

    index: int
    rows: tuple[GoldenRow, ...]
    #: The shared subject, or None when it varies anywhere in the group (rendered per row
    #: for every member in that case, never just the odd one out).
    subject: str | None
    #: Dewrapped paragraphs identical across every member, from the front and the back.
    #: Count-based, not position-based: a member with a different total paragraph count
    #: (a shape-changing fault injection) just shrinks these — there is no fallback mode
    #: that would render some rows differently from others in the same group.
    prefix: tuple[str, ...]
    suffix: tuple[str, ...]

    def own(self, row: GoldenRow) -> list[str]:
        """This row's own contiguous middle — everything the group does not share.
        Empty for a row whose whole body is prefix+suffix (a singleton group, or a
        member with no varying paragraph at all)."""
        paras = _dewrap(row.body).split("\n\n")
        return paras[len(self.prefix) : len(paras) - len(self.suffix)]


def group_rows_by_body(rows: Sequence[GoldenRow]) -> list[BodyGroup]:
    """Group rows that share a rendered template, for spec-major display.

    Key is `(spec, touch)`; groups in first-appearance order, rows keep their relative
    order inside a group. Sharing is discovered, not declared: "paragraphs 1..n are the
    spec template" is false in practice (a spec interpolates `{{Company}}` into whichever
    paragraph carries the pitch, so the shared set is a contiguous run from one END, not a
    fixed index range) — so the shared prefix/suffix is computed per group from the actual
    rendered bodies.

    **Duplicate split.** `build_eval_sheet.add_duplicates()` inserts the same `row_id`
    twice and deliberately spreads the copies apart so `intra_rater_agreement` measures
    self-consistency, not recall. Grouping by body would pull them adjacent and, with the
    shared text factored out, make the remaining per-row text byte-identical — exactly
    what that measurement must not see. So a `row_id` already present in the CURRENTLY
    OPEN instance for its key forces a new instance to open at that row's position; the
    same id reappearing in an EARLIER, already-closed instance of the same key is fine
    and expected — that is the duplicate landing where it was meant to.
    """
    groups: list[dict] = []
    open_for_key: dict[tuple[str, int], dict] = {}

    for row in rows:
        key = (row.spec, row.touch)
        g = open_for_key.get(key)
        if g is not None and row.row_id in g["ids"]:
            g = None
        if g is None:
            g = {"rows": [], "ids": set()}
            groups.append(g)
            open_for_key[key] = g
        g["rows"].append(row)
        g["ids"].add(row.row_id)

    result: list[BodyGroup] = []
    for i, g in enumerate(groups, 1):
        members: list[GoldenRow] = g["rows"]
        subjects = {m.subject for m in members}
        subject = next(iter(subjects)) if len(subjects) == 1 else None

        paras_list = [_dewrap(m.body).split("\n\n") for m in members]
        shortest = min(len(p) for p in paras_list)

        prefix_len = 0
        while prefix_len < shortest and len({p[prefix_len] for p in paras_list}) == 1:
            prefix_len += 1
        suffix_len = 0
        while (
            suffix_len < shortest - prefix_len
            and len({p[len(p) - 1 - suffix_len] for p in paras_list}) == 1
        ):
            suffix_len += 1

        first = paras_list[0]
        prefix = tuple(first[:prefix_len])
        suffix = tuple(first[len(first) - suffix_len :]) if suffix_len else ()
        result.append(
            BodyGroup(index=i, rows=tuple(members), subject=subject, prefix=prefix, suffix=suffix)
        )
    return result


def render_labeling_sheet(
    rows: Sequence[GoldenRow],
    prefill: dict[str, dict] | None = None,
    fields: Sequence[str] = LABEL_FIELDS,
) -> str:
    """Spec-major markdown labeling sheet: each shared body template is rendered ONCE as a
    `## Body` header block, with only each row's own varying paragraph(s) listed beneath
    it under a `### Row` card — the thing being judged is the thing that visually varies.
    Carries rendered subject + body + the row's own context — nothing a recipient would
    not themselves know, and nothing this pipeline computed about the row (no linter
    verdict, no adjudication score, no injection flag, no batch identity).

    Grouping (see :func:`group_rows_by_body`) is by identity — `(spec, touch)` — never by
    "which rows happen to render the same," which is what keeps this blind: a
    fault-injected row's mutated paragraph is simply part of what varies within its
    group, alongside every organic variation (an interpolated `{{Company}}`, a different
    signal clause), with no separate rendering mode for it.

    ``fields`` is the sheet's own declared subset of the quality card, in the label
    spelling — passed in by :mod:`gtm_core.build_eval_sheet` (the module that owns the
    sheet surface) and defaulting to everything a label can carry. It is a parameter
    rather than a read of :data:`LABEL_FIELDS` so that "what the sheet asks" and "what a
    label stores" are two declarations a test can compare, instead of one fact wearing
    two names.

    ``prefill`` maps ``row_id -> {"send_it": bool, ..., "note": str}``. A row present in it
    is rendered with those answers already filled in, for the operator to CORRECT rather
    than author; a row absent from it renders blank.

    **The blank rows are the methodologically load-bearing ones.** Pre-filling is a real
    concession: on a row where the operator keeps the suggested answer, agreement and
    acquiescence are indistinguishable afterward, so that label cannot cleanly validate the
    judge that suggested it (PRD §2.4's self-agreement problem, in a quieter form). Rows
    labeled cold carry no such doubt, which is why
    :func:`gtm_core.build_eval_sheet.build_golden_set` holds a stratified subset back and
    why :func:`seal_holdout` can restrict itself to them.
    """
    prefill = prefill or {}
    n_blank = sum(1 for r in rows if r.row_id not in prefill)
    field_list = " / ".join(f"`{f}`" for f in fields)
    lines = [
        "# Email eval — labeling sheet",
        "",
        f"{len(rows)} rows. For each: `send_it` (Y/N — would you send this to someone you "
        f"respect), then {field_list} (Y/N/`-` for not-applicable), then a one-line note on "
        "the FIRST thing that stood out — cause, not every downstream symptom.",
        "",
        '**`fact_earns_its_place`** — does the opening fact earn its place? Not "is the '
        'fact true" and not "is the fact interesting": would this email be *worse* '
        "without THIS fact, or would the sentence after it read exactly the same under a "
        "different one? Y = the email needs this fact.",
        "",
        "**`claim_within_status`** — would you defend every sentence here? N when the body "
        "claims a capability we cannot yet stand behind, or cites a figure we cannot show "
        "was measured. Y = nothing in it outruns what we can back.",
        "",
        "**`account_fit` is the only question about the COMPANY.** Answer N only when this "
        "company should not be contacted at all — they sell what we sell, they regulate it, "
        "they already shipped it. A weak opener, a claim that does not land, or copy you would "
        "rewrite are all `send_it: N` with `account_fit: Y`: the email is wrong, the account is "
        "fine. N here is durable and expensive — it disqualifies the account from every future "
        "send, not just this one.",
        "",
        f"**Answer `send_it` on your own read of the email, not by adding up the "
        f"{len(fields)} sub-checks.** It is the label the judge is validated against; "
        "deriving it from the others turns a taste judgment into arithmetic.",
        "",
    ]
    if prefill and n_blank:
        lines += [
            f"**{len(rows) - n_blank} rows are pre-filled with a model's suggestion — correct "
            f"them.** The other **{n_blank} are deliberately blank**: label those cold, without "
            "reference to anything. Only the blank ones can validate a judge (on a pre-filled "
            "row, keeping the answer is indistinguishable from agreeing with it), so they are "
            "what gets sealed as the holdout. If you only have time for part of this, do the "
            "blank ones.",
            "",
        ]
    elif prefill:
        lines += [
            f"**All {len(rows)} rows are pre-filled with a model's suggestion — correct them.** "
            "There is no blank holdout on this sheet, so agreement alone cannot validate the "
            "judge: a kept answer is indistinguishable from an unread one. What still counts as "
            "evidence is every row you **change** — a disagreement is unambiguous no matter what "
            "was printed. Change freely, and where you keep an answer, make the note say why.",
            "",
        ]
    n = 0  # reading-order row number — display only; row_id is the join key everywhere
    # else (parse_filled_sheet, build_from_sheet, internal-<date>.jsonl). Numbering by
    # reading order rather than draw order keeps the operator's "N of TOTAL" progress cue
    # monotonic down the page — do not "fix" this back to matching draw order.
    for group in group_rows_by_body(rows):
        n_rows = len(group.rows)
        lines += [f"## Body {group.index} — {n_rows} row{'s' if n_rows != 1 else ''}", ""]
        if group.subject is not None:
            lines += [f"**Subject:** {group.subject}", ""]
        else:
            lines += ["**Subject:** ⟨differs per row⟩", ""]
        if group.prefix:
            lines += ["\n\n".join(group.prefix), ""]
        lines += [PER_ROW_MARKER, ""]
        if group.suffix:
            lines += ["\n\n".join(group.suffix), ""]

        for r in group.rows:
            n += 1
            ctx = r.context
            ctx_line = " · ".join(
                f"{k}: {v}"
                for k, v in (("title", ctx.get("title")), ("company", ctx.get("company")))
                if v
            )
            pre = prefill.get(r.row_id)
            if pre:
                answers = "  ".join(
                    [f"`send_it:` {_fmt(pre.get('send_it'))}"]
                    + [f"`{f}:` {_fmt(pre.get(f))}" for f in fields]
                )
                note = f"`note:` {pre.get('note', '')}"
                marker = ""
            else:
                answers = "  ".join(["`send_it:` ___"] + [f"`{f}:` ___" for f in fields])
                note = "`note:`"
                marker = "  **← label this one cold**" if prefill else ""
            own = group.own(r)
            own_text = (
                "\n\n".join(own)
                if own
                else "_(this row's copy is the shared template above, unchanged)_"
            )
            lines += [
                f"### Row {n} — `{r.row_id}`{marker}",
                "",
                f"*{ctx_line}*" if ctx_line else "",
                "",
            ]
            if group.subject is None:
                lines += [f"**Subject:** {r.subject}", ""]
            lines += [
                own_text,
                "",
                answers,
                "",
                note,
                "",
                "---",
                "",
            ]
    return "\n".join(lines)
