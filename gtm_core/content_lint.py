"""``python -m gtm_core.content_lint ASSET [--ban-file FILE]`` — the content linter, named by module.

The implementation is :mod:`gtm_core.linters.content_linter` (relocated from
``tests/linter/content_linter.py`` 2026-11-22, PI-R4.2). Skills used to run it by that path, which
exists only relative to the operator's cwd; a hosted run works in its own workspace tree and may only
``python -m`` a reviewed module (``agent/script_exec.py`` HOSTED_PY_MODULES). This entry point is a
fixed module name, never a cwd-relative path, so a file a tenant writes cannot stand in for it.
"""

from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    from gtm_core.linters import content_linter

    return content_linter.main(argv)


if __name__ == "__main__":
    sys.exit(main())
