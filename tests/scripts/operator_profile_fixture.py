"""A fictional operator profile on disk, for the migration-tool tests (PRD-104 OP-T3, OP-T4, OP-T11).

Everything is built under a caller-supplied temp directory: a host content root holding one profile with
hash-chained ledgers, a throwaway git repo with that profile's ``profiles/`` tree committed, and an empty
workspaces root. The static files come from ``tests/fixtures/operator_profile_fictional/`` (fictional
company, fictional account); the ledgers are written here with the real appender so their chains are the
real thing. Nothing here touches ``content/`` or ``profiles/`` in the repository.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path

from gtm_core.append_only import append_chained

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "operator_profile_fictional"
PROFILE = "eastvale"
WORKSPACE_ID = "6f1c2e84-3b7a-4d19-9a52-0c8e1f7d4b36"
_GIT = [
    "git",
    "-c",
    "commit.gpgsign=false",
    "-c",
    "user.name=Fixture",
    "-c",
    "user.email=f@x.example",
]


@dataclass
class World:
    root: Path
    repo: Path
    host: Path  # the host content root (``content/`` on a real host)
    workspaces: Path
    workspace_id: str
    profile: str
    commit: str

    @property
    def host_dir(self) -> Path:
        return self.host / self.profile

    @property
    def tree(self) -> Path:
        return self.workspaces / self.workspace_id

    @property
    def ws_content(self) -> Path:
        return self.tree / "content" / self.profile

    @property
    def ws_profiles(self) -> Path:
        return self.tree / "profiles" / self.profile

    @property
    def marker(self) -> Path:
        return self.host_dir / "MOVED_TO_BACKEND"


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        [*_GIT, "-C", str(repo), *args], check=True, capture_output=True, text=True
    )
    return done.stdout.strip()


def commit_profile(repo: Path, packs_toml: bytes | None = None, *, drop_packs: bool = False) -> str:
    """Commit the fixture's ``profiles/<profile>/`` into ``repo`` (initialised when new) and return the
    commit sha. ``packs_toml`` replaces the fixture's ``packs.toml``; ``drop_packs`` leaves it out."""
    repo.mkdir(parents=True, exist_ok=True)
    if not (repo / ".git").exists():
        subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    dest = repo / "profiles" / PROFILE
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(FIXTURE / "profiles" / PROFILE, dest)
    if packs_toml is not None:
        (dest / "packs.toml").write_bytes(packs_toml)
    if drop_packs:
        (dest / "packs.toml").unlink()
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "profile", "--allow-empty")
    return _git(repo, "rev-parse", "HEAD")


def _line_sha(path: Path, number: int) -> str:
    line = path.read_bytes().decode("utf-8").split("\n")[number - 1]
    return hashlib.sha256(line.encode()).hexdigest()


def write_history(path: Path, rows: int = 3) -> None:
    """A history ledger whose chain REQUIRES its ``.accepted-gaps.json`` sidecar: one hand-appended,
    unchained row sits mid-chain and the sidecar excuses exactly that line."""
    for i in range(rows):
        append_chained(path, {"event": "coverage", "n": i, "ts": f"2026-11-0{i + 1}T07:00:00Z"})
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"event": "hand-note", "ts": "2026-11-04T07:00:00Z"}) + "\n")
    gap_line = rows + 1
    append_chained(path, {"event": "stage", "n": rows, "ts": "2026-11-05T07:00:00Z"})
    sidecar = path.with_name(path.name + ".accepted-gaps.json")
    sidecar.write_text(
        json.dumps(
            {
                "accepted": [
                    {
                        "line": gap_line,
                        "sha256": _line_sha(path, gap_line),
                        "reason": "fixture: a hand-appended row",
                    }
                ]
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


def write_costs(path: Path, rows: int = 3) -> None:
    for i in range(rows):
        append_chained(
            path,
            {
                "call": f"search-{i}",
                "cost_usd": 0.01 * (i + 1),
                "ts": f"2026-11-0{i + 1}T07:01:00Z",
            },
        )


def build_world(root: Path, *, packs_toml: bytes | None = None, drop_packs: bool = False) -> World:
    """The host profile, the git repo and an empty workspaces root, all under ``root``."""
    host = root / "host-content"
    host_dir = host / PROFILE
    shutil.copytree(FIXTURE / "host" / PROFILE, host_dir)
    (host_dir / ".lock").write_bytes(b"")
    write_history(host_dir / "history.jsonl")
    write_costs(host_dir / "costs.jsonl")
    repo = root / "repo"
    commit = commit_profile(repo, packs_toml, drop_packs=drop_packs)
    workspaces = root / "workspaces"
    workspaces.mkdir()
    return World(root, repo, host, workspaces, str(uuid.UUID(WORKSPACE_ID)), PROFILE, commit)


def tree_digest(root: Path) -> dict[str, str]:
    """``{relative path: sha256}`` of every file under ``root`` (empty for a missing root), for the
    before-and-after comparisons that prove a refused or dry run wrote nothing."""
    if not root.exists():
        return {}
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }
