"""Entrypoint for ``python -m gtm_core.cells`` — parity with the pre-split module."""

from __future__ import annotations

import sys

from .cli import _cli

if __name__ == "__main__":  # pragma: no cover
    # argparse derives prog from argv[0]; the pre-split -m run saw cells.py there,
    # so keep the usage line byte-identical after the package split.
    sys.argv[0] = "cells.py"
    raise SystemExit(_cli())
