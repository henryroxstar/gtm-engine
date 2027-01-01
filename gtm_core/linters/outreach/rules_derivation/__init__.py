"""The derivation rules: the three that read the registry, and the three that read the
declaration those three rest on — ``angle-missing``, ``angle-unknown``, ``angle-conflict``.

The only module of this package that imports :mod:`gtm_core.messaging`. It asks a different
question from every other rule here. The rest of the gate asks *is this sentence well-formed*;
these ask *is this sentence derivable from a fact the tenant has statused*. That is the whole
point of the 2026-09-24 retirement: twenty-five regexes that guessed at persuasiveness are
replaced by three that read the registry the drafting skill was handed.

**Two levers, one source.** ``gtm_core.messaging.resolve.angle_for`` picks what a body MAY say;
these rules check what it DID say. Both call ``registry.load`` — the same loader, the same
closed sets, the same fail-closed parse — so a drafting step and its gate cannot disagree about
what ``verified`` means. A second reader of ``claims.toml`` living here would be the drift the
registry exists to remove.

**§R5, and the two paths differ — read this before adding a rule here.** Everything that
SELECTS is read from the declaration surface (:func:`gtm_core.hook_coverage.declared.
declaration_surface`): which angle, and therefore which claim, proof and seat, plus the five
``slot_<id>:`` lines. That surface is a fenced ``Key: value`` front block wherever it sits, plus
bolded ``**Field:** value`` lines in the document's HEADER — above the first email section. A
rendered email body is on neither, so the copy under test reaches nothing the gate selects on,
on either path — the spec-side form of the property ``agent/publish.py`` holds by reading every
field outside the ``⟦POST⟧`` span. ``tests/injection/`` holds the standing proof.

**The residual is stated here exactly as ``declared.py`` states it, and never more strongly.**
A bolded field line forged into the HEADER block itself would still be read; the header is
author-written front matter, but one of its fields (``**Why-now:**`` in the Tier-A pack
template) carries the row's researched clause, so a multi-line paste there is the one remaining
way row text reaches this surface. Until the 2026-09-24 invariant review this paragraph instead
claimed a row "cannot reach any of it, on either path", while ``declared.py`` recorded a much
wider residual — two modules, two answers for one property, and the stronger claim sat in the
module that had just wired the pack path. It was not academic there: on that path ``spec_text``
is the whole document *including the rendered bodies*, so a pasted clause whose line read
``**slot_proof:** none`` SUPPRESSED the ``slot-attribution`` ERROR that names the missing slot,
and a ``**Angle:**`` in a body outranked a declaration written lower down. Narrowing the
unfenced rung to the header closed both; do not re-widen one module's claim without the other.

What differs is the COPY UNDER TEST. On the render path it is the touch TEMPLATES, so it is
the author's words and nothing else. On the pack path a 1:1 body is already *rendered*: the
drafter pasted the row's researched clause into the prose, and there is no template to fall
back to. So on that path the copy is a mix of author text and row-derived text, and the
guarantee is weaker and different — it is **one-directional**:

    row-derived text may only ADD a refusal here, never suppress one.

That holds by construction rather than by filtering, and every rule below is written to keep
it: ``claim-status`` iterates the registry's ``do_not_say`` phrases and appends a hit;
``proof-status`` iterates the figures found and appends when no ``measured`` proof carries one.
Neither has a branch where more text produces fewer findings. It is the same asymmetry
``declared._conflicts`` already records for the legacy fields, and it is what makes an
injection cost a loud error rather than a quiet pass. **A future rule that CLEARS a finding on
evidence found in the copy would break it, and must read the template only.**

The direction is not merely tolerable on the pack path, it is right: a 1:1 body is what
actually ships, so a scraped sentence quoting a figure the tenant cannot stand behind is the
overclaim this registry exists to stop, whoever typed it.

**Off unless a registry is passed.** Same opt-in shape as ``premise_vocab`` and
``domain_aliases`` — and the same hazard, which is how ``cta-unstaged-artifact`` sat inert for
months. Both CLIs therefore load the registry whenever ``--profile`` is given, rather than
behind a flag of their own.


PRD-101 PI-R4.1 Batch 6.10a: the pre-split ``rules_derivation.py`` monolith became this
package; every name it exposed is re-exported here, so ``from gtm_core.linters.outreach.rules_derivation import X``
and ``gtm_core.linters.outreach.rules_derivation.<name>`` attribute access are unchanged.
"""

from __future__ import annotations

import re as re
from typing import TYPE_CHECKING as TYPE_CHECKING

from ..model import Violation as Violation
from .angles import _FIGURE_RE as _FIGURE_RE
from .angles import _MERGE_TAG_RE as _MERGE_TAG_RE
from .angles import _NUM as _NUM
from .angles import _PERCENT_UNITS as _PERCENT_UNITS
from .angles import _POINT_UNITS as _POINT_UNITS
from .angles import _SCALE_ABBREV as _SCALE_ABBREV
from .angles import _SLOT_RE as _SLOT_RE
from .angles import _TIME_ABBREV as _TIME_ABBREV
from .angles import _UNIT_ALT as _UNIT_ALT
from .angles import SLOT_IDS as SLOT_IDS
from .angles import Copy as Copy
from .angles import _copy_under_test as _copy_under_test
from .angles import _phrase_re as _phrase_re
from .angles import lint_angle as lint_angle
from .claims import _figures as _figures
from .claims import _magnitude as _magnitude
from .claims import lint_claim_status as lint_claim_status
from .claims import lint_proof_status as lint_proof_status
from .slots import _PROOF_TOKEN_RE as _PROOF_TOKEN_RE
from .slots import lint_derivation as lint_derivation
from .slots import lint_proof_spent as lint_proof_spent
from .slots import lint_slot_attribution as lint_slot_attribution

if TYPE_CHECKING:  # pragma: no cover - typing only (as in the pre-split module)
    from .angles import Angle as Angle
    from .angles import Registry as Registry
