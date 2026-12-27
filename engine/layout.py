"""PDF page -> lines, paragraphs, tables and pictures, with old-font Hindi already fixed."""
import io, re, statistics as st
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from . import legacy

def _keep_render_mode():
    """These old fonts have no bold cut, so files thicken the letters with an outline (text mode 2).
    pdfminer reads that setting and drops it; keep it on each letter."""
    from pdfminer.converter import PDFLayoutAnalyzer as A
    from pdfminer.pdfdevice import PDFTextDevice as D
    if getattr(A, "_keeps_mode", False): return
    import pdfplumber.page as Q
    Q.ALL_ATTRS.add("render_mode")
    string, char = D.render_string, A.render_char
    def render_string(self, textstate, *a, **k): self._mode = textstate.render; return string(self, textstate, *a, **k)
    def render_char(self, *a, **k):
        adv = char(self, *a, **k); self.cur_item._objs[-1].render_mode = getattr(self, "_mode", 0); return adv
    D.render_string, A.render_char, A._keeps_mode = render_string, render_char, True


_keep_render_mode()
LEGACY_SCALE = .76  # Kruti Dev letters are small for their point size; this keeps line widths alike


@dataclass
class Span:
    text: str; size: float; bold: bool = False; italic: bool = False; underline: bool = False; color: str | None = None; hindi: bool = False; font: str = ""; sup: bool = False; unsure: bool = False


@dataclass
class Seg:  # a stretch of text with no big gap in it
    x0: float; x1: float; y: float; size: float; spans: list


@dataclass
class Line:
    segs: list; y: float
    x0 = property(lambda s: s.segs[0].x0)
    x1 = property(lambda s: s.segs[-1].x1)
    size = property(lambda s: max(g.size for g in s.segs))
    text = property(lambda s: " ".join("".join(p.text for p in g.spans) for g in s.segs))


@dataclass
class Para:
    lines: list; align: str = "left"; left: float = 0; right: float = 0; first: float = 0; before: float = 0; pitch: float = 0; rule: str = ""; tabs: list = field(default_factory=list); y: float = 0; exact: bool = False  # exact: keep the line height whatever the font asks for


@dataclass
class Table:
    rows: list; widths: list; y: float; bottom: float; borders: bool = True; before: float = 0; heights: list = field(default_factory=list); x0: float = 0; indent: float = 0  # rows: list of (blocks, colspan, rowspan) | None


@dataclass
class Picture:
    data: bytes; x0: float; w: float; h: float; y: float; bottom: float; before: float = 0; floating: bool = False  # floating: pinned to its place on the page


def _color(c):
    try:
        c = tuple(float(v) for v in (c if isinstance(c, (tuple, list)) else (c,)))
    except (TypeError, ValueError):
        return None
    if len(c) == 1: c = c * 3
    if len(c) == 4: c = tuple((1 - v) * (1 - c[3]) for v in c[:3])
    if len(c) != 3 or max(c) < .2: return None
    h = "".join("%02X" % round(255 * min(1, max(0, v))) for v in c)
    return None if h == "FFFFFF" else h


def fonts_of(pdf_pages):
    text = defaultdict(list)
    for p in pdf_pages:
        for c in p.chars: text[c["fontname"]].append(c["text"])
    return {f: legacy.font_kind(f, "".join(t)) for f, t in text.items()}


def _face(fn):
    return "Courier New" if "courier" in fn or "mono" in fn else "Calibri" if "calibri" in fn or "carlito" in fn else "Arial" if re.search("arial|helvet|sans|verdana|tahoma|segoe", fn) else "Cambria" if "cambria" in fn else "Times New Roman"


