"""T9 (PRD-081 ``GE-R7``, decision ``081-OD-4``): the per-company one-click unsubscribe switch and
the "global" market rule in the pre-send compliance preflight (``gtm_core.email_compliance``).

(a) With the switch on — always, for a hosted tenant — a sequence whose ``List-Unsubscribe``
    header is off fails the check even when the unsubscribe text is set. A ``false`` in a hosted
    ``settings.json`` is ignored, because that file is in the tree the run may write (the
    person-only setting that would turn it off, and the limits of what this check guards against,
    are in ``PENDING.md``). On an operator checkout, with
    the switch set off on purpose it passes as it does today; the checkout defaults to off, so the
    sequences that set the header off under the 2026-10-07 rule keep passing.
(b) Under ``"global"`` a blank country fails with or without ``--strict-market``, and the postal
    address and opt-out checks stay required.

Every identity here is invented (§R9). A hosted tree is anything inside
``<...>/workspaces/<uuid>/`` (``gtm_core.paths.inside_workspace``) or a session with
``GTM_WORKSPACE_ID`` set.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest

from gtm_core import email_compliance as ec

# Address-shaped on purpose: check_addresses wants a digit and six or more words.
SIG_GOOD = "Riley Quinn | Lantern Digital Pte Ltd | 7 Harbour Lane #03-01 | Singapore 000007"
SIG_BARE = "Riley"

PROFILE = "lantern-digital"


@pytest.fixture(autouse=True)
def _no_session_workspace(monkeypatch):
    """A hosted session sets GTM_WORKSPACE_ID; these tests choose hosted-ness by the tree alone."""
    monkeypatch.delenv("GTM_WORKSPACE_ID", raising=False)


def _hosted_root(tmp_path: Path) -> Path:
    root = tmp_path / "workspaces" / str(uuid.uuid4()) / "content"
    (root / PROFILE).mkdir(parents=True)
    return root


def _operator_root(tmp_path: Path) -> Path:
    root = tmp_path / "checkout" / "content"
    (root / PROFILE).mkdir(parents=True)
    return root


def _write_switch(root: Path, value) -> None:
    (root / PROFILE / "settings.json").write_text(
        json.dumps({ec.ONE_CLICK_SETTING: value}), encoding="utf-8"
    )


def _settings(header: str, *, text: str = "Reply 'stop' and I won't write again.", link: str = ""):
    return {
        "payload": {
            "settings": [
                {"code": 13, "value": header},
                {"code": 2, "value": text},
                {"code": 1, "value": link},
            ]
        }
    }


def _accounts(sig: str):
    return {
        "payload": {
            "emails": [
                {
                    "fromEmail": "riley@lantern.example",
                    "settings": [{"code": "signature", "value": sig}],
                }
            ]
        }
    }


def _cli(
    tmp_path: Path,
    *,
    header: str = "0",
    sig: str = SIG_GOOD,
    text: str = "Reply 'stop' and I won't write again.",
    country: str = "Singapore",
    market: str = "Singapore",
    profile: str | None = PROFILE,
) -> list[str]:
    (tmp_path / "accounts.json").write_text(json.dumps(_accounts(sig)), encoding="utf-8")
    (tmp_path / "settings.json").write_text(
        json.dumps(_settings(header, text=text)), encoding="utf-8"
    )
    (tmp_path / "leads.csv").write_text(
        f"email,country\nlead@harbour.example,{country}\n", encoding="utf-8"
    )
    argv = [
        "preflight",
        "--accounts-json",
        str(tmp_path / "accounts.json"),
        "--settings-json",
        str(tmp_path / "settings.json"),
        "--leads-csv",
        str(tmp_path / "leads.csv"),
        "--market",
        market,
    ]
    if profile:
        argv += ["--profile", profile]
    return argv


# ------------------------------------------------------------------ (a) the per-company switch


def test_hosted_default_requires_the_one_click_header(tmp_path):
    """No settings.json at all: a hosted tree is ON by default."""
    assert ec.one_click_required(PROFILE, _hosted_root(tmp_path)) is True


def test_operator_default_keeps_the_header_optional(tmp_path):
    """The owner's checkout defaults OFF, so the 2026-10-07 header-off sequences keep passing."""
    assert ec.one_click_required(PROFILE, _operator_root(tmp_path)) is False


