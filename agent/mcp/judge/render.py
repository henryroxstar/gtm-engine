"""The one place the judge reaches the linter's template renderer.

Isolated in its own module so :mod:`agent.mcp.judge.scoring` stays importable without the
linter import, and so there is exactly one copy of it rather than one per caller.

Imported the same documented way :mod:`gtm_core.cells` imports ``seat_of`` and
:mod:`gtm_core.build_eval_sheet` imports ``render``/``parse_spec``: from
:mod:`gtm_core.linters.outreach` (relocated from ``tests/linter/`` 2026-11-22, PI-R4.2).
Two implementations of "what does this row actually receive" would drift, and the drift
would be invisible: the judge would score copy nobody sends.

Since 2026-09-04 it also re-exports the 1:1 **pack** parsers, for the same reason and under
the same rule: a pack is a rendered email for one named person, and there must be exactly one
definition of what a pack says. They come through here rather than through a second import
of their own.
"""

from __future__ import annotations

from gtm_core.linters.outreach import (
    Touch,
    detect_format,
    parse_draft_outreach_pack,
    parse_prospect_pack,
    parse_spec,
    render,
)

__all__ = [
    "Touch",
    "detect_format",
    "parse_draft_outreach_pack",
    "parse_prospect_pack",
    "parse_spec",
    "render",
]
