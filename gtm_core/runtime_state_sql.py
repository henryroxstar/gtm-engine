"""SQL statements and pure row helpers for :mod:`gtm_core.runtime_state_pg` (PRD-107 SS-R2 / WS4a).

Split out of ``gtm_core/runtime_state_pg.py`` so both modules stay well below the §R10 500-line
ceiling while keeping all SQL definitions and deterministic row-shaping logic in one leaf module.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from decimal import Decimal

from gtm_core.denial_summary import reason_code, summarize
from gtm_core.errors import InvalidInput
from gtm_core.metering.money import ZERO_DEC, quantize_credits
from gtm_core.runtime_state import AuditRow

INSERT_COST = """
    INSERT INTO cost_records
        (workspace_id, profile_name, run_id, stage, model, cost_usd_v2, record_id,
         source, tool, units, unit_kind, lease_epoch, node_id, billable)
    VALUES (
        $1::uuid, $2, $3, $4, $5, $6, $7::uuid, $8, $9, $10, $11, $12::bigint, $13,
        CASE
            WHEN $3::text IS NULL OR $12::bigint IS NULL THEN true
            ELSE COALESCE((SELECT r.lease_epoch = $12::bigint
                             FROM runs r WHERE r.id::text = $3::text), true)
        END
    )
    ON CONFLICT (workspace_id, record_id) WHERE record_id IS NOT NULL DO NOTHING
"""

RUN_SPEND = """
    SELECT COALESCE(SUM(cost_usd_v2), 0.0) AS usd
      FROM billable_cost_records
     WHERE workspace_id = $1::uuid AND run_id = $2::text
"""

UNIT_TOTAL = """
    SELECT COALESCE(SUM(units), 0)::float AS total
      FROM billable_cost_records
     WHERE workspace_id = $1::uuid AND tool = $2 AND unit_kind = $3
       AND recorded_at >= $4 AND recorded_at < $5
"""

MONTH_COST = """
    SELECT COALESCE(SUM(cost_usd_v2), 0.0)::float AS total
      FROM billable_cost_records
     WHERE workspace_id = $1::uuid AND profile_name = $2
       AND recorded_at >= $3 AND recorded_at < $4
"""

AUDIT_LOCK = "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))"

AUDIT_TAIL = """
    SELECT COALESCE(MAX(seq), 0) AS max_seq,
           (SELECT row_sha256 FROM workspace_audit_events
             WHERE workspace_id = $1::uuid AND profile_name = $2
             ORDER BY seq DESC LIMIT 1) AS prev_sha256
      FROM workspace_audit_events
     WHERE workspace_id = $1::uuid AND profile_name = $2
"""

INSERT_AUDIT = """
    INSERT INTO workspace_audit_events
        (workspace_id, profile_name, run_id, seq, event_type, payload, prev_sha256, row_sha256)
    VALUES ($1::uuid, $2, $3, $4, $5, $6::jsonb, $7, $8)
    RETURNING seq, event_type, payload, prev_sha256, row_sha256, run_id,
              recorded_at::text AS recorded_at
"""

AUDIT_ROWS = """
    SELECT seq, event_type, payload, prev_sha256, row_sha256, run_id,
           recorded_at::text AS recorded_at
      FROM workspace_audit_events
     WHERE workspace_id = $1::uuid AND profile_name = $2
     ORDER BY seq
"""

COMMITTED_EVENTS = ("published", "scheduled", "schedule_voided")

COMMITTED_HASHES = (
    "SELECT event_type, payload->>'content_sha256' AS digest FROM workspace_audit_events"
    " WHERE workspace_id = $1::uuid AND profile_name = $2 AND event_type = ANY($3::text[])"
    " AND payload->>'content_sha256' IS NOT NULL ORDER BY seq"
)

INSERT_DENIAL = """
    INSERT INTO workspace_denial_events
        (workspace_id, profile_name, run_id, tool_name, reason, detail)
    VALUES ($1::uuid, $2, $3, $4, $5, $6::jsonb)
"""

DENIAL_ROWS = """
    SELECT tool_name, reason, detail, recorded_at::text AS recorded_at
      FROM workspace_denial_events
     WHERE workspace_id = $1::uuid AND profile_name = $2 AND recorded_at >= $3
     ORDER BY recorded_at ASC
