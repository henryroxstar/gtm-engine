# `cockpit/` — Telegram Operator Cockpit

Long-lived Telegram bot (`uv run python -m cockpit.bot`) providing the human-in-the-loop operator interface, restart-safe session continuity, and inline approval buttons for Gate 1 (plan), Gate 2 (publish/enroll/DNC), and inbound replies.

> **Why `cockpit/` and not `telegram/`?**
> The runtime depends on `python-telegram-bot`, whose import name is `telegram`. Naming a local package `telegram/` would shadow the dependency at import time.

## Module Map

| Module | Role |
|---|---|
| `bot.py` | Telegram `Application` entrypoint, command/handler registration, per-chat whitelist (`TELEGRAM_ALLOWED_CHAT_ID`), `init_sentry(service="cockpit")`, and error handling (transient Telegram transport errors `NetworkError` / `TimedOut` / `RetryAfter` log at `WARNING` instead of paging Sentry at `ERROR`). |
| `commands.py` + `ingress.py` + `chatqueue.py` | Slash command handlers (`/profile`, `/stop`, `/onboard`, `/onboard_confirm`, etc.), per-chat update queuing so button presses reach waiting handlers and rapid messages batch cleanly. |
| `gates.py` + `cron_gate1.py` | Gate 1 (plan), Gate 2 (`publish` / `email_enroll` / `dnc_add`), and reply-gate inline approval buttons; refuses to stage truncated previews. |
| `guard.py` + `epoch.py` + `represent.py` + `restart.py` | Restart-safe state recovery: validates inline buttons against boot epoch, batches pre-restart pending items into a single digest, and resumes SDK conversations cleanly. |
| `health.py` + `limits.py` | Real process heartbeat, in-process watchdog (never kills a mid-flight external send), and crash-loop safe mode. |
| `delivery.py` + `copy.py` + `base.py` | Safe Telegram HTML escaping, `⟦FILE:...⟧` attachment delivery, and message-length splitting (`<= 4,096` chars). |
| `onboarding.py` | Conversational `/onboard` staging & `/onboard_confirm` promotion (`/wizard` is permanently refused; profile setup lives in Claude Code `setup`). |
| `hooks.py` + `voice_mode.py` | Strike-based denial escalation alerts and voice-mode interaction support. |

## Security Invariants

- **Strict chat whitelist:** Only chat IDs listed in `TELEGRAM_ALLOWED_CHAT_ID` may interact or press approval buttons.
- **Per-chat profile binding:** Profile is bound per `chat_id` in `SessionStore` and persisted across restarts (`agent/cockpit_state.py`); the active company is restated on every Gate 2 prompt.
- **No direct ledger writes or permission bypass:** All ledger writes and external dispatches delegate to `agent/` (`agent/publish.py`, `agent/ledgers.py`, `agent/permissions.py`).
- **Read-only profiles mount on VPS:** The `gtm-agent` container mounts `./profiles` read-only so cockpit sessions cannot mutate live profile files directly.
