"""SS-T3 (PRD-107 SS-R3) — the two runtime-state modes, without a database.

The laptop half of the dual-mode contract, and the mode-resolution rules that decide which half a
process gets. Everything here is pure: no Postgres, no relay, no network. The hosted half — real
rows in ``workspace_audit_events`` — is ``tests/backend/test_hosted_runtime_consumers_live.py``.

What it holds:

* ``ENV=development`` with ``GTM_WORKSPACE_ID`` unset writes the local ``*.jsonl`` and
  ``suppression.csv`` shapes and opens **zero** sockets. A Cowork user with no Docker must not
  notice PRD-107 exists.
* A hardened environment with ``GTM_HOSTED_SINGLE_STORE=1`` and no workspace raises an actionable
  refusal instead of writing local files nobody monitors (PRD-107 UX-13).
* The relay and pool branches resolve to the adapters they name, and the relay client refuses a
  non-loopback URL — the lease is a capability, and it does not travel off the host.
* ``child_state_env`` forwards exactly the four single-store variables and never a ``DATABASE_URL``.
* The audit-chain verifier is discriminating: it passes a sound chain and names a gap, a rewrite and
  a re-order separately (§R18 — a check that cannot fail is not a check).
"""

from __future__ import annotations

import socket
from pathlib import Path

import pytest

from gtm_core.runtime_state import (
    GENESIS_SHA256,
    HOSTED_SINGLE_STORE_ENV,
    STATE_RELAY_LEASE_FILE_ENV,
    STATE_RELAY_URL_ENV,
    WORKSPACE_ID_ENV,
    AuditRow,
    HostedSingleStoreMisconfigured,
    RuntimeStateUnavailable,
    child_state_env,
    resolve_runtime_state,
    row_sha256,
    verify_audit_chain,
)
from gtm_core.runtime_state_file import JsonlSqliteRuntimeStateAdapter
from gtm_core.runtime_state_pg import PostgresRuntimeStateAdapter
from gtm_core.runtime_state_relay_client import RelayHttpRuntimeStateAdapter, _is_loopback_url

_DEV = {"ENV": "development"}
_HARDENED = {"ENV": "production"}
_WS = "11111111-2222-3333-4444-555555555555"


@pytest.fixture
def no_sockets(monkeypatch):
    """Count every socket a test opens. The laptop mode must open none."""
    opened: list[str] = []
    real_socket = socket.socket
    real_create_connection = socket.create_connection

    class CountingSocket(real_socket):  # noqa: N801 — mirrors the class it wraps
        def connect(self, address):
            opened.append(f"socket.connect:{address}")
            return super().connect(address)

        def connect_ex(self, address):
            opened.append(f"socket.connect_ex:{address}")
            return super().connect_ex(address)

    def counting_create_connection(address, *args, **kwargs):
        opened.append(f"create_connection:{address}")
        return real_create_connection(address, *args, **kwargs)

    monkeypatch.setattr(socket, "socket", CountingSocket)
    monkeypatch.setattr(socket, "create_connection", counting_create_connection)
    return opened


def _chain(count: int = 3) -> list[AuditRow]:
    """A sound hash chain of ``count`` rows, built the way the adapters build one."""
    rows: list[AuditRow] = []
    prev = GENESIS_SHA256
    for seq in range(1, count + 1):
        payload = {"n": seq, "content_sha256": f"digest-{seq}"}
        digest = row_sha256(prev, seq, "published", payload)
        rows.append(AuditRow(seq, "published", payload, prev, digest))
        prev = digest
    return rows


