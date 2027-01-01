"""PRD-078 image posture: TI-R6 (F-14) / T8, deploy/Dockerfile.mcp runs as non-root uid 10001 and
mcp mounts volumes read-only; TI-R15 / T20, deploy/Dockerfile.backend keeps its compiler in the
builder stage."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE_MCP = REPO_ROOT / "deploy" / "Dockerfile.mcp"
COMPOSE_YML = REPO_ROOT / "deploy" / "docker-compose.yml"


def _instructions() -> list[tuple[str, str]]:
    """``(INSTRUCTION, rest)`` with line continuations joined and comments dropped."""
    if not DOCKERFILE_MCP.exists():
        pytest.skip("deploy/Dockerfile.mcp not present in OSS carve")
    out: list[tuple[str, str]] = []
    buf = ""
    for raw in DOCKERFILE_MCP.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not buf and (not line or line.startswith("#")):
            continue
        if line.endswith("\\"):
            buf += line[:-1] + " "
            continue
        buf += line
        head, _, rest = buf.partition(" ")
        out.append((head.upper(), rest.strip()))
        buf = ""
    return out


def test_mcp_dockerfile_ends_as_non_root_user() -> None:
    ins = _instructions()
    users = [(i, rest) for i, (name, rest) in enumerate(ins) if name == "USER"]
    assert users, "deploy/Dockerfile.mcp has no USER: the process runs as root"
    last_user_idx, who = users[-1]
    assert who.split(":")[0] not in ("root", "0"), f"the last USER is {who!r}"
    last_run_idx = max((i for i, (name, _r) in enumerate(ins) if name == "RUN"), default=-1)
    assert last_user_idx > last_run_idx, (
        "a RUN after the final USER would either fail or run as the unprivileged user"
    )


def test_mcp_dockerfile_creates_user_with_fixed_uid_10001() -> None:
    runs = " ".join(rest for name, rest in _instructions() if name == "RUN")
    m = re.search(r"useradd[^&;]*--uid\s+(\d+)", runs)
    assert m, "the non-root user in deploy/Dockerfile.mcp is created without a fixed --uid"
    assert int(m.group(1)) == 10001, f"expected fixed --uid 10001, got {m.group(1)}"


def test_mcp_compose_mounts_content_and_profiles_read_only() -> None:
    if not COMPOSE_YML.exists():
        pytest.skip("deploy/docker-compose.yml not present in OSS carve")
    raw = yaml.safe_load(COMPOSE_YML.read_text(encoding="utf-8"))
    mcp_volumes = raw.get("services", {}).get("mcp", {}).get("volumes", [])
    assert "content:/app/content:ro" in mcp_volumes, (
        f"mcp service must mount content read-only; got {mcp_volumes!r}"
    )
    assert "profiles:/app/profiles:ro" in mcp_volumes, (
        f"mcp service must mount profiles read-only; got {mcp_volumes!r}"
    )


def test_t20_backend_dockerfile_keeps_compiler_in_builder_stage_only() -> None:
    """T20 (TI-R15 A16): `build-essential` and `gcc` are used only in a builder stage of
    `deploy/Dockerfile.backend`, never installed in the final runtime stage."""
    dockerfile_backend = REPO_ROOT / "deploy" / "Dockerfile.backend"
    if not dockerfile_backend.exists():
        pytest.skip("deploy/Dockerfile.backend not present in OSS carve")
    raw = dockerfile_backend.read_text(encoding="utf-8")
    stages = re.split(r"(?m)^FROM\s+", raw)
    assert len(stages) >= 3, (
        "deploy/Dockerfile.backend must use a multi-stage build for compiler isolation"
    )
    final_stage = stages[-1]
    assert "build-essential" not in final_stage, (
        "final stage of deploy/Dockerfile.backend must not install build-essential"
    )
    assert not re.search(r"\bgcc\b", final_stage), (
        "final stage of deploy/Dockerfile.backend must not invoke or install gcc"
    )
    assert "COPY --from=" in final_stage and "/usr/local/sbin/" in final_stage, (
        "final stage must copy compiled /usr/local/sbin/gtm-launch from builder stage"
    )

    # A hosted `uv run` still accepts the index-pointing options (`--index-url`, `--find-links`,
    # ...): what stops them installing anything is that the runtime never syncs. The ENV that
    # says so is pinned here, and `UV_NO_SYNC=0 uv run ...` is refused at the shell layer
    # (agent/script_exec.py `_DANGEROUS_EXEC_ENV`), so neither route re-enables a sync.
    assert re.search(r"(?m)^\s*UV_NO_SYNC=1\b", final_stage), (
        "final stage of deploy/Dockerfile.backend must set UV_NO_SYNC=1: index options cannot install"
    )
