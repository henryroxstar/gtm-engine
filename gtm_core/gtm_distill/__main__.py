"""Entrypoint for ``python -m gtm_core.gtm_distill`` — parity with the pre-split module."""

from __future__ import annotations

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
