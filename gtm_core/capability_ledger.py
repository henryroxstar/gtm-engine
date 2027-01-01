"""Audit rows for the sequencer capability assertions (SC2/SC4) — recording, not judging.

Split from :mod:`gtm_core.email_compliance` on purpose, and the split is structural rather
than tidiness. That module is in the daily preflight report's roster
(:data:`gtm_core.preflight_report.ROSTER`), and a roster module must reach no model, no
network, and no ledger: the report runs it every day to *judge* piped payloads, and a
judging pass that writes is a judging pass with a side effect
(``tests/test_preflight_report.py::test_no_roster_module_reaches_a_model_or_the_network``).

So the preflight decides, and this records what it decided. Only the CLI calls these —
never :func:`~gtm_core.email_compliance.check_capabilities`, which stays pure.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from gtm_core.ledgers import Ledgers


def _ledgers(profile: str) -> Any:
    from gtm_core.ledgers import Ledgers
    from gtm_core.paths import PathConfig

    return Ledgers(PathConfig.from_env(), profile)


_ATTESTABLE_SETTINGS_FALLBACK: dict[str, list[dict[str, str]]] = {
    "saleshandy": [
        {"setting": "ooo_auto_pause", "ui_path": "Settings → User Settings → Out of Office"},
    ],
    "smartlead": [
        {
            "setting": "bounce_auto_pause_threshold",
            "ui_path": "Campaign → Settings → Bounce Rate Threshold (%)",
        },
        {"setting": "ooo_auto_pause", "ui_path": "Campaign → Settings → Out of Office Handling"},
    ],
    "instantly": [
        {
            "setting": "bounce_auto_pause_threshold",
            "ui_path": "Settings → Deliverability → Bounce Protection",
        },
        {"setting": "ooo_auto_pause", "ui_path": "Campaign → Options → Stop on Auto-Reply"},
    ],
    "lemlist": [
        {"setting": "bounce_auto_pause_threshold", "ui_path": "Settings → Safety → Bounce Rate"},
        {"setting": "ooo_auto_pause", "ui_path": "Campaign → Settings → Out of Office"},
    ],
}


def attestable_settings(
    provider: str | None = None,
    registry_path: Any = None,
    *,
    profile: str | None = None,
    content_root: Any = None,
) -> list[dict[str, str]]:
    """Return sorted list of attestable settings for provider (D10).

    Only settings marked unreadable_via_api (or readable_via_api is False) with a non-empty
    ui_path can be attested. A readable setting whose read fails must block, never be offered
    for attestation.
    """
    from gtm_core.sequencers import _load_registry

    provider_name = (provider or "").strip().casefold()
    if not provider_name and profile:
        try:
            from gtm_core.email_tool_set import read_email_tool

            provider_name = read_email_tool(profile, content_root=content_root)
        except Exception:
            provider_name = "saleshandy"
    provider_name = provider_name or "saleshandy"
    try:
        registry = _load_registry(registry_path)
    except Exception:
        registry = None

    if registry and isinstance(registry, dict):
        prov_table = registry.get("providers", {}).get(provider_name, {})
        caps = prov_table.get("capabilities", {})
        if caps:
            results: list[dict[str, str]] = []
            for name, cap in caps.items():
                if not isinstance(cap, dict):
                    continue
                readable = cap.get("readable_via_api")
                status = cap.get("status")
                ui_path = cap.get("ui_path")
                if (readable is False or status == "unreadable_via_api") and ui_path:
                    results.append({"setting": name, "ui_path": str(ui_path)})
            return sorted(results, key=lambda s: s["setting"])

    fallback = _ATTESTABLE_SETTINGS_FALLBACK.get(provider_name, [])
    return sorted(fallback, key=lambda s: s["setting"])


def _extract_report_findings(report: Any) -> tuple[str, list[str], list[str]]:
    """Return (overall, failed_names, detail) from a report object."""
    if report is None:
        return "PASS", [], []
    report_overall = str(getattr(report, "overall", "") or "").strip().upper()
    if not report_overall:
        report_overall = "FAIL" if getattr(report, "failed", False) else "PASS"
    failed_names = [
        getattr(c, "name", str(c))
        for c in (getattr(report, "checks", None) or [])
        if str(getattr(c, "status", "")).strip().upper() == "FAIL"
    ]
    if failed_names:
        report_overall = "FAIL"
    detail = [str(d) for d in getattr(report, "detail", [])]
    return report_overall, failed_names, detail


def record_capability_asserted(
    profile: str,
    *,
    provider: str,
    sequence_id: str | None = None,
    report: Any = None,
    attested: bool | list[str] | set[str] | frozenset[str] | None = None,
    detail: list[str] | None = None,
    status: str | None = None,
    overall: str | None = None,
    failed_checks: list[str] | None = None,
    step_ids: list[str] | None = None,
    registry_path: Any = None,
    content_root: Any = None,
) -> dict[str, Any]:
    """Record a capability_asserted row with D10 attestation guardrails.

    A readable setting whose live read failed MUST BLOCK (overall == 'FAIL') and is NEVER
    granted as attested.
    """
    attestable = attestable_settings(provider, registry_path=registry_path)
    attestable_names = {s["setting"] for s in attestable}

    failed_names: list[str] = list(failed_checks or [])
    rep_overall, rep_failed, rep_detail = _extract_report_findings(report)
    for name in rep_failed:
        if name not in failed_names:
            failed_names.append(name)

    final_overall = (
        "FAIL"
        if (rep_overall == "FAIL" or overall == "FAIL")
        else (overall or status or "PASS").strip().upper()
    )
    final_status = "FAIL" if final_overall == "FAIL" else (status or final_overall).strip().upper()

    if final_overall == "FAIL" or final_status == "FAIL":
        final_overall, final_status = "FAIL", "FAIL"
        actual_attested: list[str] = []
    elif attested is True:
        actual_attested = sorted(attestable_names)
    elif isinstance(attested, (list, set, frozenset, tuple)):
        actual_attested = sorted(name for name in attested if name in attestable_names)
    else:
        actual_attested = []

    final_detail = list(detail or rep_detail)

    row: dict[str, Any] = {
        "event": "capability_asserted",
        "skill": "email-compliance",
        "provider": provider,
        "sequence_id": sequence_id,
        "status": final_status,
        "attested": actual_attested,
        "detail": final_detail,
    }
    if final_overall is not None:
        row["overall"] = final_overall
        row["failed_checks"] = failed_names
    if step_ids:
        row["step_ids"] = list(step_ids)

    if content_root is not None:
        from types import SimpleNamespace

        from gtm_core.ledgers import Ledgers

        Ledgers(SimpleNamespace(content_root=content_root), profile).append_history(row)
    else:
        _ledgers(profile).append_history(row)
    return row


def record_asserted(
    profile: str,
    *,
    provider: str,
    sequence_id: str | None,
    status: str,
    attested: list[str],
    detail: list[str],
    overall: str | None = None,
    failed_checks: list[str] | None = None,
    step_ids: list[str] | None = None,
) -> None:
    """Append a ``capability_asserted`` row: was this sequence checked, and when.

    Written for a FAIL as well as a pass — a refused staging attempt is exactly the event
    somebody later wants to find, and "no row" would make a refusal indistinguishable from
    a run that never happened. Answerable from ``ledger_cli`` with no provider call.

    ``status`` is the capability check's own verdict. ``overall`` is the verdict of the WHOLE
    preflight (postal address, opt-out, market as well), which is what the CLI's exit code
    reports; ``gtm_core.load_preconditions`` refuses a load when either failed. ``step_ids`` are
    the sequence's step ids, so a hosted import that names only a step can be traced back to the
    sequence it loads. All three are written only when given, so a caller that predates them
    produces the row it always did. A ``sequence_id`` of None records a check that was bound to
    no sequence: it is on the ledger but satisfies no load.
    """
    row: dict[str, Any] = {
        "event": "capability_asserted",
        "skill": "email-compliance",
        "provider": provider,
        "sequence_id": sequence_id,
        "status": status,
        "attested": sorted(attested),
        "detail": detail,
    }
    if overall is not None:
        row["overall"] = overall
        row["failed_checks"] = list(failed_checks or [])
    if step_ids:
        row["step_ids"] = list(step_ids)
    _ledgers(profile).append_history(row)


def record_autoset(
    profile: str,
    *,
    provider: str,
    capability: str,
    setting_code: int,
    value_before: str | None,
    value_after: str | None,
) -> None:
    """Append a ``capability_autoset`` row carrying BOTH values.

    Both, because the row alone must be enough to reconstruct the previous state and
    reverse the change (test plan §3.E). A row recording only the new value would say a
    setting was changed without saying to what from, which is not an audit trail.
    """
    _ledgers(profile).append_history(
        {
            "event": "capability_autoset",
            "skill": "email-compliance",
            "provider": provider,
            "capability": capability,
            "setting_code": setting_code,
            "value_before": value_before,
            "value_after": value_after,
        }
    )


def ensure_gate2_compliance_record(
    draft: dict[str, Any], profile: str, content_root: Any, *, ledgers: Ledgers | None = None
) -> None:
    """Record the Gate-2 human compliance attestation for ``sequence_id`` when no substantive
    compliance check failed during an unattended ``sequence`` stage (R6).

    Under the hosted single store the history is in the database, which the approval step (no ``ledgers``)
    cannot reach: it leaves the record to ``backend.email_dispatch``, which passes the dispatch's own."""
    sequence_id = str(draft.get("sequence_id") or "").strip()
    if not sequence_id or not profile or content_root is None:
        return
    from types import SimpleNamespace

    from gtm_core.ledgers import Ledgers
    from gtm_core.load_preconditions import HistoryUnreadable, latest_preflight, ledger_rows

    if ledgers is None:
        ledgers = Ledgers(SimpleNamespace(content_root=content_root), profile)
        if ledgers.history_in_store:
            return
    try:
        rows = ledger_rows(ledgers, content_root, profile)
    except (HistoryUnreadable, ValueError):
        return  # leave unreadable history for load_refusal to refuse at dispatch
    existing = latest_preflight(rows, sequence_id)
    if existing is None:
        return
    status = str(existing.get("status") or "").strip().upper()
    overall = str(existing.get("overall") or status).strip().upper()
    if status in {"PASS", "WARN"} and overall in {"PASS", "WARN"}:
        return
    failed = existing.get("failed_checks") or []
    detail = [str(d) for d in (existing.get("detail") or []) if isinstance(d, str)]
    blocks = [d for d in detail if "FAIL" in d]
    provider = str(draft.get("provider") or "saleshandy").strip().casefold()
    attestable = attestable_settings(provider)
    attestable_names = {s["setting"] for s in attestable}
    if not attestable_names:
        attestable_names = {"ooo_auto_pause"}

    only_attestable_blocks = (
        failed in ([], ["capabilities"])
        and bool(blocks)
        and all(any(name in d and "--attest" in d for name in attestable_names) for d in blocks)
    )
    if not only_attestable_blocks:
        return
    attested_names = sorted(name for name in attestable_names if any(name in d for d in blocks))
    if not attested_names:
        attested_names = sorted(attestable_names)
    step_ids = [
        str(s["step_id"])
        for s in (draft.get("steps") or [])
        if isinstance(s, dict) and s.get("step_id")
    ]
    detail_lines = [
        f"WARN [ATTESTED — an operator confirmed it, nothing was read] "
        f"{provider}/{name}: Gate 2 human approval recorded per-run attestation"
        for name in attested_names
    ]
    ledgers.append_history(
        {
            "event": "capability_asserted",
            "skill": "email-compliance",
            "provider": provider,
            "sequence_id": sequence_id,
            "status": "WARN",
            "overall": "PASS",
            "failed_checks": [],
            "attested": attested_names,
            "detail": detail_lines,
            "step_ids": step_ids,
            "via": "gate_actions",
        }
    )
