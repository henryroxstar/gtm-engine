"""HTML artboard document template, part B: pill/contrast/footer/viewport CSS and body markup.

PRD-101 PI-R4.1 Batch 6.7: the pre-split render_html.py build() f-string, lines 601-1001,
verbatim except ``self.spec.title`` which arrives as the ``title`` parameter.
"""

from __future__ import annotations

from .text import _format_editorial_text, sanitize_text

__all__ = ["_render_body"]


def _render_body(
    *,
    font_scale: float,
    contrast_left_bg: str,
    contrast_left_border: str,
    contrast_right_bg: str,
    contrast_right_border: str,
    contrast_right_shadow: str,
    viewport_slug: str,
    block_count: int,
    eyebrow: str,
    title: str,
    subtitle_html: str,
    logo: str,
    blocks_html: list[str],
    footnotes_html: str,
    domain_html: str,
) -> str:
    """Render the status-badge CSS through the closing </html> (template part B)."""
    return f"""/* Fixed-Width Monospace Status Badges */
.cve-pill {{
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 72px;
  padding: 4px 8px;
  border-radius: 4px;
  font-family: var(--cve-font-mono, monospace);
  font-size: calc(10px * var(--cve-font-scale, {font_scale}));
  font-weight: 600;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  text-align: center;
  flex-shrink: 0;
}}
.cve-pill-yours {{
  background: #000000;
  color: #26D07C;
  border: 1.4px solid #26D07C;
}}
.cve-pill-shipped {{
  background: #000000;
  color: #26D07C;
  border: 1.4px solid #26D07C;
}}
.cve-pill-partial {{
  background: #000000;
  color: #FBBF24;
  border: 1.4px solid #FBBF24;
}}
.cve-pill-scoped {{
  background: #000000;
  color: #9AA3B2;
  border: 1.4px solid rgba(244, 246, 251, 0.24);
}}

/* Asymmetric Agency Contrast Pair Block — flush-left rows matching ScorecardGrid padding */
.cve-contrast-pair {{
  flex: 0.95;
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 24px;
  align-items: stretch;
}}
.cve-contrast-card {{
  border-radius: 10px;
  overflow: hidden;
  display: flex;
  flex-direction: column;
}}
.cve-contrast-left {{
  background: {contrast_left_bg};
  border: {contrast_left_border};
  border-top: 2px solid rgba(154, 163, 178, 0.35);
}}
.cve-contrast-right {{
  background: {contrast_right_bg};
  border: {contrast_right_border};
  border-top: 2px solid var(--cve-canvas-accent, var(--cve-primary));
  box-shadow: {contrast_right_shadow};
}}
.cve-contrast-header {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 14px var(--cve-cell-pad-x);
  background: rgba(10, 24, 42, 0.55);
  border-bottom: 1px solid var(--cve-rule, rgba(196, 207, 238, 0.16));
  flex-shrink: 0;
}}
.cve-contrast-title {{
  font-size: calc(15.5px * var(--cve-font-scale, {font_scale}));
  font-weight: 600;
  letter-spacing: -0.01em;
}}
.cve-contrast-left .cve-contrast-title {{
  color: var(--cve-muted, #C4CFEE);
}}
.cve-contrast-right .cve-contrast-title {{
  color: var(--cve-fg);
}}
.cve-contrast-tag {{
  font-family: var(--cve-font-mono, monospace);
  font-size: calc(10px * var(--cve-font-scale, {font_scale}));
  letter-spacing: 0.10em;
  text-transform: uppercase;
  padding: 3px 8px;
  border-radius: 4px;
  white-space: nowrap;
  flex-shrink: 0;
}}
.cve-contrast-left .cve-contrast-tag {{
  color: #FDA4AF;
  background: rgba(244, 63, 94, 0.12);
  border: 1px solid rgba(244, 63, 94, 0.24);
}}
.cve-contrast-right .cve-contrast-tag {{
  color: var(--cve-canvas-accent, #72F5FA);
  background: rgba(52, 100, 253, 0.22);
  border: 1px solid rgba(114, 245, 250, 0.32);
}}
.cve-contrast-list {{
  list-style: none;
  display: flex;
  flex-direction: column;
  flex: 1;
}}
.cve-contrast-item {{
  flex: 1;
  display: flex;
  align-items: center;
  gap: 14px;
  font-size: calc(15px * var(--cve-font-scale, {font_scale}));
  line-height: 1.38;
  padding: 12px var(--cve-cell-pad-x);
  border-bottom: 1px solid var(--cve-rule, rgba(196, 207, 238, 0.10));
}}
.cve-contrast-item:last-child {{
  border-bottom: none;
}}
.cve-contrast-left .cve-contrast-item {{
  color: var(--cve-muted, #C4CFEE);
}}
.cve-contrast-right .cve-contrast-item {{
  color: var(--cve-fg);
  font-weight: 500;
}}
.cve-marker-left,
.cve-marker-right {{
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
  border-radius: 4px;
  font-family: var(--cve-font-mono, monospace);
  font-size: calc(11px * var(--cve-font-scale, {font_scale}));
  font-weight: 600;
  flex-shrink: 0;
}}
.cve-marker-left {{
  color: #FB7185;
  background: rgba(244, 63, 94, 0.14);
  border: 1px solid rgba(244, 63, 94, 0.26);
}}
.cve-marker-right {{
  color: var(--cve-canvas-accent, #72F5FA);
  background: rgba(52, 100, 253, 0.22);
  border: 1px solid rgba(114, 245, 250, 0.32);
}}

/* Editorial Colophon Footer */
.cve-footer {{
  margin-top: var(--cve-section-gap);
  padding-top: 12px;
  border-top: 1px solid var(--cve-rule, rgba(196, 207, 238, 0.16));
  display: flex;
  justify-content: space-between;
  align-items: flex-end;
  gap: 24px;
  flex-shrink: 0;
}}
.cve-footnotes {{
  font-size: calc(11px * var(--cve-font-scale, {font_scale}));
  color: var(--cve-muted, var(--cve-fg));
  opacity: 0.80;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 3px;
  line-height: 1.35;
}}
.cve-fn-id {{
  font-family: var(--cve-font-mono, monospace);
  color: var(--cve-canvas-accent, var(--cve-primary));
  margin-right: 6px;
}}
.cve-colophon-domain {{
  font-family: var(--cve-font-mono, monospace);
  font-size: calc(11px * var(--cve-font-scale, {font_scale}));
  letter-spacing: 0.12em;
  text-transform: uppercase;
  color: var(--cve-canvas-accent, var(--cve-muted));
  white-space: nowrap;
  opacity: 0.88;
}}

/* Portrait Social 4x5 (1080x1350) Rhythm Overrides */
.cve-artboard[data-viewport="social-4x5"] {{
  --cve-col1-width: 28%;
  --cve-cell-pad-x: 22px;
  --cve-section-gap: 22px;
  padding: 46px 52px 38px 52px;
}}
.cve-artboard[data-viewport="social-4x5"] .cve-title {{
  font-size: calc(36px * var(--cve-font-scale, {font_scale}));
}}
.cve-artboard[data-viewport="social-4x5"] .cve-subtitle {{
  font-size: calc(16px * var(--cve-font-scale, {font_scale}));
}}
.cve-artboard[data-viewport="social-4x5"] .cve-stat-value-col,
.cve-artboard[data-viewport="social-4x5"] .cve-stat-center,
.cve-artboard[data-viewport="social-4x5"] .cve-stat-delta-col {{
  padding-top: 24px;
  padding-bottom: 24px;
}}
.cve-artboard[data-viewport="social-4x5"] .cve-scorecard-table th {{
  padding: 16px var(--cve-cell-pad-x);
}}
.cve-artboard[data-viewport="social-4x5"] .cve-scorecard-table td {{
  padding: 18px var(--cve-cell-pad-x);
  font-size: calc(15.5px * var(--cve-font-scale, {font_scale}));
}}
.cve-artboard[data-viewport="social-4x5"] .cve-contrast-header {{
  padding: 16px var(--cve-cell-pad-x);
}}
.cve-artboard[data-viewport="social-4x5"] .cve-contrast-item {{
  padding: 14px var(--cve-cell-pad-x);
  font-size: calc(15px * var(--cve-font-scale, {font_scale}));
}}

/* Portrait Social 4x5 with 2 Blocks (e.g. StatCallout + ScorecardGrid) */
.cve-artboard[data-viewport="social-4x5"][data-blocks="2"] {{
  --cve-section-gap: 28px;
  padding: 54px 56px 44px 56px;
}}
.cve-artboard[data-viewport="social-4x5"][data-blocks="2"] .cve-header {{
  padding-bottom: 24px;
}}
.cve-artboard[data-viewport="social-4x5"][data-blocks="2"] .cve-title {{
  font-size: 42px;
}}
.cve-artboard[data-viewport="social-4x5"][data-blocks="2"] .cve-subtitle {{
  font-size: 18.5px;
}}
.cve-artboard[data-viewport="social-4x5"][data-blocks="2"] .cve-stat-value-col,
.cve-artboard[data-viewport="social-4x5"][data-blocks="2"] .cve-stat-center,
.cve-artboard[data-viewport="social-4x5"][data-blocks="2"] .cve-stat-delta-col {{
  padding-top: 34px;
  padding-bottom: 34px;
}}
.cve-artboard[data-viewport="social-4x5"][data-blocks="2"] .cve-stat-value {{
  font-size: 62px;
}}
.cve-artboard[data-viewport="social-4x5"][data-blocks="2"] .cve-stat-label {{
  font-size: 19px;
}}
.cve-artboard[data-viewport="social-4x5"][data-blocks="2"] .cve-scorecard-table th {{
  padding: 22px var(--cve-cell-pad-x);
  font-size: 13px;
}}
.cve-artboard[data-viewport="social-4x5"][data-blocks="2"] .cve-scorecard-table td {{
  padding: 28px var(--cve-cell-pad-x);
  font-size: 19px;
  line-height: 1.45;
}}
.cve-artboard[data-viewport="social-4x5"][data-blocks="2"] .cve-cat-kicker {{
  font-size: 11.5px;
}}
.cve-artboard[data-viewport="social-4x5"][data-blocks="2"] .cve-cat-title {{
  font-size: 20px;
}}

/* Portrait Executive One-Pager (1240x1754) Rhythm Overrides */
.cve-artboard[data-viewport="onepager-pdf"] {{
  --cve-col1-width: 26%;
  --cve-cell-pad-x: 28px;
  --cve-section-gap: 24px;
  padding: 54px 64px 44px 64px;
}}
.cve-artboard[data-viewport="onepager-pdf"] .cve-header {{
  padding-bottom: 22px;
}}
.cve-artboard[data-viewport="onepager-pdf"] .cve-logo svg {{
  height: 38px;
}}
.cve-artboard[data-viewport="onepager-pdf"] .cve-title {{
  font-size: calc(44px * var(--cve-font-scale, {font_scale}));
  line-height: 1.12;
}}
.cve-artboard[data-viewport="onepager-pdf"] .cve-subtitle {{
  font-size: calc(18.5px * var(--cve-font-scale, {font_scale}));
}}
.cve-artboard[data-viewport="onepager-pdf"] .cve-stat-value-col,
.cve-artboard[data-viewport="onepager-pdf"] .cve-stat-center,
.cve-artboard[data-viewport="onepager-pdf"] .cve-stat-delta-col {{
  padding-top: 26px;
  padding-bottom: 26px;
}}
.cve-artboard[data-viewport="onepager-pdf"] .cve-stat-value {{
  font-size: calc(56px * var(--cve-font-scale, {font_scale}));
}}
.cve-artboard[data-viewport="onepager-pdf"] .cve-stat-label {{
  font-size: calc(18.5px * var(--cve-font-scale, {font_scale}));
}}
.cve-artboard[data-viewport="onepager-pdf"] .cve-panel-scorecard {{
  flex: 1.25;
}}
.cve-panel-bar {{
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 13px var(--cve-cell-pad-x);
  background: rgba(10, 24, 42, 0.85);
  border-bottom: 1px solid var(--cve-rule, rgba(196, 207, 238, 0.18));
  font-family: var(--cve-font-mono, monospace);
  font-size: 11px;
  letter-spacing: 0.12em;
  text-transform: uppercase;
  color: var(--cve-canvas-accent, #72F5FA);
  flex-shrink: 0;
}}
.cve-panel-bar-right {{
  color: var(--cve-muted, #C4CFEE);
  opacity: 0.85;
}}
.cve-artboard[data-viewport="onepager-pdf"] .cve-scorecard-table th {{
  padding: 18px var(--cve-cell-pad-x);
  font-size: calc(12.5px * var(--cve-font-scale, {font_scale}));
}}
.cve-artboard[data-viewport="onepager-pdf"] .cve-scorecard-table td {{
  padding: 20px var(--cve-cell-pad-x);
  font-size: calc(17.5px * var(--cve-font-scale, {font_scale}));
  line-height: 1.42;
}}
.cve-artboard[data-viewport="onepager-pdf"] .cve-cat-kicker {{
  font-size: calc(11px * var(--cve-font-scale, {font_scale}));
}}
.cve-artboard[data-viewport="onepager-pdf"] .cve-cat-title {{
  font-size: calc(18.5px * var(--cve-font-scale, {font_scale}));
}}
.cve-artboard[data-viewport="onepager-pdf"] .cve-contrast-pair {{
  flex: 0.72;
}}
.cve-artboard[data-viewport="onepager-pdf"] .cve-contrast-header {{
  padding: 16px var(--cve-cell-pad-x);
}}
.cve-artboard[data-viewport="onepager-pdf"] .cve-contrast-title {{
  font-size: calc(18px * var(--cve-font-scale, {font_scale}));
}}
.cve-artboard[data-viewport="onepager-pdf"] .cve-contrast-item {{
  font-size: calc(17px * var(--cve-font-scale, {font_scale}));
  padding: 16px var(--cve-cell-pad-x);
  line-height: 1.42;
}}
.cve-exec-strip {{
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 20px;
  flex-shrink: 0;
}}
.cve-exec-card {{
  background: rgba(10, 24, 42, 0.56);
  border: 1px solid var(--cve-rule, rgba(196, 207, 238, 0.16));
  border-top: 2px solid var(--cve-canvas-accent, var(--cve-primary));
  border-radius: 10px;
  padding: 18px var(--cve-cell-pad-x);
  display: flex;
  flex-direction: column;
  gap: 8px;
}}
.cve-exec-kicker {{
  font-family: var(--cve-font-mono, monospace);
  font-size: 10.5px;
  letter-spacing: 0.10em;
  text-transform: uppercase;
  color: var(--cve-canvas-accent, #72F5FA);
}}
.cve-exec-body {{
  font-size: 15.5px;
  font-weight: 500;
  color: var(--cve-fg);
  line-height: 1.38;
}}
</style>
</head>
<body>
<div class="cve-artboard" data-viewport="{viewport_slug}" data-blocks="{block_count}">
  <div class="cve-header">
    <div class="cve-header-main">
      <div class="cve-eyebrow">
        <span class="cve-eyebrow-dot"></span>
        <span>{sanitize_text(eyebrow)}</span>
      </div>
      <h1 class="cve-title">{_format_editorial_text(title)}</h1>
      {subtitle_html}
    </div>
    {logo}
  </div>
  <div class="cve-body">
    {"".join(blocks_html)}
  </div>
  <div class="cve-footer">
    {footnotes_html}
    {domain_html}
  </div>
</div>
</body>
</html>"""
