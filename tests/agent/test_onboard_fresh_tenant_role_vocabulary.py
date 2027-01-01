"""A freshly onboarded tenant passes the role-vocabulary contract, and runs on the shipped default.

`profiles/_template/knowledge/role-vocabulary.toml` is a schema example whose first instruction
is *"Delete this file unless you need it"*: its personas are fictional (`owner-operator`,
`budget-holder`), written to teach the shape, not to seat anyone. Onboarding used to copy it into
every new tenant along with the fact registry's tables, which did two things at once:

* the tenant silently stopped using `gtm_core.role_vocabulary.DEFAULT_VOCABULARY` and seated its
  recipients against the fictional example instead;
* `tests/contracts/test_role_vocabulary.py::_customised_profiles` (which keys on the file being
  present) then counted the tenant as *customised*, and
  `test_a_customised_profile_has_no_unmapped_personas` refused the inherited placeholder
  `hook-matrix.md`, which has no persona axis at all.

The fix withholds the vocabulary at onboarding (`TEMPLATE_KNOWLEDGE_EXCLUDED`). The fact
registry still loads, because `registry.load` reads seats through `role_vocabulary.load`, which
answers the default for a tenant with no file.

These tests run the real onboarding render against the real `_template` and then run the real
contract test against the result, so they fail on the mechanism (a fresh tenant counted as
customised), not on a restated copy of it.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from agent.onboard import render
from gtm_core.messaging import registry
from gtm_core.role_vocabulary import DEFAULT_VOCABULARY, clear_cache, load
from tests.agent.test_onboard_settings import _base_draft
from tests.contracts import test_role_vocabulary as contract

_TEMPLATE = Path(__file__).resolve().parents[2] / "profiles" / "_template" / "knowledge"
_TENANT = "newtenant"


def _onboard(root: Path) -> Path:
    """Render a fresh tenant from the live skeleton and write it under ``root``, as staging would."""
    files = render(_base_draft(), template_knowledge_dir=_TEMPLATE)
    assert files, "render produced nothing — every assertion below would be vacuous"
    tenant = root / _TENANT
    for rel, content in files.items():
        dest = tenant / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content, encoding="utf-8")
    return tenant


def _run_contract(root: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Run the role-vocabulary contract test over ``root`` exactly as CI runs it over profiles/."""
    monkeypatch.setattr(contract, "PROFILES", root)
    customised = contract._customised_profiles()
    for profile in customised:
        contract.test_a_customised_profile_has_no_unmapped_personas(profile)
    return customised


def test_the_premise_the_template_ships_an_example_vocabulary_and_a_placeholder_matrix():
    """If the skeleton stops shipping either file, the control below no longer tests anything."""
    assert (_TEMPLATE / "role-vocabulary.toml").is_file()
    assert (_TEMPLATE / "hook-matrix.md").is_file()


def test_a_fresh_tenant_passes_the_role_vocabulary_contract(tmp_path, monkeypatch):
    root = tmp_path / "profiles"
    tenant = _onboard(root)

    assert (tenant / "knowledge" / "hook-matrix.md").is_file(), (
        "the placeholder hook matrix is still inherited; only the vocabulary is withheld"
    )
    assert not (tenant / "knowledge" / "role-vocabulary.toml").exists(), (
        "the template's example role-vocabulary.toml was carried to a new tenant"
    )
    # A fresh tenant has made no promise about its personas, so the contract does not apply to it.
    assert _run_contract(root, monkeypatch) == []


def test_a_fresh_tenant_seats_recipients_on_the_shipped_default(tmp_path):
    """The runtime half: no file means the built-in default, not the template's fictional one."""
    root = tmp_path / "profiles"
    _onboard(root)
    clear_cache()
    assert load(_TENANT, root) is DEFAULT_VOCABULARY


def test_a_fresh_tenant_registry_still_resolves_seats(tmp_path):
    """Withholding the vocabulary must not cost the registry its seats (they come from the default)."""
    root = tmp_path / "profiles"
    _onboard(root)
    clear_cache()
    loaded = registry.load(_TENANT, profiles_root=root)
    assert loaded.seats, "the registry resolved no seats for a fresh tenant"


def test_control_inheriting_the_example_vocabulary_fails_the_contract(tmp_path, monkeypatch):
    """Negative control: the same fresh tenant plus the template's vocabulary is refused.

    Proves the pass above comes from the withholding, not from a contract that cannot fail.
    """
    root = tmp_path / "profiles"
    tenant = _onboard(root)
    shutil.copyfile(
        _TEMPLATE / "role-vocabulary.toml", tenant / "knowledge" / "role-vocabulary.toml"
    )
    with pytest.raises(AssertionError):
        _run_contract(root, monkeypatch)
