from gtm_core.preflight import adjudicate, render


def test_web_floor_offer_when_contacts_falls_back_to_web():
    # With no connectors connected and needed={"contacts"}
    observed = {"vibe": "absent", "rocketreach": "absent", "apollo": "absent"}
    verdict = adjudicate(observed, ["contacts"])
    assert verdict["proceed"] is False
    assert verdict.get("web_floor_offer") is True

    rendered = render(verdict)
    assert "You can still run on free web search" in rendered
    assert "companies only, no verified contacts, nothing to load into a sender" in rendered
    assert "I stopped before spending" in rendered
    assert (
        "the step you asked for needs verified contacts and no contact tool is connected"
        in rendered
    )
    assert "Connect Vibe or RocketReach in Settings → Connectors" in rendered
    assert "say 'run it on web search' to get companies only" in rendered


def test_workspace_mode_auto_proceeds_on_web_discovery_with_byok_contacts():
    """Issue #337: in workspace mode, web discovery + BYOK contacts auto-proceeds without blocking.
    No RocketReach key here: with one, discovery runs on RocketReach instead (issue #1005)."""
    observed = {"vibe": "absent", "rocketreach": "absent", "apollo": "ok"}
    verdict = adjudicate(observed, ["discovery", "contacts"], workspace_mode=True)
    assert verdict["proceed"] is True
    assert verdict["web_floor_offer"] is False
    assert "discovery" in verdict["degraded"]
    assert "discovery" not in verdict["blocking"]
    assert verdict["capabilities"]["discovery"]["via"] == "web"
    assert verdict["capabilities"]["contacts"]["via"] == "apollo"


def test_workspace_discovery_runs_on_rocketreach_and_is_not_a_fallback():
    """Issue #1005: a workspace cannot connect Vibe, so with a RocketReach key its discovery runs on
    RocketReach company search (size, industry and country filters) — the standard path, not degraded."""
    verdict = adjudicate(
        {"vibe": "absent", "rocketreach": "ok"}, ["discovery", "contacts"], workspace_mode=True
    )
    discovery = verdict["capabilities"]["discovery"]
    assert discovery["available"] is True
    assert discovery["via"] == "rocketreach"
    assert discovery["primary"] == "rocketreach"
    assert discovery["degraded"] is False
    assert discovery["note"] == ""
    assert "discovery" not in verdict["degraded"] and "discovery" not in verdict["blocking"]
    assert verdict["proceed"] is True


def test_operator_discovery_without_vibe_falls_back_to_rocketreach_with_a_warning():
    """An operator can connect Vibe, so RocketReach discovery is a fallback they are told about —
    a warning, not the web-floor stop it was before RocketReach was in the discovery waterfall."""
    verdict = adjudicate(
        {"vibe": "absent", "rocketreach": "ok"}, ["discovery"], workspace_mode=False
    )
    discovery = verdict["capabilities"]["discovery"]
    assert discovery["via"] == "rocketreach"
    assert discovery["primary"] == "vibe"
    assert "discovery" in verdict["degraded"] and "discovery" not in verdict["blocking"]
    assert "running on fallback 'rocketreach'" in discovery["note"]
    assert verdict["proceed"] is True


def test_workspace_discovery_with_vibe_ok_is_not_a_fallback_either():
    """Ranking, not equality, decides a fallback: a provider above the primary is never one."""
    verdict = adjudicate({"vibe": "ok", "rocketreach": "ok"}, ["discovery"], workspace_mode=True)
    assert verdict["capabilities"]["discovery"]["via"] == "vibe"
    assert verdict["capabilities"]["discovery"]["degraded"] is False


def test_workspace_discovery_with_company_search_spent_drops_to_web_and_says_why():
    """The 1000/day company_search lockout: RocketReach is live and in credit but cannot search,
    so discovery drops to the web floor and the note names the spent action."""
    limits = {
        "rocketreach": {
            "rate_limits": [{"action": "company_search", "duration": "day", "remaining": 0}]
        }
    }
    verdict = adjudicate(
        {"vibe": "absent", "rocketreach": "ok"},
        ["discovery"],
        workspace_mode=True,
        limits=limits,
    )
    discovery = verdict["capabilities"]["discovery"]
    assert discovery["via"] == "web"
    assert discovery["rate_limited"] == ["rocketreach"]
    assert "rocketreach 'company_search' rate-limited (0 remaining this day)" in discovery["note"]
    assert "discovery" in verdict["degraded"] and "discovery" not in verdict["blocking"]


def test_workspace_mode_env_auto_detection(monkeypatch):
    """WORKSPACE_ID in environment auto-enables workspace mode."""
    monkeypatch.setenv("WORKSPACE_ID", "00000000-0000-0000-0000-000000000001")
    observed = {"vibe": "absent", "rocketreach": "absent", "apollo": "ok"}
    verdict = adjudicate(observed, ["discovery", "contacts"])
    assert verdict["workspace_mode"] is True
    assert verdict["proceed"] is True
    assert "discovery" in verdict["degraded"]
    assert "discovery" not in verdict["blocking"]


def test_workspace_mode_refuses_when_contacts_falls_back_to_web():
    """In workspace mode, missing contact tools still blocks when contacts are needed."""
    observed = {"vibe": "absent", "rocketreach": "absent", "apollo": "absent"}
    verdict = adjudicate(observed, ["discovery", "contacts"], workspace_mode=True)
    assert verdict["proceed"] is False
    assert verdict["web_floor_offer"] is True
    assert "contacts" in verdict["blocking"]

    rendered = render(verdict)
    assert "Connect RocketReach or Apollo in Settings → Integrations" in rendered


def test_preflight_cli_workspace_flag(capsys):
    """The --workspace CLI flag passes workspace_mode to adjudicate."""
    import json

    from gtm_core.preflight import main

    code = main(
        [
            "--profile",
            "fixtureco",
            "--observed",
            json.dumps({"vibe": "absent", "rocketreach": "ok"}),
            "--need",
            "discovery,contacts",
            "--workspace",
        ]
    )
    assert code == 0
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert payload["proceed"] is True
    assert payload["workspace_mode"] is True
