from __future__ import annotations

import json
import re

_YAML_SPECIAL = re.compile(r"[:,{}\[\]#&*!|>'\"%@`\n\\]")

#: A written range such as "1-50", "11 to 200" or "50 – 500" (hyphen, en or em dash, or "to").
_SIZE_BAND = re.compile(r"(\d[\d,]*)\s*(?:[-\u2013\u2014]|to)\s*(\d[\d,]*)")
SMALL_BAND_CEILING = 1000
_SIZE_NOT_PLAIN = re.compile(r"[$\u20ac\u00a3]|\d\s*(?:\+|[kmb]\b|thousand|million|billion)", re.I)


def is_small_band(company_size: str) -> bool:
    """True when the size text is a range whose UPPER bound is below 1,000 employees.

    A single number, "Enterprise", "50+", "10,001+" or empty text is not a band, so nothing built on
    this changes for them: the size was never said to stop short of a large company.
    """
    text = company_size or ""
    bands = _SIZE_BAND.findall(text)
    # Exactly one plain range. A second range, a "+", a currency sign or a unit ("1-5k", "10 to 50 thousand",
    # "$1-5M revenue") means the text is not one headcount band, so it is not read as small.
    if len(bands) != 1 or _SIZE_NOT_PLAIN.search(text):
        return False
    low, high = (int(g.replace(",", "")) for g in bands[0])
    return low <= high < SMALL_BAND_CEILING


DEFAULT_SEGMENT_MIX = "70% startup / 30% enterprise"
SMALL_BAND_SEGMENT_MIX = "100% startup / 0% enterprise"


def _flow_scalar(text: object) -> str:
    """A value that is safe inside a YAML flow mapping. Plain names stay byte-identical; one with a
    colon, comma or brace is quoted, or the strict reader of this block (the run scope) refuses the
    whole profile (red team F2)."""
    value = str(text)
    return json.dumps(value) if _YAML_SPECIAL.search(value) or value != value.strip() else value


def _render_profile_md(
    company: dict,
    voice: dict,
    icp: dict,
    pillars: list,
    products: list,
    brand: dict,
    settings: dict | None = None,
    *,
    workspace_mode: bool = False,
) -> str:
    settings = settings or {}
    slug = company["slug"]
    brand_name = company["brand_name"]
    name = company["name"]
    social = company.get("social_handle", "")
    markets = company.get("markets", [])
    palette = brand.get("palette", [])

    title = settings.get("title", "Founder")
    email_signature = settings.get("email_signature", name.split()[0])
    segment_mix = settings.get(
        "segment_mix",
        SMALL_BAND_SEGMENT_MIX
        if is_small_band(icp.get("company_size", ""))
        else DEFAULT_SEGMENT_MIX,
    )
    monthly_tool_budget_usd = settings.get("monthly_tool_budget_usd", 50)
    per_run_cap_usd = settings.get("per_run_cap_usd", 10)
    language = settings.get("language", "English")

    is_ws = (
        workspace_mode
        or bool(settings.get("workspace_mode"))
        or bool(settings.get("_workspace_mode"))
    )
    if is_ws:
        budget_block = "# Budget governed by workspace plan & spending cap in Settings"
    else:
        budget_block = (
            f"monthly_tool_budget_usd: {monthly_tool_budget_usd}\n"
            f"per_run_cap_usd:         {per_run_cap_usd}"
        )

    flagship = next((p for p in products if p.get("flagship")), products[0] if products else {})
    flagship_slug = flagship.get("slug", "") if flagship else ""

    products_yaml = "\n".join(
        f"  - {{ slug: {p['slug']}, name: {_flow_scalar(p['name'])}, "
        f"capabilities: [{', '.join(p.get('capabilities', []))}], "
        f"flagship: {'true' if p.get('flagship') else 'false'} }}"
        for p in products
    )

    pillars_inline = "[" + ", ".join(pillars) + "]" if pillars else "[]"
    palette_inline = str(palette) if palette else '["#000000", "#FFFFFF"]'
    connectors_block = _render_connectors_block(settings.get("connectors", []))

    return f"""# {name} — Profile Bundle

> The settings for **{slug}**, filled in when you set up your company.
> **Never put a password or an API key here.**

## Identity
```
name:            {name}
title:           {title}
email_signature: {email_signature}
```

## Company & products  *(one company, one or more products)*
```
company:         {name}
brand_name:      {brand_name}
default_product: {flagship_slug}
products:
{products_yaml}
```

## Markets
```
target_markets:  [{", ".join(markets)}]
language:        {language}
```

## ICP weighting  *(your split between small and large customers)*
```
segment_mix:         {segment_mix}
# Who you sell to is described in full under "Who you sell to".
```

## Budget
```
{budget_block}
```

## Connector plans & entitlements  *(which plan each metered tool is on, and what it allows)*

The dollar budget above covers tools that charge for each use. A tool with a flat monthly plan
(RocketReach and similar) costs almost nothing per use, so its real limit is a monthly count. Write
that count here so work can stay inside it. Check it again whenever your plan changes.

{connectors_block}

## Output location
```
output_folder: content/{slug}/
```
> Work about one company is kept together, in a folder of its own.

## Brand  *(used for posts, slides and images)*
```
brand_palette:   {palette_inline}
brand_assets:    knowledge/brand/
# The full guidance is in your brand notes.
```

## Content OS  *(what you post about)*
```
content_pillars: {pillars_inline}
social_handle:   {social}
```
"""


