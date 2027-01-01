"""OP-T4a..e, OP-T4h, OP-T4i (PRD-089 OP-R4 Cut 2): person token checks inside dispatch-intents."""

from __future__ import annotations

import asyncio
import hashlib
import os
import subprocess
import sys
import time
from pathlib import Path

import jwt
import pytest

from gtm_core.dispatch_intents import FileIntentStore
from gtm_core.ledgers import Ledgers
from gtm_core.paths import PathConfig

REPO = Path(__file__).resolve().parents[2]
SECRET = "dispatch-intents-cli-test-secret!!"
OTHER_SECRET = "different-signing-key-32-bytes!!!!"


def _seed_store(tmp_path: Path) -> tuple[Path, Path, Path, str]:
    content_root = tmp_path / "content"
    profiles_root = tmp_path / "profiles"
    (content_root / "tidewater").mkdir(parents=True, exist_ok=True)
    (profiles_root / "tidewater").mkdir(parents=True, exist_ok=True)
    ledgers = Ledgers(
        PathConfig(
            content_root=content_root,
            profiles_root=profiles_root,
            default_profile="tidewater",
        ),
        "tidewater",
    )
    store = FileIntentStore(ledgers)
    claimed = asyncio.run(store.claim("s1", ["quinn@quarry.example"], tool="enroll"))
    assert claimed.ok and claimed.batch_id, claimed.message
    intents_path = content_root / "tidewater" / "dispatch-intents.jsonl"
    history_path = content_root / "tidewater" / "history.jsonl"
    history_path.write_text('{"event":"seed"}\n', encoding="utf-8")
    return content_root, intents_path, history_path, claimed.batch_id


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _run_cli(
    argv: list[str],
    *,
    content_root: Path,
    profiles_root: Path,
    env_overrides: dict[str, str | None] | None = None,
    module: str = "gtm_core.ledger_cli",
    script_path: bool = False,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    for k in ("GTM_GATE_TOKEN_SECRET", "BACKEND_JWT_SECRET", "GTM_PERSON_TOKEN"):
        env.pop(k, None)
    env["GTM_CONTENT_ROOT"] = str(content_root)
    env["GTM_PROFILES_ROOT"] = str(profiles_root)
    if env_overrides:
        for k, v in env_overrides.items():
            if v is None:
                env.pop(k, None)
            else:
                env[k] = v
    cmd = (
        [sys.executable, str(REPO / "gtm_core" / "dispatch_intents_cli.py"), *argv]
        if script_path
        else [sys.executable, "-m", module, *argv]
    )
    return subprocess.run(
        cmd,
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )


# ── OP-T4a ───────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "case",
    ["sent", "not-sent", "sent-recipients", "removed", "reconcile-record"],
)
def test_a_settle_without_a_person_token_changes_nothing(tmp_path: Path, case: str) -> None:
    content_root, intents_path, history_path, batch_id = _seed_store(tmp_path)
    profiles_root = tmp_path / "profiles"
    before_intents = _sha(intents_path)
    before_history = _sha(history_path)

    if case == "sent":
        args = ["dispatch-intents", "--profile", "tidewater", "resolve", batch_id, "--sent"]
    elif case == "not-sent":
        args = ["dispatch-intents", "--profile", "tidewater", "resolve", batch_id, "--not-sent"]
    elif case == "sent-recipients":
        rec = tmp_path / "sent.txt"
        rec.write_text("quinn@quarry.example\n", encoding="utf-8")
        args = [
            "dispatch-intents",
            "--profile",
            "tidewater",
            "resolve",
            batch_id,
            "--sent-recipients",
            str(rec),
        ]
    elif case == "removed":
        args = [
            "dispatch-intents",
            "--profile",
            "tidewater",
            "removed",
            "--sequence",
            "s1",
            "--recipient",
            "quinn@quarry.example",
        ]
    else:
        exp = tmp_path / "export.txt"
        exp.write_text("quinn@quarry.example\n", encoding="utf-8")
        args = [
            "dispatch-intents",
            "--profile",
            "tidewater",
            "--reconcile",
            "--sequence",
            "s1",
            "--sequencer-export",
            str(exp),
            "--record",
        ]

    res = _run_cli(args, content_root=content_root, profiles_root=profiles_root)
    assert res.returncode == 1, (case, res.stdout, res.stderr)
    assert "[dispatch-intents] refused, nothing changed: no person token." in res.stderr
    assert _sha(intents_path) == before_intents
    assert _sha(history_path) == before_history


# ── OP-T4b ───────────────────────────────────────────────────────────────────