def _raise(segs):
    """Footnote numbers sit a little above their line; hand them back to it."""
    small = [s for s in segs if len(s.spans) == 1 and len(s.spans[0].text) <= 4]; gone = set()
    for s in small:
        for h in segs:
            if h is s or id(h) in gone or h.size < s.size * 1.3 or not .08 < (h.y - s.y) / h.size < .7: continue
            s.spans[0].sup = True; s.spans[0].size = h.spans[0].size
            if abs(s.x0 - h.x1) < h.size * .5: h.spans.append(s.spans[0]); h.x1 = max(h.x1, s.x1); gone.add(id(s)); break
            if abs(h.x0 - s.x1) < h.size * .8: h.spans.insert(0, s.spans[0]); s.spans[0].text += " "; h.x0 = min(h.x0, s.x0); gone.add(id(s)); break
            s.spans[0].sup = False; s.spans[0].size = s.size
    return [s for s in segs if id(s) not in gone]


def _rules(page):
    """Horizontal rules, including ones drawn as many small dots or dashes: (x0, x1, y)."""
    bits = [(r["x0"], r["x1"], (r["top"] + r["bottom"]) / 2) for r in list(page.rects) + list(page.lines) if abs(r["bottom"] - r["top"]) < 2.2 and r["x1"] > r["x0"]]
    rows = defaultdict(list)
    for b in bits: rows[round(b[2])].append(b)
    out = []
    for k in sorted(rows):
        cur = None
        for x0, x1, y in sorted(rows[k]):
            if cur and x0 - cur[1] < 5: cur[1] = max(cur[1], x1)
            else:
                if cur: out.append(cur)
                cur = [x0, x1, y]
        if cur: out.append(cur)
    return [tuple(r) for r in out if r[1] - r[0] > 8]


def _segments(chars, kinds, rules):
    chars = [c for c in chars if c.get("upright", True) and c["size"] > 1 and c["text"]]
    seen, runs, cur = {}, [], None
    ink, blanks = None, 0  # last printed letter, and spaces typed since
    for c in chars:
        y = c["bottom"] if "matrix" not in c else c["_y"]
        key = (c["text"], round(c["x0"]), round(y))
        if c["text"].strip() and key in seen and abs(seen[key]["x0"] - c["x0"]) < .8:
            seen[key]["_bold"] = True; continue  # drawn twice to look bold
        seen[key] = c
        leg = kinds.get(c["fontname"]) == "legacy"
        wide = ink is not None and blanks >= 3 and c["x0"] - ink["x1"] > 2.2 * c["size"]  # a column made with the space bar
        if c["text"].isspace(): blanks += 1; wide = False
        else: ink, blanks = c, 0
        if cur and not (wide and c["fontname"].lower().find("courier") < 0) and abs(cur[-1]["_y"] - y) < c["size"] * .18 and -c["size"] * 1.6 < c["x0"] - cur[-1]["x1"] < c["size"] * (1.5 if cur[-1]["text"].isspace() else 1.0):
            cur.append(c)
        else:
            cur = [c]; runs.append(cur)
        c["_leg"] = leg
    segs = []
    for r in runs:
        while r and r[-1]["text"].isspace(): r.pop()
        while r and r[0]["text"].isspace(): r.pop(0)
        if not r: continue
        groups, prev = [], None
        for c in r:
            fn = c["fontname"].lower()
            leg = c["_leg"]; size = round(c["size"] * 2) / 2
            mid, y = (c["x0"] + c["x1"]) / 2, c["_y"]
            und = any(a - 1 <= mid <= b + 1 and -1 < ry - y < c["size"] * .32 for a, b, ry in rules)
            k = (leg, size, "bold" in fn or "black" in fn or c.get("_bold", False) or c.get("render_mode") == 2, "italic" in fn or "oblique" in fn or bool(c.get("matrix")) and c["matrix"][3] > 0 and .12 < c["matrix"][2] / c["matrix"][3] < .6, und, _color(c.get("non_stroking_color")), "" if leg else _face(fn), c.get("_unsure", False))
            t = c["text"]
            if prev is not None and c["x0"] - prev["x1"] > c["size"] * .22 and not prev["text"].isspace() and not t.isspace(): t = " " + t
            if t.isspace() and groups: groups[-1][1].append(" ")
            elif groups and groups[-1][0] == k: groups[-1][1].append(t)
            else: groups.append((k, [t]))
            prev = c
        spans = []
        for (leg, size, b, i, u, col, face, unsure), t in groups:
            s = "".join(t)
            if leg: s = legacy.to_unicode(s)
            s = re.sub(r"[\x00-\x08\x0b-\x1f\ufffd]", "", re.sub(r"\s", " ", s) if face == "Courier New" else re.sub(r"\s+", " ", s))
            if s: spans.append(Span(s, size * (LEGACY_SCALE if leg else 1), b, i, u, col, bool(re.search("[\u0900-\u097f]", s)), face, unsure=unsure))
        if spans: segs.append(Seg(min(c["x0"] for c in r), max(c["x1"] for c in r), st.median(c["_y"] for c in r), max(c["size"] for c in r), spans))
    return segs


