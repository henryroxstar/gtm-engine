"""Confined one-shot spec regeneration helper for ``email-quality`` (PRD-078 TI-R12).

Replaces the nested ``python -m agent`` invocation in ``email-quality`` with a dedicated CLI that:
1. Carries :meth:`agent.path_confinement.Confinement.for_workspace` when running inside a hosted
   workspace (or confines to the active profile's ``content/`` and ``profiles/`` trees).
2. Validates ``--spec``, ``--defect-report`` (read) and ``--out`` (write) against that confinement
   before reading or writing a byte.
3. Enforces :data:`gtm_core.adjudication.cli.REGENERATION_CAP` on the target spec.
4. Feeds the fresh one-shot session ONLY the spec's YAML front block, the defect report, and the
   instruction (never the old spec body or worker draft).
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any

from gtm_core import observability
from gtm_core.adjudication.cli import REGENERATION_CAP, regeneration_count
from gtm_core.locks import profile_lock

from . import permissions, profiles
from .config import Config
from .denial_log import make_denial_sink
from .path_confinement import Confinement, check_read, check_write
from .session import build_agent_options, stream_brain_messages

logger = logging.getLogger("agent.spec_regen")

RunnerFn = Callable[[str, Any, Confinement], Coroutine[Any, Any, str]]


def extract_front_block(text: str) -> str:
    """Return only the YAML frontmatter block (`--- ... ---`) of a spec file, never its body."""
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        return ""
    out = [lines[0]]
    for line in lines[1:]:
        out.append(line)
        if line.strip() == "---":
            return "".join(out)
    return ""


def resolve_confinement(cfg: Any, profile: str, confine: Confinement | None = None) -> Confinement:
    """Return the active workspace confinement, or build one for the current environment."""
    if confine is not None:
        return confine
    ws_id = (os.environ.get("GTM_WORKSPACE_ID") or os.environ.get("WORKSPACE_ID") or "").strip()
    if ws_id:
        return Confinement.for_workspace(ws_id, Path(cfg.repo_root), profile_name=profile)
    content_dir = (Path(cfg.content_root) / profile).resolve()
    profile_dir = (Path(cfg.profiles_root) / profile).resolve()
    return Confinement(
        read_roots=(content_dir, profile_dir),
        write_roots=(content_dir,),
        # PI-R4.3 latent-bug fix: ``cwd`` is required (the dir relative paths resolve
        # from); a local profile run works in its content dir, the one write root.
        cwd=content_dir,
        workspace_id=None,
        profile_name=profile,
    )


def _verify_paths(
    spec_path: Path,
    defect_report_path: Path,
    out_path: Path,
    confine: Confinement,
    cwd: Path,
) -> None:
    for path in (spec_path, defect_report_path):
        if bad := check_read(str(path), confine, cwd):
            raise PermissionError(f"spec_regen read refused ({bad[0]}): {bad[1]}")
    if bad := check_write(str(out_path), confine, cwd):
        raise PermissionError(f"spec_regen write refused ({bad[0]}): {bad[1]}")


async def _default_runner(
    cfg: Any,
    profile: str,
    prompt: str,
    can_use_tool: Any,
) -> str:
    from claude_agent_sdk import AssistantMessage, TextBlock

    options = build_agent_options(cfg, profile, can_use_tool=can_use_tool)
    chunks: list[str] = []
    with profile_lock(Path(cfg.content_root), profile, blocking=True):
        async for msg in stream_brain_messages(options, prompt):
            if isinstance(msg, AssistantMessage):
                for block in msg.content:
                    if isinstance(block, TextBlock):
                        chunks.append(block.text)
    return "".join(chunks)


def regenerate_spec(
    cfg: Any,
    *,
    profile: str,
    spec_path: Path,
    defect_report_path: Path,
    out_path: Path,
    instruction: str,
    confine: Confinement | None = None,
    runner: RunnerFn | None = None,
) -> int:
    """Validate confinement and regeneration cap, run a fresh one-shot session, and write ``out_path``."""
    active_confine = resolve_confinement(cfg, profile, confine)
    cwd = active_confine.write_roots[0].parent if active_confine.write_roots else Path.cwd()
    _verify_paths(spec_path, defect_report_path, out_path, active_confine, cwd)

    count = regeneration_count(spec_path)
    if count >= REGENERATION_CAP:
        raise ValueError(
            f"regeneration cap reached for {spec_path.name} ({count} >= {REGENERATION_CAP})"
        )

    front_block = extract_front_block(spec_path.read_text(encoding="utf-8"))
    defect_report = defect_report_path.read_text(encoding="utf-8")
    prompt = (
        f"{instruction.strip()}\n\n"
        f"## Spec Front Block (do not read the old body)\n```yaml\n{front_block.strip()}\n```\n\n"
        f"## Defect Report ({defect_report_path.name})\n{defect_report.strip()}\n"
    )

    sink = make_denial_sink(cfg, profile, "spec-regen")
    can_use_tool = permissions.make_headless_can_use_tool(
        on_deny=sink,
        confine=active_confine,
        profile=profile,
    )

    if runner is not None:
        output = asyncio.run(runner(prompt, can_use_tool, active_confine))
    else:
        output = asyncio.run(_default_runner(cfg, profile, prompt, can_use_tool))

    if output:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(output, encoding="utf-8")
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m agent.spec_regen",
        description="Confined one-shot spec regeneration from front block + defect report.",
    )
    parser.add_argument("--profile", "-p", required=True, help="Active profile slug.")
    parser.add_argument("--spec", type=Path, required=True, help="Existing spec file path.")
    parser.add_argument(
        "--defect-report", type=Path, required=True, help="Defect report markdown path."
    )
    parser.add_argument("--out", type=Path, required=True, help="Output regenerated spec path.")
    parser.add_argument("--repo-root", type=Path, default=None, help="Override repo root.")
    parser.add_argument("instruction", help="Regeneration instruction for the fresh session.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    cfg = Config.from_env(repo_root=args.repo_root)
    observability.configure_logging()
    try:
        profiles.profile_dir(cfg.profiles_root, args.profile)
        return regenerate_spec(
            cfg,
            profile=args.profile,
            spec_path=args.spec,
            defect_report_path=args.defect_report,
            out_path=args.out,
            instruction=args.instruction,
        )
    except (PermissionError, ValueError, OSError) as exc:
        print(f"[spec-regen] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
