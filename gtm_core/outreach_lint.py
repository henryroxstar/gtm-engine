"""``python -m gtm_core.outreach_lint ARGS`` — the outreach copy gate, named by module.

The implementation is :mod:`gtm_core.linters.outreach` (relocated from ``tests/linter/outreach/``
2026-11-22, PI-R4.2). Skills used to run it as ``tests/linter/outreach_linter.py``, a path that
exists only relative to the operator's cwd: a hosted run works in its own workspace tree, where it
does not, and a hosted run may only ``python -m`` a reviewed module (``agent/script_exec.py``
HOSTED_PY_MODULES). This entry point is a fixed module name, never a cwd-relative path, so a file
a tenant writes cannot stand in for it.
"""

from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    from gtm_core.linters.outreach.cli import main as cli_main

    return cli_main(argv)


if __name__ == "__main__":
    sys.exit(main())
