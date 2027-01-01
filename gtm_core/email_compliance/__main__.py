"""Entrypoint for ``python -m gtm_core.email_compliance`` — parity with the pre-split module."""

from __future__ import annotations

from .cli import main

if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
