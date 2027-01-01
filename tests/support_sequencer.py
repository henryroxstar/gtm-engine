"""Shared harness for the sequencer adapter tests: a fake vendor behind httpx's MockTransport.

``install_fake(monkeypatch, handler)`` swaps the ``httpx.AsyncClient`` the adapter builds for one that
answers from ``handler(request) -> httpx.Response`` and records every request. Nothing leaves the process,
so a test can assert on EXACTLY what the adapter sent: the host, method, path, query, headers and body.
"""

from __future__ import annotations

from collections.abc import Callable

import httpx

from agent.mcp.sequencer import adapter as adapter_mod

Handler = Callable[[httpx.Request], httpx.Response]

#: Captured once at import, so a second ``install_fake`` in the same test replaces the first handler
#: instead of wrapping the first factory (which would let the first handler keep answering).
_REAL_ASYNC_CLIENT = httpx.AsyncClient


class Recorder:
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []

    @property
    def calls(self) -> list[tuple[str, str]]:
        """``[(METHOD, path), …]`` in order."""
        return [(r.method, r.url.path) for r in self.requests]

    def hosts(self) -> set[str]:
        return {r.url.host for r in self.requests}

    def bodies(self) -> list[bytes]:
        return [r.content for r in self.requests]


def install_fake(monkeypatch, handler: Handler) -> Recorder:
    rec = Recorder()

    def wrapped(request: httpx.Request) -> httpx.Response:
        rec.requests.append(request)
        return handler(request)

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(wrapped)
        return _REAL_ASYNC_CLIENT(*args, **kwargs)

    monkeypatch.setattr(adapter_mod.httpx, "AsyncClient", factory)
    return rec


def json_response(data, status: int = 200, headers: dict | None = None) -> httpx.Response:
    return httpx.Response(status, json=data, headers=headers or {})
