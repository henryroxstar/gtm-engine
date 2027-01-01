"""Cloudflare R2 storage client (S3-compatible API via boto3).

Implements Phase 1 (media host uploader) and Phase 2 (artifact mirror / presigned URLs).

Containment & security invariants:
  - Credentials from Doppler / env, never echoed to logs or ledgers.
  - Endpoints pinned to Cloudflare R2 storage domain.
  - Presigning is local cryptographic signing (SigV4) with zero network call.
"""

from __future__ import annotations

import contextlib
import mimetypes
import os
import re
import secrets
import uuid
from pathlib import Path
from typing import Any

from .media_host import EgressRefused, MediaHostError, _safe_source
from .paths import _safe_segment, resolve_content_root

_DEFAULT_PRIVATE_BUCKET = "gtm-content-prd"
#: (connect_s, read_s, attempts) for the request-path HEAD in :func:`object_exists`; a few seconds
#: and one attempt, so an unreachable R2 costs one short wait, not a stalled api worker.
_HEAD_TIMEOUTS: tuple[float, float, int] = (3.0, 3.0, 1)
_DEFAULT_PUBLIC_BUCKET = "gtm-public-prd"


def is_configured() -> bool:
    """Check if Cloudflare R2 credentials are set in the environment."""
    return bool(
        os.getenv("R2_ACCOUNT_ID")
        and os.getenv("R2_ACCESS_KEY_ID")
        and os.getenv("R2_SECRET_ACCESS_KEY")
    )


def private_bucket() -> str:
    """The private bucket every call here targets unless a caller names another. The one home for
    the ``R2_BUCKET_NAME``-or-default resolution the uploads, deletes and the erasure job's R2
    adapter share (PI-R3.3)."""
    return os.getenv("R2_BUCKET_NAME") or _DEFAULT_PRIVATE_BUCKET


def get_s3_client(
    account_id: str | None = None,
    access_key: str | None = None,
    secret_key: str | None = None,
    *,
    timeouts: tuple[float, float, int] | None = None,
) -> Any:
    """Create a boto3 S3 client configured for Cloudflare R2.

    ``timeouts`` is ``(connect_s, read_s, max_attempts)`` for a caller whose wait must be bounded
    (a HEAD on the request path); left ``None``, boto3's own defaults apply, which suit the
    uploads and downloads that run off the request path.
    """
    import boto3
    from botocore.config import Config

    acc_id = account_id or os.getenv("R2_ACCOUNT_ID")
    key_id = access_key or os.getenv("R2_ACCESS_KEY_ID")
    secret = secret_key or os.getenv("R2_SECRET_ACCESS_KEY")

    if not acc_id or not key_id or not secret:
        raise MediaHostError(
            "R2 credentials not configured (R2_ACCOUNT_ID, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY)"
        )

    endpoint_url = f"https://{acc_id}.r2.cloudflarestorage.com"

    return boto3.client(
        "s3",
        endpoint_url=endpoint_url,
        aws_access_key_id=key_id,
        aws_secret_access_key=secret,
        region_name="auto",
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "path"},
            **(
                {
                    "connect_timeout": timeouts[0],
                    "read_timeout": timeouts[1],
                    "retries": {"max_attempts": timeouts[2]},
                }
                if timeouts
                else {}
            ),
        ),
    )


def upload_file(
    file_path: Path,
    key: str,
    *,
    bucket: str | None = None,
    content_type: str | None = None,
    s3_client: Any = None,
) -> str:
    """Upload a file to an R2 bucket and return its object key."""
    if not file_path.is_file():
        raise MediaHostError(f"Cannot upload non-existent file: {file_path}")

    target_bucket = bucket or os.getenv("R2_BUCKET_NAME") or _DEFAULT_PRIVATE_BUCKET
    client = s3_client or get_s3_client()

    extra_args: dict[str, str] = {}
    ctype = content_type or mimetypes.guess_type(str(file_path))[0]
    if ctype:
        extra_args["ContentType"] = ctype

    client.upload_file(
        str(file_path),
        target_bucket,
        key,
        ExtraArgs=extra_args if extra_args else None,
    )
    return key


def generate_presigned_url(
    key: str,
    *,
    bucket: str | None = None,
    expires_in: int = 3600,
    client_method: str = "get_object",
    s3_client: Any = None,
) -> str:
    """Generate a presigned SigV4 URL for direct browser access."""
    target_bucket = bucket or os.getenv("R2_BUCKET_NAME") or _DEFAULT_PRIVATE_BUCKET
    client = s3_client or get_s3_client()

    params: dict[str, Any] = {"Bucket": target_bucket, "Key": key}

    url: str = client.generate_presigned_url(
        ClientMethod=client_method,
        Params=params,
        ExpiresIn=expires_in,
    )
    return url