# -- laptop mode -------------------------------------------------------------------------------
def test_development_without_a_workspace_writes_local_files_and_opens_no_sockets(
    tmp_path: Path, no_sockets
):
    """The zero-Docker promise: real JSONL and CSV on disk, nothing on the network."""
    from gtm_core.ledgers import Ledgers
    from gtm_core.suppression import writer

    port = resolve_runtime_state(profile="acme-example", content_root=tmp_path, environ=dict(_DEV))
    assert isinstance(port, JsonlSqliteRuntimeStateAdapter)

    port.record_cost(
        {
            "cost_usd": "0.5",
            "model": "claude-haiku-4-5",
            "tool": "rocketreach",
            "units": 2,
            "unit_kind": "lookups",
        }
    )
    port.append_denial({"tool": "Bash", "reason": "denied", "detail": "shell egress"})
    assert port.unit_total("rocketreach", "lookups") == 2.0

    ledgers = Ledgers(type("Cfg", (), {"content_root": tmp_path})(), "acme-example")
    ledgers.append_history({"event": "published", "content_sha256": "digest-1"})
    assert ledgers.published_content_hashes() == {"digest-1"}
    assert [r["event"] for r in ledgers.iter_history()] == ["published"]

    # The real suppression CSV, written by the one writer §R21 names — not a hand-rolled stand-in.
    from gtm_core.suppression.model import Suppression

    ledger_path = tmp_path / "acme-example" / "suppression.csv"
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    writer.record(
        ledger_path,
        [Suppression(email="dana@example.test", reason="dnc-optout", date="2026-11-30")],
    )
    assert ledger_path.is_file(), "no local suppression.csv was written"
    assert "dana@example.test" in ledger_path.read_text(encoding="utf-8")

    assert (tmp_path / "acme-example" / "costs.jsonl").is_file()
    assert (tmp_path / "acme-example" / "denials.jsonl").is_file()
    assert (tmp_path / "acme-example" / "history.jsonl").is_file()
    assert no_sockets == [], f"laptop mode opened sockets: {no_sockets}"


def test_a_hosted_workspace_with_the_flag_off_still_uses_local_files(tmp_path: Path, no_sockets):
    """``GTM_HOSTED_SINGLE_STORE`` unset is the dual-store status quo: nothing changes."""
    port = resolve_runtime_state(
        profile="acme-example",
        content_root=tmp_path,
        workspace_id=_WS,
        environ={"ENV": "production"},
    )
    assert isinstance(port, JsonlSqliteRuntimeStateAdapter)
    assert no_sockets == []


# -- fail-closed mode resolution ---------------------------------------------------------------
def test_hardened_single_store_without_a_workspace_refuses_with_a_cli_action(tmp_path: Path):
    """UX-13: an actionable refusal, not a silent fall back to unmonitored local files."""
    with pytest.raises(HostedSingleStoreMisconfigured) as excinfo:
        resolve_runtime_state(
            profile="acme-example",
            content_root=tmp_path,
            environ={**_HARDENED, HOSTED_SINGLE_STORE_ENV: "1"},
        )
    message = str(excinfo.value)
    assert "--workspace-id" in message, message
    assert WORKSPACE_ID_ENV in message, message
    assert list(tmp_path.rglob("*.jsonl")) == [], "the refusal still wrote local ledger files"


def test_single_store_with_a_workspace_resolves_to_the_relay_or_the_pool(tmp_path: Path):
    """Both hosted branches resolve, and the relay one is what a credential-less child gets."""
    lease = tmp_path / "run.lease"
    lease.write_text("gtm_rsr_placeholder", encoding="utf-8")
    lease.chmod(0o400)

    via_relay = resolve_runtime_state(
        profile="acme-example",
        content_root=tmp_path,
        workspace_id=_WS,
        environ={
            **_HARDENED,
            HOSTED_SINGLE_STORE_ENV: "1",
            STATE_RELAY_URL_ENV: "http://127.0.0.1:1",
            STATE_RELAY_LEASE_FILE_ENV: str(lease),
        },
    )
    assert isinstance(via_relay, RelayHttpRuntimeStateAdapter)

    sentinel_pool = object()
    via_pool = resolve_runtime_state(
        profile="acme-example",
        content_root=tmp_path,
        pool=sentinel_pool,
        workspace_id=_WS,
        environ={**_HARDENED, HOSTED_SINGLE_STORE_ENV: "1"},
    )
    assert isinstance(via_pool, PostgresRuntimeStateAdapter)

    with pytest.raises(RuntimeStateUnavailable) as neither:
        resolve_runtime_state(
            profile="acme-example",
            content_root=tmp_path,
            workspace_id=_WS,
            environ={**_HARDENED, HOSTED_SINGLE_STORE_ENV: "1"},
        )
    assert STATE_RELAY_URL_ENV in str(neither.value)


