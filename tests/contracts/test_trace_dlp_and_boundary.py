"""Contract test for trace cassettes: size budget and zero-DLP leakage (PRD-072)."""

from __future__ import annotations

import json
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CASSETTES_DIR = REPO_ROOT / "tests" / "fixtures" / "cassettes"

# Ceilings from PRD-072
MAX_CASSETTE_COUNT = 5
MAX_CASSETTE_BYTES = 250 * 1024  # 250 KB

SECRET_PATTERNS = [
    re.compile(r"sk-ant-[a-zA-Z0-9_\-]{20,}"),
    re.compile(r"\bsk-[a-zA-Z0-9]{20,}\b"),
    re.compile(r"dp\.pt\.[a-zA-Z0-9_\-]{20,}"),
    re.compile(
        r"(?:bearer|token|secret|password|api[_-]?key)\s*[:=]\s*['\"][a-zA-Z0-9_\-]{16,}['\"]",
        re.IGNORECASE,
    ),
]

# Real customer emails (allowed: *.example, *.example.com, *.example.org, *.test, *.local)
EMAIL_PATTERN = re.compile(r"\b[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Z|a-z]{2,})\b")
ALLOWED_DOMAINS = {"example.com", "example.org", "example.net", "test.local", "example"}


def test_cassette_budget_and_count():
    assert CASSETTES_DIR.is_dir(), f"Cassettes directory {CASSETTES_DIR} does not exist"
    cassettes = list(CASSETTES_DIR.glob("*.cassette.jsonl"))

    assert len(cassettes) > 0, "At least one golden cassette fixture must exist"
    assert len(cassettes) <= MAX_CASSETTE_COUNT, (
        f"Exceeded maximum allowed cassette fixtures: {len(cassettes)} > {MAX_CASSETTE_COUNT}"
    )

    for c in cassettes:
        size = c.stat().st_size
        assert size <= MAX_CASSETTE_BYTES, (
            f"Cassette {c.name} ({size} bytes) exceeds {MAX_CASSETTE_BYTES} byte budget"
        )


def test_cassette_dlp_and_secret_hygiene():
    cassettes = list(CASSETTES_DIR.glob("*.cassette.jsonl"))

    for c in cassettes:
        lines = c.read_text(encoding="utf-8").splitlines()
        for idx, line in enumerate(lines, start=1):
            if not line.strip():
                continue
            # 1. Must be valid JSON
            try:
                json.loads(line)
            except json.JSONDecodeError as exc:
                raise AssertionError(f"Malformed JSON in {c.name}:{idx}: {exc}") from exc

            # 2. Secret scanning
            for pat in SECRET_PATTERNS:
                match = pat.search(line)
                assert match is None, (
                    f"Secret pattern {pat.pattern} detected in {c.name}:{idx}: {match.group(0)}"
                )

            # 3. PII / Email scanning (synthetic domains only)
            for m in EMAIL_PATTERN.finditer(line):
                domain = m.group(1).lower()
                assert domain in ALLOWED_DOMAINS or domain.endswith(".example"), (
                    f"Non-synthetic email address detected in {c.name}:{idx}: {m.group(0)}"
                )
