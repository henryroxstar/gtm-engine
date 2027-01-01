"""Deterministic (non-LLM) DNC mirror refresh + reconciliation — the scheduled check.

Runs as a plain Python script on a systemd timer (``systemd/gtm-dnc-sync.*``), NOT through
the Claude Agent SDK loop, for the same reason :mod:`agent.optout_sweep` does not: reading a
suppression list and comparing two sets is arithmetic, not judgment, and routing it through
a model would spend tokens to make it less reliable.

**What this fixes.** ``suppression.csv`` carries ``dnc-optout`` rows — each one a claim about
a *third-party system*: that this person is on the provider's global Do Not Contact list and
therefore cannot be mailed by any sequence, including ones this repo never built. Every other
suppression reason is a claim about our own files that :func:`gtm_core.suppression.verify` can
settle by reading them. This one could not be settled locally at all, so until something
actually compared it against a live payload it was simply believed — and on 2026-08-11 three
real opt-outs sat unmirrored for six weeks while the ledger said otherwise.

**Two jobs, and the second one is the point.**

1. Refresh the freshness-gated cache the send path already blocks on
   (:func:`gtm_core.prospects_consolidate.paths.dnc_cache_path`). Nothing else in this repo
   refreshes it on a schedule, so it went stale and the gate started refusing.
2. Reconcile (:func:`gtm_core.suppression.reconcile_dnc`) and alert ONCE on divergence.

**What it must never do — and this is a boundary, not a preference.** It never writes to
``suppression.csv``. The reverse direction (an entry on the provider with no ledger row) is
*expected*: the provider's list legitimately holds hand-added exclusions that were never
opt-outs. Appending those as ``dnc-optout`` would relabel a hand-added exclusion as a
recipient-initiated opt-out, which inflates the opt-out rate the wave gate blocks on and
corrupts the one number that is supposed to mean "people asked us to stop".

**An empty payload refuses.** A list this repo expects entries in and reads as empty is worth a
person's look even when every reply was well formed, so nothing is written —
``reconcile_dnc`` refuses on empty too.

Cost: zero metered calls (Saleshandy is a flat subscription; no LLM spend), so unlike
``gtm-outcomes-loop`` this needs no budget-guard ExecStartPre.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys

from agent.config import Config
from agent.dnc_read import read_provider_dnc
from agent.ledgers import Ledgers
from agent.sequencer_tools import read_tools
from gtm_core import suppression
from gtm_core.prospect_paths import suppression_ledger
from gtm_core.prospects_consolidate.paths import dnc_cache_path

logger = logging.getLogger("agent.dnc_sync")


async def run(profile: str, *, cfg: Config | None = None) -> int:
    """Refresh the DNC cache and reconcile the ledger against it. Returns an exit code."""
    cfg = cfg or Config.from_env()
    tools = read_tools(cfg, profile)
    ledgers = Ledgers(cfg, profile)

    read = await read_provider_dnc(tools)
    emails, domains, status = read.emails, read.domains, read.status

    if status == "not_configured":
        # Not a failure: this deployment has no Saleshandy connector wired, so there is no
        # DNC list to mirror. Exiting nonzero would fire systemd/notify.sh on every run —
        # an alert no operator can act on from its text, which is how someone learns to
        # ignore the one that matters. Quiet, but never silent.
        logger.warning(
            "dnc_sync: no Saleshandy connector configured for profile=%s — DNC not mirrored",
            profile,
        )
        ledgers.append_history(
            {
                "event": "dnc_sync_skipped",
                "skill": "dnc-sync",
                "reason": f"{tools.provider}_not_configured",
                "action_required": "the provider DNC list is not being mirrored, so the "
                "freshness-gated cache the send path blocks on will go stale — set "
                "SALESHANDY_API_KEY and verify it reaches the container",
            }
        )
        return 0

    if status == "error":
        return 1

    if not emails and not domains:
        # An unparsed payload and a genuinely empty DNC list are indistinguishable here.
        # Writing "0 entries" over a cache that has real ones would return every
        # opted-out person to the sendable pool — the 2026-08-11 incident shape exactly.
        logger.error(
            "dnc_sync: provider returned no DNC entries at all for profile=%s — refusing to "
            "overwrite the cache (an unparsed payload looks identical to an empty list)",
            profile,
        )
        ledgers.append_history(
            {
                "event": "dnc_sync_refused",
                "skill": "dnc-sync",
                "reason": "empty_provider_payload",
                "action_required": "the DNC read returned nothing; the previous cache was "
                "KEPT. Confirm in the Saleshandy UI whether the list is genuinely empty "
                "before trusting any send window.",
            }
        )
        return 1

    # Merged, never replaced: a partial read must not drop an entry the cache already holds.
    # The reconcile below uses this run's fresh read, never the merged cache.
    cache_path = dnc_cache_path(profile, cfg.content_root)
    cache_unreadable = False
    try:
        suppression.write_dnc_cache(cache_path, emails, domains, provider=tools.provider)
    except suppression.DncCacheUnreadable as exc:
        cache_unreadable = True
        logger.error("dnc_sync: cache not refreshed for profile=%s: %s", profile, exc)
        ledgers.append_history(
            {
                "event": "dnc_sync_refused",
                "skill": "dnc-sync",
                "reason": "cache_unreadable",
                "action_required": "the DNC cache could not be read, so it was KEPT and not "
                "refreshed; fix or move it by hand, then let the next sync run.",
            }
        )

    ledger_path = suppression_ledger(profile, cfg.content_root)
    ledger = suppression.load(ledger_path) if ledger_path.is_file() else {}
    findings = suppression.reconcile_dnc(ledger, emails, domains)

    ledger_addrs = {
        (row.email or "").strip().lower()
        for row in ledger.values()
        if (row.reason or "").strip().lower() in suppression.PROVIDER_DNC_REASONS
    }
    provider_only = len({e for e in emails if e} - ledger_addrs)

    ledgers.append_history(
        {
            "event": "dnc_reconciled",
            "skill": "dnc-sync",
            "provider_emails": len(emails),
            "provider_domains": len(domains),
            "findings": findings,
            # Reported as a COUNT, never as an action: a provider entry with no ledger row
            # is a hand-added exclusion, not an opt-out, and is never written to
            # suppression.csv. Mirroring it as `dnc-optout` would inflate the opt-out rate
            # the wave gate blocks on.
            "provider_only": provider_only,
        }
    )

    if findings:
        from agent.gate_notify import push_dnc_divergence

        try:
            await push_dnc_divergence(
                cfg, cfg.profiles_root, profile, findings, provider_only=provider_only
            )
        except Exception:
            # A notification failure must never turn a completed reconcile into a systemd
            # alert: the durable `dnc_reconciled` row above is already written.
            logger.warning("dnc_sync: push_dnc_divergence failed", exc_info=True)

    logger.info(
        "dnc_sync: profile=%s emails=%d domains=%d findings=%d provider_only=%d",
        profile,
        len(emails),
        len(domains),
        len(findings),
        provider_only,
    )
    # The reconcile ran on the fresh read; a cache left unrefreshed is still a failed sync.
    return 1 if cache_unreadable else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="agent.dnc_sync",
        description="Refresh the provider DNC mirror and reconcile the suppression ledger.",
    )
    parser.add_argument("--profile", required=True)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    return asyncio.run(run(args.profile))


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
