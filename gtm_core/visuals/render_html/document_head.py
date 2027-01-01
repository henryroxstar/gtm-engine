"""HTML artboard document template, part A: head, shell, header, stat and scorecard CSS.

PRD-101 PI-R4.1 Batch 6.7: the pre-split render_html.py build() f-string, lines 252-600,
verbatim; the caller concatenates part A + part B into the identical document.
"""

from __future__ import annotations

__all__ = ["_render_head"]


def _render_head(
    *,
    css: str,
    typekit_head: str,
    font_scale: float,
    width: int,
    height: int,
    body_bg_image: str,
    body_bg_size: str,
    body_bg_pos: str,
    eyebrow_dot_shadow: str,
    stat_card_bg: str,
    stat_card_border: str,
    stat_card_shadow: str,
    scorecard_bg: str,
    scorecard_border: str,
    scorecard_shadow: str,
    th_focal_bg: str,
    td_focal_bg: str,
) -> str:
    """Render the document head through the scorecard CSS (template part A)."""
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">{typekit_head}
<style>
{css}
:root {{
  --cve-font-scale: {font_scale};
  --cve-col1-width: 26%;
  --cve-cell-pad-x: 24px;
  --cve-section-gap: 20px;
}}
* {{ box-sizing: border-box; margin: 0; padding: 0; }}
body {{
  width: {width}px;
  height: {height}px;
  background-color: var(--cve-bg);
  background-image:
    {body_bg_image};
  background-size: {body_bg_size};
  background-position: {body_bg_pos};
  color: var(--cve-fg);
  font-family: var(--cve-font-family);
  -webkit-font-smoothing: antialiased;
  overflow: hidden;
  display: flex;
  justify-content: center;
  align-items: center;
}}
.cve-accent-gradient {{
  background: var(--cve-accent-gradient, linear-gradient(90deg, var(--cve-primary), var(--cve-canvas-accent, var(--cve-accent))));
  -webkit-background-clip: text;
  background-clip: text;
  color: transparent;
  -webkit-text-fill-color: transparent;
  display: inline;
}}
.cve-artboard {{
  width: 100%;
  height: 100%;
  padding: 42px 60px 34px 60px;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  position: relative;
}}
/* 4 Mission Control 22px HUD corner L-bracket reticles */
.cve-artboard::before {{
  content: "";
  position: absolute;
  inset: 22px;
  pointer-events: none;
  z-index: 2;
  background:
    linear-gradient(to right, rgba(114, 245, 250, 0.42) 2px, transparent 2px) 0 0,
    linear-gradient(to bottom, rgba(114, 245, 250, 0.42) 2px, transparent 2px) 0 0,
    linear-gradient(to left, rgba(114, 245, 250, 0.42) 2px, transparent 2px) 100% 0,
    linear-gradient(to bottom, rgba(114, 245, 250, 0.42) 2px, transparent 2px) 100% 0,
    linear-gradient(to right, rgba(114, 245, 250, 0.42) 2px, transparent 2px) 0 100%,
    linear-gradient(to top, rgba(114, 245, 250, 0.42) 2px, transparent 2px) 0 100%,
    linear-gradient(to left, rgba(114, 245, 250, 0.42) 2px, transparent 2px) 100% 100%,
    linear-gradient(to top, rgba(114, 245, 250, 0.42) 2px, transparent 2px) 100% 100%;
  background-repeat: no-repeat;
  background-size: 22px 22px;
}}
/* 60px x 60px Mission Control hairline grid with radial vignette mask */
.cve-artboard::after {{
  content: "";
  position: absolute;
  inset: 0;
  background-image:
    linear-gradient(to right, var(--cve-grid-line, rgba(123, 215, 221, 0.18)) 1px, transparent 1px),
    linear-gradient(to bottom, var(--cve-grid-line, rgba(123, 215, 221, 0.18)) 1px, transparent 1px);
  background-size: 60px 60px;
  background-position: center center;
  -webkit-mask-image: radial-gradient(ellipse 80% 70% at 50% 50%, rgba(0, 0, 0, 0.65) 0%, rgba(0, 0, 0, 0.25) 65%, transparent 100%);
  mask-image: radial-gradient(ellipse 80% 70% at 50% 50%, rgba(0, 0, 0, 0.65) 0%, rgba(0, 0, 0, 0.25) 65%, transparent 100%);
  opacity: 0.55;
  pointer-events: none;
  z-index: 0;
}}
.cve-header, .cve-body, .cve-footer {{
  position: relative;
  z-index: 1;
}}

