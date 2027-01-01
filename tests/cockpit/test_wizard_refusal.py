"""PRD-075 A1-R19 / D9: the Telegram ``/wizard`` no longer writes ``profiles/``.

It refuses the moment it is typed, before any question, pointing at the ``setup`` skill on the
laptop; it leaves ``/help``; a message sent afterwards is an ordinary message for the brain (the
old intercept that swallowed it is gone); and nothing it can reach writes under ``profiles/``.
On the operator VPS the cockpit container also mounts ``profiles/`` read-only, so a write could
not succeed there even if one were reintroduced (the compose contract at the bottom).
"""

from __future__ import annotations

import ast
import asyncio
import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("telegram", reason="python-telegram-bot not installed")

from fakes import FakeBot, FakeMsg, make_cfg, recording_stream  # noqa: E402

from cockpit import bot as botmod  # noqa: E402

CHAT_ID = 909
_REPO = Path(__file__).resolve().parents[2]
REFUSAL = "Profile setup moved to Claude Code on the laptop: run the setup skill."


def _make_cockpit(tmp_path):
    cfg = make_cfg(tmp_path, chat_ids={CHAT_ID})
    profile_dir = cfg.profiles_root / "example"
    profile_dir.mkdir(parents=True, exist_ok=True)
    (profile_dir / "PROFILE.md").write_text("# example\n")
    return botmod.Cockpit(cfg)


def _update(msg, args=None):
    update = SimpleNamespace(effective_chat=SimpleNamespace(id=CHAT_ID), message=msg)
    return update, SimpleNamespace(bot=FakeBot(), args=args or [])


def _tree_hash(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        digest.update(str(path.relative_to(root)).encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


@pytest.mark.parametrize("args", [[], ["example"], ["no-such-company"]])
def test_wizard_refuses_at_once_and_asks_nothing(tmp_path, args):
    """Before any question, and before the profile is even looked up: an unknown name gets the
    same one line, so the command is not a probe for which companies exist."""
    cockpit = _make_cockpit(tmp_path)
    before = _tree_hash(cockpit.cfg.profiles_root)
    msg = FakeMsg(CHAT_ID)
    update, context = _update(msg, args)
    asyncio.run(cockpit.cmd_wizard(update, context))

    assert msg.replies == [REFUSAL]
    assert cockpit._wizard_state == {}, "a refused wizard opens no state"
    assert _tree_hash(cockpit.cfg.profiles_root) == before


def test_text_after_wizard_goes_to_the_brain_not_to_a_wizard(monkeypatch, tmp_path):
    cockpit = _make_cockpit(tmp_path)
    calls: list = []
    monkeypatch.setattr(cockpit.store, "run", recording_stream(calls, "ok"))
    asyncio.run(cockpit.cmd_wizard(*_update(FakeMsg(CHAT_ID))))

    msg = FakeMsg(CHAT_ID, text="We sell rocket boosters to launch providers.")
    asyncio.run(cockpit.on_text(*_update(msg)))

    assert calls == [(CHAT_ID, "We sell rocket boosters to launch providers.")]


def test_wizard_leaves_the_command_list_but_still_answers_when_typed(tmp_path):
    from telegram.ext import Application, CommandHandler

    cockpit = _make_cockpit(tmp_path)
    assert "wizard" not in [c for c, _ in cockpit.registered_commands()]
    assert "wizard_cancel" not in [c for c, _ in cockpit.registered_commands()]
    from cockpit import commands

    assert "wizard" not in commands._COMMAND_DESCRIPTIONS

    app = Application.builder().token("123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11").build()
    cockpit.register(app)
    typed = [
        c for h in app.handlers.get(0, []) if isinstance(h, CommandHandler) for c in h.commands
    ]
    assert "wizard" in typed, "a typed /wizard must reach the refusal, not fall through to nothing"

    msg = FakeMsg(CHAT_ID)
    asyncio.run(cockpit.cmd_help(*_update(msg)))
    assert "/wizard" not in msg.replies[0]


def test_no_wizard_module_writes_the_filesystem():
    """Nothing the wizard can still reach writes a file. ``agent/wizard.py`` keeps only the
    read-only ``knowledge_status``; the cockpit handler keeps only the refusal."""
    for rel in ("agent/wizard.py", "cockpit/onboarding.py"):
        tree = ast.parse((_REPO / rel).read_text(encoding="utf-8"))
        # `WizardHandlers` is the class under test; OnboardHandlers (/onboard) stages through
        # agent.onboard and is the supported path, not this contract's subject.
        scope = (
            [
                n
                for n in ast.walk(tree)
                if isinstance(n, ast.ClassDef) and n.name == "WizardHandlers"
            ]
            if rel.startswith("cockpit")
            else [tree]
        )
        assert _write_calls(scope) == [], f"{rel} writes: {_write_calls(scope)}"


def _write_calls(nodes) -> list[str]:
    writers = {"write_text", "write_bytes", "mkdir", "touch", "unlink", "rename", "replace", "open"}
    found = []
    for root in nodes:
        for node in ast.walk(root):
            if isinstance(node, ast.Call):
                name = getattr(node.func, "attr", getattr(node.func, "id", ""))
                if name in writers:
                    found.append(f"{name}@{node.lineno}")
    return found


def test_the_write_scan_can_fail():
    """§R12 control: a planted ``write_text`` is reported."""
    planted = ast.parse("def f(p):\n    p.write_text('x')\n")
    assert _write_calls([planted]) == ["write_text@2"]


def test_the_cockpit_container_mounts_profiles_read_only():
    """C2: the service that runs the cockpit bind-mounts ``./profiles`` at ``/app/profiles``
    with ``read_only: true``. ``gtm-agent`` is the image whose default command is the cockpit
    (Dockerfile ``CMD``). Reading the compose file is the check; running the box is not."""
    import yaml

    compose = yaml.safe_load((_REPO / "docker-compose.yml").read_text(encoding="utf-8"))
    service = compose["services"]["gtm-agent"]
    mounts = [
        v for v in service["volumes"] if isinstance(v, dict) and v.get("target") == "/app/profiles"
    ]
    assert len(mounts) == 1, "the cockpit service must mount /app/profiles exactly once"
    assert mounts[0].get("read_only") is True