def object_exists(key: str, *, bucket: str | None = None, s3_client: Any = None) -> bool:
    """``HEAD`` one private object; ``True`` only when R2 answers.

    Any :class:`botocore.exceptions.ClientError` is ``False``, not just a 404: an S3-compatible
    store answers HEAD on a missing key with 403 when the credential lacks ``ListBucket``, and a
    presigned GET would fail the same way, so R2 saying no for any reason means "do not redirect
    there". A non-``ClientError`` (connection refused, timeout) says nothing about the object and
    propagates; the only caller (PRD-081 GE-R18 artifact download) already treats any raised error
    as "serve the local file", which keeps the fallback decision in one place.

    The default client waits a bounded time (:data:`_HEAD_TIMEOUTS`): this HEAD runs synchronously
    on the download route, and boto3's defaults (60 s connect/read × retries) would hold the api
    worker's event loop for minutes against a black-holed endpoint before the fallback could run.
    """
    from botocore.exceptions import ClientError

    target_bucket = bucket or os.getenv("R2_BUCKET_NAME") or _DEFAULT_PRIVATE_BUCKET
    client = s3_client or get_s3_client(timeouts=_HEAD_TIMEOUTS)
    try:
        client.head_object(Bucket=target_bucket, Key=key)
    except ClientError:
        return False
    return True


_COMPANY_PREFIX = re.compile(
    r"^[A-Za-z0-9-]+/(?:content|profiles|staging)/[A-Za-z0-9][A-Za-z0-9_-]*/$"
)

#: (connect_s, read_s, attempts) for the request-path GET in :func:`read_object` — same reasoning
#: as :data:`_HEAD_TIMEOUTS`: a black-holed endpoint must cost seconds, not an api worker's loop.
_GET_TIMEOUTS: tuple[float, float, int] = (3.0, 10.0, 1)

#: A single artifact served through the api is capped here. Larger deliverables go out as a
#: presigned redirect (``generate_presigned_url``), which streams from R2 and never buffers.
MAX_INLINE_OBJECT_BYTES = 64 * 1024 * 1024


def delete_object(key: str, *, bucket: str | None = None) -> bool:
    """Delete ONE private object; ``True`` when R2 accepted the delete.

    S3's delete is idempotent — a key that was already gone answers success — so this is safe to
    retry, which is what the self-service artifact delete and the retention sweep both need:
    each removes the object BEFORE the row that points at it, so a failure leaves the row and a
    repeat call resumes (PRD-107 SS-R7, the ordering ``workspace_tombstones`` already follows).
    A :class:`MediaHostError` says R2 refused; the caller decides whether that is fatal.

    No ``s3_client`` seam, unlike its neighbours: nothing injects one, and the injected-client
    parameter is typed loosely enough that adding two more would grow a ratchet that is full
    (``tests/lint/test_inline_suppression_ratchet.py``). Callers that need a stub patch this
    function, which is what its tests do.
    """
    from botocore.exceptions import ClientError

    target_bucket = bucket or private_bucket()
    client = get_s3_client(timeouts=_HEAD_TIMEOUTS)
    try:
        client.delete_object(Bucket=target_bucket, Key=key)
    except ClientError as exc:
        raise MediaHostError(f"R2 refused to delete {key!r}: {exc}") from exc
    return True


def read_object(
    key: str,
    *,
    bucket: str | None = None,
    max_bytes: int = MAX_INLINE_OBJECT_BYTES,
) -> bytes | None:
    """``GET`` one private object's bytes, or ``None`` when it is not there.

    ``None`` and not a raise for a missing key, so a caller serving an artifact can fall through
    to its next source; any other :class:`botocore.exceptions.ClientError` (a refused credential,
    a throttled request) raises :class:`MediaHostError`, because guessing "not there" would turn
    a misconfiguration into a silent 410 for a file that exists. An object over ``max_bytes`` is
    refused rather than buffered into the api worker's memory.
    """
    from botocore.exceptions import ClientError

    target_bucket = bucket or private_bucket()
    client = get_s3_client(timeouts=_GET_TIMEOUTS)
    try:
        resp = client.get_object(Bucket=target_bucket, Key=key)
    except ClientError as exc:
        code = str((exc.response or {}).get("Error", {}).get("Code", ""))
        if code in ("404", "NoSuchKey", "NotFound"):
            return None
        raise MediaHostError(f"R2 could not read {key!r}: {exc}") from exc
    body = resp.get("Body")
    if body is None:  # a stub without a stream answers nothing rather than empty bytes
        return None
    with contextlib.closing(body):
        length = int(resp.get("ContentLength") or 0)
        if length > max_bytes:
            raise MediaHostError(f"R2 object {key!r} is {length} bytes, over the {max_bytes} cap")
        data = body.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise MediaHostError(
                f"R2 object {key!r} exceeded the {max_bytes}-byte streaming read cap"
            )
        return bytes(data)


