"""Unit tests for gtm_core.style_override (PRD 2026-10-21 video remix lane).

Tests the run-scoped style override lifecycle:
- request writes schema-validated style-override.json with status="requested"
- approve requires human approver, matching plan_sha256, writes approved_by/seal
- admit enforces kill switch, approved status, matching run_id, matching plan_sha256,
  matching reference hash, closed departure list, and closed rights
- audit trail in history.jsonl
- path confinement under content root
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from gtm_core.style_override import (
    OverrideError,
    admit,
    approve,
    override_path,
    request,
)


@pytest.fixture
def mock_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    content_root = tmp_path / "content"
    content_root.mkdir(parents=True)
    tenant_dir = content_root / "test_tenant"
    tenant_dir.mkdir(parents=True)
    monkeypatch.setenv("GTM_CONTENT_ROOT", str(content_root))
    monkeypatch.setenv("GTM_STYLE_OVERRIDE_ENABLED", "1")
    # C30: the seal needs a real key (there is no fallback constant). A fictional one, test-only.
    monkeypatch.setenv("GTM_GATE_SECRET", "fictional-seal-key-for-tests")
    return {"content_root": content_root, "tenant": "test_tenant"}


def test_override_path_confined(mock_env):
    path = override_path(
        "sample-slug", profile="test_tenant", content_root=mock_env["content_root"]
    )
    expected = (
        mock_env["content_root"]
        / "test_tenant"
        / "video"
        / "remix"
        / "sample-slug"
        / "style-override.json"
    )
    assert path == expected


def test_request_creates_valid_record(mock_env, tmp_path: Path):
    ref_file = tmp_path / "ref.mp4"
    ref_file.write_bytes(b"reference video fake bytes")
    ref_hash = hashlib.sha256(b"reference video fake bytes").hexdigest()

    plan_file = tmp_path / "plan.md"
    plan_file.write_text("# Plan Card\nSample plan", encoding="utf-8")
    plan_hash = hashlib.sha256(plan_file.read_bytes()).hexdigest()

    departures = {
        "imagery.style": "vintage cartoon rap parody",
        "palette": "high-contrast neon yellow",
    }
    forbidden = ["Celebrity A", "Cartoon Mascot X"]

    path = request(
        slug="sample-slug",
        run_id="run-12345",
        reference_path=ref_file,
        rights="licensed",
        departures=departures,
        plan_path=plan_file,
        forbidden_names=forbidden,
        profile="test_tenant",
        content_root=mock_env["content_root"],
    )

    assert path.is_file()
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert doc["status"] == "requested"
    assert doc["run_id"] == "run-12345"
    assert doc["slug"] == "sample-slug"
    assert doc["reference"]["sha256"] == ref_hash
    assert doc["reference"]["rights"] == "licensed"
    assert doc["departures"] == departures
    assert doc["forbidden_names"] == forbidden
    assert doc["plan_sha256"] == plan_hash
    assert doc["approved_by"] is None
    assert doc["approval_seal"] is None

    # History audit check
    history_file = mock_env["content_root"] / "test_tenant" / "history.jsonl"
    assert history_file.is_file()
    events = [
        json.loads(line)
        for line in history_file.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert any(
        e.get("event") == "style_override_requested" and e.get("run_id") == "run-12345"
        for e in events
    )


def test_request_refuses_invalid_rights(mock_env, tmp_path: Path):
    ref_file = tmp_path / "ref.mp4"
    ref_file.write_bytes(b"bytes")
    plan_file = tmp_path / "plan.md"
    plan_file.write_bytes(b"plan")

    with pytest.raises(OverrideError, match="rights"):
        request(
            slug="sample-slug",
            run_id="run-1",
            reference_path=ref_file,
            rights="fair_use",  # Not in {own, licensed}
            departures={"palette": "red"},
            plan_path=plan_file,
            profile="test_tenant",
            content_root=mock_env["content_root"],
        )


def test_request_refuses_illegal_departure_keys(mock_env, tmp_path: Path):
    ref_file = tmp_path / "ref.mp4"
    ref_file.write_bytes(b"bytes")
    plan_file = tmp_path / "plan.md"
    plan_file.write_bytes(b"plan")

    for illegal_key in ("disclosure.line", "gates", "destination", "budget", "voice.md"):
        with pytest.raises(OverrideError, match=f"departure.*{illegal_key}"):
            request(
                slug="sample-slug",
                run_id="run-1",
                reference_path=ref_file,
                rights="own",
                departures={illegal_key: "tampered"},
                plan_path=plan_file,
                profile="test_tenant",
                content_root=mock_env["content_root"],
            )


def test_approve_requires_human_and_matching_plan(mock_env, tmp_path: Path):
    ref_file = tmp_path / "ref.mp4"
    ref_file.write_bytes(b"bytes")
    plan_file = tmp_path / "plan.md"
    plan_file.write_bytes(b"plan bytes")
    plan_hash = hashlib.sha256(b"plan bytes").hexdigest()

    path = request(
        slug="sample-slug",
        run_id="run-1",
        reference_path=ref_file,
        rights="own",
        departures={"palette": "dark"},
        plan_path=plan_file,
        profile="test_tenant",
        content_root=mock_env["content_root"],
    )

    # Empty approver refused
    with pytest.raises(OverrideError, match="approved_by"):
        approve(
            path,
            approved_by="",
            plan_sha256=plan_hash,
            profile="test_tenant",
            content_root=mock_env["content_root"],
        )

    # Whitespace approver refused
    with pytest.raises(OverrideError, match="approved_by"):
        approve(
            path,
            approved_by="   ",
            plan_sha256=plan_hash,
            profile="test_tenant",
            content_root=mock_env["content_root"],
        )

    # Mismatched plan hash refused
    with pytest.raises(OverrideError, match="plan_sha256"):
        approve(
            path,
            approved_by="human_user",
            plan_sha256="0" * 64,
            profile="test_tenant",
            content_root=mock_env["content_root"],
        )

    # Valid approval
    res = approve(
        path,
        approved_by="human_user",
        plan_sha256=plan_hash,
        profile="test_tenant",
        content_root=mock_env["content_root"],
    )
    assert res["status"] == "approved"
    assert res["approved_by"] == "human_user"
    assert res["approval_seal"] is not None

    # Check history.jsonl
    history_file = mock_env["content_root"] / "test_tenant" / "history.jsonl"
    events = [
        json.loads(line)
        for line in history_file.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert any(
        e.get("event") == "style_override_approved" and e.get("approved_by") == "human_user"
        for e in events
    )


def test_approve_for_run_discovers_and_approves(mock_env, tmp_path: Path):
    from gtm_core.style_override import approve_for_run

    ref_file = tmp_path / "ref.mp4"
    ref_file.write_bytes(b"bytes")
    plan_file = tmp_path / "plan.md"
    plan_file.write_bytes(b"plan bytes")

    path = request(
        slug="sample-slug-auto",
        run_id="run-auto-1",
        reference_path=ref_file,
        rights="own",
        departures={"palette": "dark"},
        plan_path=plan_file,
        profile="test_tenant",
        content_root=mock_env["content_root"],
    )

    plan_hash = hashlib.sha256(b"plan bytes").hexdigest()

    # Calling for wrong run returns None
    assert (
        approve_for_run(
            "run-other",
            plan_sha256=plan_hash,
            profile="test_tenant",
            approved_by="operator",
            content_root=mock_env["content_root"],
        )
        is None
    )

    # Calling for matching run succeeds
    approved_path = approve_for_run(
        "run-auto-1",
        plan_sha256=plan_hash,
        profile="test_tenant",
        approved_by="operator",
        content_root=mock_env["content_root"],
    )
    assert approved_path == path
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert doc["status"] == "approved"
    assert doc["approved_by"] == "operator"


def test_admit_success_and_tamper_defenses(
    mock_env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    ref_file = tmp_path / "ref.mp4"
    ref_file.write_bytes(b"bytes")

    plan_file = tmp_path / "plan.md"
    plan_file.write_bytes(b"plan bytes")
    plan_hash = hashlib.sha256(b"plan bytes").hexdigest()

    path = request(
        slug="sample-slug",
        run_id="run-1",
        reference_path=ref_file,
        rights="own",
        departures={"palette": "dark"},
        plan_path=plan_file,
        forbidden_names=["VIP Person"],
        profile="test_tenant",
        content_root=mock_env["content_root"],
    )

    # 1. Unapproved record cannot be admitted
    with pytest.raises(OverrideError, match="status.*approved"):
        admit(
            path,
            run_id="run-1",
            current_plan_sha256=plan_hash,
            reference_path=ref_file,
            profile="test_tenant",
            content_root=mock_env["content_root"],
        )

    approve(
        path,
        approved_by="human_user",
        plan_sha256=plan_hash,
        profile="test_tenant",
        content_root=mock_env["content_root"],
    )

    # 2. Successful admission
    admitted = admit(
        path,
        run_id="run-1",
        current_plan_sha256=plan_hash,
        reference_path=ref_file,
        profile="test_tenant",
        content_root=mock_env["content_root"],
    )
    assert admitted["departures"] == {"palette": "dark"}
    assert admitted["forbidden_names"] == ["VIP Person"]

    # 3. Kill switch off refuses
    monkeypatch.setenv("GTM_STYLE_OVERRIDE_ENABLED", "0")
    with pytest.raises(OverrideError, match="disabled"):
        admit(
            path,
            run_id="run-1",
            current_plan_sha256=plan_hash,
            reference_path=ref_file,
            profile="test_tenant",
            content_root=mock_env["content_root"],
        )
    monkeypatch.setenv("GTM_STYLE_OVERRIDE_ENABLED", "1")

    # 4. Mismatched run_id refuses
    with pytest.raises(OverrideError, match="run_id"):
        admit(
            path,
            run_id="other-run",
            current_plan_sha256=plan_hash,
            reference_path=ref_file,
            profile="test_tenant",
            content_root=mock_env["content_root"],
        )

    # 5. Edited plan refuses
    with pytest.raises(OverrideError, match="plan_sha256"):
        admit(
            path,
            run_id="run-1",
            current_plan_sha256="1" * 64,
            reference_path=ref_file,
            profile="test_tenant",
            content_root=mock_env["content_root"],
        )

    # 6. Swapped/edited reference file refuses
    swapped_ref = tmp_path / "swapped.mp4"
    swapped_ref.write_bytes(b"different content")
    with pytest.raises(OverrideError, match="reference"):
        admit(
            path,
            run_id="run-1",
            current_plan_sha256=plan_hash,
            reference_path=swapped_ref,
            profile="test_tenant",
            content_root=mock_env["content_root"],
        )

    # 7. Forged/tampered record (tampering departures or seal) refuses
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["departures"]["gates"] = "publish"
    path.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(OverrideError, match="seal|departure"):
        admit(
            path,
            run_id="run-1",
            current_plan_sha256=plan_hash,
            reference_path=ref_file,
            profile="test_tenant",
            content_root=mock_env["content_root"],
        )
