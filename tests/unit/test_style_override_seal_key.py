"""C30 (PRD-080 ``BL-R7`` part 3, test plan ``T7c``): the style-override seal key.

A style override lets one remix run depart from the brand kit, and the approval is sealed with an HMAC
so a record the brain writes for itself cannot pass ``admit``. Three things make that true, one test
group each:

* **The seal is read from the real variable names**, ``GTM_GATE_SECRET`` or ``GTM_OVERRIDE_SECRET``, and
  from nothing else. The code used to fall back to a constant written in the source when neither was
  set, so on any stack without the key the seal was one anyone reading this repo could compute. Without
  a key there is now no seal: approving and admitting both refuse. The tenant scrub blanks both names in
  a tenant run (``agent/session.py``), so the check can only pass in a server process, never in the
  tenant's own command line.
* **A stack with the feature off boots without the key.** Nothing refuses to start for a feature that is
  off: no boot path names the key, and the parts of the module a run can reach without the feature work
  with no key set.
* **The approve command is on the agent's deny list.** Approving is a person's act at the plan gate;
  the brain is refused it on every Bash call, whatever its confinement, and keeps ``request``.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent import permissions
from agent.path_confinement import Confinement
from agent.permissions import classify_tool, make_headless_can_use_tool
from agent.session import _tenant_env_scrub
from gtm_core import style_override
from gtm_core.style_override import OverrideError, admit, approve, request

REPO = Path(__file__).resolve().parents[2]
SEAL_NAMES = ("GTM_GATE_SECRET", "GTM_OVERRIDE_SECRET")
PROFILE = "acme"
#: Fictional test keys. Not secrets: they exist only inside this file.
KEY_A = "fictional-seal-key-a"
KEY_B = "fictional-seal-key-b"
#: The constant the module used to fall back to. A record sealed with it must never be admitted.
OLD_PUBLIC_FALLBACK = "gtm-internal-gate-seal-domain-2026"


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    for name in SEAL_NAMES:
        monkeypatch.delenv(name, raising=False)
    content_root = tmp_path / "content"
    (content_root / PROFILE).mkdir(parents=True)
    monkeypatch.setenv("GTM_CONTENT_ROOT", str(content_root))
    monkeypatch.setenv("GTM_STYLE_OVERRIDE_ENABLED", "1")
    ref = tmp_path / "ref.mp4"
    ref.write_bytes(b"fictional reference bytes")
    plan = tmp_path / "plan.md"
    plan.write_bytes(b"fictional plan card")
    return SimpleNamespace(
        root=content_root,
        ref=ref,
        plan=plan,
        plan_sha=hashlib.sha256(b"fictional plan card").hexdigest(),
    )


def _request(world) -> Path:
    return request(
        slug="sample-remix",
        run_id="run-fictional-1",
        reference_path=world.ref,
        rights="own",
        departures={"palette": "dark"},
        plan_path=world.plan,
        profile=PROFILE,
        content_root=world.root,
    )


def _approve(world, path: Path) -> dict:
    return approve(
        path,
        approved_by="person-fictional",
        plan_sha256=world.plan_sha,
        profile=PROFILE,
        content_root=world.root,
    )


def _admit(world, path: Path) -> dict:
    return admit(
        path,
        run_id="run-fictional-1",
        current_plan_sha256=world.plan_sha,
        reference_path=world.ref,
        profile=PROFILE,
        content_root=world.root,
    )


def _seal_with(key: str, doc: dict) -> str:
    """The seal ``key`` gives ``doc``, computed independently of the module's key lookup."""
    dep_s = json.dumps(doc.get("departures", {}), sort_keys=True)
    forb_s = json.dumps(doc.get("forbidden_names", []), sort_keys=True)
    ref_sha = doc.get("reference", {}).get("sha256")
    payload = (
        f"{doc.get('profile', '')}:{doc.get('run_id')}:{doc.get('plan_sha256')}:{ref_sha}:"
        f"{doc.get('approved_by')}:{doc.get('approved_at')}:{dep_s}:{forb_s}"
    )
    return hmac.new(key.encode(), payload.encode(), hashlib.sha256).hexdigest()


# ── the seal is read from the real variable names ──────────────────────────────────────────────


@pytest.mark.parametrize("name", SEAL_NAMES)
def test_the_seal_is_keyed_by_each_real_name(world, monkeypatch, name):
    monkeypatch.setenv(name, KEY_A)
    path = _request(world)
    doc = _approve(world, path)
    assert doc["approval_seal"] == _seal_with(KEY_A, doc)
    assert _admit(world, path)["departures"] == {"palette": "dark"}


def test_with_no_key_set_approving_refuses_rather_than_sealing_with_a_constant(world):
    path = _request(world)
    with pytest.raises(OverrideError, match="GTM_GATE_SECRET"):
        _approve(world, path)
    assert json.loads(path.read_text(encoding="utf-8"))["status"] == "requested"


