"""Thread/async-safe effect contexts: publish, email and DNC dispatch windows."""

from __future__ import annotations

import contextlib
import contextvars

# Export surface re-exported by the package barrel; the underscore names are explicitly exported.
__all__ = [
    "_dnc_context",
    "_email_context",
    "_publish_context",
    "dnc_context",
    "email_context",
    "in_dnc_context",
    "in_email_context",
    "in_publish_context",
    "publish_context",
]

#: Thread/async-safe flag: True only while ``agent/publish.py`` is dispatching an
#: operator-approved publish. Used by ``_classify_mcp`` to allow Reap publish verbs
#: in that narrow window and deny them everywhere else.
_publish_context: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "agent_publish_context", default=False
)

#: Thread/async-safe flag: True only while ``agent/email_dispatch.py`` is dispatching an
#: operator-approved lead enrollment. Used by ``_classify_mcp`` to allow the Saleshandy
#: enrollment verbs in that narrow window and deny them everywhere else. Mirrors
#: ``_publish_context`` exactly, for the A11 email-enrollment gate.
_email_context: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "agent_email_context", default=False
)


#: Thread/async-safe flag: True only while ``agent/dnc_dispatch.py`` is dispatching an
#: operator-approved DNC add. Mirrors ``_publish_context``/``_email_context`` exactly.
_dnc_context: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "agent_dnc_context", default=False
)


def in_publish_context() -> bool:
    """True when running inside an approved publish dispatch."""
    return _publish_context.get()


@contextlib.contextmanager
def publish_context():
    """Set the publish-context flag for the duration of the block.

    Used by ``agent/publish_dispatch.dispatch_approved_publish`` to wrap the actual
    outbound publish call. ContextVars propagate across async/await, so MCP tool calls
    made by a publisher implementation inside this block see the flag.
    """
    token = _publish_context.set(True)
    try:
        yield
    finally:
        _publish_context.reset(token)


def in_email_context() -> bool:
    """True when running inside an approved enrollment dispatch."""
    return _email_context.get()


@contextlib.contextmanager
def email_context():
    """Set the email-context flag for the duration of the block.

    Used by ``agent/email_dispatch.dispatch_approved_enrollment`` to wrap the actual
    Saleshandy enrollment call. ContextVars propagate across async/await, so a call made
    inside this block sees the flag; the brain's own tool calls never run inside it.
    """
    token = _email_context.set(True)
    try:
        yield
    finally:
        _email_context.reset(token)


def in_dnc_context() -> bool:
    """True when running inside an approved DNC-add dispatch."""
    return _dnc_context.get()


@contextlib.contextmanager
def dnc_context():
    """Set the DNC-context flag for the duration of the block.

    Used by ``agent/dnc_dispatch.dispatch_approved_dnc_add`` to wrap the actual provider
    write. ContextVars propagate across async/await, so a call made inside this block sees
    the flag; the brain's own tool calls never run inside it.

    The three contexts are NOT interchangeable: a publish dispatch cannot open a DNC write,
    and a DNC dispatch cannot open an enrollment. Each effect gets its own window, or the
    gate that approved one set of bytes would authorise a different action entirely.
    """
    token = _dnc_context.set(True)
    try:
        yield
    finally:
        _dnc_context.reset(token)
