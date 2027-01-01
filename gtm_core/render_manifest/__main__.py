"""Entrypoint for ``python -m gtm_core.render_manifest`` — parity with the pre-split module."""

from __future__ import annotations

from .cli import main

# PI-R4.1 Batch 6.10a: the pre-split module bound validate_draft_pool in a bottom-of-file
# import (above this block — a 2026-09-08 fix for an inert CLI gate). After the split the
# write/load submodules import it at their top, so main() always sees it bound; the barrel
# still re-exports it. render_manifest_pool imports ManifestError lazily inside its function,
# so these top-level imports create no cycle in either import order.
if __name__ == "__main__":
    raise SystemExit(main())
