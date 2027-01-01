"""The one place a brain query's cost is read (PRD 2026-10-29 M1-M3).

The CLI reports what it enforces on the final ``ResultMessage``: ``model_usage[model].costUSD`` sums to
``total_cost_usd``, the number ``max_budget_usd`` stops on, subagents included. Per-``AssistantMessage``
usage is not that number: the CLI sends one message per content block with the whole message's usage, output
is a start-of-stream snapshot, and subagent messages never reach the stream. So cost is recorded once per
query per model, from the result.

Two facts shape the helper:

* ``total_cost_usd`` and ``model_usage`` are **cumulative per connection**, reset by a
  ``ConversationResetMessage``. A reused client (a warm session) therefore records the **delta** from the
  previous result; a one-shot client has no previous total and records the whole.
* A stream can end with no result (cancel, crash). The query is then **estimated** from per-message usage,
  de-duplicated by ``message_id`` (the last value per id), and marked ``basis='estimated'``.

Pure: messages in, :class:`~gtm_core.metering.CostRecord` out. Callers own the sink and the awaiting.
Layering: ``agent/`` imports this module, never the reverse.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import time
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from typing import Any

from gtm_core.metering import CostRecord
from gtm_core.metering.money import token_cost_usd, usd_for_ledger
from gtm_core.telemetry import QueryTelemetryTracker, TurnTelemetry

_log = logging.getLogger(__name__)

#: A 1-hour cache write is priced at 2x the input rate; a 5-minute write at ``CACHE_WRITE_MULT`` (1.25x).
CACHE_WRITE_1H_MULT = 2.0
#: A step the CLI stopped at ``per_run_cap_usd`` cannot honestly have cost more than a multiple of it.
CREDIBLE_CAP_MULTIPLE = 2.0

#: Longest a call site waits for its sink's in-flight writes at the end of a query.
FLUSH_TIMEOUT_S = 30.0

BASIS_CLI = "cli"
BASIS_REGISTRY = "registry"
BASIS_ESTIMATED = "estimated"

_TOKEN_KEYS = (
    ("inputTokens", "input_tokens"),
    ("outputTokens", "output_tokens"),
    ("cacheCreationInputTokens", "cache_creation_input_tokens"),
    ("cacheReadInputTokens", "cache_read_input_tokens"),
)


def _num(value: Any) -> float | None:
    """A finite, non-negative number, else ``None`` (bool and str are not numbers here)."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) and value >= 0 else None


def estimate_usd(usage: dict | None, rates: tuple[float, float]) -> float:
    """Registry-rate cost of one usage dict. The 1h cache write is 2x, the 5m write 1.25x, a read 0.1x."""
    u = usage or {}
    rate_in, rate_out = rates

    def tok(key: str) -> float:
        return _num(u.get(key)) or 0.0

    written = tok("cache_creation_input_tokens")
    split_raw = u.get("cache_creation")
    split = split_raw if isinstance(split_raw, dict) else {}
    one_hour = min(_num(split.get("ephemeral_1h_input_tokens")) or 0.0, written)
    five_min = min(_num(split.get("ephemeral_5m_input_tokens")) or 0.0, written - one_hour)
    lump = written - one_hour - five_min  # no breakdown for these: the 5-minute rate
    cost = token_cost_usd(
        tok("input_tokens"),
        tok("output_tokens"),
        in_per_1k=rate_in,
        out_per_1k=rate_out,
        cache_write=five_min + lump,
        cache_read=tok("cache_read_input_tokens"),
        cache_write_1h=one_hour,
    )
    return usd_for_ledger(cost)