"""

RELEASE_KINDS = ("failed", "not_sent", "removed")

DISPATCH_LATEST = """
    SELECT DISTINCT ON (recipient_key) recipient_key, kind, batch_id
      FROM dispatch_intents
     WHERE workspace_id = $1::uuid AND sequence_id = $2 AND recipient_key = ANY($3::text[])
     ORDER BY recipient_key, id DESC
"""

DISPATCH_GENS = """
    SELECT recipient_key, count(*) AS n
      FROM dispatch_intents
     WHERE workspace_id = $1::uuid AND sequence_id = $2 AND recipient_key = ANY($3::text[])
       AND kind = ANY($4::text[])
     GROUP BY recipient_key
"""

DISPATCH_HOLD = """
    SELECT kind FROM dispatch_intents
     WHERE workspace_id = $1::uuid AND sequence_id = '*'
       AND kind IN ('hold', 'hold_cleared')
     ORDER BY id DESC LIMIT 1
"""

INSERT_CLAIM = """
    INSERT INTO dispatch_intents
        (workspace_id, batch_id, sequence_id, recipient_key, kind, generation, tool, label, provider)
    SELECT $1::uuid, $2, $3, r.key, 'claim', r.gen, $4, $5, $8
      FROM unnest($6::text[], $7::int[]) AS r(key, gen)
"""

DISPATCH_OWNED = """
    WITH mine AS (
        SELECT DISTINCT sequence_id, recipient_key FROM dispatch_intents
        WHERE workspace_id = $1::uuid AND batch_id = $2 AND kind = 'claim'
    ), latest AS (
        SELECT DISTINCT ON (d.sequence_id, d.recipient_key)
               d.sequence_id, d.recipient_key, d.kind, d.batch_id
        FROM dispatch_intents d
        JOIN mine m ON m.sequence_id = d.sequence_id AND m.recipient_key = d.recipient_key
        WHERE d.workspace_id = $1::uuid
        ORDER BY d.sequence_id, d.recipient_key, d.id DESC
    )
    SELECT sequence_id, recipient_key FROM latest WHERE batch_id = $2 AND kind = 'claim'
"""

INSERT_DISPATCH_EVENTS = """
    INSERT INTO dispatch_intents (workspace_id, batch_id, sequence_id, recipient_key, kind, detail)
    SELECT $1::uuid, $2, t.s, t.r, t.k, $3
      FROM unnest($4::text[], $5::text[], $6::text[]) AS t(s, r, k)
