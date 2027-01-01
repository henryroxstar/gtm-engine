"""The keyed hash for a record kept about a person after their data is gone (PRD-081 ``OD-6`` (b)).

Owner decision 2026-11-15 (``081-OD-6`` option b): the suppression rows kept for an erased person,
one per address, hold a keyed hash of the normalised address (and of name plus domain), the key's id,
the reason and a date — never the readable value. The erasure (D8) and the later tasks that keep a hashed record of a person
(the erasure receipt, D13; the opt-out tombstone an account delete keeps, D15) hash through this
module, and this docstring is the one home of what a key change does (below). It is not the only
keyed hash in the repo: ``backend.services.signup_grant`` has its own, under ``BACKEND_JWT_SECRET``,
for the signup-grant record (PRD-080 BL-R19); unifying the two is C35's, not this module's.

**Construction.** ``HMAC-SHA256(scope_key, label || 0x00 || value)``, written ``h1:<hex>``. The
label keeps one use's digest apart from every other use of the same key: an address hashed for
suppression never equals the same address hashed for anything else. ``scope_key`` is derived per
workspace, ``HMAC-SHA256(master, "gtm-pii-hash-scope" || 0x00 || scope)``: a hosted workspace's scope
is its id, a single-tenant tree's scope is :data:`SINGLE_TENANT_SCOPE`.

**Why derived per workspace.** A hosted run's environment has every secret-shaped variable blanked
(``agent.session._tenant_env_scrub``), so the master never reaches it — and it must not: with the
master, a tenant could test addresses against another workspace's kept rows in any leaked copy. But
the gates a hosted run's tools call (``gtm_core.suppression.LedgerIndex.match``) must still match
its own workspace's kept rows, or every gate in a workspace with one erased person refuses every
row. So the backend hands each run its OWN workspace's scope key, under :data:`RUN_SCOPE_ENV` (a
name that is not secret-shaped on purpose: it is that workspace's matching key and nothing more),
and the master stays with the server processes.

**The master is** :data:`MASTER_ENV`, a dedicated variable, never ``BACKEND_JWT_SECRET``: rotating
the session secret (the response to a leaked session key) must never orphan a kept row.

**Never rotate it — the one home of this fact; compose, the example env files, the runtime contract
and the security self-assessment link here.** Changing the key orphans every kept row: the readable
values are gone, so nothing can re-key them. A reader does not then let erased people through: each
kept row carries the :func:`key_id` it was made under, and a reader that finds a row whose key id is
not the current key's answers "suppressed" for every row and logs an ERROR naming the variable (never
its value). So a changed key is an outage of every gate holding a kept row, never a silent re-contact;
the way back is the old key.

**A missing key fails closed.** :func:`keyed_hash` raises :class:`KeyedHashUnavailable`. The erasure
refuses to start without it, and a suppression check that holds a kept row it cannot compare
answers "suppressed" (the stance ``load_suppression_index`` takes on a ledger it cannot read).

**The opt-out tombstones an account delete keeps hash under it too** (PRD-081 GE-R19,
``backend/services/optout_tombstones.py``). Once any tombstone exists, a missing or changed key refuses
every send of every federated-sign-in workspace (every hosted one), because none of them can be told
apart from the sender a tombstone binds; and a federated account's delete holding opt-outs stalls with
a 503 and the delete sweep's alert until the key is back. So a hardened api, worker or mcp refuses to boot
without a usable key (``gtm_core.deploy_env.check_pii_hash_key``).

The digest is still pseudonymised personal data (GDPR Recital 26): it is kept, not anonymised.
Pure stdlib.
"""

from __future__ import annotations

import hashlib
import hmac
import os

__all__ = [
    "MASTER_ENV",
    "RUN_SCOPE_ENV",
    "SINGLE_TENANT_SCOPE",
    "KeyedHashUnavailable",
    "keyed_hash",
    "available",
    "key_id",
    "run_scope_key",
    "short_tag",
]

#: The master key's variable. Server processes only (api, worker, mcp); blanked from a hosted run.
MASTER_ENV = "GTM_PII_HASH_KEY"
#: Where a hosted run finds its own workspace's scope key (hex), set by ``agent.session._tenant_env``.
#: Read only together with ``GTM_WORKSPACE_ID`` naming the same scope.
RUN_SCOPE_ENV = "GTM_WORKSPACE_MATCH_SALT"
#: The scope of a tree that is not a hosted workspace (an operator box, a laptop).
SINGLE_TENANT_SCOPE = "single-tenant"
#: A master shorter than this is refused: a short HMAC key is a guessable one.
MIN_MASTER_CHARS = 32
#: The version prefix every digest carries, so a later construction can sit beside this one.
PREFIX = "h1:"
_SCOPE_LABEL = b"gtm-pii-hash-scope\x00"
_KEY_CHECK_LABEL = b"gtm-pii-hash-key-check\x00"


