"""Person-held CLI gate and settle token (PRD-089 OP-R5, OA-R14).

Stdlib-only (plus ``os``/``hmac``/``hashlib``) so ``gtm_core/dispatch_intents_cli.py`` and
``agent/protected_state.py`` can share one token verifier without creating an ``agent`` import
edge from ``gtm_core``. Never imports network libraries (§R6).
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import hmac
import json
import os
import subprocess  # nosec B404 -- person_token run/-- and self-check spawn explicit argv without shell=True
import sys
import tempfile
import time
from pathlib import Path

#: Env var carrying a short-lived person token minted for CLI gate decisions and settles.
PERSON_TOKEN_ENV = "GTM_PERSON_TOKEN"  # nosec B105 -- env var name, not a secret
#: Env var holding the HMAC signing key for CLI person tokens (never set in containers).
GATE_TOKEN_SECRET_ENV = "GTM_GATE_TOKEN_SECRET"  # nosec B105 -- env var name, not a secret
#: Audience stamped on every CLI person token; web sign-in tokens lack it.
CLI_PERSON_AUD = "gtm-cli-person"

__all__ = [
    "CLI_PERSON_AUD",
    "GATE_TOKEN_SECRET_ENV",
    "PERSON_TOKEN_ENV",
    "check_person_gate_token",
    "format_settle_refusal",
    "mint_person_gate_token",
    "verify_person_gate_token",
]


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    pad = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(segment + pad)


def _mint_secret(secret: str | None = None) -> str:
    if secret is not None:
        return secret.strip()
    return (os.environ.get(GATE_TOKEN_SECRET_ENV) or "").strip()


def mint_person_gate_token(
    sub: str = "operator", *, secret: str | None = None, ttl_s: int = 300
) -> str:
    """Mint a short-lived HS256 person token with ``aud="gtm-cli-person"`` (no fallback key)."""
    if not (1 <= ttl_s <= 900):
        raise ValueError(f"ttl_s must be between 1 and 900 seconds, got {ttl_s}")
    key = _mint_secret(secret)
    if not key:
        raise ValueError(f"{GATE_TOKEN_SECRET_ENV} is required")
    now = int(time.time())
    header = _b64url_encode(
        json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode()
    )
    payload = _b64url_encode(
        json.dumps(
            {
                "sub": sub,
                "type": "access",
                "aud": CLI_PERSON_AUD,
                "iat": now,
                "exp": now + ttl_s,
            },
            separators=(",", ":"),
        ).encode()
    )
    signing_input = f"{header}.{payload}".encode("ascii")
    sig = _b64url_encode(hmac.new(key.encode("utf-8"), signing_input, hashlib.sha256).digest())
    return f"{header}.{payload}.{sig}"


def _resolve_verify_key(secret: str | None) -> str:
    if secret is not None:
        return secret.strip()
    return (os.environ.get(GATE_TOKEN_SECRET_ENV) or "").strip()


def _format_ago(seconds: float) -> str:
    mins = max(1, int(seconds // 60))
    return f"{mins} min"


def _parse_verified_payload(raw: str, key: str) -> tuple[dict | None, str]:
    parts = raw.split(".")
    if len(parts) != 3:
        return None, "malformed"
    try:
        header = json.loads(_b64url_decode(parts[0]))
        payload = json.loads(_b64url_decode(parts[1]))
        got_sig = _b64url_decode(parts[2])
    except Exception:  # noqa: BLE001
        return None, "malformed"
    if (
        not isinstance(header, dict)
        or header.get("alg") != "HS256"
        or not isinstance(payload, dict)
    ):
        return None, "malformed"
    expected_sig = hmac.new(
        key.encode("utf-8"), f"{parts[0]}.{parts[1]}".encode("ascii"), hashlib.sha256
    ).digest()
    if not hmac.compare_digest(got_sig, expected_sig):
        return None, "wrong_key"
    return payload, "ok"


def check_person_gate_token(
    token: str | None = None, *, secret: str | None = None
) -> tuple[bool, str]:
    """Validate ``token`` (or ``GTM_PERSON_TOKEN``) and return ``(ok, reason)``."""
    raw = (token if token is not None else os.environ.get(PERSON_TOKEN_ENV, "")).strip()
    if not raw:
        return False, "missing"
    key = _resolve_verify_key(secret)
    if not key:
        return False, "key_not_set"
    payload, parse_err = _parse_verified_payload(raw, key)
    if payload is None:
        return False, parse_err

    now = time.time()
    exp = payload.get("exp")
    if not isinstance(exp, int | float) or exp + 60 < now:
        ago = _format_ago(now - exp) if isinstance(exp, int | float) else "recently"
        return False, f"expired:{ago}"
    if (
        payload.get("via")
        or payload.get("agent_id")
        or payload.get("type") != "access"
        or not payload.get("sub")
    ):
        return False, "not_a_person_token"

    return (True, "ok") if payload.get("aud") == CLI_PERSON_AUD else (False, "wrong_audience")


def verify_person_gate_token(token: str | None = None, *, secret: str | None = None) -> bool:
    """Boolean wrapper around :func:`check_person_gate_token`."""
    ok, _ = check_person_gate_token(token, secret=secret)
    return ok


def format_settle_refusal(reason: str, command_hint: str = "<this command>") -> str:
    """Return the PRD-089 §6 one-line refusal message for ``dispatch-intents``."""
    if reason == "missing":
        return (
            "[dispatch-intents] refused, nothing changed: no person token. "
            f"Run the same command as: doppler run -- uv run python -m gtm_core.person_token run -- {command_hint}"
        )
    if reason.startswith("expired:"):
        ago = reason.split(":", 1)[1]
        return (
            f"[dispatch-intents] refused, nothing changed: your token expired {ago} ago. "
            "Run it again through person_token run."
        )
    if reason == "wrong_key":
        return (
            "[dispatch-intents] refused, nothing changed: the token was signed with a different "
            "key (another Doppler config?)."
        )
    if reason == "wrong_audience":
        return (
            "[dispatch-intents] refused, nothing changed: this is a web sign-in token, "
            "which this command no longer accepts."
        )
    if reason == "key_not_set":
        return (
            "[dispatch-intents] refused, nothing changed: GTM_GATE_TOKEN_SECRET is not set "
            "in this shell. Run it under doppler run -- (PRD-089 §3.B step 3)."
        )
    return (
        f"[dispatch-intents] refused, nothing changed: token is not a person token ({reason}). "
        "Run it through person_token run."
    )


def _missing_key_message() -> str:
    return (
        "[person-token] refused: GTM_GATE_TOKEN_SECRET is not set. Make one with "
        "openssl rand -base64 32, add it to the Doppler config this shell uses "
        "(never a container), and run this under doppler run --."
    )


def _cmd_mint(ttl: int) -> int:
    try:
        tok = mint_person_gate_token("operator", ttl_s=ttl)
    except ValueError:
        print(_missing_key_message(), file=sys.stderr)
        return 1
    print(tok)
    return 0


def _cmd_run(ttl: int, cmd: list[str]) -> int:
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    if not cmd:
        print("[person-token] refused: run requires -- <command ...>", file=sys.stderr)
        return 2
    try:
        tok = mint_person_gate_token("operator", ttl_s=ttl)
    except ValueError:
        print(_missing_key_message(), file=sys.stderr)
        return 1
    env = os.environ.copy()
    env[PERSON_TOKEN_ENV] = tok
    return subprocess.run(cmd, env=env, check=False).returncode  # nosec B603 -- operator-supplied argv, shell=False


def _cmd_check() -> int:
    try:
        tok = mint_person_gate_token("operator", ttl_s=60)
    except ValueError:
        print(
            "[person-token] check failed: key_not_set (GTM_GATE_TOKEN_SECRET is not set in this shell).",
            file=sys.stderr,
        )
        return 1
    ok, reason = check_person_gate_token(tok)
    if not ok:
        print(f"[person-token] check failed: {reason}", file=sys.stderr)
        return 1

    from gtm_core.dispatch_intents import FileIntentStore
    from gtm_core.ledgers import Ledgers
    from gtm_core.paths import PathConfig

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        content_root = tmp_path / "content"
        profiles_root = tmp_path / "profiles"
        (content_root / "check").mkdir(parents=True, exist_ok=True)
        (profiles_root / "check").mkdir(parents=True, exist_ok=True)
        ledgers = Ledgers(
            PathConfig(
                content_root=content_root,
                profiles_root=profiles_root,
                default_profile="check",
            ),
            "check",
        )
        store = FileIntentStore(ledgers)
        claimed = asyncio.run(store.claim("s1", ["check@quarry.example"], tool="enroll"))
        if not claimed.ok or not claimed.batch_id:
            print(f"[person-token] check failed: {claimed.message}", file=sys.stderr)
            return 1

        env = os.environ.copy()
        env[PERSON_TOKEN_ENV] = tok
        env["GTM_CONTENT_ROOT"] = str(content_root)
        env["GTM_PROFILES_ROOT"] = str(profiles_root)
        res = subprocess.run(  # nosec B603 -- fixed sys.executable -m argv, shell=False
            [
                sys.executable,
                "-m",
                "gtm_core.dispatch_intents_cli",
                "--profile",
                "check",
                "resolve",
                claimed.batch_id,
                "--not-sent",
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if res.returncode != 0:
            print(f"[person-token] check failed: {res.stderr.strip()}", file=sys.stderr)
            return 1
    print(
        "phase 2 OK: a token minted here verifies (audience gtm-cli-person) and settles a scratch batch"
    )
    return 0


def _bounded_ttl(raw: str) -> int:
    try:
        val = int(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid ttl: {raw!r}") from exc
    if not (1 <= val <= 900):
        raise argparse.ArgumentTypeError("ttl must be between 1 and 900 seconds")
    return val


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="gtm_core.person_token", allow_abbrev=False)
    sub = ap.add_subparsers(dest="subcommand", required=True)

    p_mint = sub.add_parser("mint", help="Mint a short-lived person token to stdout")
    p_mint.add_argument("--ttl", type=_bounded_ttl, default=300)

    p_run = sub.add_parser("run", help="Run a command with GTM_PERSON_TOKEN set in its child env")
    p_run.add_argument("--ttl", type=_bounded_ttl, default=300)
    p_run.add_argument("cmd", nargs=argparse.REMAINDER)

    sub.add_parser("check", help="Verify phase-2 key setup against a scratch settle")

    ns = ap.parse_args(argv)
    if ns.subcommand == "mint":
        return _cmd_mint(ns.ttl)
    if ns.subcommand == "run":
        return _cmd_run(ns.ttl, ns.cmd)
    if ns.subcommand == "check":
        return _cmd_check()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
