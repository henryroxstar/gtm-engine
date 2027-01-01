"""The individual preflight checks (account integrity, list fit, merge hygiene, suppression, hook coverage, email compliance, groundedness, signal record) and their roster.

Split from preflight_report.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

from .. import (
    account_integrity,
    email_compliance,
    hook_coverage,
    list_fit,
    merge_hygiene,
    run_scope,
    signal_record,
    suppression,
)
from ..prospect_paths import suppression_ledger
from ..signal_sources import sources_dir_for
from .lanes import _LANE_PENDING, _LANE_SKIPPED, _across_groups, _lane_detail, _lane_groups, _minus
from .model import FAIL, OK, Check, CheckResult, _Inputs, _no_list, _skip

__all__ = [
    "_run_account_integrity",
    "_run_list_fit",
    "_run_merge_hygiene",
    "_run_suppression",
    "_run_hook_coverage",
    "_run_email_compliance",
    "_run_groundedness",
    "_run_signal_record",
    "ROSTER",
]


def _run_account_integrity(i: _Inputs) -> CheckResult:
    if i.rows is None:
        return _no_list("account_integrity", i)
    groups = _lane_groups(i.rows)
    errors: list[str] = []
    warnings: list[str] = []
    #: One shared set for both tiers, not `seen_errors`/`seen_warnings` apart: `hold`'s
    #: demotion below can move the SAME account-level finding string that a real lane
    #: already reported as an ERROR into the WARN tier, and a per-tier `seen` would let
    #: that string through twice — once per tier — for one account. `_across_groups`
    #: dedupes across LANES; this makes it also dedupe across the tier a lane's findings
    #: land in.
    seen: set[str] = set()
    rows = accounts = 0
    for lane, group in groups:
        a = account_integrity.audit_rows(
            group,
            i.profile,
            content_root=i.content_root,
            profiles_root=i.profiles_root,
            fieldnames=i.fieldnames,
            acked=i.acked,
            budget=i.budget,
            as_of=i.as_of,
            lane=lane,
        )
        # `audit_rows` runs `audit_records` inside itself, so the record tier arrives here
        # a second time. `signal_record` owns those findings; this entry keeps only what
        # is genuinely account-level (no-dossier, domain-*, competitor, leadership).
        # `_across_groups` is what stops the NUMERATOR repeating the mistake the account
        # count made below. `audit_rows` dedupes its account tier per CALL, so an account
        # whose rows sit in two lanes is audited twice and reports `no-dossier` (and the
        # competitor / leadership lines) once per lane — against a denominator that is now
        # distinct over the whole file. A rate with a summed numerator over a distinct
        # denominator is wrong in the direction that reads as precise. Within one group the
        # multiset is preserved: a CSV genuinely carrying the same person twice is a
        # finding, not a duplicate — the same rule `_minus` follows.
        lane_errors = list(a.errors)
        lane_warnings = list(a.warnings)
        # A header predating the research record is one file-level fact, not N row facts —
        # `signal_record` reports it that way and this must not re-expand it.
        lane_record_missing = [f"record-columns-missing: {c}" for c in a.record_missing_columns]
        if lane == _LANE_SKIPPED:
            lane_errors = lane_warnings = lane_record_missing = []
        elif lane == _LANE_PENDING:
            lane_warnings = lane_warnings + lane_errors
            lane_errors = []
        errors += _across_groups(_minus(lane_errors, i.record_seen), seen)
        errors += _across_groups(lane_record_missing, seen)
        warnings += _across_groups(_minus(lane_warnings, i.record_seen), seen)
        rows += a.rows
    # Counted across the WHOLE file, never summed over the lane groups. An account's rows
    # can sit in two lanes at once — 25 of 578 did on the first live run, mostly
    # `excluded`+`generic` — and summing each group's own distinct count reported 603.
    # That number is not just printed: it is the `denominators` base every WARN-tier rate
    # is measured against, so the inflation quietly understated all of them. `account_key` is
    # the identity `audit_rows` itself dedupes on, so the two cannot drift apart.
    from ..lanes.router import account_key

    accounts = len({tok for r in i.rows if (tok := account_key(r))})
    return CheckResult(
        name="account_integrity",
        status=FAIL if errors else OK,
        detail=f"{rows} row(s), {accounts} account(s); lanes: {_lane_detail(groups)}",
        errors=errors,
        warnings=warnings,
        denominators=dict.fromkeys((f.partition(": ")[0] for f in warnings), accounts or rows),
    )


def _run_list_fit(i: _Inputs) -> CheckResult:
    if i.rows is None:
        return _no_list("list_fit", i)
    a = list_fit.audit_rows(i.rows, i.as_of, acked=i.acked, budget=i.budget)
    # list_fit's findings are advisory by construction: it flags a wrong seat, it never
    # disqualifies a real person. They are warnings here for the same reason.
    return CheckResult(
        name="list_fit",
        status=OK,
        detail=f"{a.rows} row(s), {a.signal_usable} usable signal(s)",
        warnings=list(a.findings),
        denominators=dict.fromkeys((f.partition(": ")[0] for f in a.findings), a.rows),
    )


def _run_merge_hygiene(i: _Inputs) -> CheckResult:
    if i.rows is None:
        return _no_list("merge_hygiene", i)
    errors: list[str] = []
    warnings: list[str] = []
    for r in i.rows:
        who = (r.get("email") or r.get("company") or "?").strip()
        for f in merge_hygiene.check_row(r):
            line = f"{f.rule}: {who} — {f.detail}"
            (errors if f.level == "block" else warnings).append(line)
    return CheckResult(
        name="merge_hygiene",
        status=FAIL if errors else OK,
        detail=f"{len(i.rows)} row(s)",
        errors=errors,
        warnings=warnings,
        denominators=dict.fromkeys((f.partition(": ")[0] for f in warnings), len(i.rows)),
    )


def _run_suppression(i: _Inputs) -> CheckResult:
    ledger_path = suppression_ledger(i.profile, i.content_root)
    # Company ∪ workspace on C1 (PRD-075 A1-R13.6); an unreadable workspace ledger raises.
    index = suppression.load_suppression_index(i.profile, i.content_root)
    if not index and not ledger_path.is_file():
        return _skip("suppression", f"no suppression ledger at {ledger_path}")
    if i.rows is None:
        return _no_list("suppression", i)
    findings = suppression.verify(i.csv_path, index)
    # A build output disagreeing with the ledger means a suppressed person is sitting in
    # a load file. That blocks — it is the one finding class here that cannot be a warning.
    return CheckResult(
        name="suppression",
        status=FAIL if findings else OK,
        detail=f"ledger {ledger_path.name}, {len(i.rows)} row(s)",
        errors=[f"suppression-disagreement: {f}" for f in findings],
    )


def _run_hook_coverage(i: _Inputs) -> CheckResult:
    try:
        c = hook_coverage.audit_campaign(
            i.profile,
            content_root=i.content_root,
            profiles_root=i.profiles_root,
            product=i.product,
        )
    except run_scope.ScopeError as exc:
        # A dropped product is not "not configured": skipping here would switch this gate off,
        # silently, for exactly the profiles that have a second product.
        return CheckResult(
            name="hook_coverage",
            status=FAIL,
            detail="no product named for a profile with more than one",
            errors=[f"product-required: {exc}"],
        )
    except (FileNotFoundError, ValueError) as exc:
        # No matrix or no cells.toml is "not configured", not "broken".
        return _skip("hook_coverage", f"not measurable for this profile: {exc}")
    return CheckResult(
        name="hook_coverage",
        status=OK,
        detail=f"{c.unassignable_rows} unassignable row(s)",
        warnings=list(c.findings),
    )


def _run_email_compliance(i: _Inputs) -> CheckResult:
    """Only the offline third of the compliance gate.

    ``check_addresses`` and ``check_optout`` read raw ``list_email_accounts`` /
    ``get_sequence_settings`` payloads that only a live provider call produces. Running
    the market check and saying so is honest; claiming to run all three would put a
    connector-dependent check inside a gate whose whole warrant is that it needs nothing.
    """
    if i.rows is None:
        return _no_list("email_compliance", i)
    try:
        markets = email_compliance.read_target_markets(i.profile, i.profiles_root)
    except (FileNotFoundError, ValueError) as exc:
        return _skip("email_compliance", f"no bounded market list: {exc}")
    # The rows the one gate reader holds (an erased person's kept row included, PRD-081 GE-R13).
    gate = suppression.load_suppression_index(i.profile, i.content_root)
    suppressed = {
        str(row.get("email") or "").strip().lower() for row in i.rows if gate.match(row)
    } - {""}
    r = email_compliance.check_markets(i.rows, markets, suppressed=suppressed)
    lines = [f"out-of-market: {d}" for d in r.detail]
    return CheckResult(
        name="email_compliance",
        status=FAIL if r.failed else OK,
        detail=f"markets={','.join(markets)} (market check only)",
        errors=lines if r.failed else [],
        warnings=[] if r.failed else lines,
        denominators=dict.fromkeys(("out-of-market",), len(i.rows)),
    )


def _run_groundedness(i: _Inputs) -> CheckResult:
    """Tiers 1–2 need a *rendered* body, which a load list does not carry.

    Tier 0 is ``signal_record.check_record``, which the roster already runs directly.
    Tiers 1 and 2 read rendered email text, and that only exists once copy is composed —
    where :mod:`agent.mcp.judge` runs this same cascade per row (W1a). Reporting the skip
    with that pointer is the honest state; silently omitting the entry would leave the
    roster looking like it covers something it does not.
    """
    return _skip(
        "groundedness",
        "tiers 1-2 need rendered bodies (run per-row in the judge path); "
        "tier 0 is covered by signal_record",
    )


def _run_signal_record(i: _Inputs) -> CheckResult:
    if i.rows is None:
        return _no_list("signal_record", i)
    groups = _lane_groups(i.rows)
    errors: list[str] = []
    warnings: list[str] = []
    checked = rows = 0
    missing: list[str] = []
    for lane, group in groups:
        a = signal_record.audit_records(
            group,
            i.fieldnames,
            as_of=i.as_of,
            lane=lane,
            # `content_root / "sources"` (no profile segment) is not where the hook writes
            # captures (`content_root/<profile>/sources`) — see the matching note in
            # `account_integrity.audit_rows`.
            sources_dir=sources_dir_for(i.profile, i.content_root) if i.content_root else None,
            profile=i.profile,
        )
        errs, warns = list(a.errors), list(a.warnings)
        if lane == "generic":
            # The gate's own rule for this lane (`audit_rows(..., lane="generic")`), applied
            # by the same function so the daily unit and the gate cannot disagree.
            errs, demoted = account_integrity.demote_generic_advisory(errs)
            warns += demoted
        elif lane == _LANE_PENDING:
            # `hold` may still be re-routed — see `_LANE_PENDING` above — so its record
            # findings stay visible, just never blocking a report over a row this list
            # will not send regardless.
            warns += errs
            errs = []
        elif lane == _LANE_SKIPPED:
            # `excluded` never enrols from this list — see `_LANE_SKIPPED` above.
            errs, warns = [], []
        errors += errs
        warnings += warns
        checked += a.checked
        rows += a.rows
        missing = a.missing_columns  # a property of the header, identical for every group
    errors += [f"record-columns-missing: {c}" for c in missing]
    return CheckResult(
        name="signal_record",
        status=FAIL if errors else OK,
        detail=f"{checked}/{rows} row(s) checked; lanes: {_lane_detail(groups)}",
        errors=errors,
        warnings=warnings,
        denominators=dict.fromkeys((f.partition(": ")[0] for f in warnings), checked or rows),
    )


#: The declared roster. Order is report order — cheapest and most structural first, so a
#: header defect is read before the findings it invalidates.
ROSTER: tuple[Check, ...] = (
    Check("signal_record", "gtm_core.signal_record", _run_signal_record),
    Check("account_integrity", "gtm_core.account_integrity", _run_account_integrity),
    Check("merge_hygiene", "gtm_core.merge_hygiene", _run_merge_hygiene),
    Check("suppression", "gtm_core.suppression", _run_suppression),
    Check("list_fit", "gtm_core.list_fit", _run_list_fit),
    Check("email_compliance", "gtm_core.email_compliance", _run_email_compliance),
    Check("hook_coverage", "gtm_core.hook_coverage", _run_hook_coverage),
    Check("groundedness", "gtm_core.groundedness", _run_groundedness),
)
