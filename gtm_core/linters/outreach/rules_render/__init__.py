"""Rules that need a TEMPLATE and a ROW: merge tags, signal evidence, premise — each reads a
``{{Tag}}`` template against a prospect row. Row-data hygiene itself stays in
``gtm_core.merge_hygiene`` and is called from ``driver``.

**What left on 2026-09-24 (outbound fact registry, FR3).** The four DECLARATION rules —
``lint_hook_cell``, ``lint_signal_cell``, ``lint_signal_column`` and ``lint_stakes`` — are
gone. Each checked that a spec's hand-written front-block field was internally consistent with
something else hand-written; the registry makes all four of those fields *derivations* of one
declared ``angle:`` (`gtm_core.hook_coverage.declared.derived_fields`), so the consistency
question is answered by the loader instead of by a rule. ``lint_premise`` stays: it is the one
rule here that judges the ROW's own untrusted evidence rather than a declaration.

PRD-101 PI-R4.1 Batch 6.10a: the pre-split ``rules_render.py`` monolith became this
package; every name it exposed is re-exported here, so ``from gtm_core.linters.outreach.rules_render import X``
and ``gtm_core.linters.outreach.rules_render.<name>`` attribute access are unchanged.
"""

from __future__ import annotations

import re as re

from gtm_core.merge_hygiene import ends_in_sibilant as ends_in_sibilant
from gtm_core.merge_hygiene import signal_clause as signal_clause
from gtm_core.merge_hygiene import signal_is_event as signal_is_event
from gtm_core.merge_hygiene import signal_on_topic as signal_on_topic
from gtm_core.merge_hygiene import signal_stray_digits as signal_stray_digits
from gtm_core.merge_hygiene import starts_with_article as starts_with_article

from ..model import EmailBlock as EmailBlock
from ..model import Touch as Touch
from ..model import Violation as Violation
from ..parse import _MERGE_TAG_RE as _MERGE_TAG_RE
from ..parse import TAG_TO_COLUMN as TAG_TO_COLUMN
from ..parse import render as render
from ..text import ARCHETYPES as ARCHETYPES
from ..text import ENTERPRISE_NEVER_RE as ENTERPRISE_NEVER_RE
from ..text import STARTUP_MAX_WORDS as STARTUP_MAX_WORDS
from ..text import _sentences as _sentences
from .merge_tags import _ARTICLE_BEFORE_TAG_RE as _ARTICLE_BEFORE_TAG_RE
from .merge_tags import _POSSESSIVE_RE as _POSSESSIVE_RE
from .merge_tags import lint_article_collision as lint_article_collision
from .merge_tags import lint_empty_merge_tags as lint_empty_merge_tags
from .merge_tags import lint_merge_tags as lint_merge_tags
from .merge_tags import lint_possessive as lint_possessive
from .merge_tags import lint_unused_signal_columns as lint_unused_signal_columns
from .premise import _GREETING_RE as _GREETING_RE
from .premise import PREMISE_SATURATION as PREMISE_SATURATION
from .premise import _domains_aliased as _domains_aliased
from .premise import lint_opener_dated as lint_opener_dated
from .premise import lint_premise as lint_premise
from .register import _ARCHETYPE_RE as _ARCHETYPE_RE
from .register import _DATED_RE as _DATED_RE
from .register import lint_archetype as lint_archetype
from .register import lint_segment_register as lint_segment_register
from .signal_rules import _AGENT_HOMONYM_RE as _AGENT_HOMONYM_RE
from .signal_rules import _AI_MARKER_RE as _AI_MARKER_RE
from .signal_rules import _SIGNAL_CONTRADICTION_RE as _SIGNAL_CONTRADICTION_RE
from .signal_rules import MIN_UNIQUE_SHARE as MIN_UNIQUE_SHARE
from .signal_rules import _unique_share as _unique_share
from .signal_rules import lint_same_company_divergence as lint_same_company_divergence
from .signal_rules import lint_signal_agent_homonym as lint_signal_agent_homonym
from .signal_rules import lint_signal_contradiction as lint_signal_contradiction
from .signal_rules import lint_signal_relevance as lint_signal_relevance
from .signal_rules import lint_touch_personalisation as lint_touch_personalisation
