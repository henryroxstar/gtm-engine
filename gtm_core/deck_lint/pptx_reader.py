"""Stdlib-only PowerPoint (.pptx) archive reader for ``gtm_core.deck_lint``.

Extracts slides in presentation order from ``ppt/presentation.xml`` and its relationships,
converting each slide into a ``Slide`` object so ``D1``–``D6`` and ``D10``–``D13`` run natively on
Mode A ``.pptx`` deliverables without requiring Slidev ``slides.md``. Also extracts shape bounding
boxes and font sizes so ``_d1_pptx`` can detect title-to-card vertical collisions, missing
``<p:notesMasterIdLst>`` XML declarations, and narrow-card URL wrap risks.
"""

from __future__ import annotations

import html
import math
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

# Element is only a type-hint alias here; every untrusted XML parse goes through defusedxml (ET).
from xml.etree.ElementTree import Element  # nosec B405  # nosemgrep: use-defused-xml

import defusedxml.ElementTree as ET

from .model import ERROR, WARN, Finding, Slide

_EMU_PER_INCH = 914400.0
_NS = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
}
_URL_TOKEN_RE = re.compile(
    r"(?:https?://\S+|\b(?:docs|portal|github|www)\.[a-z0-9.-]+\.[a-z]{2,}/\S+)",
    re.IGNORECASE,
)


@dataclass
class PptxShapeBox:
    """Bounding box (in inches) and typography metadata for a single shape on a `.pptx` slide."""

    x: float
    y: float
    w: float
    h: float
    text: str
    max_font_pt: float = 12.0
    has_fill: bool = False
    urls: list[str] = field(default_factory=list)


@dataclass
class PptxSlideMeta:
    """Parsed `.pptx` slide pairing a ``Slide`` model with raw shape geometry."""

    slide: Slide
    shapes: list[PptxShapeBox] = field(default_factory=list)


@dataclass
class PptxDeckMeta:
    """Full parsed `.pptx` archive metadata."""

    slides: list[Slide]
    slide_metas: list[PptxSlideMeta]
    has_notes_slides: bool = False
    has_notes_master_id_lst: bool = True


def _rels_map(zf: zipfile.ZipFile, rels_path: str) -> dict[str, str]:
    if rels_path not in zf.namelist():
        return {}
    root = ET.fromstring(zf.read(rels_path))
    out: dict[str, str] = {}
    for rel in root:
        rid = rel.attrib.get("Id", "")
        target = rel.attrib.get("Target", "")
        if rid and target:
            out[rid] = target
    return out


def _Ordered_slide_paths(zf: zipfile.ZipFile) -> tuple[list[str], bool]:
    if "ppt/presentation.xml" not in zf.namelist():
        return [], True
    pres_bytes = zf.read("ppt/presentation.xml")
    pres_text = pres_bytes.decode("utf-8", errors="ignore")
    has_notes_master_id_lst = "notesMasterIdLst" in pres_text
    pres_root = ET.fromstring(pres_bytes)
    rels = _rels_map(zf, "ppt/_rels/presentation.xml.rels")
    slide_paths: list[str] = []
    for sld_id in pres_root.findall(".//p:sldIdLst/p:sldId", _NS):
        rid = sld_id.attrib.get(f"{{{_NS['r']}}}id", "")
        target = rels.get(rid, "")
        if target:
            norm = target.lstrip("/")
            if not norm.startswith("ppt/"):
                norm = f"ppt/{norm}"
            if norm in zf.namelist():
                slide_paths.append(norm)
    return slide_paths, has_notes_master_id_lst


def _extract_shape(sp: Element, slide_rels: dict[str, str]) -> PptxShapeBox | None:
    xfrm = sp.find(".//a:xfrm", _NS)
    if xfrm is None:
        return None
    off = xfrm.find("a:off", _NS)
    ext = xfrm.find("a:ext", _NS)
    if off is None or ext is None:
        return None
    try:
        x = int(off.attrib.get("x", "0")) / _EMU_PER_INCH
        y = int(off.attrib.get("y", "0")) / _EMU_PER_INCH
        w = int(ext.attrib.get("cx", "0")) / _EMU_PER_INCH
        h = int(ext.attrib.get("cy", "0")) / _EMU_PER_INCH
    except ValueError:
        return None

    sp_pr = sp.find("p:spPr", _NS)
    has_fill = sp_pr is not None and sp_pr.find("a:solidFill", _NS) is not None

    paras: list[str] = []
    max_pt = 0.0
    urls: list[str] = []
    for p in sp.findall(".//p:txBody/a:p", _NS):
        runs: list[str] = []
        for r in p.findall("a:r", _NS):
            t_el = r.find("a:t", _NS)
            if t_el is not None and t_el.text:
                runs.append(t_el.text)
            r_pr = r.find("a:rPr", _NS)
            if r_pr is not None:
                sz = r_pr.attrib.get("sz")
                if sz and sz.isdigit():
                    max_pt = max(max_pt, int(sz) / 100.0)
                hlink = r_pr.find("a:hlinkClick", _NS)
                if hlink is not None:
                    rid = hlink.attrib.get(f"{{{_NS['r']}}}id", "")
                    if rid and rid in slide_rels:
                        urls.append(slide_rels[rid])
        line = "".join(runs).strip()
        if line:
            paras.append(line)
            for m in _URL_TOKEN_RE.findall(line):
                urls.append(m.rstrip(".,;)"))

    text = "\n".join(paras).strip()
    return PptxShapeBox(
        x=x,
        y=y,
        w=w,
        h=h,
        text=text,
        max_font_pt=max_pt or 11.0,
        has_fill=has_fill,
        urls=urls,
    )


