"""The outreach copy gate: one rule engine, one ``RULES_VERSION``, one command line.

Merged 2026-09-24 from ``outreach_pack_linter.py`` (2865 lines) and ``merge_render_linter.py``
(2253). They were already one engine wearing two CLIs — merge_render imported ``lint_email``,
``lint_hedge_stem`` and ``lint_thread_repetition`` from the pack linter and called
``gtm_core.merge_hygiene.check_row`` itself — so "which linter owns this rule" had no answer a
reader could derive, and the two ``RULES_VERSION`` constants disagreed by fifteen days.

Relocated 2026-11-22 (PI-R4.2) from ``tests/linter/outreach/`` to ``gtm_core/linters/outreach/``:
this is production code — it gates every outbound email before staging and ``gtm_core`` imports
the seat resolver and the spec parser from here rather than keeping a second copy. Its tests
stayed beside the denylist under ``tests/linter/``. Entry: ``../outreach_linter.py``.

Layering, lowest first — a module may import only from the ones above it: ``model`` (types,
version, rule inventory), ``text`` (tokenisers + word tables), ``roles`` (the ONE seat
resolver), ``parse`` (parsers, ``{{Tag}}`` renderer, loaders), ``rules_copy`` (one email),
``rules_batch`` (more than one email + the pack entry points), ``rules_render`` (a template
AND a row), ``rules_derivation`` (the spec against the fact registry — the only module that
imports ``gtm_core.messaging``), ``driver`` (``lint_merge_render`` + reports), ``cli``
(argparse + selftests).
"""

from __future__ import annotations

import sys
from pathlib import Path

# ``gtm_core`` has to be importable when the process started inside the package's own directory
# (the CLI script's prologue). Same walk-up the merged files carried, now written once.
_REPO_ROOT = str(Path(__file__).resolve().parents[3])
if _REPO_ROOT not in sys.path:  # pragma: no cover - import plumbing
    sys.path.insert(0, _REPO_ROOT)

# The canonical spelling is ``gtm_core.linters.outreach``; bare ``outreach`` still resolves for
# a process that puts ``gtm_core/linters`` on the path (the CLI shim). Without aliasing, the two
# spellings would build two module objects — two ``RULES_VERSION``s, two ``_SEAT_RULES``, two
# vocabulary caches — and a run's result would depend on import ORDER. Aliasing makes the second
# import return the first object, so the fork is unrepresentable rather than merely discouraged;
# `_ALIASES` is the pair, stated once, that the contract test reads instead of retyping them.
_ALIASES = ("outreach", "gtm_core.linters.outreach")
for _alias in _ALIASES:  # pragma: no cover - import plumbing
    sys.modules.setdefault(_alias, sys.modules[__name__])

from . import (  # noqa: E402
    cli,
    driver,
    model,
    parse,
    roles,
    rules_batch,
    rules_copy,
    rules_derivation,
    rules_render,
    text,
)

# The submodules need the same aliasing, one level down, and it has to happen AFTER the
# `from . import` above: consumers spell them `from outreach.rules_derivation import ...`, and
# a dotted name absent from `sys.modules` is imported through the parent's `__path__` — which
# resolves, to a SECOND copy of the submodule. Aliasing the package alone would move the fork
# rather than close it.
for _alias in _ALIASES:  # pragma: no cover - import plumbing
    for _sub, _obj in list(sys.modules.items()):
        if _sub.startswith(f"{__name__}."):
            sys.modules.setdefault(f"{_alias}.{_sub.rpartition('.')[2]}", _obj)

