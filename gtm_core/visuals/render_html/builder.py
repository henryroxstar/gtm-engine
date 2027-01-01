"""HTMLArtboardBuilder — layout compilation and block rendering for the CVE artboard.

PRD-101 PI-R4.1 Batch 6.7: split from the render_html.py monolith; method bodies
verbatim. build() delegates the document f-string to document_head + document_body
and concatenates the parts, producing the byte-identical pre-split document.
"""

from __future__ import annotations

import re
from typing import Any

from gtm_core.visuals.brand_embed import BrandEmbedder
from gtm_core.visuals.compiler import LayoutCompiler
from gtm_core.visuals.schema import (
    ContrastPairBlock,
    CVESpec,
    ScorecardGridBlock,
    StatCalloutBlock,
)

from .document_body import _render_body
from .document_head import _render_head
from .text import _format_editorial_text, sanitize_text

__all__ = [
    "HTMLArtboardBuilder",
]


class HTMLArtboardBuilder:
    """Compiles layout and generates a self-contained brand-locked HTML artboard."""

    def __init__(self, spec: CVESpec, embedder: BrandEmbedder | None = None) -> None:
        self.spec = spec
        self.embedder = embedder or BrandEmbedder(profile=spec.profile)
        self.compiler = LayoutCompiler(spec)
        self.compiled: dict[str, Any] = self.compiler.compile()
        self.scale_factor: float = self.compiled.get("scale_factor", 1.0)

    def _derive_eyebrow(self) -> str:
        has_scorecard = any(isinstance(b, ScorecardGridBlock) for b in self.spec.blocks)
        has_stat = any(isinstance(b, StatCalloutBlock) for b in self.spec.blocks)
        if has_scorecard and not has_stat:
            return "COMPETITIVE ARCHITECTURE // EXECUTIVE BATTLECARD"
        if has_stat and has_scorecard:
            return "EXECUTIVE BRIEFING // TELEMETRY & ARCHITECTURE"
        if has_stat:
            return "BENCHMARK TELEMETRY // VERIFIED METRICS"
        return "STRATEGIC ARCHITECTURE // EXECUTIVE BRIEF"

    def _synthesize_battlecard_stat(self, scorecard: ScorecardGridBlock) -> StatCalloutBlock:
        """Synthesize an executive summary stat strip for one-pager battlecards lacking a StatCallout."""
        total_rows = len(scorecard.rows)
        yours_count = sum(
            1
            for r in scorecard.rows
            if any(c.status.value in ("yours", "shipped") for c in r.cells)
        )
        return StatCalloutBlock(
            id="synthesized-battlecard-summary",
            value=f"{yours_count} / {total_rows}",
            label=f"Verified architectural advantage across {total_rows} core enterprise evaluation dimensions",
            delta="Full-Stack Coverage",
        )

    def _synthesize_scorecard_contrast(self, scorecard: ScorecardGridBlock) -> ContrastPairBlock:
        """Synthesize a 3-point contrast summary for 2-block portrait posters lacking a ContrastPair."""
        sample_rows = scorecard.rows[:3]
        left_pts = [
            f"Unverified {r.category.lower()} across multi-hop agent execution" for r in sample_rows
        ]
        right_pts = [r.cells[-1].text for r in sample_rows if r.cells]
        return ContrastPairBlock(
            id="synthesized-governance-contrast",
            left_title="Unscoped Runtime Exposure",
            left_points=left_pts or ["Static credentials without runtime attestation"],
            right_title="Verifiable Control Enforcement",
            right_points=right_pts or ["Cryptographic policy enforcement per agent run"],
        )

    def _render_exec_strip(self, scorecard: ScorecardGridBlock) -> str:
        """Render a 3-column architectural verification strip for tall A4 one-pagers."""
        cards_html: list[str] = []
        for idx, row in enumerate(scorecard.rows[:3], start=1):
            focal_text = row.cells[0].text if row.cells else ""
            cards_html.append(
                f'<div class="cve-exec-card">'
                f'<div class="cve-exec-kicker">0{idx} // VERIFIED PILLAR · {_format_editorial_text(row.category.upper())}</div>'
                f'<div class="cve-exec-body">{_format_editorial_text(focal_text)}</div>'
                f"</div>"
            )
        return f'<div class="cve-exec-strip">{"".join(cards_html)}</div>'

    def build(self) -> str:
        """Generate the complete self-contained HTML artboard string."""
        css = self.embedder.generate_embedded_css(theme=self.spec.theme)
        logo = self.embedder.get_logo_html(theme=self.spec.theme)
        colophon_domain = (
            self.embedder.get_colophon_domain()
            if hasattr(self.embedder, "get_colophon_domain")
            else ""
        )
        width = self.compiled["viewport"]["width"]
        height = self.compiled["viewport"]["height"]
        viewport_slug = re.sub(r"[^a-z0-9-]", "-", str(self.spec.viewport).lower())
        eyebrow = self._derive_eyebrow()

        effective_blocks = list(self.spec.blocks)
        has_stat = any(isinstance(b, StatCalloutBlock) for b in effective_blocks)
        has_contrast = any(isinstance(b, ContrastPairBlock) for b in effective_blocks)
        scorecard_block = next(
            (b for b in effective_blocks if isinstance(b, ScorecardGridBlock)), None
        )
        if viewport_slug == "onepager-pdf" and not has_stat and scorecard_block is not None:
            effective_blocks.insert(0, self._synthesize_battlecard_stat(scorecard_block))
        if (
            viewport_slug == "social-4x5"
            and len(effective_blocks) == 2
            and not has_contrast
            and scorecard_block is not None
        ):
            effective_blocks.append(self._synthesize_scorecard_contrast(scorecard_block))

        block_count = len(effective_blocks)
        font_scale = (
            1.0
            if (viewport_slug in ("social-4x5", "onepager-pdf") and len(self.spec.blocks) <= 2)
            else self.scale_factor
        )

        blocks_html: list[str] = []
        for block in effective_blocks:
            if isinstance(block, ScorecardGridBlock):
                blocks_html.append(self._render_scorecard(block, viewport_slug=viewport_slug))
            elif isinstance(block, StatCalloutBlock):
                blocks_html.append(self._render_stat(block, total_blocks=block_count))
            elif isinstance(block, ContrastPairBlock):
                blocks_html.append(self._render_contrast(block))

        if (
            viewport_slug == "onepager-pdf"
            and scorecard_block is not None
            and len(scorecard_block.rows) <= 5
        ):
            blocks_html.append(self._render_exec_strip(scorecard_block))

        footnotes_html = ""
        if self.spec.footnotes:
            fn_items = "".join(
                f'<li><span class="cve-fn-id">[{sanitize_text(fn.id)}]</span> {_format_editorial_text(fn.text)}</li>'
                for fn in self.spec.footnotes
            )
            footnotes_html = f'<ul class="cve-footnotes">{fn_items}</ul>'
        else:
            footnotes_html = (
                '<div class="cve-footnotes cve-footnotes-empty">'
                "<span>VERIFIED ARCHITECTURE SPECIFICATION // FIELD ENABLEMENT EDITION</span>"
                "</div>"
            )

        domain_html = (
            f'<div class="cve-colophon-domain">{sanitize_text(colophon_domain)}</div>'
            if colophon_domain
            else f'<div class="cve-colophon-domain">{sanitize_text(self.spec.profile.upper())}</div>'
        )

        subtitle_html = (
            f'<p class="cve-subtitle">{_format_editorial_text(self.spec.subtitle)}</p>'
            if self.spec.subtitle
            else ""
        )

        ds_policy = getattr(self.embedder, "get_design_system_policy", dict)()
        motion_policy = getattr(self.embedder, "get_motion_policy", dict)()
        typekit_link = getattr(self.embedder, "get_typekit_link_html", lambda: "")()
        typekit_head = f"\n{typekit_link}" if typekit_link else ""
        is_glass_hairline = str(ds_policy.get("panel_style") or "") == "glass-hairline"
        glow_on_focal = bool(motion_policy.get("glow_on_focal", True))

        body_bg_image, body_bg_size, body_bg_pos, eyebrow_dot_shadow = (
            (
                "var(--cve-bg-plate, none),\n"
                "    radial-gradient(circle at 85% 15%, rgba(52, 100, 253, 0.14) 0%, transparent 50%),\n"
                "    radial-gradient(circle at 15% 85%, rgba(114, 245, 250, 0.05) 0%, transparent 45%)",
                "cover, 100% 100%, 100% 100%",
                "center, center, center",
                "0 0 10px var(--cve-canvas-accent, var(--cve-primary))",
            )
            if glow_on_focal
            else ("var(--cve-bg-plate, none)", "cover", "center", "none")
        )

        (
            stat_card_bg,
            stat_card_border,
            stat_card_shadow,
            scorecard_bg,
            scorecard_border,
            scorecard_shadow,
            contrast_left_bg,
            contrast_left_border,
            contrast_right_bg,
            contrast_right_border,
            contrast_right_shadow,
            th_focal_bg,
            td_focal_bg,
        ) = (
            (
                "var(--cve-panel-bg, rgba(244, 246, 251, 0.03))",
                "1px solid var(--cve-panel-border, rgba(244, 246, 251, 0.12))",
                "none",
                "var(--cve-panel-bg, rgba(244, 246, 251, 0.03))",
                "1px solid var(--cve-panel-border, rgba(244, 246, 251, 0.12))",
                "none",
                "var(--cve-panel-bg, rgba(244, 246, 251, 0.03))",
                "1px solid var(--cve-panel-border, rgba(244, 246, 251, 0.12))",
                "var(--cve-panel-bg, rgba(244, 246, 251, 0.03))",
                "1px solid var(--cve-panel-border, rgba(244, 246, 251, 0.12))",
                "none",
                "rgba(52, 100, 253, 0.08)",
                "rgba(52, 100, 253, 0.04)",
            )
            if is_glass_hairline
            else (
                "linear-gradient(135deg, rgba(52, 100, 253, 0.15) 0%, rgba(27, 37, 58, 0.72) 100%)",
                "1px solid rgba(114, 245, 250, 0.24)",
                "0 10px 28px rgba(0, 0, 0, 0.20)",
                "rgba(27, 37, 58, 0.54)",
                "1px solid var(--cve-rule, rgba(196, 207, 238, 0.18))",
                "0 12px 30px rgba(0, 0, 0, 0.20)",
                "rgba(10, 24, 42, 0.58)",
                "1px solid var(--cve-rule, rgba(196, 207, 238, 0.16))",
                "linear-gradient(160deg, rgba(52, 100, 253, 0.15) 0%, rgba(27, 37, 58, 0.72) 100%)",
                "1px solid rgba(114, 245, 250, 0.26)",
                "0 12px 30px rgba(0, 0, 0, 0.22)",
                "rgba(52, 100, 253, 0.20)",
                "rgba(52, 100, 253, 0.09)",
            )
        )

        return _render_head(
            css=css,
            typekit_head=typekit_head,
            font_scale=font_scale,
            width=width,
            height=height,
            body_bg_image=body_bg_image,
            body_bg_size=body_bg_size,
            body_bg_pos=body_bg_pos,
            eyebrow_dot_shadow=eyebrow_dot_shadow,
            stat_card_bg=stat_card_bg,
            stat_card_border=stat_card_border,
            stat_card_shadow=stat_card_shadow,
            scorecard_bg=scorecard_bg,
            scorecard_border=scorecard_border,
            scorecard_shadow=scorecard_shadow,
            th_focal_bg=th_focal_bg,
            td_focal_bg=td_focal_bg,
        ) + _render_body(
            font_scale=font_scale,
            contrast_left_bg=contrast_left_bg,
            contrast_left_border=contrast_left_border,
            contrast_right_bg=contrast_right_bg,
            contrast_right_border=contrast_right_border,
            contrast_right_shadow=contrast_right_shadow,
            viewport_slug=viewport_slug,
            block_count=block_count,
            eyebrow=eyebrow,
            title=self.spec.title,
            subtitle_html=subtitle_html,
            logo=logo,
            blocks_html=blocks_html,
            footnotes_html=footnotes_html,
            domain_html=domain_html,
        )

    def _render_category_cell(self, category: str, row_idx: int) -> str:
        """Render Column 1 category cell with stacked monospace kicker and flush-left title."""
        if " · " in category:
            kicker, title = category.split(" · ", 1)
            kicker_html = _format_editorial_text(kicker.strip())
            title_html = _format_editorial_text(title.strip())
        else:
            kicker_html = f"0{row_idx} // DIMENSION"
            title_html = _format_editorial_text(category.strip())
        return (
            f'<td class="cve-td-category">'
            f'<div class="cve-cat-stack">'
            f'<span class="cve-cat-kicker">{kicker_html}</span>'
            f'<strong class="cve-cat-title">{title_html}</strong>'
            f"</div>"
            f"</td>"
        )

    def _render_scorecard(self, block: ScorecardGridBlock, viewport_slug: str = "") -> str:
        max_cells = max((len(r.cells) for r in block.rows), default=0)
        # Ensure column headers align with [category_col, *cell_cols]
        if len(block.columns) == max_cells and max_cells > 0:
            col_headers = ["Stage / Dimension", *block.columns]
        else:
            col_headers = list(block.columns)

        # Identify which cell column (0-indexed among row.cells) is the focal ("ours" / "now") column
        focal_cell_idx: int | None = None
        if max_cells > 0:
            best_score = -1
            for c_idx in range(max_cells):
                header_text = (
                    col_headers[c_idx + 1].lower() if (c_idx + 1) < len(col_headers) else ""
                )
                score = 0
                if any(
                    kw in header_text for kw in ("ours", "now", "focal", "target", "mockplatform")
                ):
                    score += 3
                for r in block.rows:
                    if c_idx < len(r.cells) and r.cells[c_idx].status.value in ("yours", "shipped"):
                        score += 2
                if score > best_score and score > 0:
                    best_score = score
                    focal_cell_idx = c_idx

        th_parts: list[str] = []
        for idx, col_name in enumerate(col_headers):
            if idx == 0:
                th_parts.append(
                    f'<th class="cve-col-category">{_format_editorial_text(col_name)}</th>'
                )
            elif focal_cell_idx is not None and (idx - 1) == focal_cell_idx:
                th_parts.append(
                    f'<th class="cve-col-focal">{_format_editorial_text(col_name)}</th>'
                )
            else:
                th_parts.append(f"<th>{_format_editorial_text(col_name)}</th>")

        trs: list[str] = []
        for row_idx, row in enumerate(block.rows, start=1):
            tds = [self._render_category_cell(row.category, row_idx)]
            for c_idx, cell in enumerate(row.cells):
                fn = (
                    f' <sup class="cve-fn-id">[{sanitize_text(cell.footnote_ref)}]</sup>'
                    if cell.footnote_ref
                    else ""
                )
                pill = f'<span class="cve-pill cve-pill-{cell.status.value}">{cell.status.value}</span>'
                td_cls = ' class="cve-td-focal"' if c_idx == focal_cell_idx else ""
                tds.append(
                    f"<td{td_cls}>"
                    f'<div class="cve-cell-inner">'
                    f'<span class="cve-cell-text">{_format_editorial_text(cell.text)}{fn}</span>'
                    f"{pill}"
                    f"</div>"
                    f"</td>"
                )
            trs.append(f"<tr>{''.join(tds)}</tr>")
        panel_bar = (
            '<div class="cve-panel-bar">'
            "<span>SECTION 01 // ARCHITECTURAL CAPABILITY MATRIX</span>"
            f'<span class="cve-panel-bar-right">{len(block.rows)} EVALUATED DIMENSIONS</span>'
            "</div>"
            if viewport_slug == "onepager-pdf"
            else ""
        )
        return (
            f'<div class="cve-panel-scorecard">'
            f"{panel_bar}"
            f'<table class="cve-scorecard-table">'
            f"<thead><tr>{''.join(th_parts)}</tr></thead>"
            f"<tbody>{''.join(trs)}</tbody>"
            f"</table>"
            f"</div>"
        )

    def _render_stat(self, block: StatCalloutBlock, total_blocks: int = 1) -> str:
        fn = (
            f' <sup class="cve-fn-id">[{sanitize_text(block.footnote_ref)}]</sup>'
            if block.footnote_ref
            else ""
        )
        delta_html = (
            f'<div class="cve-stat-delta-col"><div class="cve-stat-delta">{_format_editorial_text(block.delta)}</div></div>'
            if block.delta
            else ""
        )
        single_cls = " cve-stat-card-single" if total_blocks == 1 else ""
        return (
            f'<div class="cve-stat-card{single_cls}">\n'
            f'  <div class="cve-stat-value-col"><div class="cve-stat-value">{_format_editorial_text(block.value)}</div></div>\n'
            f'  <div class="cve-stat-center">\n'
            f'    <div class="cve-stat-kicker">VERIFIED ARCHITECTURE METRIC</div>\n'
            f'    <div class="cve-stat-label">{_format_editorial_text(block.label)}{fn}</div>\n'
            f"  </div>\n"
            f"  {delta_html}\n"
            f"</div>"
        )

    def _render_contrast(self, block: ContrastPairBlock) -> str:
        left_lis = "".join(
            f'<li class="cve-contrast-item">'
            f'<span class="cve-marker-left">×</span>'
            f"<span>{_format_editorial_text(p)}</span>"
            f"</li>"
            for p in block.left_points
        )
        right_lis = "".join(
            f'<li class="cve-contrast-item">'
            f'<span class="cve-marker-right">✓</span>'
            f"<span>{_format_editorial_text(p)}</span>"
            f"</li>"
            for p in block.right_points
        )
        return (
            f'<div class="cve-contrast-pair">\n'
            f'  <div class="cve-contrast-card cve-contrast-left">\n'
            f'    <div class="cve-contrast-header">\n'
            f'      <h3 class="cve-contrast-title">{_format_editorial_text(block.left_title)}</h3>\n'
            f'      <span class="cve-contrast-tag">BASELINE / RISK</span>\n'
            f"    </div>\n"
            f'    <ul class="cve-contrast-list">{left_lis}</ul>\n'
            f"  </div>\n"
            f'  <div class="cve-contrast-card cve-contrast-right">\n'
            f'    <div class="cve-contrast-header">\n'
            f'      <h3 class="cve-contrast-title">{_format_editorial_text(block.right_title)}</h3>\n'
            f'      <span class="cve-contrast-tag">TARGET ARCHITECTURE</span>\n'
            f"    </div>\n"
            f'    <ul class="cve-contrast-list">{right_lis}</ul>\n'
            f"  </div>\n"
            f"</div>"
        )
