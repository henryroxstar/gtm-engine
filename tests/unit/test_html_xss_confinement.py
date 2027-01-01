r"""Tests for PRD-079 OA-R8 / F-17 (T10): review-page XSS confinement and brand colour fallback.

Verifies:
- T10a: `generate_cards_page` in `gtm_core/send_cards.py` refuses non-http(s) `source_url` schemes
  (`javascript:alert(1)`, `data:text/html,...`, `vbscript:...`) so no non-http(s) `<a href=...>` is
  rendered, while `https://` and `http://` links render with `rel="noopener noreferrer"`.
- T10b: `generate_cards_page` with a `cell_id` containing a plain apostrophe renders no inline
  `onchange=` handler (`data-cell-id` read by a static listener instead), and every `<script>` block
  parses cleanly in Node (`node --check`).
- T10c: `generate_cards_page` performs a single substitution pass covering `__CARDS_HTML__` and
  `__CARDS_JSON__` (using `gtm_core.htmlpage.script_json`), so a card field containing the literal
  `__CARDS_JSON__` or `__CARDS_HTML__` is not expanded, and `</script>` inside a card field is
  escaped as `<\/script>`.
- T10d: `resolve_diagram_theme` and `render_html` in `gtm_core/diagrams/render.py` fall back to the
  default colour when a palette value fails the safe CSS colour pattern (without rejecting the
  render), while accepting all valid hex, `rgb(...)`, `rgba(...)`, `hsl(...)`, and named palette
  values in `profiles/**/BRAND.toml`.
"""

from __future__ import annotations

import re
import subprocess
import tempfile
import tomllib
from pathlib import Path

import pytest

from gtm_core.diagrams.ir import DiagramIR, DiagramNode
from gtm_core.diagrams.render import _DEFAULT_THEME, render_html, resolve_diagram_theme
from gtm_core.send_cards import generate_cards_page

REPO = Path(__file__).resolve().parents[2]


def _make_cell(
    *,
    cell_id: str = "base:enterprise:technical:run500-tech",
    source_url: str = "https://example.com/talks/ada",
    opener: str = "Saw your talk on agent security",
    angle: str = "API Gateway Architecture",
    note_or_body: str = "<p>Hi Ada, quick note.</p>",
) -> dict:
    return {
        "cell_id": cell_id,
        "cohort": "enterprise",
        "seat": "technical",
        "message_variant": "run500-tech",
        "angle": angle,
        "segment": "enterprise",
        "premise_ids": ["premise-gateway-auth"],
        "proof_ids": ["proof-fhir-proxy"],
        "gate_receipt": {
            "integrity": "pass",
            "suppression": "pass",
            "compliance": "pass",
            "freshness": "pass",
        },
        "is_personalised": True,
        "example_member": {
            "name": "Ada Lovelace",
            "email": "ada@lovelace.example",
            "company": "Lovelace Analytics",
            "subject": "Agent identity at Lovelace Analytics",
            "body": note_or_body,
        },
        "members": [
            {
                "name": "Ada Lovelace",
                "email": "ada@lovelace.example",
                "company": "Lovelace Analytics",
                "industry": "Software",
                "country": "US",
                "level": "C-Level",
                "seat": "technical",
                "opener": opener,
                "source_url": source_url,
                "capture_date": "2026-09-01",
                "signal_kind": "event",
                "ticked": True,
            }
        ],
        "panel_verdicts": [
            {
                "persona": "CISO",
                "verdict": "pass",
                "notes": "Security framing aligns with gate.",
            }
        ],
    }


def _assert_all_scripts_parse_in_node(html_doc: str) -> None:
    scripts = re.findall(r"<script[^>]*>(.*?)</script>", html_doc, flags=re.DOTALL | re.IGNORECASE)
    assert scripts, "Expected at least one <script> block in rendered review page"
    for idx, script_body in enumerate(scripts):
        with tempfile.NamedTemporaryFile("w", suffix=f"-{idx}.js", encoding="utf-8") as tmp:
            tmp.write(script_body)
            tmp.flush()
            proc = subprocess.run(
                ["node", "--check", tmp.name],
                capture_output=True,
                text=True,
                check=False,
            )
            assert proc.returncode == 0, f"Script #{idx} failed node --check:\n{proc.stderr}"


