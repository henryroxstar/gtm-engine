"""Per-run capability leases for the runtime-state relay (PRD-107 SS-R2).

A stdio MCP worker child gets no ``DATABASE_URL``. What it gets instead is a lease: a **256-bit
HMAC** over ``(workspace_id, profile, run_id, nonce)`` under a key that never leaves the worker
process, carried in a ``0400`` file whose *path* — never its contents — travels in
``GTM_STATE_RELAY_LEASE_FILE``.

Two properties matter, and both are why this is its own module rather than a corner of the relay:

* **The workspace is inside the signature.** A token cannot be re-aimed at another tenant's rows by
  editing it; the relay re-derives the workspace from the validated lease and treats any
  ``workspace_id`` in the request body as a cross-check to refuse (``422``), never as an input.
* **Revocation is immediate and total.** :meth:`LeaseMinter.revoke` drops the token from the
  registry *and* unlinks its file, so a lease replayed after the run ends is unknown, not merely
  flagged — the relay answers ``401`` before it acquires a pool connection.

Split out of :mod:`agent.runtime_state_relay` for the 500-line ceiling, and because the minting and
validation rules are the part a reviewer must be able to read end to end in one place.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path

from gtm_core.errors import InvalidInput, ValidationError
from gtm_core.runtime_state import LEASE_PREFIX

#: Signature bytes — 256-bit, matching the capability's stated strength.
SIGNATURE_BYTES = 32
_LEASE_FILE_MODE = 0o400
_LEASE_DIR_MODE = 0o700
#: Q2: under GTM_TENANT_LAUNCHER=1, 0o750 / 0o440 keep POSIX ACL mask r-x / r-- so default ACL
#: entries for the tenant UID grant read access while group::--- and other::--- deny every peer.
_LAUNCHER_LEASE_FILE_MODE = 0o440
_LAUNCHER_LEASE_DIR_MODE = 0o750
_LAUNCHER_LEASE_SUBDIR = ".lease"


@dataclass
class StateRelayLease:
    """One run's capability: what it may write, and where it is allowed to write it."""

    token: str
    workspace_id: str
    profile: str
    run_id: str | None = None
    lease_epoch: int | None = None
    node_id: str | None = None  # the pack node this lease writes for (PRD-117 CH-R4)
    lease_file: Path | None = None
    _revoked: bool = field(default=False, init=False, repr=False)

    def revoke(self) -> None:
        """Mark this lease dead. Idempotent: a run's ``finally`` may fire more than once."""
        self._revoked = True

    @property
    def revoked(self) -> bool:
        return self._revoked

    def with_profile(self, profile: str) -> StateRelayLease:
        """A copy bound to another profile of the SAME workspace.

        The security boundary a lease holds is the workspace: every profile inside it belongs to one
        tenant, and a backend writer legitimately addresses more than one (``wallet._audit`` writes
        the ``_billing`` pseudo-profile, ``callers/audit.record_refusal`` writes whichever profile
        the request named). Re-deriving a lease for the caller's own workspace keeps that boundary
        intact while letting those writers work; the workspace itself is never re-derivable, because
        it is inside the HMAC.
        """
        clone = StateRelayLease(
            token=self.token,
            workspace_id=self.workspace_id,
            profile=profile,
            run_id=self.run_id,
            lease_epoch=self.lease_epoch,
            node_id=self.node_id,
            lease_file=self.lease_file,
        )
        clone._revoked = self._revoked
        return clone


def _sign(key: bytes, signed_payload: str) -> str:
    return hmac.new(key, signed_payload.encode("utf-8"), hashlib.sha256).hexdigest()


def _encode_token(signed_payload: str, signature: str) -> str:
    body = base64.urlsafe_b64encode(signed_payload.encode("utf-8")).decode("ascii")
    return f"{LEASE_PREFIX}{body}.{signature}"


def _decode_token(token: str) -> tuple[str, str]:
    """``(signed_payload, signature)`` from a presented token. Raises ``ValidationError`` on junk.

    ``ValidationError`` rather than a bare ``ValueError`` (the repo's one-error-type rule); it
    subclasses both ``InvalidInput`` and ``ValueError``, so a caller catching either still works.
    """
    if not token.startswith(LEASE_PREFIX):
        raise ValidationError(message="not a runtime-state lease token")
    body, dot, signature = token[len(LEASE_PREFIX) :].partition(".")
    if not dot or not body or not signature:
        raise ValidationError(message="malformed runtime-state lease token")
    return base64.urlsafe_b64decode(body.encode("ascii")).decode("utf-8"), signature