def _blanks(segs, rules, box):
    """A rule with no words on it is a blank to fill in ("Name ______")."""
    out = []
    for x0, x1, y in rules:
        if not (box[0] - 2 <= x0 and x1 <= box[2] + 2 and box[1] <= y <= box[3]) or x1 - x0 > .75 * (box[2] - box[0]) and box[2] - box[0] > 250: continue
        over = [s for s in segs if s.x0 < x1 - 3 and s.x1 > x0 + 3 and -1 < y - s.y < s.size * .45]
        if over: continue
        near = [s for s in segs if abs(y - s.y) < s.size * .5]
        size = near[0].size * LEGACY_SCALE if near else 11
        out.append(Seg(x0, x1, near[0].y if near else y, size, [Span("_" * max(3, int((x1 - x0) / (size * .56))), size)]))
    return out


def _lines(segs):
    lines = []
    for s in sorted(segs, key=lambda s: (s.y, s.x0)):
        for l in reversed(lines[-4:]):
            if abs(l.y - s.y) < max(2.5, min(l.size, s.size) * .33) and all(s.x0 >= g.x1 - 2 or s.x1 <= g.x0 + 2 for g in l.segs):
                l.segs.append(s); break
        else: lines.append(Line([s], s.y))
    for l in lines:
        l.segs.sort(key=lambda s: s.x0)
        joined = [l.segs[0]]
        for s in l.segs[1:]:
            p = joined[-1]
            if s.x0 - p.x1 < p.size * .9:  # near enough to be the same phrase
                if s.x0 - p.x1 > p.size * .12 and not p.spans[-1].text.endswith(" "): p.spans[-1].text += " "
                p.spans += s.spans; p.x1 = max(p.x1, s.x1); p.size = max(p.size, s.size)
            else: joined.append(s)
        l.segs = joined
    return lines


_MARK = re.compile(r"^\s*(?:\(?(?:\d{1,3}|[ivxIVX]{1,5}|[a-zA-Z]|[\u0905-\u0939])[.)\]](?!\d)|\d{1,2}(?:\.\d{1,2}){1,3}\.?\s|[•●▪■➢✓*·-]\s|नोट|टिप्पणी)")


