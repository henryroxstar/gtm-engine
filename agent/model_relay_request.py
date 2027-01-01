"""Reading a tenant CLI's request body at the model relay (split out of ``model_key_relay.py``).

Lifted because ``model_key_relay.py`` sits under §R10's 500-line cap and PRD-109 ``FS-R2`` adds the
keep-alive pool, the gateway headers and the failover loop to it. What moved is the half of the
handler that faces the CLIENT rather than the provider: turning the bytes the CLI posted into one
buffer the relay can forward. It is pure reading — no credential, no upstream, no lease — which is
why it separates cleanly and why nothing here needs to know what the body means.

Both encodings the Messages API can arrive in are handled: a plain ``Content-Length`` body, and
``Transfer-Encoding: chunked``. The chunked reader is hand-rolled rather than delegated to
``http.server`` because ``BaseHTTPRequestHandler`` does not de-chunk for you, and the relay must
hold the whole body before it can forward it — it may need to present the same bytes to a second
credential when the first is rate-limited.

:data:`MAX_REQUEST_BODY_BYTES` is the ceiling on what one turn may carry. It exists so a malformed
or hostile ``Content-Length`` cannot make the worker allocate unboundedly: the relay answers ``413``
instead of reading, and it checks the running total while de-chunking rather than trusting the sum
of the chunk sizes.
"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler

from gtm_core.errors import GtmError, InvalidInput

__all__ = [
    "MAX_REQUEST_BODY_BYTES",
    "RelayBodyTooLargeError",
    "read_request_body",
]

#: 32 MiB ceiling per Messages API request.
MAX_REQUEST_BODY_BYTES = 32 * 1024 * 1024

#: How much of a chunked body to pull in one read, and the cap on a single size line.
_READ_SLICE = 65536


class RelayBodyTooLargeError(GtmError):
    """The request body exceeded :data:`MAX_REQUEST_BODY_BYTES`; answered as HTTP 413."""

    default_http_status = 413
    default_code = "payload_too_large"


def _read_chunked_body(handler: BaseHTTPRequestHandler, max_bytes: int) -> bytes:
    """De-chunk a ``Transfer-Encoding: chunked`` request body, refusing one over ``max_bytes``.

    The total is checked as it accumulates, not after: a body that declares a thousand 1 MiB chunks
    must be refused at the 33rd rather than read into memory first. A truncated chunk is an error
    rather than a short read, because forwarding half a JSON body upstream would surface as a
    provider-side parse failure that looks like the provider's fault.
    """
    chunks: list[bytes] = []
    total = 0
    while True:
        size_line = handler.rfile.readline(_READ_SLICE).strip()
        if not size_line:
            break
        chunk_len = int(size_line.split(b";", 1)[0], 16)
        if chunk_len < 0:
            raise InvalidInput(message="negative chunk length in Transfer-Encoding: chunked")
        if chunk_len == 0:
            while handler.rfile.readline(_READ_SLICE) not in (b"\r\n", b"\n", b""):
                pass
            break
        total += chunk_len
        if total > max_bytes:
            raise RelayBodyTooLargeError("payload_too_large", "request body exceeds 32 MiB limit")
        chunk = handler.rfile.read(chunk_len)
        if len(chunk) != chunk_len:
            raise InvalidInput(message="truncated chunk payload")
        chunks.append(chunk)
        handler.rfile.read(2)  # trailing CRLF
    return b"".join(chunks)


def read_request_body(
    handler: BaseHTTPRequestHandler, max_bytes: int = MAX_REQUEST_BODY_BYTES
) -> bytes:
    """The whole request body, whichever of the two encodings it arrived in."""
    te = (handler.headers.get("Transfer-Encoding") or "").lower()
    if "chunked" in te:
        return _read_chunked_body(handler, max_bytes)
    raw_len = handler.headers.get("Content-Length")
    if not raw_len:
        return b""
    length = int(raw_len)
    if length < 0:
        raise InvalidInput(message="negative Content-Length")
    if length > max_bytes:
        raise RelayBodyTooLargeError("payload_too_large", "request body exceeds 32 MiB limit")
    if length == 0:
        return b""
    data = handler.rfile.read(length)
    if len(data) != length:
        raise InvalidInput(message="truncated request body")
    return data