def test_a_hosted_run_cannot_turn_the_switch_off_through_settings_json(tmp_path):
    """settings.json is inside the tree a hosted run may write, so a ``false`` there is not a
    person's decision: the hosted switch stays ON (invariant review 2026-11-15)."""
    root = _hosted_root(tmp_path)
    _write_switch(root, False)
    assert ec.one_click_required(PROFILE, root) is True


@pytest.mark.parametrize("below", ["x", "x/y", "../tmp/z"])
def test_a_content_root_below_or_beside_the_hosted_one_is_still_hosted(tmp_path, below):
    """Re-review 2026-11-15: a run that points GTM_CONTENT_ROOT at a folder inside its workspace
    tree, writes a ``false`` there and blanks GTM_WORKSPACE_ID is still a hosted run."""
    root = (_hosted_root(tmp_path) / below).resolve()
    (root / PROFILE).mkdir(parents=True)
    _write_switch(root, False)
    assert ec.one_click_required(PROFILE, root) is True


def test_a_session_workspace_id_is_hosted_whatever_the_root(tmp_path, monkeypatch):
    root = _operator_root(tmp_path)
    _write_switch(root, False)
    monkeypatch.setenv("GTM_WORKSPACE_ID", str(uuid.uuid4()))
    assert ec.one_click_required(PROFILE, root) is True


def test_operator_switch_set_off_on_purpose_is_honoured(tmp_path):
    root = _operator_root(tmp_path)
    _write_switch(root, False)
    assert ec.one_click_required(PROFILE, root) is False


@pytest.mark.parametrize("profile", ["../other", "a/b", "..", "$PROFILE"])
def test_a_profile_that_climbs_out_is_never_read_and_fails_closed(tmp_path, profile):
    """The switch is never read from a path outside the content root; an unsafe name is ON."""
    root = _operator_root(tmp_path)
    assert ec.one_click_required(profile, root) is True


def test_operator_can_turn_the_switch_on(tmp_path):
    root = _operator_root(tmp_path)
    _write_switch(root, True)
    assert ec.one_click_required(PROFILE, root) is True


@pytest.mark.parametrize("value", ["false", "0", 0, None, [], {}])
def test_only_a_real_boolean_moves_a_hosted_switch(tmp_path, value):
    """A string, number or null is not a decision; a hosted tree keeps its ON default."""
    root = _hosted_root(tmp_path)
    _write_switch(root, value)
    assert ec.one_click_required(PROFILE, root) is True


def test_a_malformed_settings_file_leaves_a_hosted_switch_on(tmp_path):
    root = _hosted_root(tmp_path)
    (root / PROFILE / "settings.json").write_text("{not json", encoding="utf-8")
    assert ec.one_click_required(PROFILE, root) is True


def test_no_profile_falls_back_to_the_hosted_default(tmp_path):
    """A hosted preflight that names no profile still cannot read the switch off."""
    assert ec.one_click_required(None, _hosted_root(tmp_path)) is True
    assert ec.one_click_required(None, _operator_root(tmp_path)) is False


def test_check_optout_with_the_switch_on_fails_a_header_that_is_off_with_text():
    r = ec.check_optout({13: "0", 1: "", 2: "Reply 'stop'."}, require_one_click=True)
    assert r.failed
    assert any("code 13" in d and ec.ONE_CLICK_SETTING in d for d in r.detail)


def test_check_optout_with_the_switch_on_still_passes_a_header_that_is_on():
    r = ec.check_optout({13: "1", 1: "", 2: "Reply 'stop'."}, require_one_click=True)
    assert r.status == "PASS"


def test_check_optout_default_is_the_standing_rule():
    """Without the switch the 2026-10-07 shape passes exactly as before."""
    r = ec.check_optout({13: "0", 1: "", 2: "Reply 'stop'."})
    assert r.status == "PASS" and any("OFF by operator rule" in d for d in r.detail)


def test_cli_hosted_tenant_fails_a_sequence_without_the_header(tmp_path, monkeypatch, capsys):
    """(a1) hosted + switch on by default + header off: DO NOT LOAD, and the reason names the switch."""
    monkeypatch.setenv("GTM_CONTENT_ROOT", str(_hosted_root(tmp_path)))
    assert ec.main(_cli(tmp_path, header="0")) == 1
    out = capsys.readouterr().out
    assert "DO NOT LOAD" in out and ec.ONE_CLICK_SETTING in out