# Flatten the submodules into the package namespace, so a consumer sees the one flat surface
# the two merged modules exposed — underscore helpers included, since `hook_coverage.config`
# and the suites import `_norm_tokens`, `_anchors` and friends by name. Explicit re-exports
# (PI-R4.2): the old programmatic `globals().update` hid every name from the type checker;
# each name below is bound to the SAME object the flattening bound (last module in the
# layering order wins, exactly as the loop did).
from .cli import (  # noqa: E402
    _BAD,
    _GOOD,
    _GOOD_SPEC,
    _RETIRED_FLAGS,
    _SELFTEST_CASE_STUDIES,
    _SELFTEST_STEMS,
    ALL_RULE_IDS,
    DEFAULT_FIELD_LABELS,
    RULES_VERSION,
    WARN_BUDGET,
    Path,
    Touch,
    Violation,
    _add_ban_flags,
    _craft_report,
    _load_bans,
    _load_domain_aliases,
    _load_premise_vocab,
    _load_registry,
    _notice_retired_flags,
    _report,
    _run_pack,
    _run_render,
    _scoped,
    _selftest_pack,
    _selftest_render,
    _source_ctx,
    _tenant_ban_phrases,
    _write_qa_record,
    annotations,
    argparse,
    budget_verdict,
    build_parser,
    csv,
    lint_body_homogeneity,
    lint_formatted_pack,
    lint_merge_render,
    lint_merge_tags,
    lint_pack,
    lint_subject_homogeneity,
    lint_tracker_csv,
    main,
    parse_followup,
    parse_spec,
    re,
    render_budget,
    selftest,
    sys,
)
from .driver import (  # noqa: E402
    _CLAIM_HEDGE_RE,
    _DATA_BORNE_ELIGIBLE,
    _DATED_RE,
    _MERGE_TAG_RE,
    _SECOND_PERSON_CLAIM_RE,
    _VOWEL_RUN_RE,
    RULE_CATALOGUE,
    TAG_TO_COLUMN,
    TYPE_CHECKING,
    UTC,
    EmailBlock,
    _collapse_template_wide,
    _domains_aliased,
    _is_data_borne,
    _syllables,
    capacity_note,
    check_row,
    datetime,
    hashlib,
    json,
    lint_archetype,
    lint_article_collision,
    lint_derivation,
    lint_email,
    lint_empty_merge_tags,
    lint_opener_dated,
    lint_possessive,
    lint_premise,
    lint_same_company_divergence,
    lint_segment_register,
    lint_signal_agent_homonym,
    lint_signal_contradiction,
    lint_signal_relevance,
    lint_thread_repetition,
    lint_touch_personalisation,
    lint_unused_signal_columns,
    read_signature_source,
    render,
)
from .model import (  # noqa: E402
    UNCATALOGUED_RULES,
    dataclass,
)
from .parse import (  # noqa: E402
    _BLOCK_RE,
    _HONORIFICS,
    _PACK_HEADING_RE,
    _SEQ_HEADER_RE,
    _STATED_WORDS_RES,
    _STEP_RE,
    _SUBJECT_RE,
    _TOUCH_RE,
    _first_name,
    _parse_sequence,
    _quoted_body,
    _stated_words,
    _strip_meta_lines,
    _strip_quote,
    parse_ladder,
)
from .roles import (  # noqa: E402
    _ANTI_CUES,
    _CEO_TITLE_CUES,
    _DEFAULT_VOCABULARY,
    _NON_BUYER_CUES,
    _PERSONA_RULES,
    _PERSONA_TO_SEAT,
    _SEAT_RULES,
    _SECURITY_ONLY,
    _VP_JOIN_RE,
    _VP_RANK_RE,
    SEGMENT_DEFAULT_PERSONA,
    RoleVocabulary,
    _canon,
    _canon_cues,
    _cue_re,
    _matches,
    cache,
    non_buyer_of,
    persona_of,
)
from .rules_batch import (  # noqa: E402
    _ATTACH_IN_BODY_RE,
    _ATTACH_NONE_RE,
    _EMAIL_HEADING_RE,
    _PARSERS,
    DEFAULT_BANNED_STEMS,
    DEFAULT_CASE_STUDY_NAMES,
    MAX_NGRAM_EMAILS,
    MAX_TOUCHES,
    MIN_REPEAT_TOKENS,
    NGRAM_N,
    ROLE_INBOX_SENTINEL,
    WORD_COUNT_TOLERANCE,
    PackMeta,
    _csv,
    _derivation_on_a_pack,
    _ngrams,
    _norm_tokens,
    _subject_shape,
    _threads,
    detect_format,
    lint_meta,
    parse_draft_outreach_pack,
    parse_pack,
    parse_prospect_pack,
)
from .rules_copy import (  # noqa: E402
    _NAME_RE,
    _TIME_ASK_RE,
    BANNED_WORDS,
    EM_DASH,
    JARGON_TERMS,
    LEVERAGE_RE,
    MERGE_TAG_RE,
    PLACEHOLDER_RE,
    QUESTIONS_MAX,
    ROLE_INBOX_GREETING,
    SENTENCE_HARD_MAX,
    SENTENCE_SOFT_MEAN,
    SPINTAX_RE,
    SUBJECT_MAX_WORDS,
    TIME_ASK_TOKENS,
    UNRESOLVED_SENTINEL,
    URL_RE,
    VALEDICTIONS,
    WORDS_HARD_MAX,
    WORDS_HARD_MIN,
    WORDS_SOFT_MAX,
    WORDS_SOFT_MIN,
    SignatureSourceError,
    _load_vocabulary,
    is_standalone_hedge,
    lint_persona_lead,
    seat_of,
)
from .rules_derivation import (  # noqa: E402
    _FIGURE_RE,
    _NUM,
    _PERCENT_UNITS,
    _POINT_UNITS,
    _PROOF_TOKEN_RE,
    _SCALE_ABBREV,
    _SLOT_RE,
    _TIME_ABBREV,
    _UNIT_ALT,
    SLOT_IDS,
    Copy,
    _copy_under_test,
    _figures,
    _magnitude,
    _phrase_re,
    lint_angle,
    lint_claim_status,
    lint_proof_spent,
    lint_proof_status,
    lint_slot_attribution,
)
from .rules_render import (  # noqa: E402
    _AGENT_HOMONYM_RE,
    _AI_MARKER_RE,
    _ARCHETYPE_RE,
    _ARTICLE_BEFORE_TAG_RE,
    _GREETING_RE,
    _POSSESSIVE_RE,
    _SIGNAL_CONTRADICTION_RE,
    ARCHETYPES,
    ENTERPRISE_NEVER_RE,
    MIN_UNIQUE_SHARE,
    PREMISE_SATURATION,
    STARTUP_MAX_WORDS,
    _sentences,
    _unique_share,
    ends_in_sibilant,
    signal_clause,
    signal_is_event,
    signal_on_topic,
    signal_stray_digits,
    starts_with_article,
)
from .text import (  # noqa: E402
    _NAME_TOKEN_RE,
    _NON_NAMES,
    _SHRUG_RE,
    HEDGE_CUES,
    HEDGE_CUES_HOMOGENEITY,
    JACCARD_MAX,
    STANDALONE_HEDGE_MAX_WORDS,
    STOPWORDS,
    _content_words,
    _hedge_ngram_whitelist,
    _is_person_name,
    _NameRe,
)