class LeaseMinter:
    """Mints, validates and revokes one worker process's run leases."""

    def __init__(self) -> None:
        # A per-process key, never written down: forging a lease for another workspace needs it.
        self._key = secrets.token_bytes(SIGNATURE_BYTES)
        self._leases: dict[str, StateRelayLease] = {}

    def issue(
        self,
        workspace_id: str,
        profile: str,
        *,
        run_id: str | None = None,
        lease_epoch: int | None = None,
        node_id: str | None = None,
    ) -> StateRelayLease:
        """Mint one run's capability, bound to its workspace and profile by the signature."""
        if not workspace_id or not profile:
            raise InvalidInput(message="a lease needs both a workspace_id and a profile")
        signed_payload = f"{workspace_id}:{profile}:{run_id or ''}:{secrets.token_hex(16)}"
        lease = StateRelayLease(
            token=_encode_token(signed_payload, _sign(self._key, signed_payload)),
            workspace_id=workspace_id,
            profile=profile,
            run_id=run_id,
            lease_epoch=lease_epoch,
            node_id=node_id,
        )
        self._leases[lease.token] = lease
        return lease

    def validate(self, presented: str) -> StateRelayLease | None:
        """The live lease a token names, or ``None``.

        Verifies the HMAC first, in constant time, then liveness, then that the signed payload still
        names the lease it was issued for: a token that verifies but disagrees with the registry is
        a forged-or-mixed capability and is refused like any other.
        """
        if not presented:
            return None
        try:
            signed_payload, signature = _decode_token(presented)
        except (ValueError, binascii.Error, UnicodeDecodeError):
            return None
        if not hmac.compare_digest(_sign(self._key, signed_payload), signature):
            return None
        known = self._leases.get(presented)
        if known is None or known.revoked:
            return None
        fields = signed_payload.split(":")
        if len(fields) < 3 or fields[0] != known.workspace_id or fields[1] != known.profile:
            return None
        return known

    def revoke(self, lease: StateRelayLease) -> None:
        """Forget a lease and unlink its file, so a post-run replay is unknown rather than stale."""
        lease.revoke()
        self._leases.pop(lease.token, None)
        if lease.lease_file is not None:
            try:
                Path(lease.lease_file).unlink()
            except OSError:
                pass  # already gone; the registry drop above is what makes the replay fail

    def revoke_all(self) -> None:
        for lease in list(self._leases.values()):
            lease.revoke()
        self._leases.clear()

    @property
    def active_count(self) -> int:
        return len(self._leases)

    @staticmethod
    def write_lease_file(
        lease: StateRelayLease,
        directory: Path | str,
        *,
        launcher_mode: bool | None = None,
    ) -> Path:
        """Put a lease's token in a private file; return the path a child's env carries.

        Local dev uses ``0o700`` / ``0o400``. Under ``GTM_TENANT_LAUNCHER=1`` (Task 5.0 Q2), the
        file lands inside ``<directory>/.lease/`` at ``0o750`` / ``0o440`` so inherited POSIX ACLs
        let both ``backend`` and ``tenant_uid`` read while ``group::---`` / ``other::---`` refuse
        every other tenant UID.
        """
        from gtm_core.deploy_env import isolation_mode

        use_launcher = (
            isolation_mode() == "launcher" if launcher_mode is None else bool(launcher_mode)
        )
        root = Path(directory)
        if use_launcher and root.name != _LAUNCHER_LEASE_SUBDIR:
            root = root / _LAUNCHER_LEASE_SUBDIR
        dir_mode = _LAUNCHER_LEASE_DIR_MODE if use_launcher else _LEASE_DIR_MODE
        file_mode = _LAUNCHER_LEASE_FILE_MODE if use_launcher else _LEASE_FILE_MODE
        root.mkdir(mode=dir_mode, parents=True, exist_ok=True)
        # nosemgrep: python.lang.security.audit.insecure-file-permissions.insecure-file-permissions -- local 0o700 is owner-only; launcher 0o750 sets POSIX ACL mask r-x while g::---/o::--- block peers (Q2).
        root.chmod(dir_mode)
        path = root / f"state-relay-{secrets.token_hex(8)}.lease"
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, file_mode)
        try:
            # nosemgrep: python.lang.security.audit.insecure-file-permissions.insecure-file-permissions -- local 0o400 is owner-only; launcher 0o440 sets POSIX ACL mask r-- so tenant_uid reads via ACL (Q2).
            os.fchmod(fd, file_mode)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(lease.token)
        except OSError:
            path.unlink(missing_ok=True)
            raise
        lease.lease_file = path
        return path
