"""Entrypoint for ``python -m gtm_core.diagrams.mermaid_extract`` — parity with the pre-split module."""

from __future__ import annotations

from .cli import _configure_stdout_utf8, main

if __name__ == "__main__":
    _configure_stdout_utf8()
    raise SystemExit(main())
