"""Loading real rows: staged sequences and drafted cells, enriched with seat and cell.

PI-R4.1 Batch 6.5: moved verbatim from gtm_core/build_eval_sheet.py (loading real rows).
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

from gtm_core.linters.outreach import parse_spec, seat_of

from .. import run_scope
from ..cells import load_cell_map
from ..eval_calibration import draft_cell_dirs
from ..hook_coverage import Matrix, declared_cell, derive_row_cell, parse_matrix
from ..paths import resolve_knowledge_file, resolve_profiles_root
from ..prospects_consolidate import _prospects_dir
from ..signal_record import HOOK_CELL_COLUMN, SIGNAL_COLUMN
from ..suppression import LedgerIndex, load_suppression_index

__all__ = [
    "SourcedTouches",
    "_load_matrix_if_present",
    "_row_cell",
    "all_live_rows",
    "load_draft_sources",
    "load_live_rows",
    "load_sources",
]


@dataclass(frozen=True)
class SourcedTouches:
    spec_path: str
    csv_path: str
    touches: list  # list[Touch]
    #: The hook-matrix coordinate this spec's copy was written against, read from its own
    #: front block. Carried onto every row so :data:`gtm_core.adjudication.DEFAULT_STRATA`'s
    #: ``cell`` axis can see the messaging dimension — without it the sampler spreads across
    #: who receives the copy and is blind to which argument they receive.
    cell: str = ""
    #: False for copy drafted for the eval but never staged to a sequencer. A sheet may
    #: mix the two — it is asking "is this email any good", which does not depend on
    #: whether anyone enrolled it — but it must never *hide* that it did, because a
    #: drafted cell has no outcomes and cannot be read as evidence about a live campaign.
    staged: bool = True


def load_sources(
    profile: str, content_root: Path | None = None, campaign: str | None = None
) -> list[SourcedTouches]:
    """Every (spec, touches) pair a profile's ``cells.toml`` names, spec parsed once.

    ``campaign`` scopes the sample to one campaign's sequences. A profile that is
    mid-recut has BOTH the live sequences and their replacements in ``cells.toml`` at
    once, and a sheet that mixes them calibrates the judge partly against copy that is
    being retired — so the caller must be able to say which generation it means."""
    seq_dir = _prospects_dir(profile, content_root) / "sequences"
    out = []
    for src in load_cell_map(profile, content_root):
        if campaign is not None and src.get("campaign") != campaign:
            continue
        spec_path = seq_dir / src["spec"]
        csv_path = seq_dir / src["csv"]
        if not spec_path.is_file() or not csv_path.is_file():
            continue
        spec_text = spec_path.read_text(encoding="utf-8")
        touches = parse_spec(spec_text)
        if not touches:
            continue
        declared = declared_cell(spec_text)
        out.append(
            SourcedTouches(
                str(spec_path), str(csv_path), touches, cell=(declared.raw if declared else "")
            )
        )
    return out


#: Drafted-but-unstaged copy lives one directory per cell under the profile's evals dir.
#: Each holds the same two files a staged sequence has — a spec and its row CSV — so the
#: renderer, the linter and the sampler all treat it identically; the ONLY difference is
#: that nothing enrolled it. Discovery is :func:`gtm_core.eval_calibration.draft_cell_dirs`,
#: shared with the message-axis audit so the two tools cannot disagree about which cells exist.


def load_draft_sources(profile: str, content_root: Path | None = None) -> list[SourcedTouches]:
    """Every drafted cell under ``content/<profile>/prospects/evals/drafts/<cell>/``.

    **Why this exists.** ``load_sources`` reads ``cells.toml``, which is the *staged
    sequence* join — so before this, an eval could only test copy that had already been
    committed to a sequencer. That is backwards: the point of an eval is to judge copy
    *before* it ships, and the cheapest way to widen hook-matrix coverage is to draft a
    cell and measure it without enrolling anybody.

    Drafted cells are deliberately NOT added to ``cells.toml``. That file is the
    outcome-attribution join, and its own header warns that a wrong list-or-spec pairing
    silently credits one seat's replies to another. A drafted cell has no replies to
    attribute, so registering it there would corrupt live learning data to make a sheet
    look wider."""
    out = []
    for _slug, spec_path, csv_path in draft_cell_dirs(profile, content_root):
        spec_text = spec_path.read_text(encoding="utf-8")
        touches = parse_spec(spec_text)
        if not touches:
            continue
        declared = declared_cell(spec_text)
        out.append(
            SourcedTouches(
                str(spec_path),
                str(csv_path),
                touches,
                cell=(declared.raw if declared else ""),
                staged=False,
            )
        )
    return out


def _row_cell(row: dict, source: SourcedTouches, matrix: Matrix | None) -> str:
    """The message-axis stratum for one row — prefer what the ROW itself carries over
    what the SPEC declares, so :data:`gtm_core.adjudication.DEFAULT_STRATA`'s ``cell``
    axis can finally vary WITHIN one list, not just across specs.

    Three tiers, most-specific first:

    1. ``HOOK_CELL_COLUMN`` on the row, if a research pass (or a hand backfill) wrote it.
    2. Derived from ``SIGNAL_COLUMN`` + the row's own ``title``/``segment`` via
       :func:`gtm_core.hook_coverage.derive_row_cell`, when a matrix is available —
       exactly the same derivation ``lint_signal_cell`` and ``audit_campaign`` use, so a
       row's stratum here can never disagree with what the linter and the coverage
       report say about the same row.
    3. The spec's own declared cell, then the spec path — unchanged from before this
       column existed, so a list with no per-row signal recorded stratifies exactly as
       it always did.
    """
    recorded = (row.get(HOOK_CELL_COLUMN) or "").strip()
    if recorded:
        return recorded
    signal_value = (row.get(SIGNAL_COLUMN) or "").strip()
    if signal_value and matrix is not None and matrix.ok:
        rc = derive_row_cell(
            matrix,
            email=(row.get("email") or "?").strip(),
            title=row.get("title") or "",
            segment=row.get("segment") or "",
            signal_column=signal_value,
        )
        if rc.cell is not None:
            return f"{rc.cell.persona} × {rc.cell.signal}"
    return source.cell or f"spec:{Path(source.spec_path).name}"


def load_live_rows(
    source: SourcedTouches,
    matrix: Matrix | None = None,
    suppression_index: LedgerIndex | None = None,
    profile: str | None = None,
    overlay: str | None = None,
) -> list[dict]:
    """Non-suppressed rows from one sequence's CSV, enriched with a derived ``seat`` and
    their source spec/csv paths — matching :mod:`gtm_core.cells`'s own enrichment so the
    sample strata are computed the same way the dashboard computes its cells.

    ``matrix``, when supplied, lets :func:`_row_cell` derive a row's OWN cell from its
    recorded signal rather than always falling back to the spec's declared one.

    ``suppression_index``, when supplied, is consulted the same way
    :mod:`gtm_core.account_integrity` consults it — never trusting the row's own
    ``suppression`` column alone. That column is stamped by ``suppression apply`` onto
    ``ready-to-load.csv`` / ``master-list.csv``; these per-spec sequence CSVs are older,
    unconsolidated snapshots that `apply` never touches, so a person suppressed today
    keeps showing up in a fresh eval draw indefinitely. Found 2026-09-01: two people
    disqualified via `eval_writeback apply` minutes earlier were re-sampled by the very
    next draw, because the column check alone had nothing to say about them.
    """
    rows = []
    with open(source.csv_path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            if (row.get("suppression") or "").strip():
                continue
            if suppression_index is not None and suppression_index.match(row):
                continue
            # A researched list carries its own send/drop verdict (gtm_core.signal_record).
            # A dropped row renders `{{Why Now}}` blank, so labeling it would spend a slot
            # on an email that cannot be sent. Absent column => pre-verdict list => keep.
            if (row.get("verdict") or "send").strip() != "send":
                continue
            enriched = dict(row)
            enriched["seat"] = seat_of(row.get("title") or "", profile, overlay=overlay) or "-"
            enriched["cell"] = _row_cell(row, source, matrix)
            enriched["__spec"] = source.spec_path
            enriched["__csv"] = source.csv_path
            enriched["__staged"] = source.staged
            rows.append(enriched)
    return rows


def _load_matrix_if_present(
    profile: str,
    profiles_root: Path | None = None,
    overlay: str | None = None,
    product: str | None = None,
) -> Matrix | None:
    """The profile's parsed hook-matrix, or ``None`` if it has none.

    Never raises on a missing file: ``resolve_knowledge_file`` always returns a path,
    whether or not it exists, and a profile with no matrix (or a fixture profile in a
    test) must fall back to the pre-existing spec-declared-cell behaviour exactly, not
    crash on a read of a file that was never there."""
    root = profiles_root or resolve_profiles_root()
    path = resolve_knowledge_file(root, profile, "hook-matrix.md", product=product, overlay=overlay)
    if not path.is_file():
        return None
    m = parse_matrix(path, profile=profile, overlay=overlay)
    return m if m.ok else None


def all_live_rows(
    profile: str,
    content_root: Path | None = None,
    campaign: str | None = None,
    include_drafts: bool = False,
    profiles_root: Path | None = None,
    overlay: str | None = None,
    product: str | None = None,
) -> tuple[list[dict], dict[str, list]]:
    """Every live row across every source, plus a ``spec_path -> touches`` map for
    rendering. One row dict per (recipient, source) — a recipient enrolled in only one
    sequence at a time in this pipeline, so no de-dup is needed.

    ``include_drafts`` adds the profile's drafted-but-unstaged cells
    (:func:`load_draft_sources`). Off by default: a caller measuring the live campaign
    must not silently pick up copy nobody ever sent."""
    product = run_scope.require(profile, product, profiles_root=profiles_root).product
    matrix = _load_matrix_if_present(profile, profiles_root, overlay=overlay, product=product)
    sources = load_sources(profile, content_root, campaign=campaign)
    if include_drafts:
        sources = sources + load_draft_sources(profile, content_root)
    # Company ∪ workspace on C1 (PRD-075 A1-R13.6); an empty index keeps meaning "no ledger".
    suppression_index = load_suppression_index(profile, content_root) or None
    rows: list[dict] = []
    touches_by_spec: dict[str, list] = {}
    for src in sources:
        touches_by_spec[src.spec_path] = src.touches
        rows.extend(load_live_rows(src, matrix, suppression_index, profile, overlay=overlay))
    return rows, touches_by_spec
