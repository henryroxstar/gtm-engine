"""Entrypoint for ``python -m gtm_core.prospects_state`` — parity with the pre-split module."""

from __future__ import annotations

from .cli import _cli

if __name__ == "__main__":
    raise SystemExit(_cli())
