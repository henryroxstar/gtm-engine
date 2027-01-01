"""``scripts/admin_sync.py`` must fit the server's per-sync cap (PRD-080 BL-R9, C19).

``POST /v1/admin/sync`` refuses more than ``MAX_RECORDS_PER_SYNC`` records in one request, counted
across every kind. The script used to send one payload, so a profile with more records than the
cap would have been refused outright; it now splits the payload into requests that each fit, in
kind order (accounts before the contacts that name them), and every record is sent exactly once.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

try:
    from backend.routers.admin_sync import MAX_RECORDS_PER_SYNC, AdminSyncPayload
except ModuleNotFoundError:
    pytest.skip(
        "backend.routers.admin_sync is withheld from this distribution", allow_module_level=True
    )

ROOT = Path(__file__).resolve().parents[2]
KINDS = list(AdminSyncPayload.model_fields)


@pytest.fixture(scope="module")
def admin_sync():
    spec = importlib.util.spec_from_file_location(
        "scripts_admin_sync", ROOT / "scripts/admin_sync.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _payload(**counts: int) -> dict[str, list[dict]]:
    return {kind: [{"kind": kind, "i": i} for i in range(counts.get(kind, 0))] for kind in KINDS}


def test_every_chunk_fits_the_cap_and_every_record_is_sent_once_in_kind_order(admin_sync) -> None:
    payload = _payload(
        accounts=120, contacts=1_130, suppressions=3, people=0, outcomes=7, content_items=40
    )
    chunks = admin_sync.chunk_payload(payload, MAX_RECORDS_PER_SYNC)

    assert len(chunks) == 3  # 1300 records at 500 a request
    for chunk in chunks:
        assert set(chunk) == set(KINDS)  # the server's model, every kind present
        assert 0 < sum(len(v) for v in chunk.values()) <= MAX_RECORDS_PER_SYNC

    sent = [(kind, rec["i"]) for chunk in chunks for kind in KINDS for rec in chunk[kind]]
    expected = [(kind, rec["i"]) for kind in KINDS for rec in payload[kind]]
    assert sent == expected  # once each, accounts first, contacts next


def test_a_payload_under_the_cap_is_one_request_and_an_empty_one_is_none(admin_sync) -> None:
    small = _payload(accounts=2, contacts=5)
    assert admin_sync.chunk_payload(small, MAX_RECORDS_PER_SYNC) == [small]
    assert admin_sync.chunk_payload(_payload(), MAX_RECORDS_PER_SYNC) == []


def test_the_script_uses_the_servers_cap(admin_sync) -> None:
    assert admin_sync.MAX_RECORDS_PER_SYNC == MAX_RECORDS_PER_SYNC
