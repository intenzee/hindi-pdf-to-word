"""Blocks -> an editable Word file. The page is planned with real letter widths first, so one PDF page stays one Word page."""
import io, re
from collections import Counter
from dataclasses import dataclass, field
from xml.sax.saxutils import escape
from docx import Document
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls, qn
from . import metrics
from .layout import WHITE, Columns, Line, Para, Picture, Note, Seg, Span, Table

HINDI, LATIN = "Nirmala UI", "Times New Roman"
LOG = None  # a list here collects the page plan, for checking
NS = nsdecls("w", "r", "wp", "a", "pic")
tw = lambda pt: int(round(pt * 20))  # points to twentieths, Word's unit


# ---------- sizes ----------
def _face(s): return HINDI if s.hindi else s.font or LATIN


def _size(s): return max(4, round(s.size * 2) / 2)


def _tall(s): return metrics.line_height(_face(s)) * _size(s)


def _drop(s): return (.27 if s.hindi else .216) * _size(s)  # how far letters hang below the baseline


def _spans(b): return [s for l in b.lines for g in l.segs for s in g.spans if s.text.strip()] or [s for l in b.lines for g in l.segs for s in g.spans]


def _rows_needed(b, width, k100=100):
    """How many lines Word will need for this paragraph."""
    x, n = b.first, 1; room = width - b.left - b.right + .5
    for i, l in enumerate(b.lines):
        for j, g in enumerate(l.segs):
            if j: x = max(x + 4, next((t - b.left for t in b.tabs if t - b.left > x), x + 36)) if i == 0 else x + 36
            for s in g.spans:
                f = _face(s); size = _size(s) * k100 / 100; gap = metrics.width(" ", f, s.bold) * size + s.track
                for k, w in enumerate(s.text.split(" ")):
                    if k: x += gap
                    if not w: continue
                    e = metrics.width(w, f, s.bold) * size + len(w) * s.track
                    if x + e > room and (x > 0 or e > room + 1): n += 1; x = 0
                    x += e
        x += 3
    return n


def _plan(b, width):
    """Pick the paragraph's line height, and squeeze it a little if it would need more lines than the original had."""
    ss = _spans(b); body = [s for s in ss if len(s.text) > 3] or ss; nat = max(map(_tall, body if len(b.lines) > 1 else ss)); b.squeeze = 0  # a big first letter does not set the line height
    if b.left > 0 and not b.first and all(len(l.segs) == 1 for l in b.lines):  # an indent never makes a short line wrap
        long = max(sum(metrics.width(s.text, _face(s), s.bold) * _size(s) for s in l.segs[0].spans) for l in b.lines)
        if long < width: b.left = min(b.left, width - long - .5)
    n = _rows_needed(b, width); had = len(b.lines)
    if n > had and (lead := [s for s in ss if s.text.count("_") > 12]):  # shorten the blank to fill in, not the letters
        for _ in range(60):
            s = max(lead, key=lambda s: s.text.count("_"))
            if n <= had or s.text.count("_") <= 12: break
            i = s.text.rindex("___"); s.text = s.text[:i] + s.text[i + 2:]; n = _rows_needed(b, width)
    if n > had:
        for k in (99, 98, 97, 96, 95):
            if _rows_needed(b, width, k) <= had: b.squeeze = k; n = had; break
        else:
            for _ in range(3):
                if max(map(_size, ss)) <= 6: break
                for s in ss: s.size = _size(s) - .5
                n = _rows_needed(b, width, 96); b.squeeze = 96
                if n <= had: break
            nat = max(map(_tall, body if len(b.lines) > 1 else ss))
    b.risk = max(0, _rows_needed(b, width, (b.squeeze or 100) + 1.5) - n)  # lines a small difference in fonts would add
    b.n = n; b.exact = b.fixed or b.pitch < nat - .2
    if b.exact and not b.fixed: b.pitch = max(b.pitch, .92 * nat if had == 1 else .84 * nat)
    b.drop = min(max(map(_drop, ss)), b.pitch * .3)
    b.top = b.y - b.pitch + b.drop; b.end = b.lines[-1].y + b.drop
    return b.n * b.pitch