def _render_connectors_block(connectors: list) -> str:
    """Render the 'Connector plans & entitlements' body from settings.connectors[].

    Each entry captures a metered tool's real plan/allowance/features — distinct from the
    dollar budget above, since a flat-subscription tool (RocketReach and similar) bills near-$0
    per call and needs a count-based limit to pace against instead. No angle-bracket
    placeholders when empty (see test_no_angle_bracket_placeholders_ship) — plain-English
    guidance instead, matching every other data-derived section in this file.
    """
    if not connectors:
        return (
            "```\n"
            "# No connector plans captured yet. When a metered tool is connected (Vibe Prospecting,\n"
            "# RocketReach, Firecrawl, ...), add its plan name, monthly allowance, and enabled premium\n"
            "# features here.\n"
            "```"
        )
    lines = ["```"]
    for c in connectors:
        name = c.get("name", "unknown")
        allowance = c.get("monthly_allowance") or {}
        allowance_str = (
            f"{allowance.get('limit')} {allowance.get('unit')}/mo"
            if allowance.get("limit") is not None and allowance.get("unit")
            else "not captured"
        )
        features = c.get("features", [])
        features_str = "[" + ", ".join(features) + "]" if features else "[]"

        lines.append(f"{name}:")
        lines.append(f"  plan:              {c.get('plan', 'not captured')}")
        lines.append(f"  billing:           {c.get('billing', 'not captured')}")
        lines.append(f"  monthly_allowance: {allowance_str}")
        lines.append(f"  features:          {features_str}")
        if c.get("notes"):
            lines.append(f"  notes:             {c['notes']}")
    lines.append("```")
    return "\n".join(lines)


def _render_voice_md(voice: dict) -> str:
    principles = "\n".join(f"- {p}" for p in voice.get("principles", []))
    ban_list = "\n".join(f"- {b}" for b in voice.get("ban_list", []))
    examples = "\n\n".join(f"> {e}" for e in voice.get("examples", []))

    return f"""# Voice & Tone Guide

## Tone
{voice.get("tone", "")}

## Principles
{principles}

## Ban list
Words and phrases to avoid:

{ban_list}

## Examples of the voice in action
{examples if examples else "_No examples captured. Add verbatim quotes from company copy._"}
"""


def _render_company_md(company: dict, draft: dict) -> str:
    return f"""# Company Overview

**Name:** {company["name"]}
**Brand:** {company["brand_name"]}
**Description:** {company["description"]}
**Markets:** {", ".join(company.get("markets", []))}
**Social:** {company.get("social_handle", "")}

## Confidence: {draft.get("confidence", "unknown")}

## Gaps identified
{chr(10).join("- " + g for g in draft.get("gaps", [])) or "_None_"}
"""


def _render_brand_notes_md(brand: dict) -> str:
    palette = brand.get("palette", [])
    palette_list = "\n".join(f"- `{c}`" for c in palette) if palette else "_Not captured._"
    assets_note = brand.get("assets_note", "_No assets note captured from source._")

    return f"""# Brand Notes

> Filled in when you set up your company. Check it against your brand guide.

## Colour palette
{palette_list}

## Assets
{assets_note}

## Next steps
- Add your official brand files
- Add logos (SVG, PNG) and any brand deck template
- Check that the colors above are the right ones
"""


def _render_market_scan_config_md(products: list) -> str:
    all_refs: list[str] = []
    for product in products:
        for ref in product.get("references", []):
            url = ref.get("url", "")
            title = ref.get("title", url)
            summary = ref.get("summary", "")
            all_refs.append(f"- [{title}]({url}){': ' + summary if summary else ''}")
    refs_text = "\n".join(all_refs) if all_refs else "_No references captured._"

    return f"""# Market Scan Config

## Reference sources
{refs_text}

## Scan instructions
Use the above URLs as seed sources for market and competitor research.
"""


