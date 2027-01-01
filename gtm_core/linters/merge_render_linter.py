"""Deprecated alias. The implementation moved into ``outreach/`` on 2026-09-24 (then at
``tests/linter/outreach/``; relocated to ``gtm_core/linters/outreach/`` 2026-11-22, PI-R4.2).

See ``outreach_pack_linter.py`` beside this file for why the two aliases still exist and when
they go. ``RULES_VERSION`` here is now the single merged value, not this module's old one.
"""

from gtm_core.linters import outreach as _pkg

globals().update({_k: _v for _k, _v in vars(_pkg).items() if not _k.startswith("__")})