/* Two-Column Masthead Header */
.cve-header {{
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 36px;
  padding-bottom: 18px;
  margin-bottom: var(--cve-section-gap);
  border-bottom: 1px solid var(--cve-rule, rgba(196, 207, 238, 0.16));
  position: relative;
  flex-shrink: 0;
}}
.cve-header::after {{
  content: "";
  position: absolute;
  bottom: -1px;
  left: 0;
  width: 96px;
  height: 2px;
  background: var(--cve-canvas-accent, var(--cve-primary));
}}
.cve-header-main {{
  display: flex;
  flex-direction: column;
  gap: 8px;
  flex: 1;
  min-width: 0;
}}
.cve-eyebrow {{
  display: inline-flex;
  align-items: center;
  gap: 10px;
  font-family: var(--cve-font-mono, monospace);
  font-size: calc(11px * var(--cve-font-scale, {font_scale}));
  font-weight: 500;
  letter-spacing: 0.14em;
  text-transform: uppercase;
  color: var(--cve-canvas-accent, var(--cve-accent-text));
}}
.cve-eyebrow-dot {{
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--cve-canvas-accent, var(--cve-primary));
  box-shadow: {eyebrow_dot_shadow};
  flex-shrink: 0;
}}
.cve-title {{
  font-size: calc(35px * var(--cve-font-scale, {font_scale}));
  font-weight: 600;
  letter-spacing: -0.025em;
  line-height: 1.12;
  color: var(--cve-fg);
}}
.cve-subtitle {{
  font-size: calc(15.5px * var(--cve-font-scale, {font_scale}));
  color: var(--cve-muted, var(--cve-fg));
  opacity: 0.92;
  line-height: 1.38;
  font-weight: 400;
}}
.cve-logo {{
  display: flex;
  align-items: center;
  flex-shrink: 0;
  padding-top: 4px;
}}
.cve-logo svg {{
  height: 34px;
  width: auto;
  max-width: 190px;
  object-fit: contain;
}}

/* Body Container: equal --cve-section-gap everywhere */
.cve-body {{
  flex: 1;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: var(--cve-section-gap);
  min-height: 0;
}}

