#!/usr/bin/env python3
"""Mode A (.pptx) deck builder and DeckCanvas helper for the build-deck skill.

Provides both:
  1. A reusable ``DeckCanvas`` class with auto-fitted titles, card collision prevention,
     dedicated single-line clickable URLs, automatic separation of seller-only prep notes
     from customer-visible PowerPoint speaker notes, and ``<p:notesMasterIdLst>`` XML repair.
  2. A CLI that renders a declarative JSON spec into a finished ``.pptx`` + ``deck-prep-notes.md``.

Usage:
    uv run python plugin/skills/build-deck/scripts/render_deck_pptx.py <spec.json> <out.pptx> [--prep-notes <prep-notes.md>]
"""

from __future__ import annotations

import argparse
import json
import math
import re
import zipfile
from pathlib import Path
from typing import Any

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

_SELLER_LINE_RE = re.compile(
    r"^\s*(?:SPEAKER\s*NOTES\s*:|SAY,\s*don't\s*print\s*:|⛔|⚠️|PRECEDENT\s*:|INTERNAL\s*:)",
    re.IGNORECASE,
)


def _rgb(hex_str: str) -> RGBColor:
    h = hex_str.lstrip("#")
    return RGBColor(int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _estimate_title_lines(title: str, font_pt: float, width_in: float = 12.1) -> int:
    chars_per_line = max(20, int((width_in * 72.0) / (font_pt * 0.56)))
    return max(1, math.ceil(len(title.strip()) / chars_per_line))


def sanitize_speaker_notes(raw_notes: str) -> tuple[str, list[str]]:
    """Split raw notes into (customer_safe_pptx_notes, seller_only_prep_lines)."""
    customer_lines: list[str] = []
    seller_lines: list[str] = []
    for line in raw_notes.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if _SELLER_LINE_RE.match(stripped):
            if not stripped.upper().startswith("SPEAKER NOTES:"):
                seller_lines.append(stripped)
            # If the line is "SAY, don't print: <talk track>", keep the clean talk track in pptx notes
            if stripped.lower().startswith("say, don't print:"):
                clean = stripped.split(":", 1)[1].strip()
                if clean and not _SELLER_LINE_RE.match(clean):
                    customer_lines.append(clean)
        else:
            customer_lines.append(stripped)
    return "\n\n".join(customer_lines), seller_lines


def fix_notes_master_id_lst(pptx_path: Path) -> None:
    """Ensure ppt/presentation.xml declares <p:notesMasterIdLst> when notesMaster1.xml exists."""
    tmp_path = pptx_path.with_suffix(".pptx.tmp")
    with zipfile.ZipFile(pptx_path, "r") as zin:
        names = set(zin.namelist())
        if "ppt/notesMasters/notesMaster1.xml" not in names:
            return
        rels_xml = zin.read("ppt/_rels/presentation.xml.rels").decode("utf-8")
        m = re.search(r'Id="(rId\d+)"[^>]+notesMaster', rels_xml)
        if not m:
            return
        rid = m.group(1)
        pres_xml = zin.read("ppt/presentation.xml").decode("utf-8")
        if "<p:notesMasterIdLst>" in pres_xml:
            return
        tag = f'<p:notesMasterIdLst><p:notesMasterId r:id="{rid}"/></p:notesMasterIdLst>'
        patched = pres_xml.replace("</p:sldMasterIdLst>", f"</p:sldMasterIdLst>{tag}", 1)
        with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                data = zin.read(item.filename)
                if item.filename == "ppt/presentation.xml":
                    data = patched.encode("utf-8")
                zout.writestr(item, data)
    tmp_path.replace(pptx_path)


class DeckCanvas:
    """Brand-aware 16:9 PowerPoint canvas with automatic layout & note hygiene."""

    def __init__(self, palette: dict[str, str] | None = None, font_family: str = "Calibri") -> None:
        self.prs = Presentation()
        self.prs.slide_width = Inches(13.333)
        self.prs.slide_height = Inches(7.5)
        self.blank = self.prs.slide_layouts[6]
        self.font = font_family
        pal = palette or {}
        self.c_canvas = _rgb(pal.get("canvas", "#050A24"))
        self.c_primary = _rgb(pal.get("primary", "#1036FF"))
        self.c_accent = _rgb(pal.get("accent", "#67FAFD"))
        self.c_light_bg = _rgb(pal.get("light_bg", "#F4F6FB"))
        self.c_white = _rgb("#FFFFFF")
        self.c_ink = _rgb(pal.get("ink", "#0A1338"))
        self.c_muted = _rgb(pal.get("muted", "#4A5578"))
        self.c_border = _rgb(pal.get("border", "#D8E0F0"))
        self.prep_notes: list[tuple[int, str, list[str], str]] = []
        self._slide_Titles: dict[int, str] = {}

    def rect(
        self,
        slide: Any,
        x: float,
        y: float,
        w: float,
        h: float,
        fill: RGBColor,
        line: RGBColor | None = None,
        line_pt: float = 1.0,
    ) -> Any:
        sh = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(x), Inches(y), Inches(w), Inches(h))
        sh.fill.solid()
        sh.fill.fore_color.rgb = fill
        if line:
            sh.line.color.rgb = line
            sh.line.width = Pt(line_pt)
        else:
            sh.line.fill.background()
        return sh

    def text_box(
        self,
        slide: Any,
        x: float,
        y: float,
        w: float,
        h: float,
        text: str,
        *,
        size: float = 12,
        color: RGBColor | None = None,
        bold: bool = False,
        align: Any = PP_ALIGN.LEFT,
        url: str | None = None,
    ) -> Any:
        tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
        tf = tb.text_frame
        tf.word_wrap = True
        tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = Inches(0.02)
        p = tf.paragraphs[0]
        p.alignment = align
        r = p.add_run()
        r.text = text
        r.font.name = self.font
        r.font.size = Pt(size)
        r.font.bold = bold
        r.font.color.rgb = color or self.c_ink
        if url:
            r.hyperlink.address = url
        return tb

    def cover_slide(
        self,
        eyebrow: str,
        title: str,
        subtitle: str,
        byline: str,
        notes_text: str = "",
    ) -> Any:
        s = self.prs.slides.add_slide(self.blank)
        idx = len(self.prs.slides)
        self._slide_Titles[idx] = title
        self.rect(s, 0, 0, 13.333, 7.5, self.c_canvas)
        self.rect(s, 0, 0, 0.18, 7.5, self.c_primary)
        self.text_box(
            s, 0.8, 1.1, 11.5, 0.4, eyebrow.upper(), size=11, color=self.c_accent, bold=True
        )
        title_pt = 36 if len(title) <= 55 else (30 if len(title) <= 80 else 26)
        self.text_box(s, 0.8, 1.65, 11.5, 1.8, title, size=title_pt, color=self.c_white, bold=True)
        self.text_box(s, 0.8, 3.65, 11.0, 1.2, subtitle, size=16, color=self.c_light_bg)
        self.rect(s, 0.8, 6.2, 11.7, 0.02, self.c_primary)
        self.text_box(s, 0.8, 6.4, 11.5, 0.4, byline, size=11, color=self.c_accent, bold=True)
        if notes_text:
            self.notes(s, notes_text)
        return s

    def content_slide(
        self,
        eyebrow: str,
        title: str,
        source: str,
        *,
        dark: bool = False,
        notes_text: str = "",
    ) -> tuple[Any, float]:
        """Add a standard content slide and return ``(slide, safe_content_top_y)``."""
        s = self.prs.slides.add_slide(self.blank)
        idx = len(self.prs.slides)
        self._slide_Titles[idx] = title
        bg = self.c_canvas if dark else self.c_light_bg
        fg = self.c_white if dark else self.c_ink
        eyebrow_col = self.c_accent if dark else self.c_primary
        src_col = self.c_light_bg if dark else self.c_muted
        self.rect(s, 0, 0, 13.333, 7.5, bg)
        self.rect(s, 0, 0, 13.333, 0.08, self.c_primary)
        self.text_box(
            s, 0.6, 0.25, 12.1, 0.3, eyebrow.upper(), size=10, color=eyebrow_col, bold=True
        )
        title_pt = 28 if len(title) <= 48 else (24 if len(title) <= 68 else 20)
        lines = _estimate_title_lines(title, title_pt, 12.1)
        title_h = max(0.52, lines * (title_pt * 1.28 / 72.0))
        self.text_box(s, 0.6, 0.56, 12.1, title_h, title, size=title_pt, color=fg, bold=True)
        safe_top_y = round(max(1.38, 0.56 + title_h + 0.14), 2)
        if source:
            self.text_box(s, 0.6, 7.08, 12.1, 0.3, f"Sources: {source}", size=8.5, color=src_col)
        if notes_text:
            self.notes(s, notes_text)
        return s, safe_top_y

    def card(
        self,
        slide: Any,
        x: float,
        y: float,
        w: float,
        h: float,
        header: str,
        bullets: list[str],
        *,
        badge: str = "",
        url: str = "",
        accent: RGBColor | None = None,
    ) -> Any:
        bar_col = accent or self.c_primary
        self.rect(slide, x, y, w, h, self.c_white, line=self.c_border, line_pt=1.0)
        self.rect(slide, x, y, w, 0.07, bar_col)
        cur_y = y + 0.14
        if badge:
            self.text_box(
                slide,
                x + 0.18,
                cur_y,
                w - 0.36,
                0.24,
                badge.upper(),
                size=8.5,
                color=bar_col,
                bold=True,
            )
            cur_y += 0.24
        self.text_box(
            slide, x + 0.18, cur_y, w - 0.36, 0.42, header, size=13, color=self.c_ink, bold=True
        )
        cur_y += 0.44
        body_h = max(0.4, (y + h) - cur_y - (0.36 if url else 0.12))
        tb = slide.shapes.add_textbox(
            Inches(x + 0.18), Inches(cur_y), Inches(w - 0.36), Inches(body_h)
        )
        tf = tb.text_frame
        tf.word_wrap = True
        tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = Inches(0.02)
        for i, b in enumerate(bullets):
            p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            p.space_after = Pt(4)
            r = p.add_run()
            r.text = f"• {b}"
            r.font.name = self.font
            r.font.size = Pt(10.5)
            r.font.color.rgb = self.c_ink
        if url:
            clean_url = url.replace("https://", "").replace("http://", "").rstrip("/")
            full_url = url if url.startswith("http") else f"https://{url}"
            self.text_box(
                slide,
                x + 0.18,
                y + h - 0.32,
                w - 0.36,
                0.24,
                clean_url,
                size=8.5,
                color=self.c_primary,
                bold=True,
                url=full_url,
            )

    def ask_box(self, slide: Any, question: str, *, y: float = 6.32) -> None:
        self.rect(slide, 0.6, y, 12.133, 0.64, self.c_canvas, line=self.c_primary, line_pt=1.2)
        self.rect(slide, 0.6, y, 0.95, 0.64, self.c_primary)
        tb = slide.shapes.add_textbox(Inches(0.6), Inches(y), Inches(0.95), Inches(0.64))
        tb.text_frame.vertical_anchor = MSO_ANCHOR.MIDDLE
        p = tb.text_frame.paragraphs[0]
        p.alignment = PP_ALIGN.CENTER
        r = p.add_run()
        r.text = "ASK"
        r.font.name = self.font
        r.font.size = Pt(10)
        r.font.bold = True
        r.font.color.rgb = self.c_white
        self.text_box(
            slide, 1.7, y + 0.12, 10.85, 0.44, question, size=11, color=self.c_white, bold=True
        )

    def links_slide(
        self,
        title: str,
        columns: list[dict[str, Any]],
        source: str = "",
        notes_text: str = "Verified resource links for self-serve evaluation, technical documentation, and open-source repositories.",
    ) -> Any:
        s, top_y = self.content_slide(
            "APPENDIX · VERIFIED RESOURCES", title, source, notes_text=notes_text
        )
        n = max(1, min(3, len(columns)))
        gap = 0.25
        col_w = (12.133 - gap * (n - 1)) / n
        card_h = 6.85 - top_y
        for idx, col in enumerate(columns[:3]):
            cx = 0.6 + idx * (col_w + gap)
            self.rect(s, cx, top_y, col_w, card_h, self.c_white, line=self.c_border, line_pt=1.0)
            self.rect(s, cx, top_y, col_w, 0.07, self.c_primary)
            self.text_box(
                s,
                cx + 0.2,
                top_y + 0.16,
                col_w - 0.4,
                0.36,
                col.get("heading", f"Resources {idx + 1}"),
                size=13,
                color=self.c_ink,
                bold=True,
            )
            iy = top_y + 0.62
            for item in col.get("items", []):
                label = item.get("label", "")
                desc = item.get("description", "")
                url = item.get("url", "")
                self.text_box(
                    s,
                    cx + 0.2,
                    iy,
                    col_w - 0.4,
                    0.24,
                    label,
                    size=10.5,
                    color=self.c_ink,
                    bold=True,
                )
                iy += 0.23
                if desc:
                    self.text_box(
                        s, cx + 0.2, iy, col_w - 0.4, 0.24, desc, size=9.0, color=self.c_muted
                    )
                    iy += 0.22
                if url:
                    clean_url = url.replace("https://", "").replace("http://", "").rstrip("/")
                    full_url = url if url.startswith("http") else f"https://{url}"
                    self.text_box(
                        s,
                        cx + 0.2,
                        iy,
                        col_w - 0.4,
                        0.24,
                        clean_url,
                        size=9.0,
                        color=self.c_primary,
                        bold=True,
                        url=full_url,
                    )
                    iy += 0.32
        return s

    def notes(self, slide: Any, raw_notes: str) -> None:
        clean_notes, seller_lines = sanitize_speaker_notes(raw_notes)
        idx = len(self.prs.slides)
        title = self._slide_Titles.get(idx, f"Slide {idx}")
        self.prep_notes.append((idx, title, seller_lines, clean_notes))
        notes_slide = slide.notes_slide
        tf = notes_slide.notes_text_frame
        tf.text = clean_notes

    def write_prep_notes(self, path: Path, deck_title: str = "Deck") -> None:
        lines = [f"# Seller Prep & Honesty Notes — {deck_title}", ""]
        for idx, title, seller_lines, clean_notes in self.prep_notes:
            lines.append(f"## Slide {idx} — {title}")
            if seller_lines:
                lines.append("**Seller Guardrails & Precedents (stripped from customer `.pptx`):**")
                for sl in seller_lines:
                    lines.append(f"- {sl}")
                lines.append("")
            if clean_notes:
                lines.append("**Talk Track (in `.pptx` speaker notes):**")
                lines.append(clean_notes)
                lines.append("")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")

    def save(
        self, out_path: Path, prep_notes_path: Path | None = None, deck_title: str = "Deck"
    ) -> None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        # Ensure at least one notes_slide exists so notesMaster1.xml is created
        if self.prs.slides:
            _ = self.prs.slides[0].notes_slide
        for slide in self.prs.slides:
            tf = slide.notes_slide.notes_text_frame
            if tf is not None:
                for p in tf.paragraphs:
                    p.font.name = self.font
                    p.font.size = Pt(11)
        self.prs.save(str(out_path))
        fix_notes_master_id_lst(out_path)
        if prep_notes_path:
            self.write_prep_notes(prep_notes_path, deck_title=deck_title)


