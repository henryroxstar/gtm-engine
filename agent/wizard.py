"""agent.wizard -- what is left of the Telegram profile wizard: a read-only status check.

The wizard used to interview the operator and write `voice.md`, `icp-personas.md`,
`competitors.md` and `pillars.md` straight into `profiles/<slug>/knowledge/`, and patch two fields
in `PROFILE.md`, with no staging and no diff (so a "yes" overwrote a promoted file). PRD-075 A1-R19
(D9) retired that: `/wizard` now refuses and points to the `setup` skill on the laptop, and this
module writes nothing. `tests/cockpit/test_wizard_refusal.py` holds it to that.
"""

from __future__ import annotations

from pathlib import Path

# ---------------------------------------------------------------------------
# Knowledge status (used by web.py /knowledge-status)
# ---------------------------------------------------------------------------

_KNOWLEDGE_FILES = ("voice.md", "icp-personas.md", "competitors.md", "pillars.md")


def knowledge_status(profiles_root: Path, profile: str) -> dict:
    """Return a dict showing which knowledge files exist.

    Response shape:
        {
            "voice": bool, "icp": bool, "competitors": bool, "pillars": bool,
            "complete": bool,  # True when all four profile-level files present
            "per_product": {   # populated when the profile declares products
                "<slug>": {"icp": bool, "market_scan": bool},
                ...
            }
        }

    ``complete`` is based on profile-level files only — per-product files are
    optional overrides and do not gate completeness.
    """
    knowledge_dir = profiles_root / profile / "knowledge"
    presence: dict = {
        "voice": (knowledge_dir / "voice.md").is_file(),
        "icp": (knowledge_dir / "icp-personas.md").is_file(),
        "competitors": (knowledge_dir / "competitors.md").is_file(),
        "pillars": (knowledge_dir / "pillars.md").is_file(),
    }
    presence["complete"] = all(v for k, v in presence.items() if k != "complete")

    from agent.profiles import load_products  # local import avoids circular risk

    products = load_products(profiles_root, profile)
    per_product: dict[str, dict] = {}
    for p in products:
        slug = p.get("slug", "")
        if not slug:
            continue
        product_dir = profiles_root / profile / "products" / slug
        per_product[slug] = {
            "icp": (product_dir / "icp-personas.md").is_file(),
            "market_scan": (product_dir / "market-scan-config.md").is_file(),
        }
    presence["per_product"] = per_product
    return presence
