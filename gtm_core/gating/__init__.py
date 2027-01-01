"""``gtm_core/gating.toml`` resolver — commercial (min_entitlement) and distribution
(oss public/private) policy.

Two axes live here, deliberately separate from ``capability_tier`` (technical — what a
skill needs to run, declared on the skill's own manifest and never duplicated here):

  commercial_floor(skill)   — the minimum Entitlement a workspace needs to reach a skill.
  oss_visibility(skill)     — whether the skill's implementation ships in the public
                               gtm-engine carve ("public") or is stubbed ("private").
  resolve_graph_entitlement — the same commercial question for a whole pack graph: the
                               max floor of its nodes, raised (never lowered) by a
                               matching [graphs.*] override.

``gtm_core/gating.toml`` is the single source of truth for both axes — changing what is
paid, or what ships publicly, is a one-file edit there, not a code change here. It is a
separate file from the skill manifest because the two axes cross: a skill can be
technically PRODUCTION and commercially free (``airq-scan``), and a graph can be priced
above every one of its own nodes' individual floors (the marketing pack).

Stdlib-only (mirrors gtm_core.packs.loader's ``tomllib`` choice — no new dependency).


PRD-101 PI-R4.1 Batch 6.10a: the pre-split ``gating.py`` monolith became this
package; every name it exposed is re-exported here, so ``from gtm_core.gating import X``
and ``gtm_core.gating.<name>`` attribute access are unchanged.
"""

from __future__ import annotations

import fnmatch as fnmatch
import re as re
import shutil as shutil
import tomllib as tomllib
from dataclasses import dataclass as dataclass
from pathlib import Path as Path

from ..capabilities import Entitlement as Entitlement
from ..capabilities import entitlement_rank as entitlement_rank
from ..skills import codegen as codegen
from ..skills.base import GTMSkill as GTMSkill
from ..skills.registry import all_skills as all_skills
from ..tiers import Tier as Tier
from .cli import main as main
from .entitlement import _skills_by_name as _skills_by_name
from .entitlement import commercial_floor as commercial_floor
from .entitlement import entitled_skills as entitled_skills
from .entitlement import oss_visibility as oss_visibility
from .entitlement import stub_list as stub_list
from .entitlement import tier_floor as tier_floor
from .graphs import _graph_refs_for_skill as _graph_refs_for_skill
from .graphs import _match_graph_override as _match_graph_override
from .graphs import derive_graph_floor as derive_graph_floor
from .graphs import resolve_graph_entitlement as resolve_graph_entitlement
from .graphs import stale_stub_bearing_declarations as stale_stub_bearing_declarations
from .graphs import stub_bearing_graphs as stub_bearing_graphs
from .graphs import undeclared_stub_bearing_graphs as undeclared_stub_bearing_graphs
from .leaks import _MIN_LEAK_LINE_LEN as _MIN_LEAK_LINE_LEN
from .leaks import _collect_lines as _collect_lines
from .leaks import _content_files as _content_files
from .leaks import find_leaked_content as find_leaked_content
from .policy import _KNOWN_CARVE_KEYS as _KNOWN_CARVE_KEYS
from .policy import _KNOWN_GRAPH_OVERRIDE_KEYS as _KNOWN_GRAPH_OVERRIDE_KEYS
from .policy import _KNOWN_SKILL_OVERRIDE_KEYS as _KNOWN_SKILL_OVERRIDE_KEYS
from .policy import _POLICY_PATH as _POLICY_PATH
from .policy import _TIER_DEFAULT_KEY as _TIER_DEFAULT_KEY
from .policy import _VALID_ENTITLEMENTS as _VALID_ENTITLEMENTS
from .policy import _VALID_OSS as _VALID_OSS
from .policy import _VALID_TIER_KEYS as _VALID_TIER_KEYS
from .policy import GatingPolicy as GatingPolicy
from .policy import GatingPolicyError as GatingPolicyError
from .policy import _policy as _policy
from .policy import _policy_cache as _policy_cache
from .policy import _validate_carve_section as _validate_carve_section
from .policy import _validate_entitlement as _validate_entitlement
from .policy import load_policy as load_policy
from .policy import reset_policy_cache as reset_policy_cache
from .public_policy import render_public_policy as render_public_policy
from .public_policy import write_public_policy as write_public_policy
from .stubs import _DOC_REF as _DOC_REF
from .stubs import _INTERFACE_HEADING_RE as _INTERFACE_HEADING_RE
from .stubs import _NEXT_HEADING_RE as _NEXT_HEADING_RE
from .stubs import _public_doc_refs as _public_doc_refs
from .stubs import extract_interface_contract as extract_interface_contract
from .stubs import render_stub_body as render_stub_body
from .stubs import strip_interface_contract as strip_interface_contract
from .stubs import stub_carve as stub_carve
