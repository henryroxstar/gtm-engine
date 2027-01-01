"""AgentSession — one persistent multi-turn SDK session bound to a single profile."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import TYPE_CHECKING, cast

from gtm_core.brain_meter import BrainMeter, flush_sink, metering_lost_line
from gtm_core.context_metrics import TurnTally, read_context_summary
from gtm_core.ledgers import Ledgers
from gtm_core.metering import BillingUnavailableError, resolve_rates

from ..subagent_limit import SubagentCounter, resolve_max
from . import options as _options

if TYPE_CHECKING:  # type hints only
    from claude_agent_sdk import ClaudeSDKClient

    from ..config import Config

# Keep the pre-split logger name: log routing and filters keyed on "agent.session" must not change.
logger = logging.getLogger("agent.session")

#: Upper bound on the one-off ``get_context_usage`` read (W4 measurement). A measurement must never
#: hold a run open: past this the figures are recorded as unavailable and the run ends normally.
_CONTEXT_SNAPSHOT_TIMEOUT_S = 5.0


# Brain cost rates (USD per 1K tokens) resolve through the shared metering contract:
# env override (BRAIN_INPUT_USD_PER_1K / BRAIN_OUTPUT_USD_PER_1K) → the registry rate
# pinned for the resolved brain model → list-pricing default. Sourcing the rate from the
# *resolved* spec means a brain_plan→brain_cheap (Sonnet→Haiku) fallback bills Haiku
# rates, not Sonnet's. Cache multipliers (1.25x write / 0.10x read) live in
# gtm_core.metering.
class AgentSession:
    """A persistent, multi-turn Claude Code session bound to one profile.

    Lifecycle: ``__init__`` (cheap, no I/O) → ``await connect()`` →
    ``async for text in run(prompt)`` (repeatable) → ``await close()``.
    """

    def __init__(
        self,
        cfg: Config,
        profile: str,
        can_use_tool=None,
        usage_sink=None,
        *,
        allowed_skills: frozenset[str] | None = None,
        resume: str | None = None,
        on_session_id=None,
        measure_context: bool = False,
        cwd: Path | None = None,
        cassette_path: Path | str | None = None,
        hosted_workspace: bool = False,
        run_id: str | None = None,
        node_budget_usd: float | None = None,
    ) -> None:
        self._cfg = cfg
        self._profile = profile
        self._can_use_tool = can_use_tool
        self._cwd = cwd
        self._hosted_workspace = hosted_workspace
        self._run_id = run_id
        # PRD-101 EA-5: a session built for a workspace whose payable headroom is below the
        # session cap carries the clamped budget for its whole life; the store evicts and
        # reconnects it when the headroom shrinks further.
        self._node_budget_usd = node_budget_usd
        self._measure_context = measure_context
        self.run_tally = TurnTally()
        self.context_summary: dict | None = None  # set after the first run; reused by warm runs
        self._context_tried = False
        self._subagents = SubagentCounter(resolve_max(cfg, profile))
        self._usage_sink = usage_sink
        self._allowed_skills = allowed_skills
        self._client = None
        self._connected = False
        self._tenant_plan = None
        self._relay_lease = None
        self._state_relay_lease = None
        self._resume = resume
        self._on_session_id = on_session_id
        self.session_id: str | None = None
        self._running = False
        self._stop_requested = False
        self._meter: BrainMeter | None = None
        self._cassette_path = cassette_path

    @property
    def resumed_from(self) -> str | None:
        """The session id this session was asked to resume (None for a fresh conversation)."""
        return self._resume

    @property
    def profile(self) -> str:
        """The profile this session is bound to."""
        return self._profile

    async def connect(self) -> None:
        """Start the underlying SDK client (idempotent)."""
        if self._connected:
            return
        cassette = self._cassette_path or os.environ.get("GTM_REPLAY_CASSETTE")
        if cassette:
            from ..cassette import CassetteTransport

            self._client = CassetteTransport(cassette, session_id=self.session_id or "root")
            await self._client.connect()
            self._connected = True
            return

        from claude_agent_sdk import ClaudeSDKClient

        # Offload option build (ensure_provisioned / plan_for / container prep) from event loop (S-07)
        options = await asyncio.to_thread(
            _options.build_agent_options,
            self._cfg,
            self._profile,
            can_use_tool=self._can_use_tool,
            allowed_skills=self._allowed_skills,
            run_id=self._run_id,
            resume=self._resume,
            subagent_counter=self._subagents,
            cwd=self._cwd,
            hosted_workspace=self._hosted_workspace,
            node_budget_usd=self._node_budget_usd,
        )
        self._tenant_plan = getattr(options, "_tenant_plan", None)
        self._relay_lease = getattr(options, "_relay_lease", None)
        self._state_relay_lease = getattr(options, "_state_relay_lease", None)
        try:
            self._client = ClaudeSDKClient(options=options)
            self._meter = None
            t0 = time.monotonic()
            await self._client.connect()
            self._connect_startup_ms: int | None = max(
                0, int(round((time.monotonic() - t0) * 1000))
            )
            self._connected = True
        except BaseException:
            if self._tenant_plan:
                self._tenant_plan.discard()
                self._tenant_plan = None
            if self._relay_lease:
                self._relay_lease.revoke()
                self._relay_lease = None
            self._drop_state_lease()
            raise

    async def run(self, prompt: str) -> AsyncGenerator[str, None]:
        """Send ``prompt`` and yield assistant ``TextBlock`` prose as it streams in (auto-connects if needed)."""
        self._running = True
        self._stop_requested = False
        try:
            if not self._connected:
                await self.connect()
            if (
                self._stop_requested
            ):  # /stop arrived while the CLI was still starting: never send the prompt
                self._stop_requested = False
                return

            # Imported lazily so this module imports without the SDK present.
            from claude_agent_sdk import AssistantMessage, ResultMessage, TextBlock

            assert self._client is not None  # connect() guarantees this
            self.run_tally = TurnTally()
            self._subagents.reset(limit=resolve_max(self._cfg, self._profile))
            meter = self._brain_meter()
            startup_ms = getattr(self, "_connect_startup_ms", None)
            self._connect_startup_ms = None
            meter.start_query(mcp_startup_ms=startup_ms)
            await self._client.query(prompt)
            async for msg in self._client.receive_response():
                if isinstance(msg, ResultMessage):
                    self._note_session_id(getattr(msg, "session_id", None))
                for rec in meter.observe(
                    msg
                ):  # records only on the final ResultMessage (delta on a warm client)
                    self._record_cost(rec)
                if isinstance(msg, AssistantMessage):
                    if msg.usage:
                        self.run_tally.note(
                            msg.usage, parent_tool_use_id=getattr(msg, "parent_tool_use_id", None)
                        )
                    for block in msg.content:
                        if isinstance(block, TextBlock):
                            yield block.text
            if note := self._subagents.note:
                yield f"\n\n{note}"
            if self._measure_context and not self._context_tried:
                # Once per session, after the first run (its MCP servers are connected by then). Bounded
                # and non-raising; a failure is recorded as unavailable and not retried.
                self._context_tried = True
                self.context_summary = await read_context_summary(
                    self._client, _CONTEXT_SNAPSHOT_TIMEOUT_S
                )
        finally:
            await self._close_query()
            self._running = False

    def _note_session_id(self, session_id: str | None) -> None:
        """Remember the SDK session id and tell the owner (best-effort: never breaks the stream)."""
        if not session_id:
            return
        self.session_id = session_id
        if self._on_session_id is not None:
            try:
                self._on_session_id(session_id)
            except Exception:  # noqa: BLE001 — persistence of the id must never break a turn
                logger.debug("on_session_id callback failed", exc_info=True)

    async def interrupt(self) -> bool:
        """Interrupt the in-flight turn (F3 ``/stop``). False when nothing is running.

        A turn counts as running from the moment ``run`` is entered, including the seconds a cold session
        spends connecting — then there is nothing to interrupt yet, so the request is remembered and the
        prompt is never sent. An idle but connected session reports ``False``: nothing was stopped.
        """
        if not self._running:
            return False
        if self._client is None or not self._connected:
            self._stop_requested = True
            return True
        # interrupt is the SDK client's live-turn stop; the cassette replay transport has none.
        await cast("ClaudeSDKClient", self._client).interrupt()
        return True

    def _brain_meter(self) -> BrainMeter:
        """This connection's meter (created on first use; rates follow the resolved brain model)."""
        if self._meter is None:
            spec = _options.resolve_model("brain_plan")
            rates = resolve_rates(
                spec, env_input="BRAIN_INPUT_USD_PER_1K", env_output="BRAIN_OUTPUT_USD_PER_1K"
            )
            self._meter = BrainMeter(
                profile=self._profile,
                model=spec.model,
                rates=rates,
                per_run_cap_usd=getattr(self._cfg, "per_run_cap_usd", None),
            )
        return self._meter

    def _record_cost(self, rec) -> None:
        """Route one cost record to the backend's sink or, on the VPS, to the hash-chained ``costs.jsonl``.

        Best-effort: a metering failure must never break the response stream. The cost formula lives in
        :mod:`gtm_core.brain_meter` (one home); the sink owns runtime and scope.

        One exception, and it is the whole point of PRD-107 SS-R5: once the sink has proven the spend
        ledger unreachable (its circuit is open and the wallet is marked), "best-effort" would be a
        silent cost drop — every further model turn would run and bill nothing. So the swallow stops
        and :class:`~gtm_core.metering.BillingUnavailableError` propagates to the executor, which
        fails the run ``ledger_unavailable`` instead of spending untracked.
        """
        if self._usage_sink is not None:
            breaker = getattr(self._usage_sink, "circuit_open", None)
            if breaker is not None and breaker():
                raise BillingUnavailableError(
                    "503 Billing Unavailable: this run's spend could not be recorded, so it stopped "
                    "rather than keep running untracked. The wallet is marked and no further metered "
                    "calls are accepted until an operator reconciles the ledger."
                )
            try:
                self._usage_sink(rec)
            except Exception:  # noqa: BLE001 — metering must never break the stream
                pass  # nosec B110 — intentional best-effort swallow
            return
        try:
            Ledgers(self._cfg, self._profile).append_cost(rec.to_jsonl_dict())
        except (
            OSError,
            ValueError,
        ) as exc:  # ValueError: Ledgers refuses an unsafe profile segment
            from gtm_core.observability import audit_write_failed

            audit_write_failed(exc, "session.runtime.AgentSession._record_cost")

    async def _close_query(self) -> None:
        """End of a query, on every exit: estimate what has no result, then wait for the sink (PRD M5)."""
        try:
            if self._meter is not None:
                for rec in self._meter.end_query():
                    self._record_cost(rec)
            for rec in await flush_sink(self._usage_sink):
                try:
                    Ledgers(self._cfg, self._profile).append_history(metering_lost_line(rec))
                except (OSError, ValueError) as exc:
                    from gtm_core.observability import audit_write_failed

                    audit_write_failed(exc, "session.runtime.AgentSession._close_query")
            breaker = getattr(self._usage_sink, "circuit_open", None)
            if breaker is not None and breaker():
                raise BillingUnavailableError(
                    "503 Billing Unavailable: this run's spend could not be recorded, so it "
                    "stopped rather than complete untracked."
                )
        except BillingUnavailableError:
            raise
        except Exception:  # noqa: BLE001 — closing a query must never mask the run's own outcome
            logger.exception("could not close the query's metering")

    async def close(self) -> None:
        """Disconnect the SDK client and release resources (idempotent)."""
        try:
            if self._client is not None and self._connected:
                await self._client.disconnect()
        finally:
            self._connected = False
            self._client = None
            if self._tenant_plan is not None:
                self._tenant_plan.discard()
                self._tenant_plan = None
            if self._relay_lease is not None:
                self._relay_lease.revoke()
                self._relay_lease = None
            self._drop_state_lease()

    def _drop_state_lease(self) -> None:
        """Revoke this run's runtime-state lease and unlink its ``0400`` file (PRD-107 SS-R2).

        A lease that outlived its run would let a replayed child keep writing ledger rows for a
        workspace whose run is over, so the revoke is on every exit path, not just the happy one.
        """
        if self._state_relay_lease is None:
            return
        from ..state_relay_attach import revoke_state_relay

        revoke_state_relay(self._state_relay_lease)
        self._state_relay_lease = None