/* Stat Callout Block — shares exact --cve-col1-width plumb line with ScorecardGrid */
.cve-stat-card {{
  position: relative;
  background: {stat_card_bg};
  border: {stat_card_border};
  border-top: 2px solid var(--cve-canvas-accent, var(--cve-primary));
  border-radius: 10px;
  display: grid;
  grid-template-columns: var(--cve-col1-width) 1fr auto;
  align-items: stretch;
  overflow: hidden;
  flex-shrink: 0;
  box-shadow: {stat_card_shadow};
}}
.cve-stat-card-single {{
  grid-template-columns: 1fr;
  padding: 40px;
  gap: 16px;
  flex: 1;
  align-content: center;
}}
.cve-stat-value-col {{
  padding: 20px var(--cve-cell-pad-x);
  border-right: 1px solid var(--cve-rule, rgba(196, 207, 238, 0.18));
  background: rgba(10, 24, 42, 0.34);
  display: flex;
  align-items: center;
}}
.cve-stat-card-single .cve-stat-value-col {{
  border-right: none;
  background: transparent;
  padding: 0;
}}
.cve-stat-value {{
  font-size: calc(48px * var(--cve-font-scale, {font_scale}));
  font-weight: 600;
  letter-spacing: -0.03em;
  line-height: 1.0;
  background: linear-gradient(95deg, #FFFFFF 0%, var(--cve-canvas-accent, var(--cve-primary)) 100%);
  -webkit-background-clip: text;
  -webkit-text-fill-color: transparent;
  white-space: nowrap;
}}
.cve-stat-card-single .cve-stat-value {{
  font-size: calc(88px * var(--cve-font-scale, {font_scale}));
}}
.cve-stat-center {{
  padding: 20px var(--cve-cell-pad-x);
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 5px;
}}
.cve-stat-card-single .cve-stat-center {{
  padding: 0;
}}
.cve-stat-kicker {{
  font-family: var(--cve-font-mono, monospace);
  font-size: calc(10px * var(--cve-font-scale, {font_scale}));
  letter-spacing: 0.12em;
  text-transform: uppercase;
  color: var(--cve-canvas-accent, #72F5FA);
  opacity: 0.9;
}}
.cve-stat-label {{
  font-size: calc(16.5px * var(--cve-font-scale, {font_scale}));
  font-weight: 500;
  color: var(--cve-fg);
  line-height: 1.35;
}}
.cve-stat-delta-col {{
  padding: 20px var(--cve-cell-pad-x);
  display: flex;
  align-items: center;
}}
.cve-stat-delta {{
  font-family: var(--cve-font-mono, monospace);
  font-size: calc(11.5px * var(--cve-font-scale, {font_scale}));
  font-weight: 500;
  letter-spacing: 0.04em;
  color: var(--cve-canvas-accent, var(--cve-accent-text));
  background: rgba(52, 100, 253, 0.20);
  border: 1px solid rgba(114, 245, 250, 0.30);
  padding: 7px 14px;
  border-radius: 6px;
  white-space: nowrap;
}}

/* Scorecard Grid Block — strict flush-left text & right-aligned uniform status badges */
.cve-panel-scorecard {{
  flex: 1.3;
  display: flex;
  flex-direction: column;
  background: {scorecard_bg};
  border: {scorecard_border};
  border-radius: 10px;
  overflow: hidden;
  box-shadow: {scorecard_shadow};
}}
.cve-scorecard-table {{
  width: 100%;
  height: 100%;
  border-collapse: collapse;
  text-align: left;
  table-layout: fixed;
}}
.cve-scorecard-table th {{
  font-family: var(--cve-font-mono, monospace);
  font-size: calc(11.5px * var(--cve-font-scale, {font_scale}));
  font-weight: 600;
  letter-spacing: 0.09em;
  text-transform: uppercase;
  color: var(--cve-muted, var(--cve-fg));
  background: rgba(10, 24, 42, 0.72);
  border-bottom: 1px solid var(--cve-rule, rgba(196, 207, 238, 0.22));
  padding: 14px var(--cve-cell-pad-x);
}}
.cve-scorecard-table th + th,
.cve-scorecard-table td + td {{
  border-left: 1px solid var(--cve-rule, rgba(196, 207, 238, 0.14));
}}
.cve-scorecard-table th.cve-col-category {{
  width: var(--cve-col1-width);
}}
.cve-scorecard-table th.cve-col-focal {{
  color: var(--cve-canvas-accent, var(--cve-fg));
  background: {th_focal_bg};
  border-top: 2px solid var(--cve-canvas-accent, var(--cve-primary));
}}
.cve-scorecard-table td {{
  border-bottom: 1px solid var(--cve-rule, rgba(196, 207, 238, 0.12));
  padding: 15px var(--cve-cell-pad-x);
  font-size: calc(15.5px * var(--cve-font-scale, {font_scale}));
  line-height: 1.38;
  vertical-align: middle;
  color: var(--cve-muted, var(--cve-fg));
}}
.cve-scorecard-table tbody tr:last-child td {{
  border-bottom: none;
}}
.cve-scorecard-table td.cve-td-category {{
  color: var(--cve-fg);
  background: rgba(10, 24, 42, 0.34);
}}
.cve-cat-stack {{
  display: flex;
  flex-direction: column;
  gap: 3px;
}}
.cve-cat-kicker {{
  font-family: var(--cve-font-mono, monospace);
  font-size: calc(10px * var(--cve-font-scale, {font_scale}));
  font-weight: 500;
  letter-spacing: 0.10em;
  text-transform: uppercase;
  color: var(--cve-canvas-accent, var(--cve-primary));
  opacity: 0.88;
}}
.cve-cat-title {{
  font-weight: 600;
  color: var(--cve-fg);
  line-height: 1.28;
}}
.cve-scorecard-table td.cve-td-focal {{
  color: var(--cve-fg);
  font-weight: 500;
  background: {td_focal_bg};
}}
.cve-cell-inner {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
}}
.cve-cell-text {{
  flex: 1;
  min-width: 0;
}}

"""
