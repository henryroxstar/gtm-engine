"""An operator brain's CLI (Telegram, cron, CLI runs) does not inherit the platform's secrets.

The brain's shell is an allow-by-default denylist on the operator path (#860), so anything in its
environment is one prompt injection away from leaving the box. The dispatchers that need the publish,
reply-send and sequencer secrets run in the Python parent, never in the CLI, so the CLI gets every
secret-shaped variable blanked except a short, named list of keys that skill scripts read themselves.
Every value here is fictional.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from unittest.mock import patch

import pytest

pytest.importorskip("claude_agent_sdk")

from agent.config import Config  # noqa: E402
from agent.operator_env import OPERATOR_SHELL_KEEP, operator_env_scrub  # noqa: E402
from agent.session import build_agent_options  # noqa: E402
from gtm_core.secret_names import WITHHELD_ENV, env_present  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
FAKE = "fictional-value-for-test-only"


def _op_cfg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Config:
    content_root = tmp_path / "content"
    profiles_root = tmp_path / "profiles"
    (content_root / "tidewater").mkdir(parents=True, exist_ok=True)
    (profiles_root / "tidewater").mkdir(parents=True, exist_ok=True)
    (profiles_root / "tidewater" / "SOUL.md").write_text("# tidewater\n", encoding="utf-8")
    (profiles_root / "tidewater" / "PROFILE.md").write_text("# tidewater\n", encoding="utf-8")
    monkeypatch.setenv("GTM_CONTENT_ROOT", str(content_root))
    return Config(
        repo_root=REPO,
        plugin_path=REPO / "plugin",
        content_root=content_root,
        profiles_root=profiles_root,
        default_profile="tidewater",
        per_run_cap_usd=1.0,
    )


# Secrets whose only legitimate reader is a Python dispatcher or an MCP server given its own env.
GATE_AND_PII_SECRETS = (
    "HERMES_PUBLISH_SECRET",
    "REPLY_SEND_SECRET",
    "SALESHANDY_API_KEY",
    "INSTANTLY_API_KEY",
    "TELEGRAM_BOT_TOKEN",
    "ROCKETREACH_API_KEY",
    "DATABASE_URL",
)


def test_gate_and_pii_secrets_never_reach_the_operator_cli(tmp_path, monkeypatch):
    cfg = _op_cfg(tmp_path, monkeypatch)
    for name in GATE_AND_PII_SECRETS:
        monkeypatch.setenv(name, FAKE)
    opts = build_agent_options(cfg, "tidewater")
    for name in GATE_AND_PII_SECRETS:
        assert opts.env.get(name) == "", name


def test_a_secret_added_tomorrow_is_blanked_without_being_named(tmp_path, monkeypatch):
    cfg = _op_cfg(tmp_path, monkeypatch)
    monkeypatch.setenv("FICTIONAL_NEW_VENDOR_API_KEY", FAKE)
    monkeypatch.setenv("FICTIONAL_QUEUE_URL", "redis://user:pw-for-test@example.invalid:6379")
    opts = build_agent_options(cfg, "tidewater")
    assert opts.env["FICTIONAL_NEW_VENDOR_API_KEY"] == ""
    assert opts.env["FICTIONAL_QUEUE_URL"] == ""


def test_keys_skill_scripts_read_and_the_cli_own_key_stay(tmp_path, monkeypatch):
    cfg = _op_cfg(tmp_path, monkeypatch)
    for name in OPERATOR_SHELL_KEEP:
        monkeypatch.setenv(name, FAKE)
    monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE)
    opts = build_agent_options(cfg, "tidewater")
    for name in (*OPERATOR_SHELL_KEEP, "ANTHROPIC_API_KEY"):
        assert opts.env.get(name, FAKE) == FAKE, name


def test_the_three_signing_secrets_are_still_blank_when_unset(tmp_path, monkeypatch):
    cfg = _op_cfg(tmp_path, monkeypatch)
    for name in ("GTM_PERSON_TOKEN", "GTM_GATE_TOKEN_SECRET", "BACKEND_JWT_SECRET"):
        monkeypatch.delenv(name, raising=False)
    opts = build_agent_options(cfg, "tidewater")
    for name in ("GTM_PERSON_TOKEN", "GTM_GATE_TOKEN_SECRET", "BACKEND_JWT_SECRET"):
        assert opts.env[name] == ""


def test_every_mcp_config_expansion_is_kept():
    """A project .mcp.json `${VAR}` is expanded from the CLI's own environment: blank it and the server
    breaks. A server started under `doppler run` gets its values from Doppler, which overrides them."""
    names: set[str] = set()
    for path in (REPO / ".mcp.json", REPO / "plugin" / ".mcp.json"):
        if not path.exists():
            continue
        for server in json.loads(path.read_text(encoding="utf-8")).get("mcpServers", {}).values():
            if server.get("command") != "doppler":
                names |= set(re.findall(r"\$\{([A-Z0-9_]+)", json.dumps(server)))
    secret_shaped = {n for n in names if n in operator_env_scrub({n: FAKE})}
    assert secret_shaped <= OPERATOR_SHELL_KEEP


def test_the_shells_suppression_gate_still_matches_a_kept_row(monkeypatch):
    """The master is withheld; the single-tenant scope's derived key is handed over, so a hashed kept
    row (an erased person's) still matches from the operator shell instead of holding every row."""
    from gtm_core import keyed_hash

    master = "fictional-master-key-for-test-only-0123456789"
    monkeypatch.setenv(keyed_hash.MASTER_ENV, master)
    monkeypatch.delenv("GTM_WORKSPACE_ID", raising=False)
    scope = keyed_hash.SINGLE_TENANT_SCOPE
    want = keyed_hash.keyed_hash("email", "someone@example.invalid", scope=scope)
    shell = {**os.environ, **operator_env_scrub(os.environ)}
    assert shell[keyed_hash.MASTER_ENV] == ""
    with patch.dict(os.environ, shell, clear=True):
        assert keyed_hash.keyed_hash("email", "someone@example.invalid", scope=scope) == want
        with pytest.raises(keyed_hash.KeyedHashUnavailable):
            keyed_hash.keyed_hash("email", "someone@example.invalid", scope="another-workspace")


def test_a_secret_whose_name_has_no_secret_shape_is_still_withheld():
    assert operator_env_scrub({"CALENDLY_PAT": FAKE})["CALENDLY_PAT"] == ""


def test_capability_probes_still_see_a_withheld_secret(tmp_path, monkeypatch):
    """The CLI names what it withheld, so a skill's capability check reports the runtime, not the shell."""
    cfg = _op_cfg(tmp_path, monkeypatch)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", FAKE)
    monkeypatch.delenv("FICTIONAL_UNSET_API_KEY", raising=False)
    opts = build_agent_options(cfg, "tidewater")
    assert "TELEGRAM_BOT_TOKEN" in opts.env[WITHHELD_ENV].split(",")
    with patch.dict(os.environ, {**os.environ, **opts.env}, clear=True):
        assert os.environ["TELEGRAM_BOT_TOKEN"] == ""
        assert env_present("TELEGRAM_BOT_TOKEN") is True
        assert env_present("FICTIONAL_UNSET_API_KEY") is False


def test_hosted_runs_are_unchanged(tmp_path, monkeypatch):
    """The tenant scrub keeps its own, stricter rule: no operator keep-list on a hosted run."""
    from agent.session import _tenant_env

    monkeypatch.setenv("FIRECRAWL_API_KEY", FAKE)
    cfg = _op_cfg(tmp_path, monkeypatch)
    assert _tenant_env(os.environ, cfg)["FIRECRAWL_API_KEY"] == ""