class BrainMeter:
    """Per-connection metering state. One instance per ``ClaudeSDKClient`` (or per one-shot stream).

    Feed every message to :meth:`observe`; it returns the records when a ``ResultMessage`` arrives. Call
    :meth:`end_query` in the call site's ``finally``: it returns the estimate when no result was seen.
    """

    def __init__(
        self,
        *,
        profile: str | None,
        model: str,
        rates: tuple[float, float],
        stage: str | None = None,
        per_run_cap_usd: float | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._profile = profile
        self._model = (
            model  # the resolved spec's model: the label for an estimate with no model of its own
        )
        self._rates = rates
        self._stage = stage
        self._cap = per_run_cap_usd
        # cumulative per connection: model -> {costUSD, <token keys>} as of the previous ResultMessage
        self._last: dict[str, dict[str, float]] = {}
        # this query's per-message usage, last value per message id: id -> (model, usage)
        self._msgs: dict[str, tuple[str, dict]] = {}
        self._anon = 0
        self._telemetry = QueryTelemetryTracker(clock=clock)
        self._last_telemetry: TurnTelemetry | None = None

    def start_query(self, *, mcp_startup_ms: int | None = None) -> None:
        """Mark the start of a query (call immediately before ``client.query(prompt)``)."""
        self._telemetry.start(mcp_startup_ms=mcp_startup_ms)

    @property
    def last_telemetry(self) -> TurnTelemetry | None:
        """Return the telemetry snapshot captured for the most recently finished query."""
        return self._last_telemetry

    # -- feeding ------------------------------------------------------------------------------------

    def observe(self, msg: Any) -> list[CostRecord]:
        """Take one stream message. Returns records only for a ``ResultMessage``. Never raises."""
        try:
            return self._observe(msg)
        except Exception:  # noqa: BLE001 — metering must never break the run
            _log.exception(
                "brain meter failed to read a message; the query falls back to an estimate"
            )
            return []

    def _observe(self, msg: Any) -> list[CostRecord]:
        kind = type(msg).__name__
        if kind == "AssistantMessage":
            self._telemetry.observe_assistant(msg)
            usage = getattr(msg, "usage", None)
            if isinstance(usage, dict) and usage:
                mid = getattr(msg, "message_id", None)
                if not isinstance(mid, str) or not mid:
                    self._anon += 1
                    mid = f"_anon{self._anon}"
                model = getattr(msg, "model", None)
                self._msgs[mid] = (
                    model if isinstance(model, str) and model else self._model,
                    usage,
                )
        elif kind == "ConversationResetMessage":
            self._last.clear()  # the SDK zeroes its running totals on a reset
        elif kind == "ResultMessage":
            return self._on_result(msg)
        return []

    def end_query(self) -> list[CostRecord]:
        """The query ended. With no result seen, estimate from the per-message usage; then forget it."""
        try:
            return self._estimate_pending()
        except Exception:  # noqa: BLE001
            _log.exception("brain meter failed to estimate an unfinished query")
            return []
        finally:
            self._msgs.clear()
            self._telemetry.reset()

    # -- result -------------------------------------------------------------------------------------

    def _on_result(self, msg: Any) -> list[CostRecord]:
        try:
            records = self._from_result(msg)
            pending, self._msgs = self._msgs, {}
            if records is None:  # unreadable result: fall back to what the messages said
                self._msgs = pending
                records = self._estimate_pending()
                self._msgs = {}
            return records
        finally:
            self._msgs.clear()
            self._telemetry.reset()

    def _from_result(self, msg: Any) -> list[CostRecord] | None:
        usage = getattr(msg, "model_usage", None)
        if not isinstance(usage, dict) or not usage:
            _log.warning("ResultMessage has no model_usage; recording an estimate")
            return None
        parsed: dict[str, dict[str, float]] = {}
        for model, entry in usage.items():
            row = self._valid_entry(entry)
            if row is None:
                _log.warning("model_usage[%r] is malformed; recording an estimate", model)
                return None
            parsed[str(model)] = row

        deltas = {m: self._delta(m, row) for m, row in parsed.items()}
        self._last = {m: dict(row) for m, row in parsed.items()}
        records: list[CostRecord] = []
        for model, d in deltas.items():
            if not any(d[k] for k, _ in _TOKEN_KEYS) and not d["costUSD"]:
                continue
            provider = usage[model].get("provider") if isinstance(usage[model], dict) else None
            basis, cost = BASIS_CLI, d["costUSD"]
            if (provider not in (None, "firstParty")) or (
                cost == 0 and any(d[k] for k, _ in _TOKEN_KEYS)
            ):
                _log.warning(
                    "model %s: provider=%s costUSD=%s; pricing at registry rates",
                    model,
                    provider,
                    cost,
                )
                basis, cost = BASIS_REGISTRY, estimate_usd(self._tokens_as_usage(d), self._rates)
            records.append(self._record(model, cost, basis, d))

        if self._cap and sum(r.cost_usd for r in records) > CREDIBLE_CAP_MULTIPLE * self._cap:
            _log.warning(
                "query cost %.4f is not credible against per_run_cap_usd=%s; recording an estimate",
                sum(r.cost_usd for r in records),
                self._cap,
            )
            return None
        return records

    @staticmethod
    def _valid_entry(entry: Any) -> dict[str, float] | None:
        if not isinstance(entry, dict):
            return None
        cost = _num(entry.get("costUSD"))
        if cost is None:
            return None
        row = {"costUSD": cost}
        for key, _ in _TOKEN_KEYS:
            value = _num(entry.get(key, 0))
            if value is None:
                return None
            row[key] = value
        return row

    def _delta(self, model: str, row: dict[str, float]) -> dict[str, float]:
        """This query's share of a cumulative total. A total that went DOWN means the SDK reset: take it whole."""
        prev = self._last.get(model)
        if prev is None or row["costUSD"] < prev["costUSD"]:
            return dict(row)
        return {k: max(0.0, row[k] - prev.get(k, 0.0)) for k in row}

    @staticmethod
    def _tokens_as_usage(d: dict[str, float]) -> dict:
        return {
            "input_tokens": d["inputTokens"],
            "output_tokens": d["outputTokens"],
            "cache_creation_input_tokens": d["cacheCreationInputTokens"],
            "cache_read_input_tokens": d["cacheReadInputTokens"],
        }

    # -- estimate -----------------------------------------------------------------------------------

    def _estimate_pending(self) -> list[CostRecord]:
        by_model: dict[str, dict[str, float]] = {}
        for model, usage in self._msgs.values():
            acc = by_model.setdefault(
                model, {"input_tokens": 0, "output_tokens": 0, "cc": 0, "cr": 0}
            )
            acc["input_tokens"] += _num(usage.get("input_tokens")) or 0
            acc["output_tokens"] += _num(usage.get("output_tokens")) or 0
            acc["cc"] += _num(usage.get("cache_creation_input_tokens")) or 0
            acc["cr"] += _num(usage.get("cache_read_input_tokens")) or 0
            acc.setdefault("usages", []).append(usage)  # type: ignore[arg-type]
        records: list[CostRecord] = []
        for model, acc in by_model.items():
            tokens = acc["input_tokens"] + acc["output_tokens"] + acc["cc"] + acc["cr"]
            if not tokens:
                continue  # a zero-token cancel leaves no row
            cost = round(sum(estimate_usd(u, self._rates) for u in acc["usages"]), 6)  # type: ignore[union-attr]
            d = {
                "costUSD": cost,
                "inputTokens": acc["input_tokens"],
                "outputTokens": acc["output_tokens"],
                "cacheCreationInputTokens": acc["cc"],
                "cacheReadInputTokens": acc["cr"],
            }
            records.append(self._record(model, cost, BASIS_ESTIMATED, d))
        return records

    def _record(self, model: str, cost: float, basis: str, d: dict[str, float]) -> CostRecord:
        cache_write = int(d["cacheCreationInputTokens"])
        cache_read = int(d["cacheReadInputTokens"])
        snap = self._telemetry.snapshot(
            cache_read_tokens=cache_read, cache_write_tokens=cache_write
        )
        self._last_telemetry = snap
        return CostRecord(
            runtime="vps",  # a sink may replace() this with its own runtime and scope
            source="brain",
            cost_usd=round(cost, 6),
            model_or_sku=model,
            profile=self._profile,
            stage=self._stage,
            input_tokens=int(d["inputTokens"]),
            output_tokens=int(d["outputTokens"]),
            cache_creation_input_tokens=cache_write,
            cache_read_input_tokens=cache_read,
            basis=basis,
            duration_ms=snap.duration_ms,
            ttft_ms=snap.ttft_ms,
            mcp_startup_ms=snap.mcp_startup_ms,
            turn_count=snap.turn_count,
            tool_call_count=snap.tool_call_count,
        )


async def flush_sink(sink: Any) -> list[CostRecord]:
    """Wait for a sink's in-flight writes and return the records it could not write (PRD M5).

    A sink with no ``flush`` (the synchronous ledger path) has nothing in flight. A record that
    exhausted its retries is logged at error level (Sentry) here; the caller also writes a
    ``metering_lost`` line to the run's ledger so the loss is never silent and never a zero row.
    """
    flush = getattr(sink, "flush", None)
    if flush is None:
        return []
    try:
        lost = list(await asyncio.wait_for(flush(), timeout=FLUSH_TIMEOUT_S))
    except TimeoutError:
        # A stalled database must not hang the end of every query. The writes are still in flight, not lost:
        # the terminal hook waits on them (state.await_meter_writes) and the reconciler is the backstop.
        _log.error(
            "brain meter: sink flush timed out after %ss; writes still in flight", FLUSH_TIMEOUT_S
        )
        return []
    except Exception:  # noqa: BLE001 — metering must never break the run
        _log.exception("brain meter could not flush its sink")
        return []
    for rec in lost:
        _log.error(
            "metering_lost: stage=%s model=%s cost_usd=%s run_id=%s",
            rec.stage,
            rec.model_or_sku,
            rec.cost_usd,
            rec.run_id,
        )
    return lost


def metering_lost_line(rec: CostRecord) -> dict[str, Any]:
    """The ``history.jsonl`` audit line for a record that could not be written."""
    return {
        "event": "metering_lost",
        "tool": rec.source,
        "model": rec.model_or_sku,
        "stage": rec.stage,
        "run_id": rec.run_id,
        "cost_usd": rec.cost_usd,
        "basis": rec.basis,
    }


async def metered_stream(
    stream: AsyncGenerator[Any, None],
    meter: BrainMeter,
    sink: Callable[[CostRecord], None],
    *,
    on_lost: Callable[[CostRecord], None] | None = None,
) -> AsyncIterator[Any]:
    """Yield every message of a one-shot stream, recording its cost once, from the final ``ResultMessage``.

    One record per model, in every exit path (a normal finish, an error result, a budget stop, a cancel or
    an exception), and the stream does not end until the sink has written them (PRD M1, M5). A record the
    sink could not write is logged by :func:`flush_sink` and handed to ``on_lost`` (the stage's
    ``metering_lost`` ledger line); it is never recorded as zero.
    """

    def _emit(records: list[CostRecord]) -> None:
        for rec in records:
            try:
                sink(rec)
            except Exception:  # noqa: BLE001 — metering must never break the stage
                _log.exception("brain cost sink failed")

    try:
        # aclosing: an exception in the CALLER'S loop body must close the inner stream and run this
        # finally NOW, not whenever the garbage collector finalises the generator (after the terminal
        # hook has already charged).
        async with contextlib.aclosing(stream):
            async for msg in stream:
                _emit(meter.observe(msg))
                yield msg
    finally:
        try:
            _emit(meter.end_query())
            for rec in await flush_sink(sink):
                if on_lost is not None:
                    try:
                        on_lost(rec)
                    except (OSError, ValueError):
                        _log.exception("could not write the metering_lost line")
        except Exception:  # noqa: BLE001 — closing a stage's metering must not mask its outcome
            _log.exception("could not close the stage's metering")


def compute_turn_cost_usd(usage: dict | Any, model: str | None = None) -> float:
    """Compute turn cost in USD from an Anthropic usage dict/object."""
    from gtm_core.metering import resolve_rates
    from gtm_core.models import pricing_spec, resolve_model

    rates = resolve_rates(
        pricing_spec(model or resolve_model("brain_plan").model),
        env_input="BRAIN_INPUT_USD_PER_1K",
        env_output="BRAIN_OUTPUT_USD_PER_1K",
    )
    if not isinstance(usage, dict):
        usage_dict = {
            "input_tokens": getattr(usage, "input_tokens", 0),
            "output_tokens": getattr(usage, "output_tokens", 0),
            "cache_creation_input_tokens": getattr(usage, "cache_creation_input_tokens", 0),
            "cache_read_input_tokens": getattr(usage, "cache_read_input_tokens", 0),
        }
    else:
        usage_dict = usage
    return estimate_usd(usage_dict, rates)


def worst_case_call_usd(
    prompt: str, system: str | None, model: str | None, max_output_tokens: int
) -> float:
    """What one direct Messages call can cost at most, for holding it to a budget before it is sent.

    Every allowed output token, plus the input estimated high: 2 ASCII characters a token, and one
    token a byte for everything else (scripts such as Chinese run near a token a character). The
    input is an estimate, not a count, so unusually dense text can exceed it. The system prompt
    carries ``cache_control``, so it is priced as a cache write.
    """

    def tokens(text: str) -> int:
        ascii_chars = sum(c.isascii() for c in text)
        return ascii_chars // 2 + len(text.encode("utf-8", "surrogatepass")) - ascii_chars

    usage = {
        "input_tokens": tokens(prompt),
        "cache_creation_input_tokens": tokens(system or ""),
        "output_tokens": max_output_tokens,
    }
    return compute_turn_cost_usd(usage, model)
