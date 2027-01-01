"""Entrypoint for ``python -m gtm_core.product_declare`` — parity with the pre-split module."""

from __future__ import annotations

import sys

from .cli import _cli

if __name__ == "__main__":
    sys.exit(_cli())
