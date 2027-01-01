"""Contract test (PRD-071): verify public symbol re-export parity across refactored subpackages."""

from __future__ import annotations

import pytest

import gtm_core.email_campaign_dashboard
import gtm_core.email_campaign_dashboard.render
import gtm_core.screen_ui


def test_screen_ui_public_exports():
    expected_symbols = {
        "SceneError",
        "SAFE_AREAS",
        "SafeArea",
        "render_caller_record_frames",
        "render_record_grid_frames",
        "render_message_card_frames",
        "render_title_card_frames",
        "render_checkpoint_flow_frames",
        "render_still_push_frames",
        "render_phone_walkthrough_frames",
        "render_class_booking_frames",
        "render_request_inspector_frames",
        "audit_fit",
        "main",
    }
    actual_symbols = set(dir(gtm_core.screen_ui))
    missing = expected_symbols - actual_symbols
    assert not missing, f"gtm_core.screen_ui is missing expected public re-exports: {missing}"


def test_video_lint_public_exports():
    # `gtm_core/video_*` is a withheld mechanic (`[carve].exclude_mechanics` in
    # gtm_core/gating.toml), so this module does not exist in the public cut. Imported here
    # rather than at module scope: a module-scope import aborts collection for the whole file
    # there, taking the three re-export contracts below with it. In the private tree the module
    # ships, so this skip never fires and the assertion still runs.
    video_lint = pytest.importorskip("gtm_core.video_lint")
    expected_symbols = {
        "SAFE_AREAS",
        "SafeArea",
        "Finding",
        "ERROR",
        "WARN",
    }
    actual_symbols = set(dir(video_lint))
    missing = expected_symbols - actual_symbols
    assert not missing, f"gtm_core.video_lint is missing expected public re-exports: {missing}"


def test_email_campaign_dashboard_public_exports():
    expected_symbols = {
        "refresh_all",
        "refresh_all_reporting",
        "render_dashboard",
        "check_all_pages",
        "build_model",
        "scope_to_campaign",
    }
    actual_symbols = set(dir(gtm_core.email_campaign_dashboard))
    missing = expected_symbols - actual_symbols
    assert not missing, (
        f"gtm_core.email_campaign_dashboard is missing expected public re-exports: {missing}"
    )


def test_render_module_backwards_compatible_getattr():
    """Verify render.py exports refresh_all and refresh_all_reporting via getattr."""
    assert callable(getattr(gtm_core.email_campaign_dashboard.render, "refresh_all"))
    assert callable(getattr(gtm_core.email_campaign_dashboard.render, "refresh_all_reporting"))