def render_from_spec(
    spec: dict[str, Any], out_path: Path, prep_notes_path: Path | None = None
) -> None:
    canvas = DeckCanvas(palette=spec.get("palette"), font_family=spec.get("font", "Calibri"))
    for s_spec in spec.get("slides", []):
        kind = s_spec.get("kind", "content")
        if kind == "cover":
            canvas.cover_slide(
                s_spec.get("eyebrow", ""),
                s_spec.get("title", ""),
                s_spec.get("subtitle", ""),
                s_spec.get("byline", ""),
                notes_text=s_spec.get("notes", ""),
            )
        elif kind == "links":
            canvas.links_slide(
                s_spec.get("title", "Where to Go Next"),
                s_spec.get("columns", []),
                source=s_spec.get("source", ""),
                notes_text=s_spec.get("notes", ""),
            )
        else:
            slide, top_y = canvas.content_slide(
                s_spec.get("eyebrow", ""),
                s_spec.get("title", ""),
                s_spec.get("source", ""),
                dark=bool(s_spec.get("dark", False)),
                notes_text=s_spec.get("notes", ""),
            )
            cards = s_spec.get("cards", [])
            ask = s_spec.get("ask", "")
            avail_h = (6.18 if ask else 6.85) - top_y
            if cards:
                n = len(cards)
                gap = 0.22
                w = (12.133 - gap * (n - 1)) / n
                for i, c in enumerate(cards):
                    canvas.card(
                        slide,
                        0.6 + i * (w + gap),
                        top_y,
                        w,
                        avail_h,
                        c.get("header", ""),
                        c.get("bullets", []),
                        badge=c.get("badge", ""),
                        url=c.get("url", ""),
                    )
            if ask:
                canvas.ask_box(slide, ask)
    canvas.save(out_path, prep_notes_path=prep_notes_path, deck_title=spec.get("title", "Deck"))


def main() -> int:
    ap = argparse.ArgumentParser(description="Render Mode A .pptx deck from JSON spec.")
    ap.add_argument("spec_path", type=Path, help="Path to deck-spec.json")
    ap.add_argument("out_path", type=Path, help="Output .pptx path")
    ap.add_argument(
        "--prep-notes",
        type=Path,
        default=None,
        help="Optional companion seller prep notes .md path",
    )
    args = ap.parse_args()
    spec = json.loads(args.spec_path.read_text(encoding="utf-8"))
    render_from_spec(spec, args.out_path, prep_notes_path=args.prep_notes)
    print(f"wrote {args.out_path} ({len(spec.get('slides', []))} slides)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