def _extract_notes(zf: zipfile.ZipFile, slide_path: str, slide_rels: dict[str, str]) -> str:
    notes_target = ""
    for target in slide_rels.values():
        if "notesSlide" in target:
            norm = target.replace("../", "ppt/").lstrip("/")
            if not norm.startswith("ppt/"):
                norm = f"ppt/{norm}"
            notes_target = norm
            break
    if not notes_target:
        # Fallback by slide number
        m = re.search(r"slide(\d+)\.xml$", slide_path)
        if m:
            cand = f"ppt/notesSlides/notesSlide{m.group(1)}.xml"
            if cand in zf.namelist():
                notes_target = cand
    if not notes_target or notes_target not in zf.namelist():
        return ""
    root = ET.fromstring(zf.read(notes_target))
    paras: list[str] = []
    for sp in root.findall(".//p:sp", _NS):
        ph = sp.find(".//p:nvPr/p:ph", _NS)
        if ph is not None and ph.attrib.get("type") == "sldNum":
            continue
        sp_lines: list[str] = []
        for p in sp.findall(".//p:txBody/a:p", _NS):
            line = "".join((t.text or "") for t in p.findall(".//a:t", _NS)).strip()
            if line:
                sp_lines.append(line)
        joined = "\n".join(sp_lines).strip()
        # Ignore bare slide numbers
        if joined and not joined.isdigit():
            paras.append(joined)
    return "\n\n".join(paras).strip()


def _partition_slide_shapes(
    index: int, text_shapes: list[PptxShapeBox]
) -> tuple[str, str, str, list[str], list[str]]:
    eyebrow = ""
    title = ""
    source = ""
    questions: list[str] = []
    body_blocks: list[str] = []
    skip_next = False

    for i, sh in enumerate(text_shapes):
        t = sh.text.strip()
        if not t or skip_next:
            skip_next = False
            continue
        if t.upper() in {"ASK", "QUESTION", "DISCOVERY QUESTION"} and i + 1 < len(text_shapes):
            nxt = text_shapes[i + 1]
            if abs(nxt.y - sh.y) < 0.35 and "?" in nxt.text:
                questions.append(nxt.text.strip())
                skip_next = True
                continue
        if re.match(r"^(?:ASK|QUESTION)\s*[:·-]\s*", t, re.IGNORECASE) and "?" in t:
            questions.append(
                re.sub(r"^(?:ASK|QUESTION)\s*[:·-]\s*", "", t, flags=re.IGNORECASE).strip()
            )
            continue
        if sh.y >= 6.85 and re.match(r"^sources?\s*:", t, re.IGNORECASE):
            source = re.sub(r"^sources?\s*:\s*", "", t, flags=re.IGNORECASE).strip()
            continue
        if not eyebrow and sh.y < 0.65 and sh.max_font_pt <= 12.5 and len(t) <= 95:
            eyebrow = t
        elif not title and sh.y < 2.2 and sh.max_font_pt >= 18.0:
            title = t
        else:
            body_blocks.append(t)

    if not questions and index > 1:
        for sh in text_shapes:
            cand = sh.text.strip()
            if sh.y >= 5.6 and cand.endswith("?") and cand in body_blocks:
                questions.append(cand)
                body_blocks.remove(cand)
                break
    return eyebrow, title, source, questions, body_blocks


def _synthesise_slide(index: int, shapes: list[PptxShapeBox], notes: str) -> Slide:
    text_shapes = sorted(
        [s for s in shapes if s.text], key=lambda s: (round(s.y, 1), round(s.x, 1))
    )
    eyebrow, title, source, questions, body_blocks = _partition_slide_shapes(index, text_shapes)

    layout = "cover" if index == 1 else "default"
    if re.search(
        r"\b(?:appendix|where to go next|resources)\b", f"{eyebrow} {title}", re.IGNORECASE
    ):
        layout = "end"
        if "appendix" not in eyebrow.lower():
            eyebrow = f"APPENDIX · {eyebrow}".strip(" ·")

    fm: dict[str, str] = {"layout": layout}
    if eyebrow:
        fm["tag"] = eyebrow
    if source:
        fm["source"] = source

    parts: list[str] = [f"<h2>{html.escape(title)}</h2>"] if title else []
    if len(body_blocks) >= 2 or len(shapes) >= 6:
        parts.append("<FlowSequence>")
        parts.extend(f"<GlassCard><p>{html.escape(b)}</p></GlassCard>" for b in body_blocks)
        parts.append("</FlowSequence>")
    else:
        parts.extend(f"<p>{html.escape(b)}</p>" for b in body_blocks)

    parts.extend(f'<AskBox question="{html.escape(q, quote=True)}" />' for q in questions)
    if source:
        parts.append(f"<p>Sources: {html.escape(source)}</p>")

    return Slide(index=index, line=index, frontmatter=fm, body="\n".join(parts), notes=notes)