def test_every_spelling_reaches_the_check(tmp_path: Path) -> None:
    content_root, intents_path, _, batch_id = _seed_store(tmp_path)
    profiles_root = tmp_path / "profiles"
    before = _sha(intents_path)

    for module, prefix, is_script in (
        ("gtm_core.ledger_cli", ["dispatch-intents"], False),
        ("agent.ledger_cli", ["dispatch-intents"], False),
        ("gtm_core.dispatch_intents_cli", [], False),
        ("gtm_core.dispatch_intents_cli", [], True),
    ):
        res = _run_cli(
            [*prefix, "--profile", "tidewater", "resolve", batch_id, "--not-sent"],
            content_root=content_root,
            profiles_root=profiles_root,
            module=module,
            script_path=is_script,
        )
        assert res.returncode == 1, (module, is_script, res.stderr)
        assert "no person token" in res.stderr
        assert _sha(intents_path) == before


# ── OP-T4c ───────────────────────────────────────────────────────────────────


def test_a_person_token_settles(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from gtm_core.person_token import mint_person_gate_token

    content_root, _, _, batch_id = _seed_store(tmp_path)
    profiles_root = tmp_path / "profiles"
    monkeypatch.setenv("GTM_GATE_TOKEN_SECRET", SECRET)
    tok = mint_person_gate_token("operator")

    res = _run_cli(
        ["dispatch-intents", "--profile", "tidewater", "resolve", batch_id, "--not-sent"],
        content_root=content_root,
        profiles_root=profiles_root,
        env_overrides={"GTM_GATE_TOKEN_SECRET": SECRET, "GTM_PERSON_TOKEN": tok},
    )
    assert res.returncode == 0, res.stderr

    ledgers = Ledgers(
        PathConfig(
            content_root=content_root,
            profiles_root=profiles_root,
            default_profile="tidewater",
        ),
        "tidewater",
    )
    import json as _json

    store = FileIntentStore(ledgers)
    assert asyncio.run(store.unresolved()) == []
    intent_rows = [
        _json.loads(ln)
        for ln in (content_root / "tidewater" / "dispatch-intents.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if ln.strip()
    ]
    assert any(r.get("kind") == "resolve" and r.get("batch_id") == batch_id for r in intent_rows), (
        intent_rows
    )
    history_rows = [
        _json.loads(ln)
        for ln in (content_root / "tidewater" / "history.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if ln.strip()
    ]
    assert any(r.get("by") == "cli" for r in history_rows), history_rows


# ── OP-T4d ───────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("kind", "expected_fragment"),
    [
        ("oauth", "not a person"),
        ("agent_id", "not a person"),
        ("refresh", "not a person"),
        ("expired", "expired"),
        ("wrong_key", "different key"),
        ("wrong_aud", "web sign-in token"),
        ("key_absent", "not set in this shell"),
    ],
)
def test_tokens_that_are_not_a_persons_are_refused_with_their_reason(
    tmp_path: Path, kind: str, expected_fragment: str
) -> None:
    content_root, intents_path, history_path, batch_id = _seed_store(tmp_path)
    profiles_root = tmp_path / "profiles"
    before_intents = _sha(intents_path)
    before_history = _sha(history_path)

    now = int(time.time())
    base = {
        "sub": "u-1",
        "type": "access",
        "iat": now - 10,
        "exp": now + 300,
        "aud": "gtm-cli-person",
    }
    key_for_env: str | None = SECRET

    def _encode(payload: dict, key: str) -> str:
        # nosemgrep: python.jwt.security.jwt-hardcode.jwt-python-hardcoded-secret
        return jwt.encode(payload, key, algorithm="HS256")

    if kind == "oauth":
        tok = _encode({**base, "via": "oauth"}, SECRET)
    elif kind == "agent_id":
        tok = _encode({**base, "agent_id": "brain"}, SECRET)
    elif kind == "refresh":
        tok = _encode({**base, "type": "refresh"}, SECRET)
    elif kind == "expired":
        tok = _encode({**base, "exp": now - 180}, SECRET)
    elif kind == "wrong_key":
        tok = _encode(base, OTHER_SECRET)
    elif kind == "wrong_aud":
        tok = _encode({"sub": "u-1", "type": "access", "iat": now, "exp": now + 300}, SECRET)
    else:
        tok = _encode(base, SECRET)
        key_for_env = None

    res = _run_cli(
        ["dispatch-intents", "--profile", "tidewater", "resolve", batch_id, "--not-sent"],
        content_root=content_root,
        profiles_root=profiles_root,
        env_overrides={"GTM_GATE_TOKEN_SECRET": key_for_env, "GTM_PERSON_TOKEN": tok},
    )
    assert res.returncode == 1, (kind, res.stderr)
    assert expected_fragment in res.stderr, (kind, res.stderr)
    assert tok not in res.stderr and tok not in res.stdout
    assert _sha(intents_path) == before_intents
    assert _sha(history_path) == before_history


# ── OP-T4e ───────────────────────────────────────────────────────────────────


def test_reads_and_holds_need_no_token(tmp_path: Path) -> None:
    content_root, _, _, _ = _seed_store(tmp_path)
    profiles_root = tmp_path / "profiles"
    exp = tmp_path / "exp.txt"
    exp.write_text("quinn@quarry.example\n", encoding="utf-8")

    for argv in (
        ["dispatch-intents", "--profile", "tidewater", "--unresolved"],
        ["dispatch-intents", "--profile", "tidewater", "--restored"],
        [
            "dispatch-intents",
            "--profile",
            "tidewater",
            "--reconcile",
            "--sequence",
            "s1",
            "--sequencer-export",
            str(exp),
        ],
    ):
        res = _run_cli(argv, content_root=content_root, profiles_root=profiles_root)
        assert res.returncode == 0, (argv, res.stderr)


# ── OP-T4h ───────────────────────────────────────────────────────────────────


def test_no_flag_combination_settles_without_a_token(tmp_path: Path) -> None:
    content_root, intents_path, history_path, batch_id = _seed_store(tmp_path)
    profiles_root = tmp_path / "profiles"
    before_intents = _sha(intents_path)
    before_history = _sha(history_path)

    for argv in (
        [
            "dispatch-intents",
            "--profile",
            "tidewater",
            "--restored",
            "resolve",
            batch_id,
            "--not-sent",
        ],
        [
            "dispatch-intents",
            "--profile",
            "tidewater",
            "--reconcile",
            "--record",
            "resolve",
            batch_id,
            "--not-sent",
        ],
        [
            "dispatch-intents",
            "--profile",
            "tidewater",
            "--restored",
            "removed",
            "--sequence",
            "s1",
            "--recipient",
            "quinn@quarry.example",
        ],
    ):
        res = _run_cli(argv, content_root=content_root, profiles_root=profiles_root)
        assert res.returncode == 1, (argv, res.stderr)
        assert _sha(intents_path) == before_intents
        assert _sha(history_path) == before_history

    read_wins = _run_cli(
        [
            "dispatch-intents",
            "--profile",
            "tidewater",
            "--unresolved",
            "removed",
            "--sequence",
            "s1",
            "--recipient",
            "quinn@quarry.example",
        ],
        content_root=content_root,
        profiles_root=profiles_root,
    )
    assert read_wins.returncode == 0, read_wins.stderr
    assert _sha(intents_path) == before_intents
    assert _sha(history_path) == before_history


# ── OP-T4i ───────────────────────────────────────────────────────────────────


def test_the_restore_order_runs_with_a_token(tmp_path: Path) -> None:
    content_root, intents_path, _, _ = _seed_store(tmp_path)
    profiles_root = tmp_path / "profiles"
    exp = tmp_path / "export.txt"
    exp.write_text("alex@quarry.example\n", encoding="utf-8")

    hold_res = _run_cli(
        ["dispatch-intents", "--profile", "tidewater", "--restored"],
        content_root=content_root,
        profiles_root=profiles_root,
    )
    assert hold_res.returncode == 0, hold_res.stderr

    bare_reconcile = _run_cli(
        [
            "dispatch-intents",
            "--profile",
            "tidewater",
            "--reconcile",
            "--sequence",
            "s1",
            "--sequencer-export",
            str(exp),
            "--record",
        ],
        content_root=content_root,
        profiles_root=profiles_root,
    )
    assert bare_reconcile.returncode == 1, bare_reconcile.stderr

    env = os.environ.copy()
    env.pop("BACKEND_JWT_SECRET", None)
    env.pop("GTM_PERSON_TOKEN", None)
    env["GTM_GATE_TOKEN_SECRET"] = SECRET
    env["GTM_CONTENT_ROOT"] = str(content_root)
    env["GTM_PROFILES_ROOT"] = str(profiles_root)

    wrapped = subprocess.run(
        [
            sys.executable,
            "-m",
            "gtm_core.person_token",
            "run",
            "--",
            sys.executable,
            "-m",
            "gtm_core.ledger_cli",
            "dispatch-intents",
            "--profile",
            "tidewater",
            "--reconcile",
            "--sequence",
            "s1",
            "--sequencer-export",
            str(exp),
            "--record",
        ],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert wrapped.returncode == 0, (wrapped.stdout, wrapped.stderr)
    assert "hold lifted" in wrapped.stdout
    assert "reconciled from sequencer" in intents_path.read_text(encoding="utf-8")
