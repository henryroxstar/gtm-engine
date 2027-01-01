"""PRD-075 A1 re-audit, items 5/6: natural opt-out wording goes workspace-wide.

Owner rule (CLAUDE.md, PRD 12.D): free text goes workspace-wide only when it names an opt-out as a
whole word or phrase, never a bare prefix, and the system errs toward not contacting.
"""

from __future__ import annotations

import pytest

from gtm_core import suppression


@pytest.mark.parametrize(
    "reason",
    [
        "opting out",
        "I am opting out",
        "don't email me",
        "dont email me",
        "don’t email me",  # curly apostrophe
        "DON’T EMAIL ME",
        "don't contact me",
        "never contact me again",
        "stop sending me",
        "removal request",
        "please delete my data",
        "right to be forgotten",
        "leave me alone",
        "no longer wish to receive",
        "do not solicit",
        "spam complaint",
    ],
)
def test_natural_opt_out_wording_goes_workspace_wide(reason):
    assert suppression.is_workspace_wide(reason)


@pytest.mark.parametrize(
    "reason",
    [
        "not an optimal fit",
        "option b preferred",
        "removed: wrong vertical",
        "stopped responding",
        "eval disqualified by founder",
        "competitor of ours",
        "wrong vertical",
        "don't know the buyer yet",  # apostrophe folding must not make every "don't" an opt-out
        "o'brien team is too small",
    ],
)
def test_company_judgments_still_stay_with_their_company(reason):
    assert not suppression.is_workspace_wide(reason)


@pytest.mark.parametrize(
    "reason",
    [
        "checked dnc: clear",
        "unsubscribe link missing in template",
        "policy: do not contact competitors",
    ],
)
def test_known_and_accepted_false_positives_go_workspace_wide(reason):
    """OWNER-ACCEPTED TRADE, do not "fix" this silently.

    These three lines are not opt-outs; they merely contain an opt-out word as a whole word. The
    matcher is a whole-word list, not a classifier, and every error it can make here is in the safe
    direction: it suppresses a company's rows across the workspace, it never lets a contact through.
    The owner's rule is to err toward not contacting. Narrowing the list to avoid these would reopen
    the opposite error (a person who asked to stop gets mailed by another company), so a change here
    needs the owner's decision, not a test edit.
    """
    assert suppression.is_workspace_wide(reason)
