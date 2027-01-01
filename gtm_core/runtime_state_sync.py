"""Run one coroutine from synchronous code, or refuse with an actionable message.

The runtime-state port is synchronous because two of its three adapters are: the file adapter does
local I/O and the relay adapter does one blocking loopback POST. The Postgres adapter is not — it
drives ``asyncpg``, whose pool is bound to the event loop that created it.

So this helper does the one safe thing in each case:

  * **No running loop** (a CLI, a hook, a stdio worker child): run the coroutine to completion on
    a fresh loop.
  * **Inside a running loop**: refuse. Blocking the loop would deadlock it, and handing the
    coroutine to a *different* thread's loop would drive an asyncpg pool from a loop it was never
    created on. The caller must ``await`` the adapter's ``a*`` twin instead — which is what the
    backend, the worker and the relay all do.
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine

from gtm_core.errors import GtmError


class SyncOverAsyncRefused(GtmError):
    """A synchronous runtime-state call was made from inside a running event loop."""

    default_http_status = 500
    default_code = "internal_error"


def run_sync[T](coroutine: Coroutine[object, object, T]) -> T:
    """Await ``coroutine`` from synchronous code. See the module docstring for the two cases."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coroutine)
    coroutine.close()
    raise SyncOverAsyncRefused(
        message=(
            "this runtime-state adapter is Postgres-backed and cannot be driven synchronously "
            "from inside a running event loop; await its a* method instead "
            "(e.g. aappend_audit, arecord_cost)"
        )
    )