# ---------- text ----------
class Out:
    """The document being written: its usual look, its pictures and links."""
    def __init__(s, doc): s.part, s.id = doc.part, 0; s.face, s.size = LATIN, 11

    def picture(s, b, pin=None):
        rid, img = s.part.get_or_add_image(io.BytesIO(b.data)); s.id += 1; cx, cy = int(b.w * 12700), int(b.h * 12700)
        pic = f'<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture"><pic:pic><pic:nvPicPr><pic:cNvPr id="{s.id}" name="Picture {s.id}"/><pic:cNvPicPr/></pic:nvPicPr><pic:blipFill><a:blip r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill><pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic></a:graphicData></a:graphic>'
        who = f'<wp:docPr id="{s.id}" name="Picture {s.id}"/><wp:cNvGraphicFramePr><a:graphicFrameLocks noChangeAspect="1"/></wp:cNvGraphicFramePr>'
        if pin is None: return f'<w:r><w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0"><wp:extent cx="{cx}" cy="{cy}"/>{who}{pic}</wp:inline></w:drawing></w:r>'
        return (f'<w:r><w:drawing><wp:anchor distT="0" distB="0" distL="0" distR="0" simplePos="0" relativeHeight="{s.id + 1}" behindDoc="{0 if b.front else 1}" locked="0" layoutInCell="1" allowOverlap="1"><wp:simplePos x="0" y="0"/>'
                f'<wp:positionH relativeFrom="page"><wp:posOffset>{int(pin[0] * 12700)}</wp:posOffset></wp:positionH><wp:positionV relativeFrom="page"><wp:posOffset>{int(pin[1] * 12700)}</wp:posOffset></wp:positionV>'
                f'<wp:extent cx="{cx}" cy="{cy}"/><wp:effectExtent l="0" t="0" r="0" b="0"/><wp:wrapNone/>{who}{pic}</wp:anchor></w:drawing></w:r>')

    def look(s, x, squeeze=0):
        """Run settings, only where they differ from the document's usual text."""
        face, size = _face(x), _size(x); o = []
        if face != s.face: o.append(f'<w:rFonts w:ascii="{face}" w:hAnsi="{face}" w:eastAsia="{face}" w:cs="{face}"/>')
        if x.bold: o.append("<w:b/><w:bCs/>")
        if x.italic: o.append("<w:i/><w:iCs/>")
        if x.color: o.append(f'<w:color w:val="{x.color}"/>')
        if x.track: o.append(f'<w:spacing w:val="{tw(x.track)}"/>')
        if squeeze: o.append(f'<w:w w:val="{squeeze}"/>')
        if size != s.size: o.append(f'<w:sz w:val="{int(size * 2)}"/><w:szCs w:val="{int(size * 2)}"/>')
        if x.unsure: o.append('<w:highlight w:val="yellow"/>')
        if x.underline: o.append('<w:u w:val="single"/>')
        if x.sup: o.append('<w:vertAlign w:val="superscript"/>')
        return f'<w:rPr>{"".join(o)}</w:rPr>' if o else ""

    def run(s, x, squeeze=0, page_no=None):
        pr = s.look(x, squeeze); text = re.sub("[\x00-\x08\x0b-\x1f\ufffe\uffff]", "", x.text)
        if page_no and (m := _lone(page_no).search(text)):
            a, b = text[:m.start()], text[m.end():]; t = lambda v: f'<w:r>{pr}<w:t xml:space="preserve">{escape(v)}</w:t></w:r>' if v else ""
            return f'{t(a)}<w:r>{pr}<w:fldChar w:fldCharType="begin"/></w:r><w:r>{pr}<w:instrText xml:space="preserve"> PAGE </w:instrText></w:r><w:r>{pr}<w:fldChar w:fldCharType="separate"/></w:r><w:r>{pr}<w:t>{page_no}</w:t></w:r><w:r>{pr}<w:fldChar w:fldCharType="end"/></w:r>{t(b)}'
        r = f'<w:r>{pr}<w:t xml:space="preserve">{escape(text)}</w:t></w:r>'
        return f'<w:hyperlink r:id="{s.part.relate_to(x.link, RT.HYPERLINK, is_external=True)}">{r}</w:hyperlink>' if x.link else r


@dataclass
class P:
    """One Word paragraph, kept open so that a page or section break can still be added to it."""
    runs: str = ""; before: float = 0; line: float = 0; exact: bool = False; left: float = 0; right: float = 0; first: float = 0; align: str = "left"
    rule: str = ""; shade: str | None = None; tabs: list = field(default_factory=list); new_page: bool = False; frame: str = ""; sect: str = ""; after: float = 0
    def xml(s):
        o = []
        if s.new_page: o.append("<w:pageBreakBefore/>")
        if s.frame: o.append(s.frame)
        if s.rule: o.append("<w:pBdr>" + "".join(f'<w:{e} w:val="single" w:sz="6" w:space="1" w:color="auto"/>' for e in ("top", "bottom") if s.rule in (e, "both")) + "</w:pBdr>")
        if s.shade: o.append(f'<w:shd w:val="clear" w:color="auto" w:fill="{s.shade}"/>')
        if s.tabs: o.append("<w:tabs>" + "".join(f'<w:tab w:val="{k}"{lead} w:pos="{tw(t)}"/>' for t, k, lead in s.tabs) + "</w:tabs>")
        o.append(f'<w:spacing w:before="{max(0, tw(s.before))}" w:after="{max(0, tw(s.after))}"' + (f' w:line="{max(20, tw(s.line))}" w:lineRule="{"exact" if s.exact else "atLeast"}"' if s.line else "") + "/>")
        if abs(s.left) >= .05 or abs(s.right) >= .05 or abs(s.first) >= .05:
            o.append(f'<w:ind w:left="{tw(s.left)}" w:right="{tw(s.right)}"' + (f' w:hanging="{tw(-s.first)}"' if s.first < 0 else f' w:firstLine="{tw(s.first)}"' if s.first else "") + "/>")
        if s.align != "left": o.append(f'<w:jc w:val="{ {"center": "center", "right": "right", "justify": "both"}[s.align]}"/>')
        return f'<w:p><w:pPr>{"".join(o)}{s.sect}</w:pPr>{s.runs}</w:p>'


def _thin(gap=0, **k): return P(line=max(1, gap), exact=True, **k)


_JOIN = re.compile("^[\u0900-\u0903\u093a-\u094f]")


