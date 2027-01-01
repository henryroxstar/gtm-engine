"""Entrypoint for ``python -m gtm_core.diagrams.drawio_extract`` — parity with the pre-split module."""

from __future__ import annotations

import sys

from .cli import main
from .decode import _configure_stdout_utf8

if __name__ == "__main__":
    # argparse derives prog from argv[0]; the pre-split -m run saw drawio_extract.py
    # there, so keep the usage line byte-identical after the package split.
    sys.argv[0] = "drawio_extract.py"
    _configure_stdout_utf8()
    raise SystemExit(main())
