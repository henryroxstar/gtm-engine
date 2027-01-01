"""Command-line surface for the gating policy checks.

Split from gating.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

from pathlib import Path

from .entitlement import stub_list
from .graphs import (
    stale_stub_bearing_declarations,
    stub_bearing_graphs,
    undeclared_stub_bearing_graphs,
)
from .leaks import find_leaked_content
from .policy import _policy
from .public_policy import write_public_policy
from .stubs import stub_carve

__all__ = [
    "main",
]


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="gtm_core.gating")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("stub-list", help="print every private skill name, one per line")
    p_carve = sub.add_parser("stub-carve", help="rewrite private skill dirs under <carved-root>")
    p_carve.add_argument("carved_root")
    p_public = sub.add_parser(
        "public-policy", help="replace the policy files under <carved-root> with their public copy"
    )
    p_public.add_argument("carved_root")
    p_leak = sub.add_parser(
        "leak-check", help="fail (rc=1) if withheld private-skill content reached <carved-root>"
    )
    p_leak.add_argument("carved_root")
    p_graphs = sub.add_parser(
        "graph-check",
        help="fail (rc=1) if <carved-root> ships a graph whose node is a private stub "
        "without a [carve].stub_bearing_graphs declaration",
    )
    p_graphs.add_argument("carved_root")
    sub.add_parser("carve-excludes", help="print rsync --exclude flags for private mechanics")
    args = parser.parse_args(argv)

    if args.cmd == "stub-list":
        for name in sorted(stub_list()):
            print(name)
        return 0
    if args.cmd in ("stub-carve", "public-policy"):
        write = stub_carve if args.cmd == "stub-carve" else write_public_policy
        for name in write(Path(args.carved_root)):
            print(f"{args.cmd}: {name}")
        return 0
    if args.cmd == "leak-check":
        hits = find_leaked_content(Path(args.carved_root))
        for h in hits:
            print(h)
        return 1 if hits else 0
    if args.cmd == "graph-check":
        packs_root = Path(args.carved_root) / "packs"
        undeclared = undeclared_stub_bearing_graphs(packs_root)
        stale = stale_stub_bearing_declarations(packs_root)
        for ref, skills in sorted(undeclared.items()):
            print(f"undeclared stub-bearing graph: {ref} runs private {', '.join(skills)}")
        for ref in stale:
            print(f"stale [carve].stub_bearing_graphs entry: {ref} carries no private node")
        if undeclared or stale:
            print(
                "fix: add or remove the entry in gtm_core/gating.toml [carve]."
                "stub_bearing_graphs (with a reason), or stop shipping the graph"
            )
            return 1
        declared = stub_bearing_graphs(packs_root)
        for ref, skills in sorted(declared.items()):
            print(f"  declared stub-bearing: {ref} ({', '.join(skills)})")
        return 0
    if args.cmd == "carve-excludes":
        policy = _policy()
        for exclude in sorted(policy.carve_exclude_mechanics | set(policy.carve_exclude_tests)):
            print(exclude)
        return 0
    return 2