def _render_brand_toml(
    company: dict,
    brand: dict,
    products: list,
    today_str: str,
) -> str:
    """Render a full-scope BRAND.toml from the onboarded draft.

    Populates all required design system tables ([palette], [palette.status], [typography],
    [typography.font_files], [logo], [imagery], [accessibility], [cta], [motion], [layout],
    [identity], [disclosure]) with safe defaults and zero angle-bracket placeholders.
    ``[disclosure].line`` is the draft's ``brand.disclosure_line``, and empty without one, so EU AI
    Act Art. 50 disclosure validation fails closed until somebody configures a line — the operator
    through ``python -m gtm_core.profile_keys``, or a hosted customer through
    ``PATCH /v1/profiles/{p}/structured`` (PRD-106 ``PC-R7``), which is the same key-scoped edit.
    A placeholder is never rendered: a truthy line would downgrade the hard "nothing is configured"
    refusal to "the post does not carry it" (``agent/onboard/knowledge.py`` says why).
    """
    raw_name = str(company.get("brand_name") or company.get("name") or "").strip()
    brand_name = raw_name.splitlines()[0].strip() if raw_name else "Brand"
    raw_disclosure = brand.get("disclosure_line")
    disclosure_line = (
        " ".join(str(raw_disclosure).split()) if isinstance(raw_disclosure, str) else ""
    )
    raw_palette = [
        str(c).strip()
        for c in (brand.get("palette") or [])
        if isinstance(c, str) and str(c).strip().startswith("#")
    ]
    canvas = raw_palette[0] if len(raw_palette) >= 1 else "#000000"
    primary = raw_palette[1] if len(raw_palette) >= 2 else "#FFFFFF"
    accent = raw_palette[2] if len(raw_palette) >= 3 else primary
    secondary = raw_palette[3] if len(raw_palette) >= 4 else "#888888"

    first_ref_url = ""
    for p in products:
        for ref in p.get("references", []):
            if ref.get("url"):
                first_ref_url = (
                    str(ref["url"]).strip().removeprefix("https://").removeprefix("http://")
                )
                break
        if first_ref_url:
            break

    return f"""# {brand_name} — Render Brand Kit
# The colors, fonts, motion and layout your designs use. Filled in when you set up your company.

[meta]
brand_name   = {json.dumps(brand_name)}
derived_from = "knowledge/brand-notes.md"
updated      = {json.dumps(today_str)}

[palette]
canvas          = {json.dumps(canvas)}
surface         = "#111111"
ink             = "#FFFFFF"
ink_muted       = "#888888"
ink_subtle      = "#666666"
primary         = {json.dumps(primary)}
accent          = {json.dumps(accent)}
secondary       = {json.dumps(secondary)}
rule            = "#333333"

canvas_light    = "#FFFFFF"
surface_light   = "#F4F5F7"
ink_light       = "#000000"
rule_light      = "#E2E5EA"

surface_panel_rgba   = "rgba(255, 255, 255, 0.03)"
surface_panel_2_rgba = "rgba(255, 255, 255, 0.06)"
border_hairline_rgba = "rgba(255, 255, 255, 0.12)"
border_strong_rgba   = "rgba(255, 255, 255, 0.20)"
grid_line_rgba       = "rgba(255, 255, 255, 0.08)"

[palette.status]
live_ok     = {json.dumps(accent)}
live_bad    = "#888888"
success     = {json.dumps(primary)}
warning     = {json.dumps(secondary)}
danger      = "#888888"
danger_text = "#B0B0B0"

[typography]
display        = "Inter"
body           = "Inter"
mono           = "JetBrains Mono"
fallback_stack = ["system-ui", "sans-serif"]
mono_stack     = ["ui-monospace", "monospace"]
source         = "system"

[typography.font_files]
caption = ""
body    = ""
label   = ""
heading = ""
display = ""
mono    = ""

[logo]
clear_space_x    = 0.5
min_width_px     = 80
default_position = "bottom-right"
safe_margin_pct  = 0.05

[assets]
logo_dark  = ""
logo_light = ""
mark_dark  = ""
mark_light = ""
watermark  = ""

[imagery]
mood      = "clean editorial photography, authentic workspace lighting, sharp focus"
avoid     = ["stock handshake cliches", "generic glowing blue brains", "3D cartoon mascots", "neon cyberpunk grids"]
treatment = "high-contrast editorial"

[captions]
style            = "sentence-case, high-contrast, bottom-third safe zone"
highlight_colour = {json.dumps(accent)}
max_words_line   = 5

[accessibility]
min_contrast = "AA"

[cta]
url = {json.dumps(first_ref_url)}

[motion]
default_tempo         = "brisk"
glow_on_focal         = false
reduced_motion        = false
motion_glow_opt_in    = false
particles_allowed     = false
gradient_text_allowed = false

[layout]
density           = "comfortable"
safe_box_fill_min = 0.90
safe_box_fill_max = 1.00

[design_system]
archetype                    = "custom"
product_override_policy      = "suite_gradient_and_logo_only"
panel_style                  = "glass-hairline"
background_plates_in_ui      = false
require_2d_telemetry         = false
forbid_gradient_fill_buttons = false
denied_fonts                 = []
denied_hexes                 = []

[identity]
soul_id               = ""
reference_element_ids = []
voice_id              = ""
voice_engine          = ""
voice_grade           = ""
heygen_avatar_id      = ""
heygen_voice_id       = ""
heygen_voice_grade    = ""
heygen_look_landscape = ""
heygen_look_portrait  = ""
restyle_preset_id     = ""
consent_note          = ""

[disclosure]
# Empty until configured — EU AI Act Art. 50 validation fails closed when empty.
line            = {json.dumps(disclosure_line)}
burn_into_frame = ""
"""
