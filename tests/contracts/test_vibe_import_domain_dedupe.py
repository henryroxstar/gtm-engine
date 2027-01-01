"""Contract test for domain-first Vibe prospect deduplication (#484)."""

from gtm_core.prospects_import import dedupe_against_exclude


def test_vibe_import_dedupe_domain_first():
    """Verify dedupe_against_exclude prioritizes domain matching over name matching."""
    # Exclude set containing both domain and company entries
    exclude_set = {"d:apex.example", "Apex Security", "d:mercury-bank.example"}

    candidates = [
        # Candidate 1: Variant name 'Apex Cyber' but matches excluded domain 'apex.example' -> must be dropped
        {"company": "Apex Cyber", "domain": "apex.example"},
        # Candidate 2: Same name 'Mercury' but distinct domain 'mercury-logistics.example' -> must be kept
        {"company": "Mercury", "domain": "mercury-logistics.example"},
        # Candidate 3: Matches excluded company name 'Apex Security' with no domain -> dropped
        {"company": "Apex Security"},
        # Candidate 4: Completely distinct company -> kept
        {"company": "Blue Sky Corp", "domain": "bluesky.example"},
    ]

    kept, dropped = dedupe_against_exclude(candidates, exclude_set)

    assert "Apex Cyber" in dropped, "Candidate sharing excluded domain must be dropped"
    assert "Apex Security" in dropped, "Candidate matching excluded company name must be dropped"
    assert any(
        c["company"] == "Mercury" and c["domain"] == "mercury-logistics.example" for c in kept
    ), "Distinct domain must not be dropped just because company name matches an exclude"
    assert any(c["company"] == "Blue Sky Corp" for c in kept)