def test_file_mode_without_a_content_root_refuses_rather_than_guessing():
    """No root means nowhere to write; guessing the CWD would put PII in the repo root."""
    with pytest.raises(RuntimeStateUnavailable):
        resolve_runtime_state(profile="acme-example", environ=dict(_DEV))


# -- child environment -------------------------------------------------------------------------
def test_child_state_env_forwards_the_lease_and_never_a_database_url(tmp_path: Path):
    """The stdio child's four variables, and the credential it must not get."""
    assert child_state_env({"ENV": "production"}) == {}, "a laptop child's env must be untouched"

    environ = {
        "ENV": "production",
        HOSTED_SINGLE_STORE_ENV: "1",
        WORKSPACE_ID_ENV: _WS,
        STATE_RELAY_URL_ENV: "http://127.0.0.1:41237",
        STATE_RELAY_LEASE_FILE_ENV: str(tmp_path / "run.lease"),
        "DATABASE_URL": "postgres://gtm_api:pw@db:5432/gtm_backend",
    }
    forwarded = child_state_env(environ)
    assert forwarded == {
        STATE_RELAY_URL_ENV: "http://127.0.0.1:41237",
        STATE_RELAY_LEASE_FILE_ENV: str(tmp_path / "run.lease"),
        WORKSPACE_ID_ENV: _WS,
        HOSTED_SINGLE_STORE_ENV: "1",
    }
    assert "DATABASE_URL" not in forwarded
    assert not any("pw" in value for value in forwarded.values())


def test_the_relay_client_refuses_a_non_loopback_base_url(tmp_path: Path):
    """A lease is a capability; it is never posted to a routable address."""
    lease = tmp_path / "run.lease"
    lease.write_text("gtm_rsr_placeholder", encoding="utf-8")
    for url in ("http://127.0.0.1:1", "http://localhost:1"):
        assert _is_loopback_url(url), url
    # Built from bare hosts so no literal URL names a routable address (tests/lint/pii_check.py).
    for host in ("0.0.0.0", "10.0.0.5", "[::2]", "relay.invalid"):
        assert not _is_loopback_url(f"http://{host}:1"), host
    for scheme in ("https://127.0.0.1:1", "file:///tmp/x", "unix:///run/relay.sock"):
        assert not _is_loopback_url(scheme), scheme
    client = RelayHttpRuntimeStateAdapter("http://relay.invalid:1", lease, "acme-example")
    with pytest.raises(RuntimeStateUnavailable) as refused:
        client.append_denial({"tool": "Bash", "reason": "denied"})
    assert "loopback" in str(refused.value), str(refused.value)


# -- the chain verifier is discriminating -------------------------------------------------------
def test_verify_audit_chain_passes_a_sound_chain():
    assert verify_audit_chain(_chain(4)) == []
    assert verify_audit_chain([]) == []


def test_verify_audit_chain_names_a_gap_a_rewrite_and_a_reorder_separately():
    """Positive control for the chain assertions elsewhere: each defect reads differently."""
    sound = _chain(4)

    gap = [
        *sound[:2],
        AuditRow(
            4, sound[3].event_type, sound[3].payload, sound[2].row_sha256, sound[3].row_sha256
        ),
    ]
    assert any("seq gap" in d for d in verify_audit_chain(gap)), verify_audit_chain(gap)

    rewritten = [
        sound[0],
        AuditRow(2, sound[1].event_type, {"n": 999}, sound[1].prev_sha256, sound[1].row_sha256),
        sound[2],
        sound[3],
    ]
    assert any("does not match its own contents" in d for d in verify_audit_chain(rewritten))

    reordered = [sound[0], sound[2], sound[1], sound[3]]
    defects = verify_audit_chain(reordered)
    assert any("prev_sha256" in d for d in defects), defects

    # A fork: two rows claiming the same predecessor.
    forked = [sound[0], sound[1], AuditRow(3, "x", {}, sound[1].prev_sha256, "f" * 64)]
    assert verify_audit_chain(forked), "a forked chain verified as sound"