class KeyedHashUnavailable(RuntimeError):
    """No usable key for this scope: nothing may be hashed, and nothing hashed may be matched."""


def _master() -> bytes | None:
    value = (os.environ.get(MASTER_ENV) or "").strip()
    return value.encode("utf-8") if len(value) >= MIN_MASTER_CHARS else None


def _scope_key(scope: str) -> bytes:
    master = _master()
    if master is not None:
        return hmac.new(master, _SCOPE_LABEL + scope.encode("utf-8"), hashlib.sha256).digest()
    run_key = (os.environ.get(RUN_SCOPE_ENV) or "").strip()
    named = (os.environ.get("GTM_WORKSPACE_ID") or "").strip()
    # An operator brain's CLI has no workspace id and no master (agent.operator_env): its run key is the
    # single-tenant scope's, so the gates its shell runs still match the kept rows.
    if run_key and (named == scope or (not named and scope == SINGLE_TENANT_SCOPE)):
        try:
            key = bytes.fromhex(run_key)
        except ValueError:
            key = b""
        if len(key) == 32:
            return key
    raise KeyedHashUnavailable(
        f"no keyed-hash key for this workspace: {MASTER_ENV} is unset or shorter than "
        f"{MIN_MASTER_CHARS} characters, and no run key names this workspace"
    )


def keyed_hash(label: str, value: str, *, scope: str) -> str:
    """``h1:<hex>`` — the keyed hash of an already-normalised ``value`` for one ``label`` and scope.

    The caller normalises (``gtm_core.suppression`` owns what an address or a person key is); this
    function never folds case or trims, so two callers cannot disagree on a value silently.
    Raises :class:`KeyedHashUnavailable` without a key, ``ValueError`` for an empty label or value.
    """
    if not label or not value:
        raise ValueError("a keyed hash needs a label and a value")
    digest = hmac.new(
        _scope_key(scope), label.encode("utf-8") + b"\x00" + value.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    return PREFIX + digest


def key_id(scope: str) -> str:
    """``k1:<16 hex>`` — which key a digest was made under, stored beside it in every kept row.

    A short HMAC of a fixed label under the scope key: it names the key without revealing anything
    about it, so a reader can tell a changed key (every digest silently stops matching) from a person
    who was never erased, and fail closed instead. Raises :class:`KeyedHashUnavailable` without a key.
    """
    return "k1:" + hmac.new(_scope_key(scope), _KEY_CHECK_LABEL, hashlib.sha256).hexdigest()[:16]


def available(scope: str) -> bool:
    """Whether :func:`keyed_hash` can hash for ``scope`` in this process."""
    try:
        _scope_key(scope)
    except KeyedHashUnavailable:
        return False
    return True


def run_scope_key(workspace_id: str) -> str | None:
    """The hex scope key a hosted run of ``workspace_id`` is handed (:data:`RUN_SCOPE_ENV`).

    Only from the master: ``None`` when this process has none, and then the run gets nothing and
    its gates fail closed on a kept row.
    """
    master = _master()
    if master is None or not workspace_id:
        return None
    return hmac.new(master, _SCOPE_LABEL + workspace_id.encode("utf-8"), hashlib.sha256).hexdigest()


def short_tag(value: str, *, scope: str = SINGLE_TENANT_SCOPE) -> str:
    """A short deterministic log tag for a person-shaped value — never the value itself.

    Failure warnings about one address (the opt-out sweep's) must survive Art. 17 erasure, so
    they carry this tag instead of the raw address (PRD-101 PI-R3.3). Keyed when a key exists
    (``t1:`` + 12 hex of the ``log-tag`` digest), an unkeyed SHA-256 prefix otherwise (``t0:``) —
    a log line is never worth raising over, so this never raises and a blank value is the
    constant ``t1:empty``. Normalises strip+lower here (unlike :func:`keyed_hash`) because the
    caller is a log statement, not a kept-row writer.
    """
    normalized = value.strip().lower()
    if not normalized:
        return "t1:empty"
    if available(scope):
        return "t1:" + keyed_hash("log-tag", normalized, scope=scope)[len(PREFIX) :][:12]
    return "t0:" + hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:12]