def _paras(lines, left, right):
    out = []; gaps = [b.y - a.y for a, b in zip(lines, lines[1:]) if 0 < b.y - a.y < 3 * a.size]
    usual = st.median(gaps) if gaps else 0
    cur, last = [], None
    def flush():
        if cur: out.append(_shape(list(cur), left, right, usual)); cur.clear()
    for l in lines:
        if cur:
            p = cur[-1]; gap = l.y - p.y
            long = p.x1 - p.x0 > .55 * (right - left) and not p.text.endswith("___") and p.segs[0].spans[0].font != "Courier New"
            word = len(l.text.split(" ")[0]) * l.size * .3
            full = p.x1 + word > right - l.size * .6
            tail_ok = len(l.segs) == 1 and (len(p.segs) == 1 or len(cur) == 1 and len(p.segs) == 2 and _MARK.match(p.text) and p.segs[0].x1 - p.segs[0].x0 < 40)
            shift = l.x0 - (cur[1].x0 if len(cur) > 1 else p.x0)
            same = abs(shift) < l.size * .5 or len(cur) == 1 and (-90 < shift < 60)
            bold = lambda q: all(s.bold for g in q.segs for s in g.spans if s.text.strip())
            if bold(p) and not bold(l) and not l.segs[0].spans[0].bold and p.segs[-1].x1 < right - l.size: flush(); cur.append(l); continue
            if not (full and long and tail_ok and same and gap < max(usual * 1.35, p.size * 1.3) and abs(l.size - p.size) < 2 and not _MARK.match(l.text)): flush()
        cur.append(l)
    flush()
    return out


def _shape(ls, left, right, usual):
    a, z = ls[0], ls[-1]; size = a.size; width = right - left
    p = Para(ls, y=a.y); p.pitch = (z.y - a.y) / (len(ls) - 1) if len(ls) > 1 else min(usual or size * 1.25, size * 1.6)
    p.pitch = max(p.pitch, 1.15 * max(s.size for s in a.segs[0].spans))
    L, R = a.x0 - left, right - a.x1
    if len(ls) == 1:
        if len(a.segs) == 1 and L > size * 1.5 and abs(L - R) < max(size, .05 * width): p.align = "center"
        elif len(a.segs) == 1 and R < size and L > .3 * width: p.align = "right"
        else: p.left = max(0, L)
    else:
        if all(abs((l.x0 - left) - (right - l.x1)) < size for l in ls) and any(l.x0 - left > size for l in ls): p.align = "center"
        else:
            p.left = max(0, min(l.x0 for l in ls[1:]) - left); p.first = a.x0 - left - p.left
            if abs(p.first) < 2: p.first = 0
            ends = [l.x1 for l in ls[:-1]]
            p.align = "justify" if max(ends) - min(ends) < size * .7 and len(ls) > 2 or len(ls) == 2 and right - a.x1 < size * .5 else "left"
            p.right = max(0, right - max(ends)) if right - max(ends) > size * 1.5 else 0
    p.tabs = [s.x0 - left for l in ls[:1] for s in l.segs[1:]]
    return p


def _gutter(lines, left, right):
    """x of the empty strip between two columns of text, if there is one."""
    w = right - left
    if w < 300 or len(lines) < 10: return None
    best = None
    for k in range(35, 66):
        x = left + w * k / 100
        cross = sum(any(s.x0 < x < s.x1 for s in l.segs) for l in lines)
        a = [s for l in lines for s in l.segs if s.x1 <= x]; b = [s for l in lines for s in l.segs if s.x0 >= x]
        span = lambda q: (min(s.y for s in q), max(s.y for s in q)) if q else (0, 0)
        (a0, a1), (b0, b1) = span(a), span(b); beside = min(a1, b1) - max(a0, b0) > .5 * (lines[-1].y - lines[0].y)
        wide = lambda q: sum(s.x1 - s.x0 > w * .2 for s in q) >= 8
        if cross <= len(lines) * .12 and beside and wide(a) and wide(b) and (best is None or cross < best[0]): best = (cross, x)
    return best and best[1]