@pytest.mark.parametrize(
    "bad_url",
    [
        "javascript:alert(1)",
        "JAVASCRIPT:alert(document.domain)",
        "  javascript:alert(1)  ",
        "data:text/html,<script>alert(1)</script>",
        "vbscript:msgbox(1)",
    ],
)
def test_t10_source_url_scheme_allowlist_blocks_non_http_and_adds_noopener(bad_url: str) -> None:
    """T10: `javascript:` and other non-http(s) source_url values never render as `<a href=...>`."""
    page_bad = generate_cards_page([_make_cell(source_url=bad_url)], stamp="2026-11-13")
    assert "<a " not in page_bad.lower()
    assert 'href="javascript:' not in page_bad.strip().lower()
    assert 'href="data:' not in page_bad.lower()
    assert 'href="vbscript:' not in page_bad.lower()

    page_https = generate_cards_page(
        [_make_cell(source_url="https://example.com/talks/ada")],
        stamp="2026-11-13",
    )
    assert 'href="https://example.com/talks/ada"' in page_https
    assert 'rel="noopener noreferrer"' in page_https

    page_http = generate_cards_page(
        [_make_cell(source_url="http://example.com/talks/ada")],
        stamp="2026-11-13",
    )
    assert 'href="http://example.com/talks/ada"' in page_http
    assert 'rel="noopener noreferrer"' in page_http


def test_t10_apostrophe_cell_id_uses_data_cell_id_without_inline_onchange_and_parses_in_node() -> (
    None
):
    """T10: `cell_id` with an apostrophe uses `data-cell-id` + static listener, no `onchange=`, valid JS."""
    cell_id = "base:enterprise:o'reilly:run'500"
    page = generate_cards_page([_make_cell(cell_id=cell_id)], stamp="2026-11-13")

    assert "onchange=" not in page.lower()
    assert 'data-cell-id="base:enterprise:o&#x27;reilly:run&#x27;500"' in page
    _assert_all_scripts_parse_in_node(page)


def test_t10_single_pass_substitution_prevents_placeholder_expansion_and_escapes_script_close() -> (
    None
):
    """T10: `__CARDS_JSON__` inside a card field is not expanded into the JSON payload, and `</script>` is escaped."""
    cell = _make_cell(
        opener="Literal token __CARDS_JSON__ and __CARDS_HTML__ plus </script><script>alert(1)</script>",
    )
    page = generate_cards_page([cell], stamp="2026-11-13")

    # The table cell in the HTML body must still show the literal token `__CARDS_JSON__`,
    # NOT the expanded `[{'cell_id': ...}]` JSON array.
    main_match = re.search(r'<main id="cards-container">(.*?)</main>', page, flags=re.DOTALL)
    assert main_match is not None
    main_html = main_match.group(1)
    assert "Literal token __CARDS_JSON__ and __CARDS_HTML__" in main_html
    assert '"panel_verdicts"' not in main_html

    # And the <script> block must escape `</script>` via `script_json` and parse cleanly in Node.
    _assert_all_scripts_parse_in_node(page)


def test_t10_invalid_brand_colour_falls_back_to_default_and_render_succeeds() -> None:
    """T10: An invalid brand colour falls back to the default colour without failing the render."""
    bad_kit = {
        "palette": {
            "primary": "red; } body { background: url(javascript:alert(1)) }",
            "accent": "</style><script>alert(1)</script>",
            "canvas": "expression(alert(1))",
        }
    }
    theme = resolve_diagram_theme(bad_kit)
    assert theme["primary"] == _DEFAULT_THEME["primary"]
    assert theme["accent"] == _DEFAULT_THEME["accent"]
    assert theme["paper"] == _DEFAULT_THEME["paper"]

    ir = DiagramIR(
        title="Test Diagram",
        nodes=[DiagramNode(id="n1", label="Service A"), DiagramNode(id="n2", label="Service B")],
        edges=[],
    )
    html_out = render_html(ir, profiles_root=bad_kit)
    assert "javascript:alert" not in html_out
    assert "<script>" not in html_out
    assert _DEFAULT_THEME["primary"] in html_out

    for valid_col in (
        "#3464FD",
        "#fff",
        "rgba(255, 255, 255, 0.06)",
        "rgb(10, 20, 30)",
        "hsl(210, 50%, 40%)",
    ):
        assert resolve_diagram_theme({"palette": {"primary": valid_col}})["primary"] == valid_col


@pytest.mark.private_tree
def test_t10_existing_brand_toml_palette_values_all_accepted() -> None:
    """Guard: the brand colour pattern accepts every existing palette colour across `profiles/**/BRAND.toml`."""
    brand_files = sorted((REPO / "profiles").glob("**/BRAND.toml"))
    if not brand_files:
        pytest.skip("No BRAND.toml in OSS tree")
    checked = 0
    for bf in brand_files:
        data = tomllib.loads(bf.read_text(encoding="utf-8"))
        palette = data.get("palette")
        if not isinstance(palette, dict):
            continue
        for key in ("canvas", "surface", "ink", "primary", "accent", "rule", "muted", "secondary"):
            val = palette.get(key)
            if isinstance(val, str) and val.strip():
                theme = resolve_diagram_theme({"palette": {"primary": val}})
                assert theme["primary"] == val.strip(), (
                    f"Rejected valid palette value {val!r} from {bf}"
                )
                checked += 1
    assert checked >= 20
