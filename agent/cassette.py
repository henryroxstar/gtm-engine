"""Boundary trace cassettes and zero-spend replay transport (PRD-072).

Intercepts at the agent message boundary to record and deterministically replay
turns without network access or model token spend.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import re
import sys
from collections.abc import AsyncGenerator, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast


def normalize_variables(text: str) -> str:
    """Normalize dynamic variables (timestamps, UUIDs, run IDs, temp paths) in prompt text."""
    # 1. ISO-8601 timestamps (e.g. 2026-11-01T10:30:00Z or with offsets)
    text = re.sub(
        r"\b\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?\b",
        "<TIMESTAMP>",
        text,
    )
    # 2. Standalone dates within brackets or quotes e.g. [2026-11-01]
    # Keep conservative to avoid mangling valid static data
    # 3. UUIDs (standard 8-4-4-4-12 hex)
    text = re.sub(
        r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b",
        "<UUID>",
        text,
    )
    # 4. Run IDs (e.g. run-12345678, run_a1b2c3d4)
    text = re.sub(
        r"\brun[-_][0-9a-fA-F]{6,16}\b",
        "<RUN_ID>",
        text,
    )
    # 5. Ephemeral test / tmp directory paths
    text = re.sub(
        r"(?:/tmp|/private/var/folders/[^\s\"']+)(?:/[a-zA-Z0-9_\-\.]+)+",
        "<TMP_PATH>",
        text,
    )
    return text


class CassetteMismatchError(Exception):
    """Raised when incoming prompt drifts from recorded cassette prompt."""

    def __init__(
        self,
        session_id: str,
        role: str,
        turn: int,
        expected_prompt: str,
        actual_prompt: str,
        cassette_path: Path,
    ) -> None:
        expected_norm = normalize_variables(expected_prompt)
        actual_norm = normalize_variables(actual_prompt)
        diff = "".join(
            difflib.unified_diff(
                expected_norm.splitlines(keepends=True),
                actual_norm.splitlines(keepends=True),
                fromfile="cassette (expected)",
                tofile="runtime (actual)",
            )
        )
        msg = (
            f"Prompt drift detected in session {session_id!r}, role {role!r}, turn {turn}:\n"
            f"{diff}\n"
            f"To update this cassette, re-run with:\n"
            f"  uv run python -m agent.session --record-cassette {cassette_path}\n"
        )
        super().__init__(msg)
        self.session_id = session_id
        self.role = role
        self.turn = turn
        self.diff = diff


class CassetteMissingTurnError(Exception):
    """Raised when a requested turn has no recorded cassette exchange."""


class CassetteRecorder:
    """Records agent boundary turns to a .cassette.jsonl file."""

    def __init__(self, cassette_path: Path | str) -> None:
        self.path = Path(cassette_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def record_turn(
        self,
        session_id: str,
        role: str,
        turn: int,
        prompt: str,
        response_messages: list[dict[str, Any]],
    ) -> None:
        norm_prompt = normalize_variables(prompt)
        p_hash = hashlib.sha256(norm_prompt.encode("utf-8")).hexdigest()
        req = {
            "session_id": session_id,
            "role": role,
            "turn": turn,
            "type": "model_request",
            "prompt_hash": p_hash,
            "normalized_prompt": norm_prompt,
            "prompt": prompt,
        }
        resp = {
            "session_id": session_id,
            "role": role,
            "turn": turn,
            "type": "model_response",
            "prompt_hash": p_hash,
            "messages": response_messages,
        }
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(req) + "\n")
            f.write(json.dumps(resp) + "\n")


class CassettePlayer:
    """Plays back recorded boundary turns with prompt verification."""

    def __init__(self, cassette_path: Path | str) -> None:
        self.path = Path(cassette_path)
        self._turns: dict[tuple[str, str, int], dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.is_file():
            raise FileNotFoundError(f"Cassette file not found: {self.path}")
        with self.path.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                key = (rec["session_id"], rec["role"], int(rec["turn"]))
                if rec.get("type") == "model_request":
                    self._turns.setdefault(key, {})["request"] = rec
                elif rec.get("type") == "model_response":
                    self._turns.setdefault(key, {})["response"] = rec

    def get_response(
        self,
        session_id: str,
        role: str,
        turn: int,
        prompt: str,
    ) -> list[dict[str, Any]]:
        key = (session_id, role, turn)
        if key not in self._turns or "response" not in self._turns[key]:
            raise CassetteMissingTurnError(
                f"No recorded cassette response for session {session_id!r}, role {role!r}, turn {turn} in {self.path}"
            )
        req = self._turns[key].get("request")
        if req:
            stored_norm = req.get("normalized_prompt") or normalize_variables(req.get("prompt", ""))
            current_norm = normalize_variables(prompt)
            if stored_norm != current_norm:
                raise CassetteMismatchError(
                    session_id, role, turn, req.get("prompt", ""), prompt, self.path
                )
        return self._turns[key]["response"].get("messages", [])


@dataclass
class _FallbackTextBlock:
    text: str


@dataclass
class _FallbackAssistantMessage:
    content: list[Any] = field(default_factory=list)
    usage: Any = None


@dataclass
class _FallbackResultMessage:
    session_id: str | None = None


@dataclass
class _FallbackToolUseBlock:
    name: str = ""
    input: dict[str, Any] = field(default_factory=dict)


class CassetteTransport:
    """Zero-spend, zero-network SDK transport reading from a cassette."""

    def __init__(
        self,
        cassette_path: Path | str,
        session_id: str = "root",
        role: str = "brain_plan",
    ) -> None:
        self.player = CassettePlayer(cassette_path)
        self.session_id = session_id
        self.role = role
        self.turn = 0
        self._pending_prompt: str | None = None
        self._connected = False

    async def connect(self) -> None:
        self._connected = True

    async def disconnect(self) -> None:
        self._connected = False

    async def close(self) -> None:
        await self.disconnect()

    async def query(self, prompt: str) -> None:
        self.turn += 1
        self._pending_prompt = prompt

    async def receive_response(self) -> AsyncGenerator[Any, None]:
        if not self._pending_prompt:
            return
        messages = self.player.get_response(
            self.session_id, self.role, self.turn, self._pending_prompt
        )
        self._pending_prompt = None

        sdk = sys.modules.get("claude_agent_sdk")
        tb_cls = getattr(sdk, "TextBlock", None) or _FallbackTextBlock
        # The SDK class or the fallback: the exact constructor signature is probed at runtime
        # (try/except TypeError below), so these factories are genuinely dynamic.
        am_cls = cast(
            "Callable[..., Any]",
            getattr(sdk, "AssistantMessage", None) or _FallbackAssistantMessage,
        )
        rm_cls = cast(
            "Callable[..., Any]", getattr(sdk, "ResultMessage", None) or _FallbackResultMessage
        )

        content_blocks = []
        for msg in messages:
            if msg.get("type") == "text":
                content_blocks.append(tb_cls(text=msg.get("text", "")))
            elif msg.get("type") == "tool_call":
                tc_cls = getattr(sdk, "ToolUseBlock", None) or _FallbackToolUseBlock
                content_blocks.append(tc_cls(name=msg.get("name", ""), input=msg.get("input", {})))

        try:
            yield am_cls(content=content_blocks, model="claude-replay", usage=None)
        except TypeError:
            yield am_cls(content=content_blocks, usage=None)

        try:
            yield rm_cls(
                subtype="success",
                duration_ms=1,
                duration_api_ms=1,
                is_error=False,
                num_turns=1,
                session_id=self.session_id,
            )
        except TypeError:
            yield rm_cls(session_id=self.session_id)
