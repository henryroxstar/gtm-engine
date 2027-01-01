"""The second-product write guard shared by every ledger writer.

Split from prospects_state.py (PRD-101 PI-R4.1 Batch 6.9); code moved verbatim.
"""

from __future__ import annotations

__all__ = ["LedgerFitRefused", "_is_second_product"]


class LedgerFitRefused(ValueError):
    """A second product tried to write fit fields to the shared ledger before it holds them."""


def _is_second_product(profile: str, product: str | None) -> bool:
    """True when ``product`` names a second product of ``profile``.

    Goes through ``run_scope.require`` even for ``None``: on a company with a selectable second
    product a writer called with no product refuses (``ProductRequired``) instead of writing as if
    it were the default product. On a single-product company ``None`` is the default product and
    every write is exactly what it always was.
    """
    from gtm_core import run_scope  # lazy: run_scope pulls in the profile parser

    return run_scope.require(profile, product).writes_as_second
