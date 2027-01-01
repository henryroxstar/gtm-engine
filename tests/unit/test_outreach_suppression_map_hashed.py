"""The outreach log's suppression map shows an erased person as suppressed (D8 review, finding 4).

``gtm_core.outreach_model.SuppressionMap`` reads every ledger row itself (so a bookkeeping row cannot
shadow an opt-out); an erased person's kept row holds only keyed digests, so the map must ask the gate
reader for those, or the page would show the person as contactable.
"""

from __future__ import annotations

from gtm_core import keyed_hash
from gtm_core.outreach_model import SuppressionMap
from gtm_core.suppression import ERASED_REASON, Suppression, erased_row

EMAIL = "dana.renner@forgeworks.example"


def test_the_map_matches_an_erased_persons_kept_row(monkeypatch, tmp_path):
    monkeypatch.setenv(keyed_hash.MASTER_ENV, "k" * 48)
    kept = erased_row(
        EMAIL, "Dana Renner", "forgeworks.example", scope=keyed_hash.SINGLE_TENANT_SCOPE, date="d"
    )
    other = Suppression(email="sam.renner@halyards.example", reason="contacted-no-reply")
    supp = SuppressionMap([other, kept], content_root=tmp_path / "content")
    assert supp.verdict(EMAIL.upper()) == (True, ERASED_REASON)
    assert supp.verdict("robin@halyards.example") == (False, "")
