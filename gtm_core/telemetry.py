"""Turn & node latency telemetry helpers and CLI reporting (PRD-102 ER-R1).

Pure stdlib module (zero network, zero runtime ``Any``, <= 220 LOC) shared by
``gtm_core.brain_meter``, ``gtm_core.observability``, and ``gtm_core.ledger_cli``.
"""

from __future__ import annotations

import json
import math
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol


class _AsyncFetchConn(Protocol):
    async def fetch(self, query: str, *args: object) -> Sequence[Mapping[str, object]]: ...


@dataclass(frozen=True)
class TurnTelemetry:
    """Latency and tool-activity metrics captured on one streaming brain query."""

    duration_ms: int | None = None
    ttft_ms: int | None = None
    mcp_startup_ms: int | None = None
    turn_count: int = 0
    tool_call_count: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0


class QueryTelemetryTracker:
    """Per-query latency, TTFT, turn-count, and tool-call accumulator for ``BrainMeter``."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._started_at: float | None = None
        self._ttft_ms: int | None = None
        self._mcp_startup_ms: int | None = None
        self._seen_turn_ids: set[str] = set()
        self._seen_tool_ids: set[str] = set()
        self._turn_count = 0
        self._tool_call_count = 0

    def _safe_now(self) -> float | None:
        try:
            val = self._clock()
        except (OSError, RuntimeError, TypeError, ValueError, ZeroDivisionError):
            return None
        return float(val) if isinstance(val, int | float) and math.isfinite(val) else None

    def start(self, *, mcp_startup_ms: int | None = None) -> None:
        self._started_at = self._safe_now()
        self._ttft_ms = None
        self._mcp_startup_ms = (
            max(0, int(mcp_startup_ms))
            if isinstance(mcp_startup_ms, int) and not isinstance(mcp_startup_ms, bool)
            else None
        )
        self._seen_turn_ids.clear()
        self._seen_tool_ids.clear()
        self._turn_count = 0
        self._tool_call_count = 0

    def reset(self) -> None:
        self._started_at = None
        self._ttft_ms = None
        self._mcp_startup_ms = None
        self._seen_turn_ids.clear()
        self._seen_tool_ids.clear()
        self._turn_count = 0
        self._tool_call_count = 0

    def elapsed_ms(self) -> int | None:
        if self._started_at is None:
            return None
        now = self._safe_now()
        if now is None:
            return None
        return max(0, int(round((now - self._started_at) * 1000.0)))

    def observe_assistant(self, msg: object) -> None:
        if self._ttft_ms is None:
            self._ttft_ms = self.elapsed_ms()
        mid = getattr(msg, "message_id", None) or getattr(msg, "id", None)
        if isinstance(mid, str) and mid:
            if mid not in self._seen_turn_ids:
                self._seen_turn_ids.add(mid)
                self._turn_count += 1
        else:
            self._turn_count += 1
        content = getattr(msg, "content", None)
        if not isinstance(content, list | tuple):
            return
        for block in content:
            is_tool = type(block).__name__ == "ToolUseBlock" or (
                isinstance(block, dict) and block.get("type") == "tool_use"
            )
            if not is_tool:
                continue
            bid = block.get("id") if isinstance(block, dict) else getattr(block, "id", None)
            if isinstance(bid, str) and bid:
                if bid not in self._seen_tool_ids:
                    self._seen_tool_ids.add(bid)
                    self._tool_call_count += 1
            else:
                self._tool_call_count += 1

    def snapshot(self, *, cache_read_tokens: int = 0, cache_write_tokens: int = 0) -> TurnTelemetry:
        return TurnTelemetry(
            duration_ms=self.elapsed_ms(),
            ttft_ms=self._ttft_ms,
            mcp_startup_ms=self._mcp_startup_ms,
            turn_count=self._turn_count,
            tool_call_count=self._tool_call_count,
            cache_read_tokens=cache_read_tokens,
            cache_write_tokens=cache_write_tokens,
        )


def derive_cache_hit_ratio(
    input_tokens: int,
    cache_write_tokens: int,
    cache_read_tokens: int,
) -> float | None:
    """Return prompt-cache read fraction ``cache_read / (input + write + read)``, or ``None`` if 0."""
    denom = (
        max(0, int(input_tokens)) + max(0, int(cache_write_tokens)) + max(0, int(cache_read_tokens))
    )
    if denom <= 0:
        return None
    return round(max(0, int(cache_read_tokens)) / denom, 4)


def _percentile(sorted_vals: list[float], pct: float) -> float | None:
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return round(sorted_vals[0], 2)
    rank = (len(sorted_vals) - 1) * pct
    lo = int(rank)
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = rank - lo
    return round(sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * frac, 2)


def _to_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    return None


def _to_float(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value)
    return None


def _parse_iso(ts: object) -> datetime | None:
    if not isinstance(ts, str) or not ts:
        return None
    raw = ts[:-1] + "+00:00" if ts.endswith("Z") else ts
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def _winning_attempt_rows(
    rows: Sequence[Mapping[str, object]],
) -> list[Mapping[str, object]]:
    """Keep only rows from the highest ``attempt`` per ``(run_id, stage)`` (PRD-101 PI-R2.1)."""
    max_attempt: dict[tuple[str, str], int] = {}
    for row in rows:
        rid = row.get("run_id")
        if not isinstance(rid, str) or not rid:
            continue
        stage = str(row.get("stage") or row.get("op") or row.get("tool") or "unknown")
        att = _to_int(row.get("attempt"))
        att_val = att if att is not None and att >= 1 else 1
        key = (rid, stage)
        if att_val > max_attempt.get(key, 0):
            max_attempt[key] = att_val
    kept: list[Mapping[str, object]] = []
    for row in rows:
        rid = row.get("run_id")
        if isinstance(rid, str) and rid:
            stage = str(row.get("stage") or row.get("op") or row.get("tool") or "unknown")
            att = _to_int(row.get("attempt"))
            att_val = att if att is not None and att >= 1 else 1
            if att_val < max_attempt.get((rid, stage), 1):
                continue
        kept.append(row)
    return kept


async def fetch_winning_attempt_cost_rows(
    conn: _AsyncFetchConn,
    workspace_id: str,
    *,
    days: int = 30,
) -> list[dict[str, object]]:
    """Fetch ``cost_records`` filtered to each run's winning ``runs.attempts`` (PRD-101 PI-R2.1)."""
    rows = await conn.fetch(
        """SELECT c.recorded_at AS ts, c.stage, c.model,
                  c.run_id, c.attempt, c.billable,
                  c.cost_usd_v2 AS cost_usd,
                  c.input_tokens, c.output_tokens,
                  c.cache_write_tokens AS cache_creation_input_tokens,
                  c.cache_read_tokens AS cache_read_input_tokens,
                  c.duration_ms, c.ttft_ms, c.mcp_startup_ms,
                  c.turn_count, c.tool_call_count
             FROM cost_records c
             LEFT JOIN runs r
               ON r.id::text = c.run_id AND r.workspace_id = c.workspace_id
            WHERE c.workspace_id = $1::uuid
              AND c.recorded_at >= now() - make_interval(days => $2::int)
              AND (r.id IS NULL OR c.attempt = r.attempts)
            ORDER BY c.recorded_at DESC""",
        workspace_id,
        max(1, int(days)),
    )
    return [dict(r) for r in rows]


