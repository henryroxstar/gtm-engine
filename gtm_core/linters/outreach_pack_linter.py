"""Deprecated alias. The implementation moved into ``outreach/`` on 2026-09-24 (then at
``tests/linter/outreach/``; relocated to ``gtm_core/linters/outreach/`` 2026-11-22, PI-R4.2).

Kept as the fork control in ``tests/linter/test_outreach_linter.py`` (the package's aliasing
deliberately does not reach a module beside the package). Delete this file and
``merge_render_linter.py`` when nothing imports them any more.
"""

from gtm_core.linters import outreach as _pkg

globals().update({_k: _v for _k, _v in vars(_pkg).items() if not _k.startswith("__")})
