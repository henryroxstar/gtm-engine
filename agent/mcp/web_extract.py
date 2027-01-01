"""In-repo read-only web extraction and provenance FastMCP server (PRD-073).

Provides zero-cost, SSRF-hardened HTML extraction with structural sanitization, enclosed in
<untrusted_web_data> provenance envelopes. It never escalates to a paid service: a bot wall
(403/429/503) is answered with a refusal that points the caller at the metered Firecrawl MCP
tool, which carries the §R2 cap check and cost row this worker does not.
"""

from __future__ import annotations

from mcp.server.fastmcp import FastMCP

from gtm_core.html_sanitize import sanitize_and_extract_markdown
from gtm_core.ssrf_guard import (
    SSRFProhibitedError,
    SSRFRedirectLimitError,
    SSRFResponseTooLargeError,
    fetch_with_redirect_guard,
)

mcp = FastMCP("web_extract")


def _handle_non_200_status(status: int, url: str) -> str:
    """Handle anti-bot challenges and HTTP error statuses (never escalates to a paid service)."""
    if status in (403, 429, 503):
        return (
            f"Blocked: HTTP {status} challenge from {url}. This worker does not escalate to paid "
            "services. If the page is needed, fetch it with the Firecrawl MCP scrape tool, which "
            "is metered and cap-checked."
        )

    if 400 <= status < 500:
        return (
            f"HTTP {status} client error from {url}. "
            "Resource unavailable (will not escalate to paid services)."
        )

    return f"HTTP {status} received from {url}."


@mcp.tool()
def extract_page(url: str, max_bytes: int = 500_000) -> str:
    """Extract high-density, sanitized Markdown from a public URL with SSRF protection.

    Args:
        url: The target HTTP or HTTPS URL to extract.
        max_bytes: Maximum payload size in bytes (default 500KB).
    """
    try:
        status, content_bytes, _headers = fetch_with_redirect_guard(url)
    except SSRFProhibitedError as exc:
        return f"Refused: SSRF prohibited for {url}: {exc}"
    except SSRFRedirectLimitError as exc:
        return f"Refused: redirect error for {url}: {exc}"
    except SSRFResponseTooLargeError as exc:
        return f"Refused: response too large for {url}: {exc}"
    except Exception as exc:
        return f"Error fetching {url}: {type(exc).__name__}: {exc}"

    if status != 200:
        return _handle_non_200_status(status, url)

    html = content_bytes.decode("utf-8", errors="replace")
    envelope = sanitize_and_extract_markdown(html, url)
    raw_bytes = envelope.encode("utf-8")
    if len(raw_bytes) > max_bytes:
        truncated = raw_bytes[:max_bytes].decode("utf-8", errors="ignore")
        # Close tag properly if truncated
        if not truncated.endswith("</untrusted_web_data>"):
            truncated += "\n[Content truncated at max_bytes]\n</untrusted_web_data>"
        return truncated
    return envelope


if __name__ == "__main__":
    mcp.run(transport="stdio")
