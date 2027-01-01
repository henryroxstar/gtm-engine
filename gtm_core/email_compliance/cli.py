"""CLI: preflight and record-autoset verbs; the capability preflight joins lazily.

PRD-101 PI-R4.1 Batch 6.6: split from the email_compliance.py monolith; bodies verbatim
except lazy sibling imports, re-rooted one package level up.
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

from .checks import (
    Result,
    check_addresses,
    check_markets,
    check_optout,
    one_click_required,
    render,
)
from .markets import read_target_markets
from .payloads import _load_json, extract_settings, extract_signatures

__all__ = [
    "_resolve_provider",
    "_record_autoset",
    "_preflight",
    "main",
]


def _resolve_provider(args) -> str | None:
    """The sequencer to assert against: ``--provider``, else the profile's ``email_tool``.

    Returns None when neither is available (no provider named, nothing to assert) and for the
    ``manual`` tool, which is a human with an inbox — it has no capabilities to read.
    """
    from ..capability_preflight import read_email_tool

    provider = getattr(args, "provider", None)
    if not provider and getattr(args, "profile", None):
        try:
            provider = read_email_tool(args.profile)
        except (FileNotFoundError, ValueError):
            return None
    if not provider or provider == "manual":
        return None
    return provider


def _record_autoset(args) -> int:
    """Record an auto-set that has already been applied, AFTER verifying the re-read shows it.

    The verification is the point: an auto-set the provider accepted but did not apply is the
    2026-08-11 shape (`modifiedAt` moved, the value did not). A `capability_autoset` row is
    written only when the after-payload actually shows the flipped value, and it carries both
    values so the row alone is enough to reverse the change (test plan §3.E).
    """
    from ..capability_preflight import _SETTING_ON, AUTOSET_ALLOWLIST

    before = extract_settings(_load_json(args.before_json))
    after = extract_settings(_load_json(args.after_json))
    was = before.get(args.code)
    now = after.get(args.code)
    if now not in _SETTING_ON:
        print(
            f"refusing to record: setting code {args.code} reads {now!r} after the write, not on "
            f"— the provider accepted the call without applying it, or the wrong code was sent",
            file=sys.stderr,
        )
        return 1
    if args.code not in AUTOSET_ALLOWLIST:
        print(
            f"refusing to record: setting code {args.code} is not on AUTOSET_ALLOWLIST "
            f"({sorted(AUTOSET_ALLOWLIST)}) — an auto-set outside the allowlist is a manual "
            "change and must be recorded as one",
            file=sys.stderr,
        )
        return 1
    from gtm_core.capability_ledger import record_autoset

    record_autoset(
        args.profile,
        provider=args.provider,
        capability=args.capability,
        setting_code=args.code,
        value_before=was,
        value_after=now,
    )
    print(f"recorded capability_autoset: {args.provider}/{args.capability} code {args.code}")
    return 0


def _preflight(args) -> int:
    results: list[Result] = []
    why_no_address: str | None = None

    accounts_raw = _load_json(args.accounts_json) if args.accounts_json else None
    settings_raw = _load_json(args.settings_json) if args.settings_json else None
    if getattr(args, "normalised_json", None):
        # An adapter's vendor-neutral read (`python -m agent.sequencer_settings_cli`, or the sequencer MCP's
        # `get_sequence_settings`): bridged into the shapes below, so the checks gain no vendor branch. An
        # unreadable value is ABSENT, never on/off.
        from ..preflight_bridge import (
            accounts_payload,
            address_note,
            normalised_settings,
            settings_payload,
        )

        try:
            normalised = normalised_settings(_load_json(args.normalised_json))
        except ValueError as exc:
            # Carry on with nothing read: every check then fails AND the FAIL is recorded, so an earlier
            # PASS for this sequence cannot stay the newest row.
            print(str(exc), file=sys.stderr)
            normalised = {}
        accounts_raw, settings_raw = accounts_payload(normalised), settings_payload(normalised)
        why_no_address = address_note(normalised)

    if accounts_raw is not None:
        addresses = check_addresses(extract_signatures(accounts_raw))
        if why_no_address:
            addresses.detail.append(f"why: {why_no_address}")
        results.append(addresses)
    if settings_raw is not None:
        results.append(
            check_optout(
                extract_settings(settings_raw), require_one_click=one_click_required(args.profile)
            )
        )

    provider = _resolve_provider(args)
    capability_result: Result | None = None
    if provider:
        from ..capability_preflight import autoset_enabled, check_capabilities

        capability_result = check_capabilities(
            provider,
            settings_raw,
            attested=frozenset(args.attest or ()),
            autoset_enabled=autoset_enabled(),
        )
        results.append(capability_result)

    if args.leads_csv:
        with open(args.leads_csv, newline="", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        markets = args.market or read_target_markets(args.profile)
        suppressed = None
        if args.suppression_ledger:
            from gtm_core import suppression as _suppression

            suppressed = set(_suppression.load(args.suppression_ledger))
        results.append(
            check_markets(rows, markets, strict=args.strict_market, suppressed=suppressed)
        )

    if not results:
        print(
            "nothing to check — pass at least one of --accounts-json / --settings-json / --leads-csv",
            file=sys.stderr,
        )
        return 2

    print(render(results, markdown=args.markdown))
    failed = [r for r in results if r.failed]

    # "Was this sequence checked, and when?" must be answerable from the ledger with no provider
    # call (test plan §3.E). Written for a FAIL too: a refused staging attempt is exactly the
    # event somebody will later want to find. And written WHETHER OR NOT --sequence-id was passed:
    # a check that left no row unless a flag was remembered is how a failed Security preflight on
    # 2026-09-26 left nothing behind. Without a sequence id the row binds to no sequence (it is
    # on the record, but `gtm_core.load_preconditions` will not accept it for a load).
    if getattr(args, "profile", None) and capability_result:
        from gtm_core.capability_ledger import record_asserted

        assert provider is not None  # capability_result only exists when a provider resolved
        record_asserted(
            args.profile,
            provider=provider,
            sequence_id=getattr(args, "sequence_id", None) or None,
            status=capability_result.status,
            attested=list(args.attest or ()),
            detail=capability_result.detail,
            overall="FAIL" if failed else "PASS",
            failed_checks=[r.name for r in failed],
            step_ids=list(getattr(args, "step_id", None) or ()),
        )

    print()
    if failed:
        print(f"DO NOT LOAD — {len(failed)} check(s) failed: {', '.join(r.name for r in failed)}")
        return 1
    print(
        "Mechanics pass. This is not legal advice — the operator still confirms (docs/playbooks/email-compliance.md)."
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="gtm_core.email_compliance",
        description="Pre-load compliance preflight: postal address, opt-out, market. Exit 1 = do not load.",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    pf = sub.add_parser("preflight", help="run the checks and gate on the result")
    pf.add_argument(
        "--profile", help="active profile (for target_markets and the one-click switch)"
    )
    pf.add_argument("--accounts-json", type=Path, help="raw list_email_accounts payload")
    pf.add_argument("--settings-json", type=Path, help="raw get_sequence_settings payload")
    pf.add_argument(
        "--normalised-json",
        type=Path,
        help="an adapter's normalised settings (python -m agent.sequencer_settings_cli, or the "
        "saved get_sequence_settings result of the sequencer MCP); replaces "
        "--settings-json and --accounts-json for Instantly, Smartlead and lemlist",
    )
    pf.add_argument("--leads-csv", type=Path, help="the lead list about to be loaded")
    pf.add_argument("--market", action="append", help="override target_markets (repeatable)")
    pf.add_argument(
        "--strict-market", action="store_true", help="treat an unknown country as a failure"
    )
    pf.add_argument(
        "--suppression-ledger",
        type=Path,
        help="suppression ledger (.pool/suppression.csv); its rows are excluded from the "
        "market check because they are not being loaded",
    )
    pf.add_argument(
        "--markdown", action="store_true", help="emit the markdown table for the sequence spec"
    )
    pf.add_argument(
        "--provider",
        help="sequencer to assert capabilities against (default: the profile's email_tool)",
    )
    pf.add_argument(
        "--attest",
        action="append",
        default=[],
        help="capability the operator confirmed in the provider UI THIS RUN (repeatable). "
        "Accepted only where the registry says the setting cannot be read back; it is never "
        "carried into a later run.",
    )
    pf.add_argument(
        "--sequence-id",
        help="bind the `capability_asserted` history row to this sequence. The row is written "
        "whenever --profile is given; without this it binds to no sequence and a load of any "
        "sequence will not accept it",
    )
    pf.add_argument(
        "--step-id",
        action="append",
        default=[],
        help="a step id of the sequence (repeatable), recorded so an import that names only a "
        "step can be traced back to this sequence",
    )
    pf.set_defaults(func=_preflight)

    ra = sub.add_parser(
        "record-autoset",
        help="record an auto-set that has ALREADY been applied and verified in the provider",
    )
    ra.add_argument("--profile", required=True, help="active profile (the ledger to write)")
    ra.add_argument("--provider", required=True, help="sequencer the setting belongs to")
    ra.add_argument("--capability", required=True, help="capability the setting implements")
    ra.add_argument("--code", required=True, type=int, help="provider setting code that changed")
    ra.add_argument(
        "--before-json", required=True, type=Path, help="settings payload read BEFORE the write"
    )
    ra.add_argument(
        "--after-json", required=True, type=Path, help="settings payload re-read AFTER the write"
    )
    ra.set_defaults(func=_record_autoset)

    args = parser.parse_args(argv)
    return args.func(args)