def _para(b, out, shift, page_no=None, slack=0):
    """shift: how far the paragraph's own area starts from the left (and right) of the place it is put."""
    p = P(line=b.pitch, exact=b.exact, left=b.left + shift[0], right=b.right + shift[1], first=b.first, align=b.align, rule=b.rule, shade=b.shade)
    if b.align in ("center", "right") : p.left, p.right, p.first = (max(0, b.left) + shift[0], max(0, b.right) + shift[1], 0)
    if slack and len(b.lines) == 1 and b.align == "left": p.right = min(p.right, 0) - slack - _past(b)  # a line that just fitted must not wrap over a hair
    p.tabs = [(t + shift[0], "left", "") for t in b.tabs if not (b.first < 0 and abs(t - b.left) < 1)]
    runs = []; lines = b.lines
    for i, l in enumerate(lines):
        for j, g in enumerate(l.segs):
            if j: runs.append("<w:r><w:tab/></w:r>")
            for k, s in enumerate(g.spans): runs.append([s, s.text])
        if i < len(lines) - 1 and isinstance(runs[-1], list):
            nxt = lines[i + 1].segs[0].spans[0].text
            if not runs[-1][1].endswith((" ", "-")) and not _JOIN.match(nxt): runs[-1][1] += " "
    merged = []
    for r in runs:
        if merged and isinstance(r, list) and isinstance(merged[-1], list) and {**r[0].__dict__, "text": 0} == {**merged[-1][0].__dict__, "text": 0}: merged[-1][1] += r[1]
        else: merged.append(r)
    while merged and isinstance(merged[-1], list) and not merged[-1][1].strip() and len(merged) > 1 and not merged[-1][0].underline: merged.pop()
    p.runs = "".join(r if isinstance(r, str) else out.run(Span(**{**r[0].__dict__, "text": r[1]}), b.squeeze, page_no) for r in merged); return p


# ---------- blocks ----------
def _past(b): return max(0, b.lines[0].x1 - b.edge) if len(b.lines) == 1 and len(b.lines[0].segs) > 1 and b.edge is not None and b.align == "left" else 0  # a header line reaching beyond the text below it


def _height(b, width, slack=0):
    """Plan a block and tell how tall it will be."""
    if isinstance(b, Para): return _plan(b, (width if b.base is None or b.edge is None else b.edge - b.base) + (slack + _past(b) if len(b.lines) == 1 else 0))
    if isinstance(b, Picture): b.top, b.end = b.y, b.bottom; return b.h
    if isinstance(b, Columns):
        b.top, b.end = b.y, b.bottom; tall = [_stack(c, x1 - x0, b.y) for c, (x0, x1) in zip(b.parts, b.xs)]
        for i, c in enumerate(b.parts):  # a page number at the foot of a column rises a little, to leave room for a longer line
            if c and c[-1].before > 15 and len(c) > 1: tall[i] -= min(13, c[-1].before - 4); c[-1].before = max(4, c[-1].before - 13)
        return max(tall)
    b.top, b.end = b.y, b.bottom; k = min(1, width / sum(b.widths)) if sum(b.widths) > width + 30 else 1; b.w = [w * k for w in b.widths]; b.pad = _padding(b); b.heights = b.heights if hasattr(b, "tall") else [max(1, h - .5) for h in b.heights]; rows = list(b.heights) or [0] * len(b.rows); tall = []; b.tops = b.tops or [sum(b.heights[:i]) + i * .5 for i in range(len(b.heights))]
    for i, row in enumerate(b.rows):
        for j, cell in enumerate(row):
            if not cell: continue
            bs, cs, rs = cell[:3]; y0 = b.y + b.tops[i] if b.tops else None
            h = _stack(bs, sum(b.w[j:j + cs]) - 2 * _cell_pad(b, cell, j), y0)
            if len(cell) > 4 and cell[4].get("turn"): h = 0  # its lines run upwards
            had = sum(b.heights[i:i + rs]) - .6 if b.heights else 0
            if had and had < h < had * 1.2 + 3: _shrink(bs, h - had - 2); h = max(had, _sum(bs) if all(isinstance(q, Para) for q in bs) else h)
            if rs == 1: rows[i] = max(rows[i], h)
            else: tall.append((i, rs, h))
    for i, rs, h in tall: rows[i + rs - 1] += max(0, h - sum(rows[i:i + rs]))
    b.risk = min(2, .6 * sum(max((p.risk for c in row if c for p in c[0] if isinstance(p, Para)), default=0) > 0 for row in b.rows)) * 13
    b.tall = [r + .5 for r in rows]; return sum(b.tall) + .5