def summarize_cost_rows(
    rows: Sequence[Mapping[str, object]],
    *,
    days: int = 30,
    now: datetime | None = None,
) -> dict[str, object]:
    """Group ``costs.jsonl`` rows by ``(stage, model)`` over trailing ``days``."""
    cutoff = (now or datetime.now(UTC)) - timedelta(days=max(1, days))
    groups: dict[tuple[str, str], list[Mapping[str, object]]] = {}
    total_rows = 0

    for row in _winning_attempt_rows(rows):
        dt = _parse_iso(row.get("ts"))
        if dt is not None and dt < cutoff:
            continue
        stage = str(row.get("stage") or row.get("op") or row.get("tool") or "unknown")
        model = str(row.get("model") or "unknown")
        groups.setdefault((stage, model), []).append(row)
        total_rows += 1

    entries: list[dict[str, object]] = []
    for (stage, model), items in sorted(groups.items()):
        durs = sorted(
            float(v) for r in items if (v := _to_int(r.get("duration_ms"))) is not None and v >= 0
        )
        ttfts = sorted(
            float(v) for r in items if (v := _to_int(r.get("ttft_ms"))) is not None and v >= 0
        )
        mcps = sorted(
            float(v)
            for r in items
            if (v := _to_int(r.get("mcp_startup_ms"))) is not None and v >= 0
        )
        in_tok = sum(max(0, _to_int(r.get("input_tokens")) or 0) for r in items)
        cw_tok = sum(max(0, _to_int(r.get("cache_creation_input_tokens")) or 0) for r in items)
        cr_tok = sum(max(0, _to_int(r.get("cache_read_input_tokens")) or 0) for r in items)
        cost_usd = round(sum(_to_float(r.get("cost_usd")) or 0.0 for r in items), 6)
        entries.append(
            {
                "stage": stage,
                "model": model,
                "count": len(items),
                "p50_ms": _percentile(durs, 0.50),
                "p90_ms": _percentile(durs, 0.90),
                "ttft_p50_ms": _percentile(ttfts, 0.50),
                "mcp_p50_ms": _percentile(mcps, 0.50),
                "cache_hit_ratio": derive_cache_hit_ratio(in_tok, cw_tok, cr_tok),
                "cost_usd": cost_usd,
            }
        )

    return {
        "days": max(1, days),
        "total_rows": total_rows,
        "groups": entries,
    }