def test_a_record_sealed_with_the_old_public_constant_is_never_admitted(world, monkeypatch):
    """The brain could compute this seal itself: with a real key set it fails, and with no key set
    the check refuses before comparing anything."""
    monkeypatch.setenv("GTM_GATE_SECRET", KEY_A)
    path = _request(world)
    doc = _approve(world, path)
    doc["approval_seal"] = _seal_with(OLD_PUBLIC_FALLBACK, doc)
    path.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(OverrideError, match="approval_seal"):
        _admit(world, path)
    monkeypatch.delenv("GTM_GATE_SECRET")
    with pytest.raises(OverrideError, match="GTM_GATE_SECRET"):
        _admit(world, path)


def test_a_seal_made_with_one_key_fails_under_another(world, monkeypatch):
    monkeypatch.setenv("GTM_GATE_SECRET", KEY_A)
    path = _request(world)
    _approve(world, path)
    monkeypatch.setenv("GTM_GATE_SECRET", KEY_B)
    with pytest.raises(OverrideError, match="approval_seal"):
        _admit(world, path)


def test_in_a_tenant_run_the_scrub_blanks_both_names_so_the_check_cannot_pass_there(
    world, monkeypatch
):
    """A server process sealed the approval; the tenant's command line inherits the scrubbed
    environment, where both names are empty, so ``admit`` there refuses."""
    monkeypatch.setenv("GTM_GATE_SECRET", KEY_A)
    monkeypatch.setenv("GTM_OVERRIDE_SECRET", KEY_B)
    path = _request(world)
    _approve(world, path)
    blanked = _tenant_env_scrub(dict.fromkeys(SEAL_NAMES, "set"))
    assert blanked == dict.fromkeys(SEAL_NAMES, "")
    for name, value in blanked.items():
        monkeypatch.setenv(name, value)
    with pytest.raises(OverrideError, match="GTM_GATE_SECRET"):
        _admit(world, path)


# ── a stack with the feature off boots without the key ────────────────────────────────────────


def test_with_the_feature_off_and_no_key_the_module_still_works_up_to_the_seal(world, monkeypatch):
    monkeypatch.setenv("GTM_STYLE_OVERRIDE_ENABLED", "0")
    assert style_override.is_enabled() is False
    path = _request(world)  # a run may still ask; nothing about asking needs the key
    assert json.loads(path.read_text(encoding="utf-8"))["status"] == "requested"
    with pytest.raises(OverrideError, match="disabled"):
        _admit(world, path)  # off is reported as off, not as a missing key


_FIRST_PARTY = ("backend", "agent", "gtm_core", "mcp_server", "cockpit")
_READS_SEAL = re.compile(r"\b(GTM_GATE_SECRET|GTM_OVERRIDE_SECRET)\b")


def test_no_code_other_than_the_seal_itself_reads_the_key():
    """A boot refusal would need a boot path that names the key. Only the seal reads it."""
    readers = sorted(
        str(path.relative_to(REPO))
        for top in _FIRST_PARTY
        for path in (REPO / top).rglob("*.py")
        if _READS_SEAL.search(path.read_text(encoding="utf-8"))
    )
    assert readers == ["gtm_core/style_override.py"], readers


def test_no_hosted_stack_requires_the_key():
    required = REPO / "deploy" / "docker-compose.hosted-required.yml"
    if not required.exists():
        pytest.skip("hosted deploy files not present")
    assert not _READS_SEAL.search(required.read_text(encoding="utf-8"))


# ── the approve command is on the agent's deny list ───────────────────────────────────────────

APPROVE_CLIS = (
    "uv run python -m gtm_core.style_override approve sample-remix --approved-by me "
    "--plan-sha256 abc --profile acme",
    "python3 -m gtm_core.style_override approve sample-remix --approved-by me --plan-sha256 abc "
    "--profile acme",
    "cd gtm_core && python -m style_override approve sample-remix --approved-by me "
    "--plan-sha256 abc --profile acme",
)
REQUEST_CLI = (
    "uv run python -m gtm_core.style_override request --profile acme --slug sample-remix "
    "--run-id r1 --plan-file content/acme/video/remix/sample-remix/plan.json "
    """--reference ref.mp4 --rights own --departures-json '{"palette": "dark"}'"""
)


@pytest.mark.parametrize("command", APPROVE_CLIS)
def test_the_agent_is_denied_the_approve_command_with_no_confinement(command):
    assert classify_tool("Bash", {"command": command}) == "deny"


@pytest.mark.parametrize("command", APPROVE_CLIS)
def test_the_agent_is_denied_the_approve_command_in_a_workspace_run(tmp_path, command):
    confine = Confinement.for_workspace("ws-fictional-1", tmp_path, profile_name=PROFILE)
    assert classify_tool("Bash", {"command": command}, confine=confine) == "deny"


def test_the_headless_callback_refuses_it_with_the_person_only_message():
    callback = make_headless_can_use_tool()
    result = asyncio.run(callback("Bash", {"command": APPROVE_CLIS[0]}, None))
    assert permissions.DESTRUCTIVE_MESSAGE in result.message


def test_the_request_command_stays_allowed():
    """The remix skill asks for an override with ``request``; only the approval is a person's. (The
    JSON is quoted, as it must be for the shell to pass it whole; an unquoted brace in a command that
    names a module on the table is refused as unreadable, the table's fail-closed stance.)"""
    assert classify_tool("Bash", {"command": REQUEST_CLI}) == "allow"
