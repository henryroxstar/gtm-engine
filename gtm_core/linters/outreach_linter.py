#!/usr/bin/env python3
"""The outreach copy gate's command line. Implementation: ``gtm_core/linters/outreach/``.

uv run python gtm_core/linters/outreach_linter.py pack   <pack.md> [...]
uv run python gtm_core/linters/outreach_linter.py render <spec.md> --csv <rows.csv> [...]
uv run python gtm_core/linters/outreach_linter.py --list-rules   # every id it can raise
uv run python gtm_core/linters/outreach_linter.py --selftest     # both positive controls
"""

from __future__ import annotations

import sys
from pathlib import Path

# The repo root, so `gtm_core` resolves when this file is run as a script from any cwd.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from gtm_core.linters.outreach.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
