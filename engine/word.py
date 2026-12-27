"""Blocks -> an editable Word file."""
import io
from docx import Document
from docx.enum.table import WD_ALIGN_VERTICAL, WD_ROW_HEIGHT_RULE
from docx.enum.text import WD_COLOR_INDEX, WD_ALIGN_PARAGRAPH as AL, WD_LINE_SPACING as LS
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor
from .layout import Para, Picture, Table

HINDI, LATIN = "Nirmala UI", "Times New Roman"


def _el(tag, **kw):
    e = OxmlElement(tag)
    for k, v in kw.items(): e.set(qn("w:" + k), str(v))
    return e


def _run(p, s):
    r = p.add_run(s.text); f = r.font; size = max(5, round(s.size * 2) / 2); f.size = Pt(size)
    f.bold, f.italic, f.underline = s.bold or None, s.italic or None, s.underline or None
    if s.sup: f.superscript = True
    if s.unsure: f.highlight_color = WD_COLOR_INDEX.YELLOW
    if s.color: f.color.rgb = RGBColor.from_string(s.color)
    pr = r._r.get_or_add_rPr(); face = HINDI if s.hindi else s.font or LATIN; f.name = face
    fonts = pr.find(qn("w:rFonts"))
    for a in ("ascii", "hAnsi", "cs", "eastAsia"): fonts.set(qn("w:" + a), face)
    # Word sizes and styles Hindi with its own "complex script" settings
    for tag, on in (("w:bCs", s.bold), ("w:iCs", s.italic)):
        if on: pr.append(_el(tag))
    pr.append(_el("w:szCs", val=int(size * 2)))
    if s.hindi: pr.append(_el("w:cs")); pr.append(_el("w:lang", val="hi-IN", bidi="hi-IN"))
    order = [qn("w:" + t) for t in "rFonts b bCs i iCs color sz szCs highlight u vertAlign cs lang".split()]
    pr[:] = sorted(pr, key=lambda e: order.index(e.tag) if e.tag in order else 5)


def _para(p, b):
    f = p.paragraph_format; f.space_after = Pt(0); f.space_before = Pt(round(max(0, b.before), 1))
    f.line_spacing_rule = LS.EXACTLY if b.exact or len(b.lines) > 1 and b.pitch >= 1.2 * max(s.size for s in b.lines[0].segs[0].spans) else LS.AT_LEAST; f.line_spacing = Pt(round(b.pitch, 1)); f.widow_control = False
    f.alignment = {"left": AL.LEFT, "center": AL.CENTER, "right": AL.RIGHT, "justify": AL.JUSTIFY}[b.align]
    if b.left: f.left_indent = Pt(b.left)
    if b.right: f.right_indent = Pt(b.right)
    if b.first: f.first_line_indent = Pt(b.first)
    for t in b.tabs:
        if t > b.left + min(b.first, 0): f.tab_stops.add_tab_stop(Pt(t))
    if b.rule:
        bd = _el("w:pBdr"); bd.append(_el("w:" + b.rule, val="single", sz=6, space=1, color="auto")); pp = p._p.get_or_add_pPr(); nxt = next((e for e in pp if e.tag in [qn("w:" + t) for t in "shd tabs spacing ind jc".split()]), None)
        nxt.addprevious(bd) if nxt is not None else pp.append(bd)
    for i, l in enumerate(b.lines):
        for j, g in enumerate(l.segs):
            if j: p.add_run("\t")
            for s in g.spans: _run(p, s)
        if i < len(b.lines) - 1 and not p.runs[-1].text.endswith((" ", "-")): p.runs[-1].text += " "


def _space(bs, top):
    y = top
    for b in bs:
        if isinstance(b, Para):
            b.before = min(500 if b.exact else 140, b.y - b.pitch * .8 - y); y = b.y + b.pitch * (len(b.lines) - 1) + b.pitch * .2
        else: b.before = min(140, b.y - y); y = b.bottom
    return bs


def _fill(box, bs, width, reuse=None):
    for b in bs:
        if isinstance(b, Table):
            if b.before > 2 or reuse is None:
                p = reuse or box.add_paragraph(); reuse = None; f = p.paragraph_format; f.space_after = f.space_before = Pt(0); f.line_spacing_rule = LS.EXACTLY; f.line_spacing = Pt(max(1, b.before))
            _tab(box, b, width); continue
        p = reuse or box.add_paragraph(); reuse = None
        if isinstance(b, Picture):
            f = p.paragraph_format; f.space_after = Pt(0); f.space_before = Pt(max(0, b.before)); f.left_indent = Pt(max(0, b.x0)) if b.x0 else None
            p.add_run().add_picture(io.BytesIO(b.data), width=Pt(b.w), height=Pt(b.h))
        else: _para(p, b)


