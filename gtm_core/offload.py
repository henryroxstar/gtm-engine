"""One bounded executor for blocking work the backend's event loop must not do itself.

PRD-080 BL-R8 (finding F-19): bcrypt hashing (register, login, password change, account delete)
and the ``costs.jsonl`` scans behind the budget guards used to run inline in coroutines, so one
slow call stalled every other request and every open event stream. They now run here: a small
fixed pool, shared by every site, with the caller's :mod:`contextvars` carried across (the same
contract as :func:`asyncio.to_thread`, which uses the loop's unbounded default executor instead).

Bounded on purpose. A fixed ``MAX_WORKERS`` means a burst of logins queues on the pool rather
than spawning a thread per request; the loop itself never waits. It is sized for short calls
(a bcrypt round, a ledger scan): the ten-minute launcher provisioning in
``agent/pipeline_executor.py`` and ``AgentSession.connect`` runs through ``asyncio.to_thread``
instead, so one provisioning run cannot hold all four workers and starve sign-in.

Threads are created lazily by the pool, so importing this module starts none.
"""

from __future__ import annotations

import asyncio
import contextvars
import functools
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

#: Workers shared by every offloaded call in the process. Small by design (see module doc).
MAX_WORKERS = 4

#: The named prefix is what lets a test tell this pool from the loop thread and from the loop's
#: default executor (``asyncio_N``).
_executor = ThreadPoolExecutor(max_workers=MAX_WORKERS, thread_name_prefix="gtm-offload")


async def run_blocking[**P, R](fn: Callable[P, R], /, *args: P.args, **kwargs: P.kwargs) -> R:
    """Run ``fn(*args, **kwargs)`` on the bounded pool and await its result.

    Exceptions propagate unchanged, so a strict ledger read still raises
    :class:`gtm_core.ledgers.LedgerUnreadableError` to the caller that fails closed on it.
    """
    loop = asyncio.get_running_loop()
    ctx = contextvars.copy_context()
    return await loop.run_in_executor(_executor, functools.partial(ctx.run, fn, *args, **kwargs))