def blocks(segs, rules, box, depth=0, edges=None):
    segs = _raise(segs + _blanks(segs, rules, box))
    if not segs: return []
    lines = _lines(segs); left = min(l.x0 for l in lines)
    rights = sorted(l.x1 for l in lines); right = rights[-1]
    if edges: left, right = edges
    elif depth: left, right = box[0] + 4, box[2] - 4
    elif len(rights) > 5:  # ignore a stray mark in the margin
        right = max(r for r in rights if sum(abs(r - q) < 6 for q in rights) >= 2) if any(sum(abs(r - q) < 6 for q in rights) >= 2 for r in rights) else right
    g = None if depth else _gutter(lines, left, right)
    if not g: return _paras(lines, left, right)
    out, band = [], []
    def flush():
        if not band: return
        a = [s for l in band for s in l.segs if s.x1 <= g]; b = [s for l in band for s in l.segs if s.x0 >= g]
        if a and b:
            y0, y1 = band[0].y, band[-1].y
            cell = lambda q: _paras(_lines(q), min(s.x0 for s in q), sorted(s.x1 for s in q)[-max(1, len(q) // 12)])
            out.append(Table([[(cell(a), 1, 1, None), (cell(b), 1, 1, None)]], [g - left, right - g], y0 - 8, y1 + 2, borders=False, x0=left))
        else: out.extend(_paras(list(band), left, right))
        band.clear()
    for l in lines:
        if any(s.x0 < g < s.x1 for s in l.segs): flush(); out += _paras([l], left, right)
        else: band.append(l)
    flush()
    return out


def _table(t, segs, rules, fills=()):
    xs = sorted({round(v, 1) for c in t.cells for v in (c[0], c[2])}); ys = sorted({round(v, 1) for c in t.cells for v in (c[1], c[3])})
    def squash(v):
        o = [v[0]]
        for q in v[1:]:
            if q - o[-1] > 3: o.append(q)
        return o
    xs, ys = squash(xs), squash(ys)
    near = lambda v, q: min(range(len(v)), key=lambda i: abs(v[i] - q))
    nr, nc = len(ys) - 1, len(xs) - 1
    if nr < 1 or nc < 1 or nr * nc < 2: return None
    grid = [[None] * nc for _ in range(nr)]; used = [[False] * nc for _ in range(nr)]
    for c in sorted(t.cells, key=lambda c: (c[1], c[0])):
        a, b, i, j = near(xs, c[0]), near(xs, c[2]), near(ys, c[1]), near(ys, c[3])
        if b <= a or j <= i or used[i][a]: continue
        inside = [s for s in segs if c[0] - 1 <= (s.x0 + s.x1) / 2 <= c[2] + 1 and c[1] - 1 <= s.y - s.size * .3 <= c[3] + 1]
        inner = [r for r in rules if r[0] > c[0] + 2 and r[1] < c[2] - 2 and c[1] + 2 < r[2] < c[3] - 2]
        area = (c[2] - c[0]) * (c[3] - c[1]); shade = None
        for r, col in fills:
            w, h = min(c[2], r["x1"]) - max(c[0], r["x0"]), min(c[3], r["bottom"]) - max(c[1], r["top"])
            if w > 0 and h > 0 and w * h > .6 * area: shade = col
        grid[i][a] = (blocks(inside, inner, c, 1), b - a, j - i, shade)
        for y in range(i, j):
            for x in range(a, b): used[y][x] = True
    for i in range(nr):
        for a in range(nc):
            if not used[i][a]: grid[i][a] = ([], 1, 1, None)
    return Table(grid, [b - a for a, b in zip(xs, xs[1:])], t.bbox[1], t.bbox[3], x0=t.bbox[0], heights=[b - a for a, b in zip(ys, ys[1:])])


def _split(chars, cells):
    """Break runs at table cell edges, so neighbouring cells never merge."""
    def home(c):
        x, y = (c["x0"] + c["x1"]) / 2, (c["top"] + c["bottom"]) / 2
        return next((i for i, b in enumerate(cells) if b[0] <= x <= b[2] and b[1] <= y <= b[3]), -1)
    out = defaultdict(list)
    for c in chars: out[home(c) if cells else -1].append(c)
    return out


def baselines(page):
    for c in page.chars: c["_y"] = float(page.height) + float(page.bbox[1]) - c["matrix"][5] if c.get("matrix") else c["bottom"]


def page_blocks(page, kinds, render=None, chars=None):
    H = float(page.height); baselines(page); chars = page.chars if chars is None else chars
    rules = _rules(page); tables = []
    if len(page.rects) + len(page.lines) + len(page.curves) < 4000:
        lined = page.filter(lambda o: not (o["object_type"] == "rect" and min(o["width"], o["height"]) > 3 and o.get("fill") and not o.get("stroke")))  # shading is not a border
        tables = [t for t in lined.find_tables() if len(t.cells) > 1 and any(c["text"].strip() for c in chars if t.bbox[0] < c["x0"] < t.bbox[2] and t.bbox[1] < c["top"] < t.bbox[3])]
    cells = [c for t in tables for c in t.cells]; by = _split(chars, cells)
    out = []; n = 0; fills = [(r, k) for r in page.rects if r.get("fill") and r["height"] > 4 and r["width"] > 4 and (k := _color(r.get("non_stroking_color")))]
    for t in tables:
        segs = []
        for c in t.cells: segs += _segments(by.get(n, []), kinds, [r for r in rules if r[0] > c[0] + 2 and r[1] < c[2] - 2]); n += 1
        tb = _table(t, segs, rules, fills)
        if tb: out.append(tb)
        else: by[-1] += [c for i in range(n - len(t.cells), n) for c in by.get(i, [])]
    free = [r for r in rules if not any(t.bbox[0] - 3 <= r[0] and r[1] <= t.bbox[2] + 3 and t.bbox[1] - 3 <= r[2] <= t.bbox[3] + 3 for t in tables)]
    segs = _segments(by.get(-1, []), kinds, free)
    W = float(page.width); tall = [r for r in list(page.rects) + list(page.lines) if r["width"] < 5 and r["height"] > .6 * H]
    border = len(tall) >= 2 and max(r["x0"] for r in tall) - min(r["x0"] for r in tall) > .7 * W or any(r["width"] > .7 * W and r["height"] > .6 * H and r.get("stroke") for r in page.rects)
    # text between tables is laid out band by band, so it never flows across one
    edges = [0] + [v for t in sorted(out, key=lambda t: t.y) for v in (t.y, t.bottom)] + [H]
    body = [s for s in segs]; left = min((s.x0 for s in body), default=0); right = max((s.x1 for s in body), default=float(page.width))
    ends = sorted(s.x1 for s in body); right = next((r for r in reversed(ends) if sum(abs(r - q) < 6 for q in ends) >= 3), right)
    for a, b in zip(edges[::2], edges[1::2]):
        out += blocks([s for s in body if a - 2 <= s.y - s.size * .3 < b + 2], [r for r in free if a <= r[2] <= b], (left, a, max(right, max((r[1] for r in free), default=0)), b), edges=(left, right)) if b > a else []
    for x0, x1, y in free:  # full-width rules under a header or over a footer
        if x1 - x0 < .75 * (right - left) or border and x1 - x0 > .85 * W: continue
        ps = [p for p in out if isinstance(p, Para)]
        up = [p for p in ps if -2 < y - (p.y + p.pitch * (len(p.lines) - 1)) < 16]; dn = [p for p in ps if 0 < p.y - y < 24]
        if up: up[-1].rule = "bottom"
        elif dn: dn[0].rule = "top"
    if render:
        for im in page.images[:30]:
            w, h = im["x1"] - im["x0"], im["bottom"] - im["top"]
            if w < 12 or h < 12 or w * h > .8 * float(page.width) * H: continue
            data = render((max(0, im["x0"]), max(0, im["top"]), min(float(page.width), im["x1"]), min(H, im["bottom"])))
            if data: out.append(Picture(data, im["x0"], w, h, im["top"], im["bottom"]))
    out.sort(key=lambda b: b.y)
    return out, bool(border)
