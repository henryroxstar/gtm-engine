"""Content linter — shared types, constants and pattern tables (spec §13.1, build-first).

Stdlib-only (no deps): the platform, prose and safe-to-share passes beside this module all
bind these names, and ``tests/contracts/test_antithesis_parity.py`` loads this file alone to
hold the antithesis patterns equal to ``gtm_core.antithesis``.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

URL_RE = re.compile(r"https?://", re.IGNORECASE)
HASHTAG_RE = re.compile(r"(?<!\w)#\w+")

# LinkedIn
LI_HOOK_MAX = 140  # mobile "see more" fold — a hard cap, not a performance number
# Performance target, distinct from the cap above. Across 309,614 LinkedIn posts (AuthoredUp,
# Dec 2025 - May 2026) median engagement falls monotonically with hook length: 0-40 chars 2.61%,
# 41-80 2.39%, 81-120 2.23%, 121-200 2.15%, 200+ 2.08%. 80 captures the top two bands. Warn, never
# error: the cap is a platform constraint, this is advice, and a legitimate hook may exceed it.
LI_HOOK_TARGET = 80
LI_BODY_MIN, LI_BODY_MAX = 1300, 2500
LI_CAROUSEL_MIN, LI_CAROUSEL_MAX = 8, 12
LI_HASHTAG_MAX = 2
# X
X_TWEET_MAX = 280
X_THREAD_MIN, X_THREAD_MAX = 2, 10
# Instagram
IG_REEL_MIN_S, IG_REEL_MAX_S = 30, 90
IG_CAROUSEL_MIN, IG_CAROUSEL_MAX = 7, 10
# Facebook
FB_SEE_MORE = 477  # chars before the "see more" fold
FB_BODY_MAX = 1000  # Facebook favors short; warn past this
FB_HASHTAG_MAX = 3

# ── prose-quality (human-voice) lint ──────────────────────────────────────────
# Advisory WARN layer catching the AI "tells" the structural lints can't see. Full judgment
# reference: docs/playbooks/prose-craft.md. Curated in-house (not lifted from any list). Whole-word /
# whole-phrase, case-insensitive. Profile-specific additions come from voice-bans.txt (--ban-file).
_AI_TELLS: tuple[str, ...] = (
    "delve",
    "leverage",
    "foster",
    "seamless",
    "robust",
    "realm",
    "tapestry",
    "testament",
    "underscores",
    "boasts",
    "myriad",
    "plethora",
    "pivotal",
    "elevate",
    "it's worth noting",
    "when it comes to",
    "needless to say",
)
_GENERIC_OPENERS: tuple[str, ...] = (
    "in today's",
    "in a world",
    "in an era",
    "in the fast-paced",
    "in the world of",
)
_EM_DASH_RE = re.compile(r"—| -- ")
# Spans wrapped in double quotes (straight or curly) are treated as verbatim source quotes and are
# exempt from the word/char-level prose rules (ban list, em dash): you quote a source exactly or
# cut it — you never reword a quote to satisfy a linter. See docs/playbooks/prose-craft.md.
_QUOTED_SPAN_RE = re.compile(r"\"[^\"]*\"|“[^”]*”")


def _mask_quoted(text: str) -> str:
    """Blank out double-quoted spans so verbatim quotes don't trip word/char-level prose lints.

    Replaces each quoted span with spaces of equal length (preserving offsets); the same word
    appearing OUTSIDE quotes is still checked.
    """
    return _QUOTED_SPAN_RE.sub(lambda m: " " * len(m.group(0)), text or "")


# Antithetical parallelism ("not X, it's Y" / "not just X but Y" / "don't X, instead Y").
_ANTITHESIS_RES: tuple[re.Pattern, ...] = (
    re.compile(r"\bit'?s not\b.{0,40}?\bit'?s\b", re.IGNORECASE),
    re.compile(r"\bnot just\b.{0,40}?\bbut\b", re.IGNORECASE),
    re.compile(r"\bisn'?t\b.{0,40}?\bit'?s\b", re.IGNORECASE),
    re.compile(r"\bdon'?t\b.{0,40}?\binstead\b", re.IGNORECASE),
    # Kept identical to gtm_core/antithesis.py (this file runs standalone and cannot import it);
    # tests/contracts/test_antithesis_parity.py holds the two sets together.
    re.compile(
        r"\byou(?:'re|\s+are)\s+not\s+[^,.!?;]{2,40},\s*you(?:'re|\s+are|\s+just)\b",
        re.IGNORECASE,
    ),
)


# ── safe-to-share lint ────────────────────────────────────────────────────────
# Tenant tokens + internal hosts are TENANT DATA, not engine code: they live in
# tests/linter/safe_share_denylist.txt (single source, shared with debrand_check.sh),
# which the OSS export EXCLUDES — so the public cut ships an EMPTY tenant denylist
# (the secret-pattern rules below still apply). Override the file for tests via
# GTM_SAFE_SHARE_DENYLIST_FILE. Absent file → empty, by design.
# The denylist STAYS under tests/linter/ after the 2026-11-22 relocation (PI-R4.2):
# tests/lint/type_gate.py and scripts/oss-export.sh read it at that exact path.
_DEFAULT_DENYLIST = (
    Path(__file__).resolve().parents[3] / "tests" / "linter" / "safe_share_denylist.txt"
)


def _load_denylist() -> tuple[tuple[str, ...], tuple[re.Pattern, ...]]:
    path = os.environ.get("GTM_SAFE_SHARE_DENYLIST_FILE") or str(_DEFAULT_DENYLIST)
    tokens: list[str] = []
    hosts: list[re.Pattern] = []
    try:
        with open(path, encoding="utf-8") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("host:"):
                    hosts.append(re.compile(line[5:].strip(), re.IGNORECASE))
                elif line.startswith("token:"):
                    tokens.append(line[6:].strip().lower())
                elif line.startswith("rtoken:"):
                    tokens.append(line[7:].strip().lower())
    except FileNotFoundError:
        pass
    return tuple(tokens), tuple(hosts)


_TENANT_TOKENS, _HOSTNAME_RES = _load_denylist()

# Credential / secret surface patterns that must not appear in public content.
_SECRET_RES: tuple[re.Pattern, ...] = (
    re.compile(r"\b\w+_TOKEN\b"),  # e.g. BACKEND_JWT_TOKEN
    re.compile(r"\b\w+_SECRET\b"),  # e.g. BACKEND_JWT_SECRET
    re.compile(r"\b\w+_API_KEY\b"),  # e.g. FIRECRAWL_API_KEY
    re.compile(r"\.env\b"),  # .env file reference
    re.compile(r"\bdoppler run\b", re.IGNORECASE),  # secret injection via a secret manager
)


@dataclass(frozen=True)
class Violation:
    severity: str  # "error" | "warn"
    rule: str
    message: str

    def __str__(self) -> str:
        return f"[{self.severity.upper()}] {self.rule}: {self.message}"
