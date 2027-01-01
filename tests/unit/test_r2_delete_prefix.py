"""``r2_client.delete_prefix``: the private-object half of a company delete (PRD-075 A1-R9 step 7).

A fake S3 client stands in for R2. The prefix is the company's own (``{ws}/content/{profile}/``) and
the delete is bound to it: a neighbour whose slug merely starts the same way (``acme`` and
``acme-two``) is not touched, and a bad prefix is refused before any call.
"""

from __future__ import annotations

import pytest

from gtm_core import r2_client


class FakeS3:
    def __init__(self, keys: list[str], fail_on: str | None = None) -> None:
        self.keys = set(keys)
        self.deleted: list[list[str]] = []
        self.fail_on = fail_on
        self.buckets: set[str] = set()

    def get_paginator(self, name: str):
        assert name == "list_objects_v2"
        outer = self

        class P:
            def paginate(self, Bucket: str, Prefix: str):  # noqa: N803
                outer.buckets.add(Bucket)
                ordered = sorted(k for k in outer.keys if k.startswith(Prefix))
                pages = [ordered[i : i + 2] for i in range(0, len(ordered), 2)] or [[]]
                for page in pages:
                    yield {"Contents": [{"Key": k} for k in page]} if page else {}

        return P()

    def delete_objects(self, Bucket: str, Delete: dict):  # noqa: N803
        batch = [o["Key"] for o in Delete["Objects"]]
        if self.fail_on and self.fail_on in batch:
            return {"Errors": [{"Key": self.fail_on, "Code": "AccessDenied"}]}
        self.deleted.append(batch)
        self.keys -= set(batch)
        return {"Deleted": [{"Key": k} for k in batch]}


WS = "11111111-1111-1111-1111-111111111111"


def test_deletes_every_object_under_the_prefix_and_only_those():
    s3 = FakeS3(
        [
            f"{WS}/content/acme/runs/a.json",
            f"{WS}/content/acme/x/b.json",
            f"{WS}/content/acme/c.json",
            f"{WS}/content/acme-two/d.json",
            f"{WS}/content/beta/e.json",
            "other-ws/content/acme/f.json",
        ]
    )
    n = r2_client.delete_prefix(f"{WS}/content/acme/", s3_client=s3)
    assert n == 3
    assert s3.keys == {
        f"{WS}/content/acme-two/d.json",
        f"{WS}/content/beta/e.json",
        "other-ws/content/acme/f.json",
    }


def test_an_empty_prefix_listing_deletes_nothing_and_succeeds():
    s3 = FakeS3([f"{WS}/content/beta/e.json"])
    assert r2_client.delete_prefix(f"{WS}/content/acme/", s3_client=s3) == 0
    assert s3.deleted == []


def test_uses_the_private_bucket_by_default(monkeypatch):
    monkeypatch.delenv("R2_BUCKET_NAME", raising=False)
    s3 = FakeS3([f"{WS}/content/acme/a"])
    r2_client.delete_prefix(f"{WS}/content/acme/", s3_client=s3)
    assert s3.buckets == {"gtm-content-prd"}


def test_a_failed_delete_raises_so_the_caller_reports_incomplete():
    s3 = FakeS3([f"{WS}/content/acme/a", f"{WS}/content/acme/b"], fail_on=f"{WS}/content/acme/b")
    with pytest.raises(r2_client.MediaHostError, match="AccessDenied"):
        r2_client.delete_prefix(f"{WS}/content/acme/", s3_client=s3)


@pytest.mark.parametrize(
    "bad", ["", "/", "content/", f"{WS}/content/", f"{WS}/content/acme", "../x/"]
)
def test_a_prefix_that_is_not_one_companys_folder_is_refused(bad):
    s3 = FakeS3([f"{WS}/content/acme/a"])
    with pytest.raises(ValueError):
        r2_client.delete_prefix(bad, s3_client=s3)
    assert s3.deleted == [] and len(s3.keys) == 1


# ── delete_workspace_prefix: the account-delete purge (PRD-081 GE-R1 item 5) ─────────────────────

WS_NEAR = "11111111-1111-1111-1111-1111111111110"  # WS plus one character: a prefix neighbour


def test_workspace_purge_deletes_every_private_object_of_the_workspace_and_only_those():
    s3 = FakeS3(
        [
            f"{WS}/content/acme/runs/a.json",
            f"{WS}/content/beta/e.json",
            f"{WS}/exports/full.zip",
            f"{WS_NEAR}/content/acme/x.json",
            "22222222-2222-2222-2222-222222222222/content/acme/f.json",
        ]
    )
    assert r2_client.delete_workspace_prefix(WS, s3_client=s3) == 3
    assert s3.keys == {
        f"{WS_NEAR}/content/acme/x.json",
        "22222222-2222-2222-2222-222222222222/content/acme/f.json",
    }


def test_workspace_purge_uses_the_private_bucket_never_the_public_one(monkeypatch):
    monkeypatch.delenv("R2_BUCKET_NAME", raising=False)
    monkeypatch.setenv("R2_PUBLIC_BUCKET", "public-media")
    s3 = FakeS3([f"{WS}/content/acme/a"])
    r2_client.delete_workspace_prefix(WS, s3_client=s3)
    assert s3.buckets == {"gtm-content-prd"}


def test_a_failed_workspace_purge_raises_so_the_tombstone_stays_open():
    s3 = FakeS3([f"{WS}/a", f"{WS}/b"], fail_on=f"{WS}/b")
    with pytest.raises(r2_client.MediaHostError, match="AccessDenied"):
        r2_client.delete_workspace_prefix(WS, s3_client=s3)


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "/",
        f"{WS}/",
        "ABCDEF01-2345-4789-ABCD-EF0123456789",
        WS.replace("-", ""),
        f"../{WS}",
        "content",
        None,
        f" {WS}",
    ],
)
def test_anything_but_a_canonical_workspace_id_is_refused_before_any_call(bad):
    s3 = FakeS3([f"{WS}/content/acme/a"])
    with pytest.raises(ValueError):
        r2_client.delete_workspace_prefix(bad, s3_client=s3)
    assert s3.deleted == [] and s3.buckets == set()