def parse_pptx(path: Path) -> PptxDeckMeta:
    """Parse a `.pptx` archive into ``PptxDeckMeta`` (`slides` + `slide_metas`)."""
    with zipfile.ZipFile(path, "r") as zf:
        slide_paths, has_notes_master_id_lst = _Ordered_slide_paths(zf)
        has_notes_slides = any(n.startswith("ppt/notesSlides/notesSlide") for n in zf.namelist())
        slides: list[Slide] = []
        metas: list[PptxSlideMeta] = []
        for idx, spath in enumerate(slide_paths, start=1):
            rels_path = spath.replace("ppt/slides/", "ppt/slides/_rels/") + ".rels"
            s_rels = _rels_map(zf, rels_path)
            s_root = ET.fromstring(zf.read(spath))
            shapes: list[PptxShapeBox] = []
            for sp in s_root.findall(".//p:sp", _NS):
                box = _extract_shape(sp, s_rels)
                if box is not None:
                    shapes.append(box)
            notes = _extract_notes(zf, spath, s_rels)
            slide_obj = _synthesise_slide(idx, shapes, notes)
            slides.append(slide_obj)
            metas.append(PptxSlideMeta(slide=slide_obj, shapes=shapes))
    return PptxDeckMeta(
        slides=slides,
        slide_metas=metas,
        has_notes_slides=has_notes_slides,
        has_notes_master_id_lst=has_notes_master_id_lst,
    )


def lint_pptx_geometry(meta: PptxDeckMeta) -> list[Finding]:
    """Check `.pptx`-specific XML integrity, title-to-card collisions, and URL wrap risks."""
    out: list[Finding] = []
    if meta.has_notes_slides and not meta.has_notes_master_id_lst:
        out.append(
            Finding(
                "D5",
                "notesMasterIdLst missing",
                ERROR,
                0,
                "ppt/presentation.xml omits <p:notesMasterIdLst>",
                "add <p:notesMasterIdLst> to ppt/presentation.xml (or save via DeckCanvas.save) "
                "so PowerPoint does not prompt to repair speaker notes",
            )
        )

    for sm in meta.slide_metas:
        idx = sm.slide.index
        if idx == 1 or "D1" in sm.slide.suppressed:
            continue
        # Find title shape (top half, large font)
        titles = [s for s in sm.shapes if s.text and 0.35 <= s.y <= 1.25 and s.max_font_pt >= 18.0]
        if titles:
            t_sh = titles[0]
            chars_per_line = max(18, int((max(t_sh.w, 8.0) * 72.0) / (t_sh.max_font_pt * 0.56)))
            est_lines = max(1, math.ceil(len(t_sh.text.strip()) / chars_per_line))
            est_bottom = t_sh.y + est_lines * (t_sh.max_font_pt * 1.26 / 72.0)
            # Find cards/content boxes starting below the title
            cards = [
                s
                for s in sm.shapes
                if s is not t_sh and s.y > t_sh.y + 0.15 and s.y < 2.2 and s.h >= 0.45
            ]
            if cards:
                min_card_y = min(c.y for c in cards)
                if est_bottom > min_card_y + 0.04:
                    out.append(
                        Finding(
                            "D1",
                            "title-card collision",
                            ERROR,
                            idx,
                            f'title (~{est_lines} lines @ {t_sh.max_font_pt:.0f}pt, bottom {est_bottom:.2f}") '
                            f'overlaps card top ({min_card_y:.2f}")',
                            'reduce title font size (e.g. 22–24pt for 2-line titles) or push card top_y >= 1.48"',
                        )
                    )

        # Check for long URLs inside narrow cards at >10pt font size that risk ugly mid-token wrapping
        for sh in sm.shapes:
            if not sh.text or sh.w <= 0 or sh.w >= 5.2:
                continue
            for m in _URL_TOKEN_RE.findall(sh.text):
                token = m.rstrip(".,;)")
                chars_cap = int((sh.w * 72.0) / (sh.max_font_pt * 0.55))
                if len(token) > chars_cap and sh.max_font_pt > 10.0:
                    out.append(
                        Finding(
                            "D1",
                            "url wrap risk",
                            WARN,
                            idx,
                            f'{token[:50]} ({len(token)} chars in {sh.w:.1f}" box @ {sh.max_font_pt:.1f}pt)',
                            "put each URL on its own dedicated line at 8.5–9.5pt so it does not wrap mid-path",
                        )
                    )
    return out
