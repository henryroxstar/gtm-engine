"""``python -m gtm_core.linters.content_linter`` — CLI parity with the old script invocation."""

import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
