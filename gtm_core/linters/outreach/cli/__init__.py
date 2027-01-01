"""The one command line: ``outreach_linter.py pack|render``, ``--selftest``, ``--list-rules``.

Two subcommands, not one flat parser: the merged CLIs shared ``--csv`` and ``--signoff`` with
DIFFERENT meanings (a tracker CSV to staleness-check vs the prospect CSV to render against;
a placeholder default vs the spec header's own ``Sign-off:``). A flat union would have had to
pick one meaning per flag — a behaviour change dressed as a refactor. Each mode keeps its
flags exactly as they were; the caller adds one word.


PRD-101 PI-R4.1 Batch 6.10a: the pre-split ``cli.py`` monolith became this
package; every name it exposed is re-exported here, so ``from gtm_core.linters.outreach.cli import X``
and ``gtm_core.linters.outreach.cli.<name>`` attribute access are unchanged.
"""

from __future__ import annotations

import argparse as argparse
import csv as csv
import re as re
import sys as sys
from pathlib import Path as Path

from gtm_core.finding_budget import WARN_BUDGET as WARN_BUDGET
from gtm_core.finding_budget import budget_verdict as budget_verdict
from gtm_core.finding_budget import render_budget as render_budget

from ..driver import _craft_report as _craft_report
from ..driver import _report as _report
from ..driver import _write_qa_record as _write_qa_record
from ..driver import lint_merge_render as lint_merge_render
from ..model import ALL_RULE_IDS as ALL_RULE_IDS
from ..model import RULES_VERSION as RULES_VERSION
from ..model import Touch as Touch
from ..model import Violation as Violation
from ..parse import DEFAULT_FIELD_LABELS as DEFAULT_FIELD_LABELS
from ..parse import _load_bans as _load_bans
from ..parse import _load_domain_aliases as _load_domain_aliases
from ..parse import _load_premise_vocab as _load_premise_vocab
from ..parse import parse_followup as parse_followup
from ..parse import parse_spec as parse_spec
from ..rules_batch import lint_body_homogeneity as lint_body_homogeneity
from ..rules_batch import lint_formatted_pack as lint_formatted_pack
from ..rules_batch import lint_pack as lint_pack
from ..rules_batch import lint_subject_homogeneity as lint_subject_homogeneity
from ..rules_batch import lint_tracker_csv as lint_tracker_csv
from ..rules_render import lint_merge_tags as lint_merge_tags
from .parser import _RETIRED_FLAGS as _RETIRED_FLAGS
from .parser import _add_ban_flags as _add_ban_flags
from .parser import _load_registry as _load_registry
from .parser import _notice_retired_flags as _notice_retired_flags
from .parser import _scoped as _scoped
from .parser import _source_ctx as _source_ctx
from .parser import build_parser as build_parser
from .run import _run_pack as _run_pack
from .run import _run_render as _run_render
from .run import main as main
from .selftests import _BAD as _BAD
from .selftests import _GOOD as _GOOD
from .selftests import _GOOD_SPEC as _GOOD_SPEC
from .selftests import _SELFTEST_CASE_STUDIES as _SELFTEST_CASE_STUDIES
from .selftests import _SELFTEST_STEMS as _SELFTEST_STEMS
from .selftests import _selftest_pack as _selftest_pack
from .selftests import _selftest_render as _selftest_render
from .selftests import _tenant_ban_phrases as _tenant_ban_phrases
from .selftests import selftest as selftest
