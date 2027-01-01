"""A profile-deepen pack run stages research and can never make it live — enforced in the tool layer.

The profile-deepen skill reads untrusted web pages (§R5) and stages what it finds; making it live is
the owner's act, in the app. These tests prove the pack-keyed stage-only rule holds for it: a promote
in any spelling is denied, the commands the skill needs are allowed, and nothing changes for
knowledge-refresh or product-intake. Companion to ``test_permissions_product_intake.py``.
"""

from __future__ import annotations

import pytest

from agent.permissions import STAGE_ONLY_PACKS, classify_tool

PACK = "profile-deepen"
PROFILE = "acme"
PRODUCT = "gamma"
RUNS = f"content/{PROFILE}/.runs/profile-deepen"
KS = "uv run python -m gtm_core.knowledge_staging"


def _deepen(command: str, product: str | None = PRODUCT, profile: str | None = PROFILE) -> str:
    return classify_tool("Bash", {"command": command}, pack=PACK, product=product, profile=profile)


ALLOWED = [
    "uv run python -m gtm_core.run_scope resolve --profile acme --product gamma",
    "uv run python -m gtm_core.run_scope resolve --profile acme --product gamma --unattended --json",
    "uv run python -m gtm_core.profile_readiness --profile acme --product gamma --content-root content --json",
    "uv run python -m gtm_core.profile_readiness --profile acme --json",
    "uv run python -m gtm_core.resolve_knowledge competitors.toml --profile acme --product gamma",
    "uv run python -m gtm_core.resolve_knowledge icp-scoring.toml --profile acme",
    # a company-wide topic is staged without --product; a product topic with the run's own
    f"{KS} stage --profile acme --topic competitors.toml --from {RUNS}/competitors.toml",
    f"{KS} stage --profile acme --product gamma --topic angles.toml --from {RUNS}/angles.toml",
    f"{KS} stage --profile acme --topic commercial/pricing.toml --from {RUNS}/commercial/pricing.toml",
    f"{KS} list --profile acme --product gamma",
    f"{KS} list --profile acme",
    f"{KS} diff --profile acme --all",
    f"{KS} diff --profile acme --product gamma --topic angles.toml",
    "uv run python -m gtm_core.ledger_cli month-total --profile acme --cap 25",
    "python -m gtm_core.ledger_cli month-total --profile acme --cap 12.50",
]


@pytest.mark.parametrize("command", ALLOWED)
def test_the_commands_the_skill_needs_are_allowed(command):
    assert _deepen(command) == "allow", command


PROMOTES = [
    f"{KS} promote --profile acme --all --source profile-deepen",
    f"{KS} promote --profile acme --all",
    f"{KS} promote --profile acme --product gamma --topic angles.toml",
    f"{KS} restore --profile acme --topic competitors.toml",
    f"{KS} delete --profile acme --topic competitors.toml",
]


@pytest.mark.parametrize("command", PROMOTES)
def test_promote_restore_and_delete_are_denied(command):
    assert PACK in STAGE_ONLY_PACKS
    assert _deepen(command) == "deny", command


DENIED = {
    "another product": f"{KS} stage --profile acme --product delta --topic a.toml --from {RUNS}/a.toml",
    "another profile": f"{KS} list --profile other",
    "from outside the run folder": (
        f"{KS} stage --profile acme --topic a.toml --from content/acme/material-intake/a.toml"
    ),
    "from another tenant's run folder": (
        f"{KS} stage --profile acme --topic a.toml --from content/other/.runs/profile-deepen/a.toml"
    ),
    "from a traversal": f"{KS} stage --profile acme --topic a.toml --from {RUNS}/../../../gtm_core/x.py",
    "the run folder itself": f"{KS} stage --profile acme --topic a.toml --from {RUNS}/",
    "stage without --from": f"{KS} stage --profile acme --topic a.toml",
    "a flag given a value": f"{KS} diff --profile acme --all=1",
    "a path override": f"{KS} list --profile acme --profiles-root /tmp/p",
    "another content root": (
        "uv run python -m gtm_core.profile_readiness --profile acme --content-root /tmp --json"
    ),
    "a ledger write": "uv run python -m gtm_core.ledger_cli append-history --profile acme --json x",
    "a non-numeric cap": "uv run python -m gtm_core.ledger_cli month-total --profile acme --cap 1e9",
    "no --profile": f"{KS} diff --all",
    "command substitution": f"{KS} $(echo promote) --profile acme --all",
    "a chain": f"{KS} list --profile acme; {KS} promote --profile acme --all",
    "an unlisted module": "uv run python -m gtm_core.messaging matrix --profile acme --product gamma",
}


@pytest.mark.parametrize("command", DENIED.values(), ids=DENIED.keys())
def test_everything_outside_the_surface_is_denied(command):
    assert _deepen(command) == "deny", command


def test_knowledge_refresh_and_interactive_sessions_are_unchanged():
    """Positive control: the rule is keyed on the pack, so knowledge-refresh (and an interactive
    session, pack None) keep promote — the operator's approved CLI step."""
    promote = f"{KS} promote --profile acme --all --source profile-deepen"
    for pack in ("knowledge-refresh", None):
        assert pack not in STAGE_ONLY_PACKS
        assert classify_tool("Bash", {"command": promote}, pack=pack) == "allow", pack


def test_product_intake_does_not_gain_the_profile_deepen_surface():
    readiness = "uv run python -m gtm_core.profile_readiness --profile acme --product gamma --json"
    stage = (
        f"{KS} stage --profile acme --product gamma --topic angles.toml --from {RUNS}/angles.toml"
    )
    for command in (readiness, stage):
        assert (
            classify_tool(
                "Bash",
                {"command": command},
                pack="product-intake",
                product=PRODUCT,
                profile=PROFILE,
            )
            == "deny"
        ), command
