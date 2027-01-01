"""Production copy linters (PI-R4.2, 2026-11-22) — relocated from ``tests/linter/``.

These gates decide whether outbound copy ships; they are production code, not tests. Their
test suites and the tenant denylist (``safe_share_denylist.txt``, read by ``tests/lint/
type_gate.py`` and ``scripts/oss-export.sh`` at that path) stayed under ``tests/linter/``.

* ``content_linter`` — platform playbooks + prose quality + safe-to-share (package).
* ``outreach`` — the merged email copy gate (pack + merge-render), one ``RULES_VERSION``.
* ``partnership_brief_linter`` — the partner-facing brief gate.
* ``outreach_linter`` / ``outreach_pack_linter`` / ``merge_render_linter`` — the pre-merge
  entry/alias spellings, kept as thin shims over ``outreach``.
"""
