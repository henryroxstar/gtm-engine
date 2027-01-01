import pytest

from gtm_core.action_urls import REQUIRED_ACTION_URL_ENVS, verify_action_urls_configured


def _env(setup_url: str, **overrides: str) -> dict[str, str]:
    return {
        "ENVIRONMENT": "staging",
        "SETUP_URL": setup_url,
        "BILLING_URL": "https://billing.example.test",
        "PRICING_URL": "https://pricing.example.test/plans",
        "FRONTEND_BASE_URL": "https://app.example.test",
        "GTM_GATEWAY_URL": "https://mcp.example.test",
        "MCP_PUBLIC_BASE_URL": "https://mcp.example.test",
        "MCP_WEBSITE_URL": "https://www.example.test",
        **overrides,
    }


@pytest.mark.parametrize("bad", ["", "https://", "https:///setup"])
def test_scheme_without_host_is_refused(bad):
    with pytest.raises(RuntimeError, match="SETUP_URL"):
        verify_action_urls_configured(_env(bad))


def test_url_with_host_is_accepted():
    verify_action_urls_configured(_env("https://app.example.test/setup"))


@pytest.mark.parametrize("var", [v for v in REQUIRED_ACTION_URL_ENVS if v != "SETUP_URL"])
def test_every_public_url_is_required_on_a_hosted_stack(var):
    with pytest.raises(RuntimeError, match=var):
        verify_action_urls_configured(_env("https://app.example.test/setup", **{var: ""}))


@pytest.mark.parametrize(
    "placeholder", ["https://example.com", "https://mcp.example.com/", "https://APP.Example.com/x"]
)
def test_the_code_default_placeholder_is_refused(placeholder):
    """The readers fall back to example.com so a laptop works; a hosted stack must never hand that out."""
    with pytest.raises(RuntimeError, match="GTM_GATEWAY_URL"):
        verify_action_urls_configured(
            _env("https://app.example.test/setup", GTM_GATEWAY_URL=placeholder)
        )


def test_development_needs_none_of_them():
    verify_action_urls_configured({"ENV": "development"})
