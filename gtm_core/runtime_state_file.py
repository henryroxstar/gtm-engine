"""Laptop / single-tenant runtime state: the local JSONL and CSV shapes (PRD-107 SS-R3).

One of the three :class:`gtm_core.runtime_state.RuntimeStatePort` adapters, in its own module
because ``runtime_state.py`` sits at the 500-line ceiling. Zero sockets, zero Docker, zero
Postgres: this is the adapter a Cowork user on a laptop gets when ``GTM_WORKSPACE_ID`` is unset.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from decimal import Decimal
from pathlib import Path

from gtm_core.runtime_state import GENESIS_SHA256, AuditRow, ClaimOutcome, _profile_of


class JsonlSqliteRuntimeStateAdapter:
    """Laptop / single-tenant mode: the existing local JSONL and CSV shapes, no sockets at all.

    Delegates to :class:`gtm_core.ledgers.Ledgers` rather than re-implementing it, so the append
    lock, ``ledger_verify`` and the CSV header contract each stay in their one home. The import is
    lazy: ``ledgers`` reads this module to learn whether it is in hosted mode, and a cycle at
    module load would break both.
    """

    def __init__(self, content_root: Path, profile: str, *, run_id: str | None = None) -> None:
        self._root = Path(content_root)
        self._profile = _profile_of(profile)
        self._run_id = run_id

    def _ledgers(self):
        from types import SimpleNamespace

        from gtm_core.ledgers import Ledgers

        return Ledgers(SimpleNamespace(content_root=self._root), self._profile)

    def record_cost(self, record: Mapping) -> str:
        row = dict(record)
        record_id = str(row.get("record_id") or uuid.uuid4())
        row["record_id"] = record_id
        row.setdefault("source", "brain")
        self._ledgers().append_cost(row)
        return record_id

    def unit_total(self, tool: str, unit_key: str, year_month: str | None = None) -> float:
        return self._ledgers().month_unit_total(tool, unit_key, year_month)

    def run_spend_usd(self, run_id: str) -> Decimal:
        from gtm_core.ledger_reads import sum_run_costs

        total = sum_run_costs(self._root / self._profile / "costs.jsonl", run_id)
        return Decimal(str(total))

    def append_audit(
        self, event_type: str, payload: Mapping, *, run_id: str | None = None
    ) -> AuditRow:
        record: dict = {"event": event_type, **dict(payload)}
        stamp = run_id if run_id is not None else self._run_id
        if stamp:
            record.setdefault("run_id", stamp)
        self._ledgers().append_history(record)
        rows = self.audit_rows()
        return rows[-1] if rows else AuditRow(0, event_type, record, GENESIS_SHA256, "")

    def audit_rows(self, *, limit: int | None = None) -> list[AuditRow]:
        out: list[AuditRow] = []
        for index, record in enumerate(self._ledgers().iter_history(), start=1):
            payload = {k: v for k, v in record.items() if k not in {"event", "run_id", "ts"}}
            out.append(
                AuditRow(
                    seq=index,
                    event_type=str(record.get("event") or ""),
                    payload=payload,
                    prev_sha256=str(record.get("prev_sha256") or GENESIS_SHA256),
                    row_sha256="",
                    run_id=record.get("run_id"),
                    recorded_at=record.get("ts"),
                )
            )
        return out[-limit:] if limit else out

    def published_content_hashes(self) -> set[str]:
        return self._ledgers().published_content_hashes()

    def append_denial(self, record: Mapping) -> None:
        self._ledgers().append_denial(dict(record))

    def claim_dispatch(
        self,
        scope: str,
        recipients: Sequence[str],
        *,
        tool: str,
        label: str | None = None,
        provider: str = "saleshandy",
    ) -> ClaimOutcome:
        """Claim under the ledger's own single lock, synchronously.

        Not ``FileIntentStore.claim``: that is ``async`` and would need ``asyncio.run``, which
        raises inside an already-running loop (a backend caller resolving a port synchronously).
        The policy is the same vocabulary — ``qualified_scope`` / ``Replay`` / ``decide`` /
        ``refusal_message`` — applied through :meth:`gtm_core.ledgers.Ledgers.claim_dispatch`, so
        the check and the append still share one exclusive lock.
        """
        from gtm_core.dispatch_intents import (
            Replay,
            decide,
            new_batch_id,
            qualified_scope,
            refusal_message,
        )

        prov = (provider or "saleshandy").strip().casefold()
        qualified = qualified_scope(prov, scope)
        wanted = list(dict.fromkeys(recipients))
        if not wanted:
            return ClaimOutcome(
                False,
                None,
                "empty_batch",
                (),
                refusal_message("empty_batch", qualified, (), count=0, label=label),
            )
        batch_id = new_batch_id()
        record = {
            "kind": "claim",
            "batch_id": batch_id,
            "scope": qualified,
            "tool": tool,
            "recipients": wanted,
            "label": label,
            "provider": prov,
        }

        def guard(rows: list[dict]) -> ClaimOutcome | None:
            replay = Replay(rows)
            decision = decide(replay.states_for(qualified, wanted), wanted)
            if decision.ok:
                return None
            return ClaimOutcome(
                False,
                None,
                decision.code,
                tuple(decision.overlap),
                refusal_message(
                    decision.code or "", qualified, decision.overlap, count=len(wanted), label=label
                ),
            )

        refused, _row = self._ledgers().claim_dispatch(guard, record)
        return refused if refused is not None else ClaimOutcome(True, batch_id, None, (), "")

    def record_dispatch_outcome(
        self, batch_id: str, state: str, *, detail: str | None = None
    ) -> None:
        self._ledgers().append_dispatch(
            {"kind": "outcome", "batch_id": batch_id, "state": state, "detail": detail}
        )

    def dispatch_rows(self, scope: str | None = None) -> list[dict]:
        rows = self._ledgers().read_dispatch_rows()
        kept = rows if scope is None else [r for r in rows if r.get("scope") == scope]
        return list(reversed(kept))

    def denials_summary(self, days: int = 7, recent: int = 10) -> dict:
        return self._ledgers().denials_summary(days=days, recent=recent)

    def month_cost_total(self, year_month: str | None = None) -> float:
        return self._ledgers().month_cost_total(year_month)
