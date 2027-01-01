"""Extract a normalized intermediate representation (IR) from Mermaid text.

PRD-101 PI-R4.1 Batch 6.7: CLI slice of the mermaid_extract.py monolith; bodies
verbatim except the parser ``prog``, pinned to the pre-split ``-m`` usage line so
--help is unchanged (the package now runs __main__.py under ``-m``).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .digest import digest, to_json
from .model import Diagram, _fail
from .parse import parse_block
from .source import load_blocks

__all__ = [
    "_configure_stdout_utf8",
    "select_diagrams",
    "main",
]


def _configure_stdout_utf8() -> None:
    """Emit digests as UTF-8 even when Windows selects a legacy codepage."""
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(encoding="utf-8", errors="strict")


def select_diagrams(diagrams: list[Diagram], selector: str | None) -> list[Diagram]:
    if selector is None:
        return diagrams[:1]
    if selector == "all":
        return diagrams
    if selector.isdigit():
        index = int(selector)
        selected = [diagram for diagram in diagrams if diagram.index == index]
        if not selected:
            _fail(f"no diagram with index {index} (have 0..{len(diagrams) - 1})")
        return selected
    _fail("--diagram must be an index or 'all'")


def main(argv: list[str] | None = None) -> int:
    # prog pinned to the pre-split basename: under `-m` the package runs __main__.py,
    # so argparse's sys.argv[0] default would drift the usage line.
    parser = argparse.ArgumentParser(
        prog="mermaid_extract.py", description=(__doc__ or "").split("\n")[0]
    )
    parser.add_argument("file", help=".mmd, .mermaid, or Markdown with mermaid fences")
    parser.add_argument("--diagram", help="diagram index or 'all' (default: first diagram)")
    parser.add_argument("--json", action="store_true", help="emit the full IR as JSON")
    parser.add_argument(
        "--max-rows",
        type=int,
        default=40,
        help="rows per table in the Markdown digest (default 40)",
    )
    parser.add_argument("--out", help="write to this path instead of stdout")
    args = parser.parse_args(argv)
    if args.max_rows < 1:
        _fail("--max-rows must be at least 1")

    path = Path(args.file)
    if not path.is_file():
        _fail(f"{path}: no such file")
    blocks = load_blocks(path)
    diagrams = [parse_block(block) for block in blocks]
    selected = select_diagrams(diagrams, args.diagram)
    output = (
        to_json(path, diagrams, selected)
        if args.json
        else digest(path, diagrams, selected, args.max_rows)
    )
    if args.out:
        try:
            Path(args.out).write_text(output, encoding="utf-8")
        except OSError as error:
            _fail(f"cannot write {args.out}: {error}")
        print(f"wrote {args.out} ({len(output)} bytes)")
    else:
        sys.stdout.write(output if output.endswith("\n") else output + "\n")
    return 0