def test_cli_hosted_tenant_with_settings_json_false_still_fails(tmp_path, monkeypatch, capsys):
    """(a2) a hosted ``false`` in settings.json does not pass the check, and the failure does not
    tell the run how to turn the check off."""
    root = _hosted_root(tmp_path)
    _write_switch(root, False)
    monkeypatch.setenv("GTM_CONTENT_ROOT", str(root))
    assert ec.main(_cli(tmp_path, header="0")) == 1
    out = capsys.readouterr().out
    assert "DO NOT LOAD" in out and "settings.json" not in out


def test_cli_operator_with_the_switch_on_fails_and_off_on_purpose_passes(
    tmp_path, monkeypatch, capsys
):
    """(a2, operator) the switch set on fails a header-off sequence; set off on purpose it passes
    exactly as the standing rule does."""
    root = _operator_root(tmp_path)
    monkeypatch.setenv("GTM_CONTENT_ROOT", str(root))
    _write_switch(root, True)
    assert ec.main(_cli(tmp_path, header="0")) == 1
    capsys.readouterr()
    _write_switch(root, False)
    assert ec.main(_cli(tmp_path, header="0")) == 0
    assert "OFF by operator rule" in capsys.readouterr().out


def test_cli_hosted_tenant_with_the_header_on_passes(tmp_path, monkeypatch):
    monkeypatch.setenv("GTM_CONTENT_ROOT", str(_hosted_root(tmp_path)))
    assert ec.main(_cli(tmp_path, header="1")) == 0


def test_cli_operator_checkout_is_unchanged(tmp_path, monkeypatch, capsys):
    """(a3) regression guard: the owner's header-off sequences pass with no settings.json."""
    monkeypatch.setenv("GTM_CONTENT_ROOT", str(_operator_root(tmp_path)))
    assert ec.main(_cli(tmp_path, header="0")) == 0
    assert "OFF by operator rule" in capsys.readouterr().out


def test_cli_hosted_without_a_profile_still_requires_the_header(tmp_path, monkeypatch):
    monkeypatch.setenv("GTM_CONTENT_ROOT", str(_hosted_root(tmp_path)))
    assert ec.main(_cli(tmp_path, header="0", profile=None)) == 1


# ------------------------------------------------------------------ (b) the "global" market rule


def test_global_blank_country_fails_without_strict():
    """(b1) a blank country is never 'allowed' by the wildcard."""
    rows = [{"email": "lead@harbour.example", "country": "", "city": ""}]
    r = ec.check_markets(rows, ["Global"])
    assert r.status == "FAIL"
    assert any(d.startswith("FAIL") and "no country" in d for d in r.detail)


def test_global_blank_country_fails_under_strict_too():
    rows = [{"email": "lead@harbour.example", "country": ""}]
    assert ec.check_markets(rows, ["Global"], strict=True).failed


def test_global_still_passes_every_named_country():
    """The wildcard still does what it is for: a KNOWN country anywhere passes."""
    rows = [
        {"email": "lead@harbour.example", "country": "France"},
        {"email": "ops@harbour.example", "country": "Chile"},
    ]
    assert ec.check_markets(rows, ["Global"]).status == "PASS"


def test_without_global_a_blank_country_still_only_warns_by_default():
    """The rule is scoped to the wildcard; a bounded market list keeps today's WARN."""
    rows = [{"email": "lead@harbour.example", "country": ""}]
    assert ec.check_markets(rows, ["Singapore"]).status == "WARN"


def test_cli_global_blank_country_fails(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("GTM_CONTENT_ROOT", str(_operator_root(tmp_path)))
    assert ec.main(_cli(tmp_path, header="1", country="", market="Global")) == 1
    assert "DO NOT LOAD" in capsys.readouterr().out


def test_cli_global_postal_address_stays_required(tmp_path, monkeypatch, capsys):
    """(b2) the wildcard relaxes jurisdiction only; a bare signature still fails."""
    monkeypatch.setenv("GTM_CONTENT_ROOT", str(_operator_root(tmp_path)))
    assert ec.main(_cli(tmp_path, header="1", sig=SIG_BARE, market="Global")) == 1
    assert "postal address" in capsys.readouterr().out


def test_cli_global_optout_stays_required(tmp_path, monkeypatch, capsys):
    """(b3) header on but no link and no text: the opt-out check still fails under global."""
    monkeypatch.setenv("GTM_CONTENT_ROOT", str(_operator_root(tmp_path)))
    assert ec.main(_cli(tmp_path, header="1", text="", market="Global")) == 1
    assert "opt-out" in capsys.readouterr().out
