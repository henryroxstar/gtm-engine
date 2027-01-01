"""Entrypoint for ``python -m gtm_core.account_integrity`` — parity with the pre-split module."""

from __future__ import annotations

import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