def _padding(b):
    """The space between a cell's edge and its words, as the original has it."""
    v = [p.lines[0].x0 - p.base + 3 for row in b.rows for c in row if c for p in c[0] if isinstance(p, Para) and p.base is not None and p.align in ("left", "justify")]
    return min(5.4, max(1, sorted(v)[len(v) // 4])) if v else 3


def _cell_pad(b, cell, j):
    """Words that nearly touch the lines need a cell with less space inside."""
    x0 = b.x0 + sum(b.widths[:j]); x1 = x0 + sum(b.widths[j:j + cell[1]]); ls = [l for p in cell[0] if isinstance(p, Para) for l in p.lines]
    word = max((metrics.width(w, _face(s), s.bold) * _size(s) * (1.14 if s.hindi and re.search("[0-9]", w) else 1) for l in ls for g in l.segs for s in g.spans for w in s.text.split()), default=0)
    return b.pad if not ls else max(0, min(b.pad, (x1 - x0 - 1.03 * word) / 2 - 1.2)) if not b.borders else max(0, min([b.pad, (x1 - x0 - 1.03 * word) / 2 - 1.2] + [min(l.x0 - x0, x1 - l.x1) - .8 for l in ls]))


def _stack(bs, width, top=None):
    """Heights of blocks under each other; sets the gap before each one."""
    y, total = top, 0
    for b in bs:
        if isinstance(b, Picture) and b.floating: b.top, b.end, b.before = b.y, b.bottom, 0; continue
        h = _height(b, width)
        if y is not None and b.top < y - .2 and isinstance(b, Para) and b.pitch > 1:  # lines set closer than the font likes
            nat = max(map(_tall, _spans(b))); new = max(.84 * nat, b.pitch - (y - b.top) / b.n); h -= (b.pitch - new) * b.n if new < b.pitch else 0
            if new < b.pitch: b.pitch = new; b.exact = b.exact or new < nat - .2
        b.before = 0 if y is None else min(400, max(0, b.top - y)); y = max(b.end, (y or 0) if b.top < (y or 0) else 0); total += h + b.before
        if isinstance(b, Para) and b.n < len(b.lines): y = min(y, max(b.top + b.n * b.pitch, b.end - (len(b.lines) - b.n) * b.pitch))  # Word needs fewer lines: what follows keeps its place on the page
    return total


def _emit(bs, out, left, right, tail=False):
    """Blocks to Word parts. left, right: the edges of the place they go to, in page coordinates."""
    got, notes = [], []
    for b in bs:
        if isinstance(b, Note):
            _stack(b.blocks, b.w, b.y)
            for q in _emit(b.blocks, out, b.x0, b.x1, True):
                if isinstance(q, P): q.frame = f'<w:framePr w:w="{tw(b.w)}" w:hSpace="0" w:wrap="around" w:vAnchor="page" w:hAnchor="page" w:x="{tw(b.x0)}" w:y="{tw(b.y)}"/>'; notes.append(q)
        elif isinstance(b, Picture):
            if b.floating:
                pin = out.picture(b, (b.x0, b.y)); got.append(("pin", pin)); continue
            mid = abs((b.x0 + b.x1) / 2 - (left + right) / 2) < 6; got.append(P(runs=out.picture(b), before=b.before, align="center" if mid else "left", left=0 if mid else max(0, b.x0 - left)))
        elif isinstance(b, Table):
            if got and isinstance(got[-1], P) and b.before > 0: got[-1].after = b.before
            elif b.before > .5 or got and isinstance(got[-1], str) or not got and not tail: got.append(_thin(b.before))
            got.append(_table(b, out, left))
        elif isinstance(b, Columns): got.append(b)
        else:
            shift = (b.base - left if b.base is not None else 0, right - b.edge if b.edge is not None else 0)
            if b.align == "center" and abs(shift[0] - shift[1]) < 6 and not b.left and not b.right: shift = (0, 0)
            p = _para(b, out, shift, None, 0 if tail else 6); p.before = b.before
            if p.shade and p.before > 1.5 and got and isinstance(got[-1], P) and got[-1].shade: got.append(_thin(p.before)); p.before = 0  # else Word colours the gap too
            got.append(p)
    pins = "".join(g[1] for g in got if isinstance(g, tuple)); got = [g for g in got if not isinstance(g, tuple)]
    if pins:
        host = next((g for g in got if isinstance(g, P)), None)
        if host: host.runs = pins + host.runs
        else: got.insert(0, _thin(runs=pins))
    if notes: at = next((i for i, g in enumerate(got) if isinstance(g, P)), len(got) - 1) + 1; got[at:at] = notes
    return got


def _join(parts): return "".join(p.xml() if isinstance(p, P) else p for p in parts)


_SIDES = ("top", "left", "bottom", "right")


def _edge(e, side):
    if not e: return f'<w:{side} w:val="nil"/>'
    return f'<w:{side} w:val="single" w:sz="{max(4, min(24, round(e[0] * 8)))}" w:space="0" w:color="{e[1] if e[1] and e[1] != WHITE else "auto"}"/>'


def _table(b, out, left):
    grid, rows = "".join(f'<w:gridCol w:w="{tw(w)}"/>' for w in b.w), []
    usual = Counter(e for row in b.rows for c in row if c and len(c) > 4 for e in c[4].get("edges", ()) if e).most_common(1); base = usual[0][0] if usual else (.5, None)
    lines = "".join(_edge(base, s) for s in (*_SIDES, "insideH", "insideV")) if b.borders else ""
    pr = f'<w:tblW w:w="{tw(sum(b.w))}" w:type="dxa"/><w:tblInd w:w="{tw(b.x0 - left)}" w:type="dxa"/>' + (f"<w:tblBorders>{lines}</w:tblBorders>" if lines else "") + f'<w:tblLayout w:type="fixed"/><w:tblCellMar><w:left w:w="{tw(b.pad)}" w:type="dxa"/><w:right w:w="{tw(b.pad)}" w:type="dxa"/></w:tblCellMar>'
    over = {}  # column -> rows still covered by a tall cell above
    xs = [b.x0]
    for w in b.w: xs.append(xs[-1] + w)
    head = len(b.rows) > 5 and b.borders and all(c is None or all(isinstance(p, Para) and all(s.bold for s in _spans(p)) for p in c[0]) for c in b.rows[0]) and all(c is None or c[2] == 1 for c in b.rows[0]) and max(b.tall[0], b.heights[0] if b.heights else 0) < 120  # a tall one would fill every page again
    for i, row in enumerate(b.rows):
        cells, j = [], 0
        while j < len(b.w):
            cell = row[j] if j < len(row) else None
            if cell is None:
                if j in over and over[j][0] > 0:
                    n, cs, tcb, shd = over[j]; over[j][0] -= 1; cells.append(f'<w:tc><w:tcPr><w:tcW w:w="{tw(sum(b.w[j:j + cs]))}" w:type="dxa"/>{f"<w:gridSpan w:val=%s/>" % chr(34).join(("", str(cs), "")) if cs > 1 else ""}<w:vMerge/>{tcb}{shd}</w:tcPr>{_thin().xml()}</w:tc>'); j += cs; continue
                cell = ([], 1, 1, None)
            bs, cs, rs, shade = cell[:4]; more = cell[4] if len(cell) > 4 else {}; w = sum(b.w[j:j + cs]); edges = more.get("edges"); tcb = shd = ""
            if edges and any(e != base for e in edges): tcb = "<w:tcBorders>" + "".join(_edge(e, s) for e, s in zip(edges, _SIDES)) + "</w:tcBorders>"
            if shade: shd = f'<w:shd w:val="clear" w:color="auto" w:fill="{shade}"/>'
            h = sum(b.tall[i:i + rs]); va = _stand(bs, h, b.y + b.tops[i] if b.tops else None, sum(b.heights[i:i + rs]) if b.heights else 0) if not more.get("turn") else "center"
            if va != "top" and bs: bs[0].before = 0
            pad = _cell_pad(b, cell, j); a = xs[j] + pad; parts = _emit(bs, out, *((bs[0].base, bs[0].edge) if more.get("turn") and bs else (a, xs[j + cs] - pad)), True) or [_thin()]
            mar = f'<w:tcMar><w:left w:w="{tw(pad)}" w:type="dxa"/><w:right w:w="{tw(pad)}" w:type="dxa"/></w:tcMar>' if pad < b.pad - .05 else ""
            if isinstance(parts[-1], str): parts.append(_thin())
            cells.append(f'<w:tc><w:tcPr><w:tcW w:w="{tw(w)}" w:type="dxa"/>' + (f'<w:gridSpan w:val="{cs}"/>' if cs > 1 else "") + ('<w:vMerge w:val="restart"/>' if rs > 1 else "") + tcb + shd + mar + (f'<w:textDirection w:val="{more["turn"]}"/>' if more.get("turn") else "") + (f'<w:vAlign w:val="{va}"/>' if va != "top" else "") + f"</w:tcPr>{_join(parts)}</w:tc>")
            if rs > 1: over[j] = [rs - 1, cs, tcb, shd]
            j += cs
        size = f'<w:trHeight w:val="{tw(b.heights[i])}" w:hRule="atLeast"/>' if b.heights and b.heights[i] > 1 else ""
        rows.append(f'<w:tr><w:trPr><w:cantSplit/>{size}{"<w:tblHeader/>" if head and i == 0 else ""}</w:trPr>{"".join(cells)}</w:tr>')
    return f'<w:tbl><w:tblPr>{pr}</w:tblPr><w:tblGrid>{grid}</w:tblGrid>{"".join(rows)}</w:tbl>'


def _stand(bs, h, y0, had):
    """Top, middle or bottom of the cell?"""
    if not bs or y0 is None or any(isinstance(b, Picture) and b.floating for b in bs): return "top"
    above, below = bs[0].top - y0, y0 + had - bs[-1].end
    if above < 3 and below > -1: return "top"
    return "center" if abs(above - below) < max(4, .16 * had) else "bottom" if below < .25 * above and above > 8 else "top"


# ---------- running headers and footers ----------
_PAGE = re.compile(r"^\W*(?:page|पृष्ठ|पेज)?\W*(\d{1,4}|[ivxlc]{1,7})(?:\W*(?:of|/)\W*\d+)?\W*$", re.I)


def _bands(pages):
    """Move text that repeats at the top or foot of the pages out of the body: page -> (header blocks, footer blocks)."""
    text = lambda b: " ".join(l.text for l in b.lines); shape = lambda b: re.sub(r"\d+", "#", re.sub(r"\s+", " ", text(b)).strip())
    ends = {0: [], 1: []}
    for g in pages:
        ps = [b for b in g["blocks"] if not (isinstance(b, Picture) and b.floating)]
        for side in (0, 1):
            got = []
            for b in ps[:3] if side == 0 else ps[::-1][:3]:
                if not isinstance(b, Para) or len(b.lines) > 2 or not (b.y < .14 * g["height"] if side == 0 else b.y > .86 * g["height"]): break
                got.append(b)
            ends[side].append(got)
    res = [([], []) for _ in pages]
    for side in (0, 1):
        count = Counter((shape(b), round(b.y / 8) + d) for got in ends[side] for b in got for d in (0, 1))
        for i, got in enumerate(ends[side]):
            n = 0
            for k, b in enumerate(got):
                same = max(count[shape(b), round(b.y / 8)], count[shape(b), round(b.y / 8) + 1])
                if same >= 3 or same == 2 and len(pages) < 8 or _PAGE.match(text(b)) and (len(pages) == 1 or side == 1 or sum(bool(_PAGE.match(text(q))) for g in ends[side] for q in g) > 1): n = k + 1
            ps = [b for b in pages[i]["blocks"] if not (isinstance(b, Picture) and b.floating)]
            if n and n < len(ps):
                take = got[:n] if side == 0 else got[:n][::-1]; res[i][side].extend(take); pages[i]["blocks"] = [b for b in pages[i]["blocks"] if not any(b is t for t in take)]
    return res


def _numbers(pages, bands):
    """Which number is the page number? Only trust one that counts up with the pages."""
    found = []
    for i, bs in enumerate(bands): found.append({int(n) - i for side in bs for b in side for l in b.lines for n in re.findall(r"\d{1,4}", l.text)})
    c = Counter(o for f in found for o in f); best = c.most_common(1)
    if not best or best[0][1] < 2 and len(pages) > 1: return None
    return best[0][0]


# ---------- the whole document ----------
def _usual(pages):
    """The face and size most of the document is set in."""
    c = Counter()
    def walk(bs):
        for b in bs:
            if isinstance(b, Para):
                for l in b.lines:
                    for g in l.segs:
                        for s in g.spans: c[_face(s), _size(s)] += len(s.text)
            elif isinstance(b, Table): [walk(cell[0]) for row in b.rows for cell in row if cell]
            elif isinstance(b, Columns): [walk(p) for p in b.parts]
    for g in pages: walk(g["blocks"])
    return c.most_common(1)[0][0] if c else (LATIN, 11)


def _sides(g):
    """Left and right edge of a page's text."""
    xs = []
    def add(bs):
        for b in bs:
            if isinstance(b, Para):
                base = g["left"] if b.base is None else b.base; edge = g["right"] if b.edge is None else b.edge
                if b.align != "center": xs.append((base + b.left + min(0, b.first), edge if b.align != "left" or len(b.lines) > 1 else min(edge, b.lines[0].x1)))
                else: xs.append((min(l.x0 for l in b.lines), max(l.x1 for l in b.lines)))
            elif isinstance(b, Table) and b.x0 + sum(b.widths) < g["width"] - 5: xs.append((b.x0, b.x1))
            elif isinstance(b, Columns): xs.append((b.xs[0][0], b.xs[-1][1]))
            elif isinstance(b, Picture) and not b.floating and b.w > .4 * g["width"]: xs.append((b.x0, b.x1))
    add(g["blocks"])
    if not xs: return g["left"], g["right"]
    return max(8, min(a for a, _ in xs)), min(g["width"] - 8, max(b for _, b in xs))


def _fit_paper(g):
    """Word allows paper up to 22 inches. Scans often claim to be far bigger; bring them back to a normal sheet."""
    big = max(g["width"], g["height"])
    if big <= 1580: return
    k = max(842 / big, min(1580 / big, 9 / _usual([g])[1])); seen = set()
    def walk(o):
        if isinstance(o, (list, tuple)): [walk(x) for x in o]; return
        if not hasattr(o, "__dataclass_fields__") or id(o) in seen: return
        seen.add(id(o))
        for f, v in list(vars(o).items()):
            if f in ("chars", "data"): continue
            if isinstance(v, float) or isinstance(v, int) and not isinstance(v, bool): setattr(o, f, v * k)
            elif f in ("tabs", "widths", "heights", "tops"): setattr(o, f, [x * k for x in v])
            elif f == "xs": o.xs = [(a * k, b * k) for a, b in v]
            else: walk(v)
    walk(g["blocks"])
    for f in ("width", "height", "left", "right", "top", "bottom"): g[f] *= k


def build(pages) -> bytes:
    """pages: list of dict(width, height, blocks, border, left, right, top, bottom)"""
    d = Document(); body = d._body._body
    for e in list(body): body.remove(e)
    for g in pages:
        for b in g["blocks"]:
            if isinstance(b, Para) and b.base is None: b.base, b.edge = g["left"], g["right"]
            if isinstance(b, Table) and not b.x0: b.x0 = g["left"]
    for g in pages: _fit_paper(g)
    out = Out(d); out.face, out.size = _usual(pages); _styles(d, out)
    bands = _bands(pages); start = _numbers(pages, bands); slots = _slots(bands, start); sides = [_sides(g) for g in pages]
    for i, g in enumerate(pages):  # pages whose margins nearly agree share them
        same = Counter(s for s, q in zip(sides, pages) if (q["width"], q["height"]) == (g["width"], g["height"])); l, r = sides[i]
        g["L"] = max((s[0] for s in same if abs(s[0] - l) < 8), key=lambda v: (sum(n for s, n in same.items() if abs(s[0] - v) < .6), -v)); g["R"] = max((s[1] for s in same if abs(s[1] - r) < 14), key=lambda v: (sum(n for s, n in same.items() if abs(s[1] - v) < .6), v))
    parts, last = [], None  # parts: Word pieces in order; last: settings of the section being filled
    for i, g in enumerate(pages):
        head, foot = bands[i]; W, H = g["width"], g["height"]; width = g["R"] - g["L"]; no = str(i + start) if start is not None else None
        for q in (head, foot): _stack(q, width, None)
        bs = [b for b in g["blocks"]]; _stack(bs, width, 0); tops = [b.top for b in bs if not getattr(b, "floating", False)]
        low = min((b.top for b in foot), default=H); floor = min(low - 1, H - 9); top = max(8, min(tops, default=40)); g["top_"] = top
        if head: top = max(top, max(b.end for b in head) + 1)
        used = _stack(bs, width, top); room = floor - top - 5
        end = max([b.end for b in bs if not getattr(b, "floating", False)] + [0])
        if LOG is not None: LOG.append((i + 1, round(used), round(room), round(top), round(floor)))
        used += _risk(bs) + .004 * used
        if used > room: _shrink(bs, used - room)
        for _ in range(4):  # still too much: smaller letters, as a last resort
            if _sum(bs) + _risk(bs) <= room + 3: break
            _smaller(bs); used = _stack(bs, width, top) + _risk(bs)
            if used > room: _shrink(bs, used - room)
        look = lambda ps: "".join(_band_xml(b, out, g, no, slots) for b in ps); h, f = look(head), look(foot)
        key = dict(W=W, H=H, L=g["L"], R=g["R"], border=_frame(g["border"]), head=h, foot=f, hy=max(8, min((b.top for b in head), default=8)) if head else 6, fy=max(8, H - max(b.end for b in foot)) if foot else 6, floor=floor, top=top)
        got = _emit(bs, out, g["L"], g["R"])
        joins = last and all(abs(key[k] - last[k]) < 3 for k in ("W", "H", "L", "R", "hy", "fy")) and all(key[k] == last[k] for k in ("border", "head", "foot"))
        if joins and got:
            last["floor"] = max(last["floor"], floor) if not foot else last["floor"]
            first = got[0] if isinstance(got[0], P) else None; lift = top - last["top"]
            if first is None or lift < -1: pass
            if lift >= -.01 and not isinstance(got[0], Columns):
                if first is None: got.insert(0, _thin(max(1, lift))); first = got[0]
                else: first.before += lift
                first.new_page = True
            else: joins = False
        if not joins:
            if last: parts.append(("section", last, "nextPage"))
            last = key
        for x in got or [P()]:
            if isinstance(x, Columns):
                parts.append(("section", {**last, "after_cols": True}, None)); parts += _columns(x, out); parts.append(("section", {**last, "cols": x}, "continuous")); last = {**last, "resumed": True}
            else: parts.append(x)
    parts.append(("section", last, "nextPage")); _write(d, body, parts, start); s = io.BytesIO(); d.save(s); return s.getvalue()


def _shrink(bs, over):
    """Take the excess out of the gaps first, then out of the line spacing."""
    for c in (b for b in bs if isinstance(b, Columns)): c.room = max(_sum(q) + _risk(q) for q in c.parts) - over
    over += 2; gaps = sum(b.before for b in bs if b.before > 3); k = min(1, over / gaps) if gaps else 0
    for b in bs:
        if b.before > 3: b.before -= b.before * k * (.999 if k < 1 else .9)
    over -= gaps * min(k, .9 if k == 1 else 1)
    for c in (b for b in bs if isinstance(b, Columns)):
        for part in c.parts:
            more = _sum(part) + _risk(part) - c.room
            if more > 0: _shrink(part, more)
    if over > 1:
        ps = [b for b in bs if isinstance(b, Para)]; tall = sum(b.n * b.pitch for b in ps); q = max(.82, 1 - over / tall) if tall else 1
        for b in ps: b.pitch *= q; b.exact = b.exact or b.pitch < max(map(_tall, _spans(b)))
        over -= tall * (1 - q)
    if over > 1:
        for t in (b for b in bs if isinstance(b, Table) and b.heights):
            spare = [max(0, h - need) for h, need in zip(t.heights, _needs(t))]; q = min(1, over / (sum(spare) or 1)); t.heights = [h - s * q for h, s in zip(t.heights, spare)]; t.tall = [h - s * q for h, s in zip(t.tall, spare)]; over -= sum(spare) * q
            if over < 1: break


def _smaller(bs):
    for b in bs:
        if isinstance(b, Para):
            for s in _spans(b): s.size = max(6, _size(s) - .5)
        elif isinstance(b, Table): b.heights = [h * .95 for h in b.heights]; [_smaller(c[0]) for row in b.rows for c in row if c]
        elif isinstance(b, Columns): [_smaller(c) for c in b.parts]


def _sum(bs): return sum(b.before + (b.n * b.pitch if isinstance(b, Para) else sum(b.tall) if isinstance(b, Table) else max(map(_sum, b.parts)) if isinstance(b, Columns) else b.bottom - b.y) for b in bs if not getattr(b, "floating", False))


def _risk(bs): return max([min(28, sum(8 * b.risk if isinstance(b, Para) else b.risk for b in bs if isinstance(b, (Para, Table))))] + [_risk(c) for b in bs if isinstance(b, Columns) for c in b.parts])


def _needs(t):
    """Smallest height each row can have."""
    rows = [4.0] * len(t.rows)
    for i, row in enumerate(t.rows):
        for c in row:
            if c and c[2] == 1: rows[i] = max(rows[i], sum((b.n * b.pitch if isinstance(b, Para) else b.bottom - b.y) + b.before * .3 for b in c[0]))
    return rows


def _lone(no): return re.compile(rf"(?<![\w./,]){no}(?![\w/]|[.,]\d)")


def _slots(bands, start):
    """Footer lines whose number really follows the page: the rest of the line is the same on another page, or there is nothing else."""
    if start is None: return Counter()
    return Counter(t for i, two in enumerate(bands) for ps in two for b in ps if (t := _slot(b, str(i + start))))


def _slot(b, no):
    t = b.lines[0].text; return _lone(no).sub("#", t, count=1) if _lone(no).search(t) else ""


def _band_xml(b, out, g, no, slots):
    t = _slot(b, no) if no else ""; no = no if t and (slots[t] > 1 or len(re.sub(r"\W", "", t)) < 5) else None
    p = _para(b, out, (b.base - g["L"], g["R"] - b.edge), no, 6); p.before = b.before; return p.xml()


def _columns(c, out):
    got = []
    for i, (bs, (a, b)) in enumerate(zip(c.parts, c.xs)):
        q = _emit(bs, out, a, b)
        if i:
            if not q or not isinstance(q[0], P): q.insert(0, _thin())
            q[0].runs = '<w:r><w:br w:type="column"/></w:r>' + q[0].runs
        got += q
    return got


def _frame(b):
    """Border round the page: how far each side is from the edge of the paper (Word allows 31 points), and its weight."""
    if not b: return None
    l, t, r, d, w, *more = b if isinstance(b, tuple) else (20, 20, 20, 20, 1.5); col, twice = more or ("auto", False)
    return tuple(min(31, max(0, round(v - w / 2))) for v in (t, l, d, r)), min(48, max(4, round(w * 8))), col, "double" if twice else "single"


def _sect(s, kind, start, rids):
    cols = '<w:cols w:space="720"/>'
    if s.get("cols"):
        xs = s["cols"].xs; one = "".join(f'<w:col w:w="{tw(b - a)}" w:space="{tw(xs[i + 1][0] - b) if i + 1 < len(xs) else 0}"/>' for i, (a, b) in enumerate(xs)); cols = f'<w:cols w:num="{len(xs)}" w:space="360" w:equalWidth="0">{one}</w:cols>'
    edge = "".join(f'<w:{e} w:val="{s["border"][3]}" w:sz="{s["border"][1]}" w:space="{v}" w:color="{s["border"][2]}"/>' for e, v in zip(_SIDES, s["border"][0])) if s["border"] else ""
    land = ' w:orient="landscape"' if s["W"] > s["H"] else ""
    return (f'<w:sectPr>{rids}<w:type w:val="{kind}"/><w:pgSz w:w="{tw(s["W"])}" w:h="{tw(s["H"])}"{land}/><w:pgMar w:top="{tw(s["top"])}" w:right="{tw(s["W"] - s["R"])}" w:bottom="{tw(s["H"] - s["floor"])}" w:left="{tw(s["L"])}" w:header="{tw(s["hy"])}" w:footer="{tw(s["fy"])}" w:gutter="0"/>'
            + (f'<w:pgBorders w:offsetFrom="page">{edge}</w:pgBorders>' if s["border"] else "") + (f'<w:pgNumType w:start="{start}"/>' if start is not None else "") + cols + "</w:sectPr>")


def _write(d, body, parts, start):
    """Put the pieces into the file, closing each section in its last paragraph."""
    from docx.opc.packuri import PackURI
    from docx.opc.part import Part
    made = {}
    def band(tag, xml):
        if (tag, xml) not in made:
            word = "header" if tag == "hdr" else "footer"; name = PackURI(f"/word/{word}{len(made) + 1}.xml")
            made[tag, xml] = d.part.relate_to(Part(name, f"application/vnd.openxmlformats-officedocument.wordprocessingml.{word}+xml", f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:{tag} {NS}>{xml or _thin().xml()}</w:{tag}>'.encode(), d.part.package), RT.HEADER if tag == "hdr" else RT.FOOTER)
        return made[tag, xml]
    any_band = any(isinstance(p, tuple) and (p[1]["head"] or p[1]["foot"]) for p in parts); out, tail, fresh, n = [], [], True, 0
    secs = [p for p in parts if isinstance(p, tuple)]
    for p in parts:
        if not isinstance(p, tuple): tail.append(p); continue
        _, s, kind = p; n += 1
        kind = kind or "nextPage"
        if s.get("resumed") and not s.get("cols"): kind = "continuous"
        if s.get("cols"): kind = "continuous"
        rids = f'<w:headerReference w:type="default" r:id="{band("hdr", s["head"])}"/><w:footerReference w:type="default" r:id="{band("ftr", s["foot"])}"/>' if any_band else ""
        xml = _sect(s, kind, start if n == 1 else None, rids)
        if n == len(secs):
            if not tail or not isinstance(tail[-1], P): tail.append(_thin())
            out += tail; out.append(xml)
        else:
            if not tail or not isinstance(tail[-1], P) or tail[-1].sect: tail.append(_thin())
            tail[-1].sect = xml; out += tail
        tail = []
    tree = parse_xml(f'<w:body {NS}>{"".join(p.xml() if isinstance(p, P) else p for p in out)}</w:body>')
    for e in list(tree): body.append(e)


def _styles(d, out):
    """The document's usual text goes into the Normal style, so typing in Word continues in the same look."""
    root = d.styles.element; pr = root.find(qn("w:docDefaults"))
    if pr is not None: root.remove(pr)
    f = out.face; z = int(out.size * 2)
    root.insert(0, parse_xml(f'<w:docDefaults {NS}><w:rPrDefault><w:rPr><w:rFonts w:ascii="{f}" w:hAnsi="{f}" w:eastAsia="{f}" w:cs="{f if f == HINDI else HINDI}"/><w:sz w:val="{z}"/><w:szCs w:val="{z}"/><w:lang w:val="en-IN" w:eastAsia="en-US" w:bidi="hi-IN"/></w:rPr></w:rPrDefault><w:pPrDefault><w:pPr><w:widowControl w:val="0"/><w:spacing w:before="0" w:after="0"/></w:pPr></w:pPrDefault></w:docDefaults>'))
    n = d.styles["Normal"].element
    for t in ("w:rPr", "w:pPr"):
        e = n.find(qn(t))
        if e is not None: n.remove(e)
    s = d.settings.element; c = s.find(qn("w:compat"))
    if c is not None:
        for e in list(c):
            if e.get(qn("w:name")) == "compatibilityMode": e.set(qn("w:val"), "15")