def _tab(box, b, width):
    k = min(1, width / sum(b.widths)); W = [w * k for w in b.widths]
    t = box.add_table(len(b.rows), len(W)) if not hasattr(box, "sections") else box.add_table(len(b.rows), len(W))
    t.autofit = False
    if b.borders: t.style = "Table Grid"
    pr = t._tbl.tblPr; m = _el("w:tblCellMar")
    for side in ("left", "right"): m.append(_el("w:" + side, w=60, type="dxa"))
    pr.append(m)
    if b.indent > 1: pr.append(_el("w:tblInd", w=int(b.indent * 20), type="dxa"))
    want = [qn("w:" + t) for t in "tblStyle tblpPr tblOverlap bidiVisual tblStyleRowBandSize tblStyleColBandSize tblW jc tblCellSpacing tblInd tblBorders shd tblLayout tblCellMar tblLook".split()]
    pr[:] = sorted(pr, key=lambda e: want.index(e.tag) if e.tag in want else 99)
    for c, w in zip(t.columns, W): c.width = Pt(w)
    for i, row in enumerate(b.rows):
        if b.heights: t.rows[i].height = Pt(b.heights[i]); t.rows[i].height_rule = WD_ROW_HEIGHT_RULE.AT_LEAST
        for j, cell in enumerate(row):
            if cell is None: continue
            bs, cs, rs, shade = cell; c = t.cell(i, j)
            if cs > 1 or rs > 1: c = c.merge(t.cell(min(i + rs, len(b.rows)) - 1, min(j + cs, len(W)) - 1))
            c.width = Pt(sum(W[j:j + cs]))
            if shade: c._tc.get_or_add_tcPr().append(_el("w:shd", val="clear", color="auto", fill=shade))
            if bs and b.heights:
                y0 = b.y + sum(b.heights[:i]); h = sum(b.heights[i:i + rs]); mid = (bs[0].y - 8 + (bs[-1].y + bs[-1].pitch * (len(bs[-1].lines) - 1) if isinstance(bs[-1], Para) else bs[-1].bottom)) / 2
                if h > 20 and abs(mid - y0 - h / 2) < h * .12 and bs[0].y - 10 > y0 + 4: c.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            if bs: _space(bs, b.y if not b.heights and getattr(bs[0], "exact", False) else bs[0].y - (bs[0].pitch * .8 if isinstance(bs[0], Para) else 0)); _fill(c, bs, sum(W[j:j + cs]), c.paragraphs[0])
            else:
                f = c.paragraphs[0].paragraph_format; f.space_after = Pt(0)


def _pin(d, pics):
    """Pictures held at a fixed spot on the page, so they never push the text."""
    p = d.add_paragraph(); f = p.paragraph_format; f.space_after = f.space_before = Pt(0); f.line_spacing_rule = LS.EXACTLY; f.line_spacing = Pt(1)
    for b in pics:
        r = p.add_run(); r.add_picture(io.BytesIO(b.data), width=Pt(b.w), height=Pt(b.h)); inl = r._r.find(".//" + qn("wp:inline"))
        a = OxmlElement("wp:anchor")
        for k, v in dict(distT=0, distB=0, distL=0, distR=0, simplePos=0, relativeHeight=2, behindDoc=1, locked=0, layoutInCell=1, allowOverlap=1).items(): a.set(k, str(v))
        s = OxmlElement("wp:simplePos"); s.set("x", "0"); s.set("y", "0"); a.append(s)
        for tag, v in (("wp:positionH", b.x0), ("wp:positionV", b.y)):
            e = OxmlElement(tag); e.set("relativeFrom", "page"); o = OxmlElement("wp:posOffset"); o.text = str(int(v * 12700)); e.append(o); a.append(e)
        kids = list(inl); a.append(kids[0]); a.append(OxmlElement("wp:wrapNone"))
        for c in kids[1:]: a.append(c)
        inl.getparent().replace(inl, a)


def build(pages) -> bytes:
    """pages: list of dict(width, height, blocks, border, left, right, top, bottom)"""
    d = Document(); st = d.styles["Normal"]; st.font.name = LATIN; st.font.size = Pt(11); st.paragraph_format.space_after = Pt(0)
    d._body._body.remove(d.paragraphs[0]._p) if d.paragraphs else None
    for n, g in enumerate(pages):
        s = d.sections[0] if n == 0 else d.add_section()
        s.page_width, s.page_height = Pt(g["width"]), Pt(g["height"])
        if g["width"] > g["height"]: s.orientation = 1
        s.left_margin, s.right_margin, s.top_margin, s.bottom_margin = Pt(g["left"]), Pt(g["width"] - g["right"]), Pt(g["top"]), Pt(max(8, min(g["height"] - g["bottom"] - 10, 40)))
        s.header_distance = s.footer_distance = Pt(10)
        old = s._sectPr.find(qn("w:pgBorders"))
        if old is not None: s._sectPr.remove(old)
        if g["border"]:
            b = _el("w:pgBorders", offsetFrom="page")
            for side in ("top", "left", "bottom", "right"): b.append(_el("w:" + side, val="single", sz=12, space=20, color="auto"))
            s._sectPr.find(qn("w:pgMar")).addnext(b)
        for b in g["blocks"]:
            if isinstance(b, Table): b.indent = max(0, b.x0 - g["left"])
            if isinstance(b, Picture) and not b.floating: b.x0 = max(0, b.x0 - g["left"])
        pinned = [b for b in g["blocks"] if getattr(b, "floating", False)]; g["blocks"] = [b for b in g["blocks"] if not getattr(b, "floating", False)]
        if pinned: _pin(d, pinned)
        _fill(d, _space(g["blocks"], g["top"]), g["right"] - g["left"])
        if g["blocks"] and isinstance(g["blocks"][-1], Table): d.add_paragraph().paragraph_format.line_spacing = Pt(1)
    out = io.BytesIO(); d.save(out); return out.getvalue()