def _fmt_ms(val: object) -> str:
    num = _to_float(val)
    return "-" if num is None else f"{int(round(num))}ms"


def _fmt_pct(val: object) -> str:
    num = _to_float(val)
    return "-" if num is None else f"{num * 100:.1f}%"


def format_latency_table(summary: Mapping[str, object], *, profile: str = "") -> str:
    """Render an aligned human-readable latency summary table."""
    groups_raw = summary.get("groups")
    groups = groups_raw if isinstance(groups_raw, list) else []
    days = summary.get("days", 30)
    if not groups:
        target = f" for profile '{profile}'" if profile else ""
        return f"No latency telemetry recorded{target} in the last {days} days."

    headers = ("Stage", "Model", "N", "p50", "p90", "TTFT p50", "MCP p50", "Cache", "Cost USD")
    body: list[tuple[str, ...]] = []
    for item in groups:
        if not isinstance(item, Mapping):
            continue
        cost = _to_float(item.get("cost_usd")) or 0.0
        body.append(
            (
                str(item.get("stage", "-")),
                str(item.get("model", "-")),
                str(item.get("count", 0)),
                _fmt_ms(item.get("p50_ms")),
                _fmt_ms(item.get("p90_ms")),
                _fmt_ms(item.get("ttft_p50_ms")),
                _fmt_ms(item.get("mcp_p50_ms")),
                _fmt_pct(item.get("cache_hit_ratio")),
                f"${cost:.4f}",
            )
        )
    widths = [max(len(headers[i]), *(len(row[i]) for row in body)) for i in range(len(headers))]
    lines = [
        "  ".join(headers[i].ljust(widths[i]) for i in range(len(headers))),
        "  ".join("-" * widths[i] for i in range(len(headers))),
    ]
    for row in body:
        lines.append("  ".join(row[i].ljust(widths[i]) for i in range(len(headers))))
    return "\n".join(lines)


def read_cost_jsonl_rows(costs_path: object) -> list[dict[str, object]]:
    """Read valid JSON object rows from a ``costs.jsonl`` file (missing file -> ``[]``)."""
    from pathlib import Path

    path = Path(str(costs_path))
    if not path.is_file():
        return []
    rows: list[dict[str, object]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        text = line.strip()
        if not text:
            continue
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            rows.append(parsed)
    return rows


def render_latency_report(
    costs_path: object,
    *,
    profile: str,
    days: int = 30,
    as_json: bool = False,
) -> str:
    """Load ``costs.jsonl`` and return either JSON or an aligned text latency table."""
    rows = read_cost_jsonl_rows(costs_path)
    summary = summarize_cost_rows(rows, days=days)
    summary["profile"] = profile
    if as_json:
        return json.dumps(summary, indent=2, ensure_ascii=False)
    return format_latency_table(summary, profile=profile)