def delete_prefix(
    prefix: str,
    *,
    bucket: str | None = None,
    s3_client: Any = None,
) -> int:
    """Delete every private object under one company's prefix and return how many.

    Only ``{workspace}/content/{company}/`` is accepted (PRD-075 A1-R9 step 7): the trailing slash keeps
    ``acme`` from reaching ``acme-two``, and a bare workspace or ``content/`` prefix would erase more
    than one company. Raises :class:`MediaHostError` when R2 reports a failure for any object, so a
    company delete answers "incomplete" and a repeat call resumes (listing again is the retry).
    Public media (``{profile}/{token}/{file}``) is a different prefix and is never touched (D13).
    """
    if not _COMPANY_PREFIX.fullmatch(prefix or ""):
        raise ValueError(f"not a company's private prefix: {prefix!r}")
    return _delete_under(prefix, bucket=bucket, s3_client=s3_client)


def delete_workspace_prefix(
    workspace_id: str,
    *,
    bucket: str | None = None,
    s3_client: Any = None,
) -> int:
    """Delete every private object of one workspace (``{workspace_id}/``) and return how many.

    The account-delete purge (PRD-081 GE-R1 item 5). Only a canonical workspace UUID is accepted and
    the prefix is always that id followed by a slash, so one workspace can never reach another whose
    id merely starts the same way, and an empty or path-shaped id is refused before any call. Same
    pinned endpoint and credentials as every other call here (:func:`get_s3_client`); no new egress.
    Raises :class:`MediaHostError` when R2 reports a failure for any object, so the delete's tombstone
    stays open and the sweep retries (listing again is the retry). Public media lives in the public
    bucket under ``{profile}/{token}/{file}`` and is never touched (081-OD-3).
    """
    try:
        canonical = str(uuid.UUID(str(workspace_id)))
    except (ValueError, TypeError, AttributeError):
        raise ValueError(f"not a workspace id: {workspace_id!r}") from None
    if canonical != workspace_id:
        raise ValueError(f"not a canonical workspace id: {workspace_id!r}")
    return _delete_under(f"{canonical}/", bucket=bucket, s3_client=s3_client)


def _delete_under(prefix: str, *, bucket: str | None, s3_client: Any) -> int:
    """List and delete every private object under an already-validated ``prefix``."""
    target_bucket = bucket or os.getenv("R2_BUCKET_NAME") or _DEFAULT_PRIVATE_BUCKET
    client = s3_client or get_s3_client()
    deleted = 0
    for page in client.get_paginator("list_objects_v2").paginate(
        Bucket=target_bucket, Prefix=prefix
    ):
        keys = [{"Key": o["Key"]} for o in page.get("Contents", [])]
        if not keys:
            continue
        resp = client.delete_objects(Bucket=target_bucket, Delete={"Objects": keys, "Quiet": True})
        errors = resp.get("Errors") or []
        if errors:
            codes = sorted({str(e.get("Code", "error")) for e in errors})
            raise MediaHostError(
                f"R2 refused to delete {len(errors)} object(s): {', '.join(codes)}"
            )
        deleted += len(keys)
    return deleted


def r2_media_uploader(
    asset_path: str,
    profile: str,
    *,
    content_root: Path | None = None,
    s3_client: Any = None,
) -> list[str]:
    """Upload an approved render to the public R2 bucket, satisfying the media_host uploader seam.

    Enforces containment per PRD §5:
      - Source must resolve under the content root.
      - Source cannot be customer PII (e.g. accounts/ directory).
      - Destination key uses an unguessable 128-bit random token.
    """
    _safe_segment(profile, "profile")
    root = content_root if content_root is not None else resolve_content_root()
    source = _safe_source(Path(asset_path), content_root=root)

    # Refuse PII paths from entering the public bucket (PRD §5 containment #4)
    rel = source.relative_to(root.resolve())
    if "accounts" in rel.parts:
        raise EgressRefused(f"Refusing to upload customer account data to public bucket: {rel}")

    public_bucket = os.getenv("R2_PUBLIC_BUCKET", _DEFAULT_PUBLIC_BUCKET)
    token = secrets.token_hex(16)
    filename = source.name
    key = f"{profile}/{token}/{filename}"

    upload_file(source, key, bucket=public_bucket, s3_client=s3_client)

    # Construct public URL
    base_url = os.getenv("R2_PUBLIC_BASE_URL", "").rstrip("/")
    if base_url:
        public_url = f"{base_url}/{key}"
    else:
        acc_id = os.getenv("R2_ACCOUNT_ID", "account")
        public_url = f"https://{public_bucket}.{acc_id}.r2.cloudflarestorage.com/{key}"

    return [public_url]