"""

DISPATCH_ROWS = (
    "SELECT id, batch_id, sequence_id, recipient_key, kind, tool, label, detail,"
    " created_at::text AS created_at FROM dispatch_intents"
    " WHERE workspace_id = $1::uuid AND ($2::text IS NULL OR sequence_id = $2) ORDER BY id DESC"
)


def month_window(year_month: str | None) -> tuple[datetime, datetime]:
    """``[start, end)`` of one UTC month — a range the planner can serve from an index."""
    now = datetime.now(UTC)
    if year_month:
        year, month = (int(part) for part in year_month.split("-", 1))
    else:
        year, month = now.year, now.month
    start = datetime(year, month, 1, tzinfo=UTC)
    end = datetime(year + (month == 12), 1 if month == 12 else month + 1, 1, tzinfo=UTC)
    return start, end


def _parse_unit_decimal(raw: object) -> Decimal:
    d = Decimal(str(raw))
    if not d.is_finite() or d < ZERO_DEC:
        raise InvalidInput(message=f"cost units must be finite and non-negative, got {raw!r}")
    return quantize_credits(d)


def expand_unit_rows(
    record_id: str, usd: Decimal, row: Mapping
) -> list[tuple[str, Decimal, Decimal | None, str | None]]:
    """Expand scalar or dict ``units`` into ``(record_id, usd, units_dec, unit_kind)`` tuples (SS-C3)."""
    if not usd.is_finite() or usd < ZERO_DEC:
        raise InvalidInput(message=f"cost_usd must be finite and non-negative, got {usd!r}")
    units = row.get("units")
    explicit_kind = row.get("unit_kind") or row.get("unit_key")
    if isinstance(units, Mapping):
        items = sorted(units.items(), key=lambda kv: str(kv[0]))
        if not items:
            return [(record_id, usd, None, None)]
        base_uuid = uuid.UUID(record_id)
        out: list[tuple[str, Decimal, Decimal | None, str | None]] = []
        for idx, (k, v) in enumerate(items):
            rid = record_id if idx == 0 else str(uuid.uuid5(base_uuid, str(k)))
            row_usd = usd if idx == 0 else ZERO_DEC
            kind = str(explicit_kind or k) if idx == 0 else str(k)
            out.append((rid, row_usd, _parse_unit_decimal(v), kind))
        return out
    units_dec = _parse_unit_decimal(units) if units is not None else None
    return [(record_id, usd, units_dec, str(explicit_kind) if explicit_kind else None)]


def summarize_denials(profile: str, days: int, recent: int, rows: Sequence[Mapping]) -> dict:
    """Shape ``workspace_denial_events`` rows to match ``Ledgers.denials_summary`` (Task 5.0 7ii).

    ``aappend_denial`` strips ``reason`` from the detail JSON and writes it to the ``reason`` column,
    so the reason code is read from the column and ``source`` from the detail.
    """
    records: list[dict] = []
    for raw in rows:
        detail = raw.get("detail")
        if isinstance(detail, str):
            detail = json.loads(detail)
        meta = dict(detail) if isinstance(detail, Mapping) else {}
        records.append(
            {
                "ts": raw.get("recorded_at"),
                "tool": str(raw.get("tool_name") or "unknown"),
                "decision": str(meta.get("decision") or "deny"),
                "outcome": str(meta.get("outcome") or raw.get("reason") or "denied"),
                "source": meta.get("source"),
                "reason": reason_code(raw.get("reason"), meta.get("outcome")),
                "detail": meta.get("detail", raw.get("reason")),
            }
        )
    return summarize(profile, days, recent, records)


def row_to_audit(row: Mapping) -> AuditRow:
    payload = row["payload"]
    if isinstance(payload, str):
        payload = json.loads(payload)
    return AuditRow(
        seq=int(row["seq"]),
        event_type=str(row["event_type"]),
        payload=dict(payload) if isinstance(payload, Mapping) else {},
        prev_sha256=str(row["prev_sha256"]),
        row_sha256=str(row["row_sha256"]),
        run_id=row["run_id"],
        recorded_at=row["recorded_at"],
    )


def normalize_dispatch_rows_for_replay(rows: list[dict], outcomes: frozenset[str]) -> list[dict]:
    """Translate flat Postgres ``dispatch_intents`` rows (DESC, per-recipient) to Replay shape."""
    if not rows or "sequence_id" not in rows[0]:
        return rows
    out: list[dict] = []
    claims: dict[str, dict] = {}
    for r in reversed(rows):
        kind = r.get("kind")
        bid = r.get("batch_id", "")
        scope = r.get("sequence_id", "")
        rec = r.get("recipient_key")
        if kind == "claim":
            if bid not in claims:
                claims[bid] = {
                    "kind": "claim",
                    "batch_id": bid,
                    "scope": scope,
                    "tool": r.get("tool", ""),
                    "recipients": [],
                    "ts": r.get("created_at", ""),
                    "label": r.get("label"),
                }
                out.append(claims[bid])
            if rec is not None:
                claims[bid]["recipients"].append(str(rec))
        elif kind in outcomes:
            out.append(
                {"kind": "outcome", "batch_id": bid, "state": kind, "detail": r.get("detail")}
            )
        elif kind in ("sent", "not_sent"):
            out.append(
                {
                    "kind": "resolve",
                    "batch_id": bid,
                    "resolution": "sent_recipients" if kind == "sent" else "not_sent",
                    "sent": [str(rec)] if (kind == "sent" and rec) else [],
                }
            )
        elif kind == "removed":
            out.append({"kind": "removed", "scope": scope, "recipients": [str(rec)] if rec else []})
        elif kind in ("hold", "hold_cleared"):
            out.append({"kind": kind, "reason": r.get("detail")})
    return out
