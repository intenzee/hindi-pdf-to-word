"""PDF page -> paragraphs, tables, columns and pictures, with old-font Hindi already fixed.

1. ink(): the page's lines, shading and drawings.   2. grids(): real tables from crossing lines.
3. figures(): drawings and photos kept as pictures. 4. arrange(): text to lines, paragraphs, columns, unruled tables."""
import copy, math, re, statistics as st
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pdfminer.pdfcolor import PDFColorSpace
from pdfminer.pdftypes import resolve1
from . import legacy, metrics


def _keep_render_mode():
    """These old fonts have no bold cut, so files thicken the letters with an outline (text mode 2).
    pdfminer reads that setting and drops it; keep it on each letter."""
    from pdfminer.converter import PDFLayoutAnalyzer as A
    from pdfminer.pdfdevice import PDFTextDevice as D
    if getattr(A, "_keeps_mode", False): return
    import pdfplumber.page as Q
    Q.ALL_ATTRS.update(("render_mode", "cid", "stretch"))
    string, char = D.render_string, A.render_char
    def render_string(self, textstate, *a, **k): self._mode, self._wide = textstate.render, textstate.scaling / 100; return string(self, textstate, *a, **k)
    def render_char(self, *a, **k):
        adv = char(self, *a, **k); o = self.cur_item._objs[-1]; o.stretch = getattr(self, "_wide", 1); n, f = k.get("cid", a[5] if len(a) > 5 else None), k.get("font", a[1] if len(a) > 1 else None); o.render_mode, o.cid = getattr(self, "_mode", 0), n if n is None or getattr(f, "is_multibyte", lambda: True)() else -1 - n; return adv  # cid: which shape of the font, whatever letter the file claims (below 0: numbered by letter code)
    D.render_string, A.render_char, A._keeps_mode = render_string, render_char, True
    from pdfminer.pdfpage import PDFPage
    start = PDFPage.__init__
    def begin(self, *a, **k):  # readers show the crop box only; what lies outside it is not part of the page
        start(self, *a, **k); m, c = self.mediabox, self.cropbox; b = (max(m[0], c[0]), max(m[1], c[1]), min(m[2], c[2]), min(m[3], c[3]))
        if b[2] - b[0] > 30 and b[3] - b[1] > 30 and max(abs(p - q) for p, q in zip(b, (0, 0, m[2], m[3]))) > 1:
            z = [0, 0, b[2] - b[0], b[3] - b[1]]; self.mediabox = self.cropbox = b; self.attrs = {**self.attrs, "MediaBox": z, "CropBox": z}  # pdfplumber would add the corner back on
    PDFPage.__init__ = begin

    from pdfminer.pdfinterp import PDFPageInterpreter as I
    init, fill, line = I.init_resources, I.do_scn, I.do_SCN
    def init_resources(self, res):
        init(self, res)
        spaces = resolve1((resolve1(res) or {}).get("ColorSpace"))
        for name, spec in (spaces if isinstance(spaces, dict) else {}).items():
            try: inks = _inks(resolve1(spec))
            except Exception: continue  # an odd colour table: the plain reading of the numbers stays
            if inks: self.csmap[name] = q = copy.copy(self.csmap.get(name) or PDFColorSpace("DeviceN", len(inks[1]) if inks[0] == "mix" else 1)); q.inks = inks
    def paint(do, space, colour):
        def go(self):
            do(self); g = self.graphicstate; inks, v = getattr(getattr(g, space), "inks", None), getattr(g, colour)
            if inks: v = v if isinstance(v, (tuple, list)) else (v,); setattr(g, colour, tuple(a + (b - a) * v[0] for a, b in zip(*inks[1])) if inks[0] == "tint" else tuple(min(1, sum(q[i] * t for q, t in zip(inks[1], v))) for i in range(4)))
        return go
    I.init_resources, I.do_scn, I.do_SCN = init_resources, paint(fill, "ncs", "ncolor"), paint(line, "scs", "scolor")


def _inks(spec):
    """A named ink (Separation) or several (DeviceN): -> ("tint", (colour at 0, colour at full)) or ("mix", CMYK share of each ink)."""
    kind = getattr(spec[0], "name", "") if isinstance(spec, list) else ""
    if kind not in ("Separation", "DeviceN"): return None
    names = [resolve1(n).name for n in (resolve1(spec[1]) if kind == "DeviceN" else [spec[1]])]; cmyk = {n: tuple(int(i == j) for j in range(4)) for i, n in enumerate(("Cyan", "Magenta", "Yellow", "Black"))}
    if all(n in cmyk for n in names): return "mix", [cmyk[n] for n in names]
    if len(names) > 1: return None
    f = resolve1(spec[3]); d = {k: resolve1(v) for k, v in getattr(f, "attrs", f).items()}
    if d["FunctionType"] == 2: ends = d.get("C0", [0]), d.get("C1", [1])
    elif d["FunctionType"] == 0 and d["BitsPerSample"] == 8:
        raw, out = f.get_data(), d.get("Decode") or d["Range"]; n = len(out) // 2; last = (resolve1(d["Size"])[0] - 1) * n
        ends = [[out[2 * i] + (out[2 * i + 1] - out[2 * i]) * raw[at + i] / 255 for i in range(n)] for at in (0, last)]
    else: ends = (1,), (0,)  # a programme: more ink is darker
    return ("tint", ends) if len(ends[0]) in (1, 3, 4) else None


_keep_render_mode()
LEGACY_SCALE = .81  # Kruti Dev letters are small for their point size; this keeps line widths alike
WHITE = "FFFFFF"


@dataclass
class Span:
    text: str; size: float; bold: bool = False; italic: bool = False; underline: bool = False; color: str | None = None; hindi: bool = False; font: str = ""; sup: bool = False; unsure: bool = False; link: str = ""; track: float = 0  # track: extra space after every letter


@dataclass
class Seg:  # a stretch of text with no big gap in it
    x0: float; x1: float; y: float; size: float; spans: list; chars: list = field(default_factory=list); near: bool = False  # near: only one stretched space before it


@dataclass
class Line:
    segs: list; y: float
    x0 = property(lambda s: s.segs[0].x0)
    x1 = property(lambda s: s.segs[-1].x1)
    size = property(lambda s: max(g.size for g in s.segs))
    text = property(lambda s: " ".join("".join(p.text for p in g.spans) for g in s.segs))


@dataclass
class Para:  # left, right, first and tabs are measured from base (and edge), the sides of the text area it sits in
    lines: list; align: str = "left"; left: float = 0; right: float = 0; first: float = 0; before: float = 0; pitch: float = 0; rule: str = ""; tabs: list = field(default_factory=list); y: float = 0
    base: float | None = None; edge: float | None = None; shade: str | None = None; fixed: bool = False  # fixed: keep the line height whatever the font asks for (scans)
    x0 = property(lambda s: min(l.x0 for l in s.lines)); x1 = property(lambda s: max(l.x1 for l in s.lines)); bottom = property(lambda s: s.lines[-1].y + s.lines[-1].size * .25)


@dataclass
class Table:
    # rows: list of (blocks, colspan, rowspan, shade[, dict(edges=, valign=, turn=)]) | None
    rows: list; widths: list; y: float; bottom: float; borders: bool = True; before: float = 0; heights: list = field(default_factory=list); x0: float = 0; indent: float = 0; tops: list = field(default_factory=list)  # tops: where each row began on the page, whatever its height becomes
    x1 = property(lambda s: s.x0 + sum(s.widths))


@dataclass
class Columns:  # newspaper columns: text runs down the first, then the next
    parts: list; xs: list; y: float; bottom: float; before: float = 0


@dataclass
class Picture:
    data: bytes; x0: float; w: float; h: float; y: float; bottom: float; before: float = 0; floating: bool = False; front: bool = False  # floating: pinned to its place on the page; front: over the text, not under it
    x1 = property(lambda s: s.x0 + s.w)


@dataclass
class Note(Picture):  # words in the margin beside the text
    blocks: list = field(default_factory=list)


_PRESS = [bytes.fromhex(v) for v in "FFFFFF 231F20 FFF101 191A00 ED028C 150000 EE1D23 170000 00AEEF 000424 00A54F 000400 2E3092 000001 363539 000000".split()]  # what the 16 full mixes of cyan, magenta, yellow and black look like in a PDF reader


def _color(c):
    try: c = tuple(float(v) for v in (c if isinstance(c, (tuple, list)) else (c,)))
    except (TypeError, ValueError): return None
    if len(c) == 1: c = c * 3
    if len(c) == 4:
        w = [math.prod(v if n >> (3 - i) & 1 else 1 - v for i, v in enumerate(min(1, max(0, v)) for v in c)) for n in range(16)]; c = tuple(sum(a * p[i] for a, p in zip(w, _PRESS)) / 255 for i in range(3))
    if len(c) != 3 or max(c) < .2: return None
    return "".join("%02X" % round(255 * min(1, max(0, v))) for v in c)


def _dark(h): return h and sum(int(h[i:i + 2], 16) * w for i, w in ((0, .3), (2, .59), (4, .11))) < 140


# ---------- fonts ----------
class Fonts(dict):
    """font name -> legacy | old_other | plain, plus the Word font and size factor that match it."""
    def __init__(s): super().__init__(); s.scale, s.face, s.bold, s.swap = {}, {}, {}, {}


_FACES = [(re.compile(k, re.I), v) for k, v in (("courier|consolas|\\bmono", "Courier New"), ("calibri|carlito", "Calibri"), ("cambria|caladea", "Cambria"), ("verdana", "Verdana"), ("georgia", "Georgia"), ("tahoma", "Tahoma"), ("trebuchet", "Trebuchet MS"),
          ("bookman", "Bookman Old Style"), ("palatino|bookantiqua", "Book Antiqua"), ("garamond", "Garamond"), ("century ?gothic", "Century Gothic"), ("segoe ?ui", "Segoe UI"), ("candara", "Candara"), ("comic", "Comic Sans MS"), ("arial ?narrow", "Arial Narrow"),
          ("times|liberation ?serif|nimbusrom|tinos|cmr\\d", "Times New Roman"), ("arial|helvet|liberation ?sans|arimo|nimbussan", "Arial"))]


def _bold(fn): return bool(re.search("bold|black|heavy|semibold|demi", fn, re.I)) and "semilight" not in fn.lower()


def _true_widths(pages):
    """Some fonts state widths several times too big while every letter is placed by hand. The step to the next letter tells the real width."""
    step, by = defaultdict(list), defaultdict(list)
    for p in pages:
        for c in p.chars: by[c["fontname"]].append(c)
        for a, b in zip(p.chars, p.chars[1:]):
            w = a["x1"] - a["x0"]
            if w > 0 and a["fontname"] == b["fontname"] and a["bottom"] == b["bottom"] and b["x0"] > a["x0"]: step[a["fontname"]].append((b["x0"] - a["x0"]) / w)
    for f, v in step.items():
        if len(v) > 20 and (k := st.median(v)) < .6:
            for c in by[f]: c["x1"] = c["x0"] + (c["x1"] - c["x0"]) * k


def fonts_of(pages):
    _true_widths(pages)
    text, wide, runs, ends = defaultdict(list), defaultdict(lambda: defaultdict(list)), defaultdict(list), defaultdict(dict)  # ends: narrowest and widest shape of a letter
    for p in pages:
        prev = None
        for c in p.chars:
            f, t = c["fontname"], c["text"]
            if prev and prev["fontname"] == f and abs(prev["top"] - c["top"]) > c["size"] * .5 and not prev["text"].isspace() and not t.isspace(): text[f].append(" ")
            text[f].append(t); w = (c["x1"] - c["x0"]) / (c["size"] or 1)
            v = w
            if c.get("upright") and "matrix" in c and c["size"] > 1 and c["matrix"][0] * c["matrix"][3] > 0: v = w * c["matrix"][3] / c["matrix"][0] / (c.get("stretch") or 1); a, b = ends[f].get(t, (v, v)); ends[f][t] = min(a, v), max(b, v)
            if len(wide[f][t]) < 3000: wide[f][t].append(v)  # the shape's own width, before any stretching
            if len(runs[f]) < 4000: runs[f].append((t, c["x0"] / (c["size"] or 1), c["x1"] / (c["size"] or 1), round(c["top"]), c.get("upright", True)))
            prev = c
    k = Fonts(); k.boxes = {f for f, t in text.items() if len({x for x in t if x.strip()}) == 1}  # fonts used for one shape only: a box to tick
    joined = {f: "".join(t) for f, t in text.items()}
    for f, t in joined.items(): k[f] = legacy.font_kind(f, t)
    if "legacy" in k.values():
        for f, t in joined.items():
            if k[f] == "plain": k[f] = legacy.font_kind(f, t, True)
    for f in k:
        w = {t: st.median(v) for t, v in wide[f].items() if len(t) == 1}; name = f.split("+")[-1]; k.bold[f] = _bold(name)
        own = legacy.own_codes(name, text[f]) if k[f] != "plain" else False
        if own is not False:
            if own and any(b - a > .03 for t, (a, b) in ends[f].items() if t.strip()): own = None  # two widths: the file uses one letter for two shapes, so only reading helps
            k[f], k.swap[f] = "legacy" if own else "old_other", own or {}
        elif k[f] == "legacy": k.swap[f] = legacy.variant({chr(ord(t) - 0xF000) if 0xF020 <= ord(t) <= 0xF0FF else t: v for t, v in w.items()})
        if k[f] == "legacy" or re.search("[\u0915-\u0939]", joined[f]):
            k.face[f] = "Nirmala UI"; k.scale[f] = 1 if "nirmala" in name.lower() else _hindi_scale(runs[f], w.get(" ", .3), k[f] == "legacy" and k.swap[f], k.bold[f]); continue
        face = next((v for r, v in _FACES if r.search(name)), None)
        if not face:
            face, heavy, off = metrics.nearest(w); mono = {round(v, 2) for t, v in w.items() if t.isalnum()}
            if off < .02: k.bold[f] = heavy  # a font without a name, known by its widths
            if len(mono) == 1 and sum(t.isalpha() for t in w) > 7: face = "Courier New"
            elif off > .06: face = "Arial" if off < 9 and re.search("sans|gothic|ui\\b|myriad|poppins|roboto|open|lato|noto(?!.*serif)|frutiger|avant", name, re.I) else face or "Times New Roman"
        both = [(v, metrics.width(t, face, k.bold[f])) for t, v in w.items() if t.isalnum()]
        r = sum(a for a, _ in both) / (sum(b for _, b in both) or 1) if len(both) > 7 else 1
        k.face[f], k.scale[f] = face, 1 if .94 < r < 1.06 or not .5 < r < 1.6 else min(1.15, max(.8, r))
    return k


def _hindi_scale(run, space, leg, bold):  # leg: letters an old font swaps, False for Unicode
    """Size of Nirmala UI that fills a line as this font does (halfway between matching the letters and matching the line)."""
    words, cur = [], []
    for t, a, b, top, up in run + [(" ", 0, 0, 0, True)]:
        if not up: continue
        if t.isspace() or cur and (abs(a - cur[-1][2]) > .3 or top != cur[-1][3]):
            if len(cur) > 2: words.append(("".join(c[0] for c in cur), cur[-1][2] - cur[0][1]))
            cur = []
        if not t.isspace(): cur.append((leg.get(t, t) if leg else t, a, b, top))
    pairs = [(w, metrics.width(legacy.to_unicode(t) if leg is not False else t, "Nirmala UI", bold)) for t, w in words]; pairs = [(a, b) for a, b in pairs if b and .4 < a / b < 1.8]
    if len(pairs) < 8: return LEGACY_SCALE if leg is not False else 1
    r = st.median(a / b for a, b in pairs); n = len(pairs); b = sum(b for _, b in pairs)
    return min(1.15, max(.65, (r + (r * b + n * min(space, .6)) / (b + n * .273)) / 2))


# ---------- the page's ink ----------
@dataclass
class Ink:
    h: list; v: list; fills: list; odd: list; boxes: list = field(default_factory=list)  # h: [x0, x1, y, weight, colour], v: [y0, y1, x, weight, colour], fills: (x0, top, x1, bottom, colour), odd: boxes of curves, boxes: little squares to tick or write in


def ink(page):
    k = Ink([], [], [], [])
    def stroke(x0, y0, x1, y1, w, c):
        if c == WHITE: return
        if x1 - x0 < 2.6 and y1 - y0 < 2.6: k.h.append([x0, x1, (y0 + y1) / 2, w, c]); k.v.append([y0, y1, (x0 + x1) / 2, w, c])  # a dot of a dotted line
        elif y1 - y0 < 2.6: k.h.append([x0, x1, (y0 + y1) / 2, w, c])
        elif x1 - x0 < 2.6: k.v.append([y0, y1, (x0 + x1) / 2, w, c])
    def box(r, fill, line):
        x0, y0, x1, y1 = r["x0"], r["top"], r["x1"], r["bottom"]; w, h = x1 - x0, y1 - y0; col = _color(r.get("non_stroking_color")); edge = _color(r.get("stroking_color")); lw = float(r.get("linewidth") or .5)
        if min(w, h) < 2.6 or fill and min(w, h) < 5 and max(w, h) > 200:
            if w < h: x0 = x1 = (x0 + x1) / 2
            else: y0 = y1 = (y0 + y1) / 2
            if fill or line: stroke(x0, y0, x1, y1, max(.25, min(w, h) if fill else lw), col if fill else edge)
            return
        if fill and col != WHITE and (col or r.get("non_stroking_color") is not None and not re.search("[A-Za-z]", str(r["non_stroking_color"]))): k.fills.append((x0, y0, x1, y1, col or "000000"))
        if line and edge != WHITE:
            for a in ((x0, y0, x1, y0), (x0, y1, x1, y1), (x0, y0, x0, y1), (x1, y0, x1, y1)): stroke(*a, lw, edge)
    for r in page.rects: box(r, r.get("fill"), r.get("stroke") and (r.get("linewidth") is None or float(r["linewidth"]) > 0 or not r.get("fill")))
    for l in page.lines:
        if min(l["x1"] - l["x0"], l["bottom"] - l["top"]) < 2.6: stroke(l["x0"], l["top"], l["x1"], l["bottom"], float(l.get("linewidth") or .5), _color(l.get("stroking_color")))
        else: k.odd.append((l["x0"], l["top"], l["x1"], l["bottom"]))
    def framed(c): p = c.get("pts") or []; return len(p) > 4 and min(c["x1"] - c["x0"], c["bottom"] - c["top"]) > 7 and all(min(x - c["x0"], c["x1"] - x) < 1.6 or min(y - c["top"], c["bottom"] - y) < 1.6 for x, y in p)
    odd = [c for c in page.curves if framed(c)] if len(page.curves) < 3000 else []; done = set()
    for i, c in enumerate(odd):  # an outline drawn as two shapes, one just inside the other, is a box
        q = next((q for q in odd[i + 1:i + 3] if all(abs(c[k] - q[k]) < 3 for k in ("x0", "x1", "top", "bottom"))), None)
        if not q or id(c) in done: continue
        done |= {id(c), id(q)}; b = tuple((c[k] + q[k]) / 2 for k in ("x0", "top", "x1", "bottom")); line = next((x for x in (c, q) if x.get("stroke") and not x.get("fill")), None); col = _color(line.get("stroking_color") if line else c.get("non_stroking_color"))
        if line and (f := q if line is c else c).get("fill") and (tint := _color(f.get("non_stroking_color"))) not in (None, WHITE): k.fills.append((*b, tint))
        if max(b[2] - b[0], b[3] - b[1]) < 26: k.boxes.append(b)
        else:
            for a in ((b[0], b[1], b[2], b[1]), (b[0], b[3], b[2], b[3]), (b[0], b[1], b[0], b[3]), (b[2], b[1], b[2], b[3])): stroke(*a, 1, col)
    for c in page.curves:
        if id(c) in done: continue
        p = c.get("pts") or []
        if p and len(p) < 40 and all(abs(a[0] - b[0]) < .6 or abs(a[1] - b[1]) < .6 for a, b in zip(p, p[1:])) and not any(s[0] == "c" for s in c.get("path") or []):
            if len(p) <= 6 and c.get("fill"): box(c, True, False)
            elif c.get("stroke"):
                for a, b in zip(p, p[1:]): stroke(min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]), float(c.get("linewidth") or .5), _color(c.get("stroking_color")))
            continue
        if c["x1"] - c["x0"] > 1 or c["bottom"] - c["top"] > 1:
            if c["bottom"] - c["top"] < 2 and c["x1"] - c["x0"] > 10: stroke(c["x0"], c["top"], c["x1"], c["bottom"], .5, _color(c.get("stroking_color") if c.get("stroke") else c.get("non_stroking_color")))
            elif _color(c.get("non_stroking_color") if c.get("fill") else c.get("stroking_color")) != WHITE: k.odd.append((c["x0"], c["top"], c["x1"], c["bottom"]))
    k.h, k.v = _join(k.h), _join(k.v); return k


def _join(bits):
    """Glue pieces lying on one line: table borders arrive cell by cell, dotted lines dot by dot."""
    rows, out = [], []
    for b in sorted(bits, key=lambda b: b[2]):
        if rows and b[2] - rows[-1][0][2] < .9: rows[-1].append(b)
        else: rows.append([b])
    for r in rows:
        cur = None
        for b in sorted(r, key=lambda b: tuple("" if v is None else v for v in b)):
            small = cur and b[1] - b[0] < 14 and cur[5] < 14
            if cur and b[0] - cur[1] < (5 if small else 1.6): cur[1] = max(cur[1], b[1]); cur[3] = max(cur[3], b[3]); cur[5] = max(cur[5], b[1] - b[0])
            else:
                cur = [*b, b[1] - b[0]]; out.append(cur)
    return [b[:5] + [b[5] < 3 and b[1] - b[0] > 30] for b in out if b[1] - b[0] > 5]  # last: made of dots


# ---------- tables drawn with lines ----------
def _cluster(v, gap):
    out = []
    for q in sorted(v):
        if out and q - out[-1][-1] < gap: out[-1].append(q)
        else: out.append([q])
    return [sum(g) / len(g) for g in out]


@dataclass
class Grid:
    xs: list; ys: list; cells: list; page_frame: bool = False  # cells: [row, col, rowspan, colspan, edges(top,left,bottom,right)]
    x0 = property(lambda s: s.xs[0]); x1 = property(lambda s: s.xs[-1]); y = property(lambda s: s.ys[0]); bottom = property(lambda s: s.ys[-1])
    def box(s, c): return s.xs[c[1]], s.ys[c[0]], s.xs[c[1] + c[3]], s.ys[c[0] + c[2]]


def grids(k, W, H):
    """Tables and boxes made by crossing lines. Returns the grids and the horizontal lines left over."""
    # a frame around the whole page is a page border, not a table
    frame = False; far = lambda b, n: b[1] - b[0] > .6 * n
    tall = [b for b in k.v if far(b, H)]; long = [b for b in k.h if far(b, W)]
    if len(tall) >= 2 and len(long) >= 2:
        l, r = min(b[2] for b in tall), max(b[2] for b in tall); t, d = min(b[2] for b in long), max(b[2] for b in long)
        if r - l > .72 * W and d - t > .72 * H and all(any(abs(b[2] - e) < 4 for b in g) for g, e in ((tall, l), (tall, r), (long, t), (long, d))) and min(l, W - r) < .1 * W and min(t, H - d) < .1 * H and not _inside_lines(k, l, r, t, d):
            side = [b for b in tall if b[2] < l + 9]; frame = (l, t, W - r, H - d, max(b[3] for b in tall), Counter(b[4] for b in side).most_common(1)[0][0] or "000000", max(b[2] for b in side) - l > 1.4)
            k.v = [b for b in k.v if not (far(b, H) and (b[2] < l + 9 or b[2] > r - 9))]; k.h = [b for b in k.h if not (far(b, W) and (b[2] < t + 9 or b[2] > d - 9))]
    n = len(k.h); up = list(range(n + len(k.v)))
    def find(i):
        while up[i] != i: up[i] = up[up[i]]; i = up[i]
        return i
    order = sorted(range(n), key=lambda i: k.h[i][2]); ys = [k.h[i][2] for i in order]
    import bisect
    for j, (y0, y1, x, *_) in enumerate(k.v):
        for q in range(bisect.bisect_left(ys, y0 - 2.6), bisect.bisect_right(ys, y1 + 2.6)):
            h = k.h[order[q]]
            if h[0] - 2.6 <= x <= h[1] + 2.6: up[find(order[q])] = find(n + j)
    sets = defaultdict(lambda: ([], []))
    for i, b in enumerate(k.h): sets[find(i)][0].append(b)
    for j, b in enumerate(k.v): sets[find(n + j)][1].append(b)
    out, free = [], []
    for hs, vs in sets.values():
        g = _grid(hs, vs)
        if g: out.append(g)
        else: free += hs
    return sorted(out, key=lambda g: -(g.x1 - g.x0) * (g.bottom - g.y)), free, frame


def _inside_lines(k, l, r, t, d):
    """Lines that join the frame: then the frame is the outside of a table."""
    return sum(l + 9 < b[2] < r - 9 and (abs(b[0] - t) < 3 or abs(b[1] - d) < 3) and b[1] - b[0] > 40 for b in k.v) + sum(t + 9 < b[2] < d - 9 and abs(b[0] - l) < 3 and abs(b[1] - r) < 3 for b in k.h) >= 2


def _grid(hs, vs):
    if len(hs) < 2 or not vs: return None
    xs, ys = _cluster([b[2] for b in vs], 3.2), _cluster([b[2] for b in hs], 3.2)
    for e, pick in ((min(b[0] for b in hs), 0), (max(b[1] for b in hs), -1)):  # sides left open
        if abs(e - xs[pick]) > 8 and sum(abs(b[0 if pick == 0 else 1] - e) < 3 for b in hs) >= 2: xs.insert(0, e) if pick == 0 else xs.append(e)
    for e, pick in ((min(b[0] for b in vs), 0), (max(b[1] for b in vs), -1)):
        if abs(e - ys[pick]) > 8 and sum(abs(b[0 if pick == 0 else 1] - e) < 3 for b in vs) >= 2: ys.insert(0, e) if pick == 0 else ys.append(e)
    nr, nc = len(ys) - 1, len(xs) - 1
    if nr < 1 or nc < 1 or nr * nc > 6000: return None
    def edges(bits, at, along):
        got = [[None] * (len(along) - 1) for _ in at]
        for b in bits:
            i = min(range(len(at)), key=lambda i: abs(at[i] - b[2]))
            for j in range(len(along) - 1):
                a, z = along[j], along[j + 1]
                if min(b[1], z) - max(b[0], a) > .55 * (z - a): got[i][j] = (b[3], b[4])
        return got
    H, V = edges(hs, ys, xs), edges(vs, xs, ys)  # H[row line][col], V[col line][row]
    up = {(r, c): (r, c) for r in range(nr) for c in range(nc)}
    def find(p):
        while up[p] != p: up[p] = up[up[p]]; p = up[p]
        return p
    for r in range(nr):
        for c in range(nc):
            if c + 1 < nc and not V[c + 1][r]: up[find((r, c))] = find((r, c + 1))
            if r + 1 < nr and not H[r + 1][c]: up[find((r, c))] = find((r + 1, c))
    parts = defaultdict(list)
    for p in up: parts[find(p)].append(p)
    cells = []
    for ps in parts.values():
        r0, r1, c0, c1 = min(p[0] for p in ps), max(p[0] for p in ps), min(p[1] for p in ps), max(p[1] for p in ps)
        whole = len(ps) == (r1 - r0 + 1) * (c1 - c0 + 1)
        for r, c, rs, cs in [(r0, c0, r1 - r0 + 1, c1 - c0 + 1)] if whole else [(r, c, 1, 1) for r, c in ps]:
            cells.append([r, c, rs, cs, (H[r][c], V[c][r], H[r + rs][c], V[c + cs][r])])
    if len(cells) == 1 and not all(cells[0][4]): return None
    return Grid(xs, ys, sorted(cells, key=lambda c: c[:2]))


# ---------- drawings and photos ----------
def figures(page, k, gs, chars, W, H, kinds={}):
    """Boxes to keep as pictures. Text inside such a box belongs to the picture."""
    imgs = [(max(0, m["x0"]), max(0, m["top"]), min(W, m["x1"]), min(H, m["bottom"])) for m in page.images]
    bare = lambda c: kinds.get(c["fontname"]) == "legacy" and "+" not in c["fontname"]  # an old font missing from the file: a picture would show its bare keys
    ground = lambda over: sum(map(bare, over)) > 2 or _prose(over) > 120  # a panel with writing on it
    held = lambda b: [c for c in chars if b[0] < (c["x0"] + c["x1"]) / 2 < b[2] and b[1] < c["_y"] - c["size"] * .3 < b[3]]
    imgs += [(c["x0"], c["top"], c["x1"], c["bottom"]) for c in page.rects + page.curves if c.get("fill") and re.search("[A-Za-z]", str(c.get("non_stroking_color") or "")) and min(c["x1"] - c["x0"], c["bottom"] - c["top"]) > 14
             and 0 <= c["x0"] and c["x1"] <= W and 0 <= c["top"] and c["bottom"] <= H and not held((c["x0"], c["top"], c["x1"], c["bottom"]))]  # a picture laid on as a pattern
    imgs = [b for b in imgs if b[2] - b[0] > 2 and b[3] - b[1] > 2 and not ground(held(b))]
    small = [b for b in k.odd if b[0] < W and b[1] < H and b[2] > 0 and b[3] > 0 and (b[2] - b[0]) * (b[3] - b[1]) < .8 * W * H]
    out = []
    for group, near in ((imgs, 1.5), (small, 7)):
        heaps = _clumps(group, near, W, H)
        if group is imgs and any(ground(held(b)) or len(held(b)) > 60 for b, _ in heaps): heaps = _clumps([b for b in imgs if not held(b)], near, W, H) + [(b, 1) for b in imgs if held(b)]  # photos that touch a tint with writing on it
        for b, n in heaps:
            w, h = b[2] - b[0], b[3] - b[1]
            if w < 12 or h < (5 if group is imgs else 9) or w * h < (60 if group is imgs else 200): continue
            if group is small and (n < 3 or min(w, h) < 14): continue
            out.append((b, group is imgs))
    done = []
    for b, photo in sorted(out, key=lambda q: -(q[0][2] - q[0][0]) * (q[0][3] - q[0][1])):
        area = (b[2] - b[0]) * (b[3] - b[1])
        if photo and area > .8 * W * H: continue  # the paper itself
        if not photo:  # take in the axes and boxes of the drawing
            for _ in range(3):
                for q in [(f[0], f[1], f[2], f[3]) for f in k.fills] + [(s[0], s[2], s[1], s[2]) for s in k.h] + [(s[2], s[0], s[2], s[1]) for s in k.v]:
                    if q[0] < b[2] + 3 and q[2] > b[0] - 3 and q[1] < b[3] + 3 and q[3] > b[1] - 3:
                        u = (min(b[0], q[0]), min(b[1], q[1]), max(b[2], q[2]), max(b[3], q[3]))
                        if (u[2] - u[0]) * (u[3] - u[1]) < 2.2 * area + 2000 and (u[2] - u[0]) < .95 * W: b = u
        over = held(b); cross = sum(c["x0"] < b[0] < c["x1"] or c["x0"] < b[2] < c["x1"] for c in over)
        if photo and ground(over) or sum(map(bare, over)) > 2: continue
        if len(over) > max(60, area / 260) or len(over) > 25 and _leaves(over, chars, b): continue  # a tint or watermark behind the text
        if any(d[0] - 2 <= b[0] and d[1] - 2 <= b[1] and d[2] + 2 >= b[2] and d[3] + 2 >= b[3] for d in done): continue
        done.append((max(0, b[0]), max(0, b[1]), min(W, b[2]), min(H, b[3])))
    return done


def _prose(chars):
    """How many letters stand in long unbroken lines."""
    n = run = 0; last = None
    for c in chars:
        run = run + 1 if last and abs(c["_y"] - last["_y"]) < 1 and -c["size"] < c["x0"] - last["x1"] < c["size"] else 1; last = c
        n += 25 if run == 25 else run > 25
    return n


def _leaves(over, chars, b):
    """Do the lines of text run on past the sides of the box?"""
    ys = {round(c["_y"]) for c in over}; return sum(round(c["_y"]) in ys and not c["text"].isspace() and (c["x1"] < b[0] and c["x1"] > b[0] - 15 or c["x0"] > b[2] and c["x0"] < b[2] + 15) for c in chars) > 3


def _clumps(boxes, near, W, H):
    """Merge boxes that touch, through a coarse map of the page so thousands of pieces stay quick."""
    if not boxes: return []
    s = 4.0; nx, ny = int(W / s) + 2, int(H / s) + 2; mark = {}
    if len(boxes) < 400:
        cur = [(b, 1) for b in boxes]; again = True
        while again:
            again, new = False, []
            for b, n in cur:
                for i, (q, m) in enumerate(new):
                    if b[0] < q[2] + near and b[2] > q[0] - near and b[1] < q[3] + near and b[3] > q[1] - near: new[i] = ((min(b[0], q[0]), min(b[1], q[1]), max(b[2], q[2]), max(b[3], q[3])), n + m); again = True; break
                else: new.append((b, n))
            cur = new
        return cur
    for b in boxes:
        for x in range(max(0, int((b[0] - near / 2) / s)), min(nx, int((b[2] + near / 2) / s) + 1)):
            for y in range(max(0, int((b[1] - near / 2) / s)), min(ny, int((b[3] + near / 2) / s) + 1)): mark[x, y] = mark.get((x, y), 0) + 1
    out = []
    while mark:
        p, _ = mark.popitem(); todo, seen, n = [p], [p], 0
        while todo:
            x, y = todo.pop()
            for q in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if q in mark: n += mark.pop(q); todo.append(q); seen.append(q)
        out.append(((max(0, min(p[0] for p in seen) * s), max(0, min(p[1] for p in seen) * s), min(W, (max(p[0] for p in seen) + 1) * s), min(H, (max(p[1] for p in seen) + 1) * s)), n + 1))
    return out


# ---------- letters to lines ----------
_SIGNS = {  # letters of picture fonts, by code
    "wingdings": {0xA7: "▪", 0xD8: "➢", 0xFC: "✓", 0x76: "❖", 0x71: "❑", 0x6F: "☐", 0x6E: "■", 0x6C: "●", 0xE0: "→", 0xF0: "⇨", 0xA8: "☐", 0xFE: "☑", 0xFB: "✗", 0x9F: "•", 0x46: "☞", 0x75: "◆", 0x2A: "✉", 0x28: "☎", 0x29: "✆"},
    "symbol": {0xB7: "•", 0xB0: "°", 0xB4: "×", 0xB1: "±", 0xA3: "≤", 0xB3: "≥", 0xD7: "·", 0xAE: "→", 0x2D: "−", 0x61: "α", 0x62: "β", 0x6D: "μ", 0x70: "π", 0x53: "Σ", 0xD0: "∠", 0xBC: "…", 0xDE: "⇒", 0xA8: "♦"},
    "rupee": {0x60: "₹"}}


def _sign(c, boxes=()):
    fn = c["fontname"].lower(); t = c["text"]; o = ord(t[0]) if t else 0
    for k, m in _SIGNS.items():
        if k in fn: return m.get(o - 0xF000 if 0xF020 <= o <= 0xF0FF else o, "•" if o >= 0xF000 else t)
    if t.startswith("(cid:"): return "☐" if .5 < (c["x1"] - c["x0"]) / c["size"] < 1.4 and c["fontname"] in boxes else ""  # a shape without a letter
    return "•" if 0xE000 <= o <= 0xF8FF else t


def _seg(run):
    return Seg(min(c["x0"] for c in run), max(c["x1"] for c in run), st.median(c["_y"] for c in run), max(c["size"] for c in run), [], run)


def _tracked(run):
    """L e t t e r s set apart evenly: note the extra space, so that no blanks are typed between them."""
    gaps = [b["x0"] - a["x1"] for a, b in zip(run, run[1:])]; z = run[0]["size"]
    if len(gaps) > 7 and (g := st.median(gaps)) > .1 * z and sum(abs(v - g) < .04 * z for v in gaps) > .85 * len(gaps):
        for c in run: c["_track"] = round(g * 20) / 20


def _runs(chars, kinds):
    """Letters in writing order -> stretches with no big gap."""
    seen, runs, cur, ink, blanks, spaces = {}, [], None, None, 0, 0  # ink: last printed letter; blanks: spaces typed since
    for c in chars:
        if not c["text"] or c["size"] <= 1: continue
        y, space = c["_y"], c["text"].isspace()
        if not space:
            z = c["size"]; a, b = int(c["x0"] / 3), int(y / 3)
            twin = next((q for i in (a, a - 1, a + 1) for j in (b, b - 1, b + 1) for q in seen.get((c["text"], i, j), ()) if abs(q["x0"] - c["x0"]) < max(.9, .1 * z) and abs(q["_y"] - y) < max(.6, .12 * z)), None)
            if twin: twin["_bold"] = True; continue  # drawn twice to look bold
            seen.setdefault((c["text"], a, b), []).append(c)
        wide = not space and ink is not None and blanks and c["x0"] - ink["x1"] > (2.2 if blanks >= 3 else 3.2) * c["size"] and "courier" not in c["fontname"].lower()  # a column made with the space bar
        if space: blanks += 1
        else: ink, blanks = c, 0
        if cur and c["x1"] - c["x0"] < .05 * c["size"] and "\u0900" < c["text"][0] < "\u0964" and abs(cur[-1]["_y"] - y) < c["size"] * .6: c["_y"] = y = cur[-1]["_y"]  # a sign set a little lower belongs to its letter
        if cur and not wide and abs(cur[-1]["_y"] - y) < c["size"] * .18 and -c["size"] * 1.6 < c["x0"] - cur[-1]["x1"] < c["size"] * (1.5 if cur[-1]["text"].isspace() else 1.0): cur.append(c)
        else: cur = [c]; runs.append(cur); c["_near"] = spaces == 1 or not spaces and wide
        spaces = spaces + 1 if space else 0
    segs = []
    for r in runs:
        while r and r[-1]["text"].isspace(): r.pop()
        while r and r[0]["text"].isspace(): r.pop(0)
        if r: _tracked(r); segs.append(_seg(r)); segs[-1].near = r[0].get("_near", False)
    return segs


_LETTER = re.compile("[\u0900-\u0903\u093a-\u094f\u0951-\u0957\u0962\u0963]")


def _spans(chars, kinds, rules=(), links=()):
    """Turn a run of PDF letters into styled Word text. Old-font letters are converted together, so a style change in mid-word does no harm."""
    items, prev, swaps = [], None, getattr(kinds, "swap", {})
    for c in chars:
        leg = kinds.get(c["fontname"]) == "legacy"; t = swaps.get(c["fontname"], {}).get(c["text"], c["text"]) if leg else _sign(c, getattr(kinds, "boxes", ()))
        if t.isspace(): t = " "
        if prev is not None and c["x0"] - prev["x1"] > c["size"] * .22 + c.get("_track", 0) and not prev["text"].isspace() and t != " ": items.append((leg, " ", prev))
        items.append((leg, t, c)); prev = c
    out, i = [], 0
    while i < len(items):
        j = i; leg = items[i][0]
        while j < len(items) and (items[j][0] == leg or items[j][1] == " "): j += 1
        if j < len(items):
            while j - 1 > i and items[j - 1][1] == " " and items[j - 1][0] != leg: j -= 1
        text, at = "", []
        for _, t, c in items[i:j]: text += t; at += [c] * len(t)
        if leg:
            text, ix = legacy.convert(text); at = [at[q] for q in ix]
        key = None
        for ch, c in zip(text, at):
            if ch < " " or ch == "\ufffd": continue
            if ch == "\xa0": ch = " "
            if key is None or not _LETTER.match(ch) and ch != " " and not (out and out[-1][0].endswith("\u094d")): new = (*_style(c, leg, kinds, rules, links), c.get("_track", 0))
            else: new = key
            if out and out[-1][1] == new: out[-1][0] += ch
            else: out.append([ch, new])
            key = new
        i = j
    spans = []
    for t, (size, b, i, u, col, face, hindi, unsure, link, sup, track) in out:
        if face != "Courier New": t = re.sub(" +", " ", t)
        if spans and spans[-1].text.endswith(" ") and t.startswith(" ") and face != "Courier New": t = t[1:]
        if t: spans.append(Span(t, size, b, i, u, col, hindi, face, unsure=unsure, link=link, sup=sup, track=track))
    for i, s in enumerate(spans):
        if s.sup:  # as big as its neighbour; Word makes it small itself
            s.size = max((q.size for q in spans[max(0, i - 1):i + 2]), default=s.size)
            if not i and len(spans) > 1 and not s.text.endswith(" "): s.text += " "
    return spans


def _style(c, leg, kinds, rules, links):
    if "_s" in c: return c["_s"]
    fn = c["fontname"]; m = c.get("matrix"); mid, y, s = (c["x0"] + c["x1"]) / 2, c["_y"], c["size"]
    und = any(r[0] - 1 <= mid <= r[1] + 1 and -1 < r[2] - y < s * .34 for r in rules)
    bold = getattr(kinds, "bold", {}).get(fn, _bold(fn)) or c.get("_bold", False) or c.get("render_mode") == 2; it = "italic" in fn.lower() or "oblique" in fn.lower() or bool(m) and m[3] > 0 and abs(m[1]) < .01 * m[3] and .12 < m[2] / m[3] < .6
    face = getattr(kinds, "face", {}).get(fn, "Times New Roman"); hindi = leg or face == "Nirmala UI" or bool(re.search("[\u0900-\u097f]", c["text"]))
    k = getattr(kinds, "scale", {}).get(fn, LEGACY_SCALE if leg else 1); col = c["_white"] if "_white" in c else _color(c.get("non_stroking_color"))
    c["_s"] = (max(4, round(s * k * 2) / 2), bold, it, und, None if col == WHITE and "_white" not in c else col, "Nirmala UI" if hindi else face, hindi, c.get("_unsure", False), next((u for u, a, t, b, d in links if a <= mid <= b and t - 1 <= y - s * .3 <= d + 1), ""), "_sup" in c)
    return c["_s"]


def _raise(segs):
    """Footnote numbers sit a little above their line; hand them back to it."""
    small = [s for s in segs if len(s.chars) <= 4]; gone = set()
    for s in small:
        for h in segs:
            if h is s or id(h) in gone or h.size < s.size * 1.3 or not .08 < (h.y - s.y) / h.size < .7: continue
            at_end, before = abs(s.x0 - h.x1) < h.size * .5, -h.size * .5 < h.x0 - s.x1 < 24 and h.x1 - h.x0 > 30
            if not (at_end or before): continue
            for c in s.chars: c["_sup"] = True
            h.chars = h.chars + s.chars if at_end else s.chars + h.chars; h.x0, h.x1 = min(h.x0, s.x0), max(h.x1, s.x1); gone.add(id(s)); break
    return [s for s in segs if id(s) not in gone]


def _blanks(segs, rules, box):
    """A rule with no words on it is a blank to fill in ("Name ______")."""
    out = []; wide = max((s.x1 for s in segs), default=box[2]) - min((s.x0 for s in segs), default=box[0])
    for x0, x1, y, _, _, *more in rules:
        if not (box[0] - 2 <= x0 and x1 <= box[2] + 2 and box[1] <= y <= box[3]): continue
        fills = more and more[0] or any(-3 < x0 - s.x1 < 12 and abs(y - s.y) < s.size * .4 for s in segs)  # dotted, or starts right after a label
        if fills: pass
        elif box[3] - box[1] > 300 and x1 - x0 > .72 * wide or x1 - x0 > .75 * (box[2] - box[0]) and box[2] - box[0] > 250: continue
        if any(s.x0 < x1 - 3 and s.x1 > x0 + 3 and -1 < y - s.y < s.size * .45 for s in segs): continue
        near = [s for s in segs if abs(y - s.y) < s.size * .5]
        size, y = (near[0].size * (.8 if near[0].size > 12 else 1), near[0].y) if near else (11, y - 1); n = max(3, int((x1 - x0) / (size * .5)))
        out.append(_seg([dict(text="_" * n, x0=x0, x1=x1, _y=y, size=size, fontname="blank", _s=(max(6, round(size * 2) / 2), False, False, False, None, "Times New Roman", False, False, "", False))]))
    return out


def _lines(segs, left=0, right=9999):
    lines = []
    for s in sorted(segs, key=lambda s: (s.y, s.x0)):
        for l in reversed(lines[-4:]):
            if abs(l.y - s.y) < max(2.5, min(l.size, s.size) * .33) and all(s.x0 >= g.x1 - 2 or s.x1 <= g.x0 + 2 for g in l.segs): l.segs.append(s); break
        else: lines.append(Line([s], s.y))
    for l in lines:
        l.segs.sort(key=lambda s: s.x0); gaps = [b.x0 - a.x1 for a, b in zip(l.segs, l.segs[1:])]
        even = len(gaps) >= 3 and max(gaps) < 2.6 * l.size and max(gaps) < 1.8 * min(gaps)  # one justified line set word by word
        even = even or right - left < 260 and l.x0 - left < 6 and right - l.x1 < 6 and len(l.segs) > 1 and all(s.near for s in l.segs[1:])  # words pushed apart in a narrow cell
        joined = [l.segs[0]]
        for s in l.segs[1:]:
            p = joined[-1]
            if (s.x0 - p.x1 < p.size * .9 or even): p.chars = p.chars + s.chars; p.x1 = max(p.x1, s.x1); p.size = max(p.size, s.size)  # near enough to be the same phrase
            else: joined.append(s)
        l.segs = joined
    return lines


def _write(lines, ctx):
    """Give every line its Word text, now that each stretch is complete."""
    for l in lines:
        near = [r for r in ctx.rules if l.y - 2 < r[2] < l.y + l.size * .4 and r[0] < l.x1 and r[1] > l.x0]; under = [r for r in near if r[1] - r[0] < 1.12 * (l.x1 - l.x0) + 8]
        for s in l.segs:
            if s.chars: s.spans = _spans(s.chars, ctx.kinds, under, ctx.links)
        l.segs = [s for s in l.segs if any(p.text.strip() for p in s.spans)]
    return [l for l in lines if l.segs]


# ---------- lines to paragraphs ----------
_MARK = re.compile(r"^\s*(?:\(?(?:\d{1,3}|[ivxIVX]{1,5}|[a-zA-Z]|[\u0905-\u0939]{1,2})[.)\]](?!\d)|\d{1,2}(?:\.\d{1,2}){1,3}\.?\s|\d{1,2}[-–]\s?(?=[^\d\s])|[•●▪■➢✓❖◆☐☑→*·–-]\s|नोट|टिप्पणी)")
_BULLET = re.compile(r"^\s*(\(?(?:\d{1,3}|[ivxIVX]{1,5}|[a-zA-Z]|[\u0905-\u0939]{1,2})[.)\]]+|\d{1,2}(?:\.\d{1,2}){1,3}\.?|[•●▪■➢✓❖◆☐☑→*·o–-])\s*$")


def _all_bold(l): return all(s.bold for g in l.segs for s in g.spans if s.text.strip())


def _main_size(l):
    c = Counter()
    for g in l.segs:
        for s in g.spans: c[s.size] += len(s.text.strip())
    return c.most_common(1)[0][0] if c else l.size


def _sizes(l): return {s.size for g in l.segs for s in g.spans if len(s.text.strip()) > 2}


def _first_word(l):
    g = l.segs[0]
    if not g.chars: return (g.x1 - g.x0)
    x = g.x1
    for c in g.chars:
        if c["text"].isspace(): x = c["x0"]; break
    return x - g.x0


def _paras(lines, left, right, ctx, depth=0):
    if not lines: return []
    out = []; gaps = [b.y - a.y for a, b in zip(lines, lines[1:]) if 0 < b.y - a.y < 3 * a.size]; usual = st.median_low(gaps) if gaps else 0
    cur = []; width = right - left; mid = (left + right) / 2
    centred = lambda l: len(l.segs) == 1 and abs((l.x0 + l.x1) / 2 - mid) < max(2.5, .012 * width) and l.x0 - left > max(l.size * 1.2, 6)
    verse, run = set(), []  # four or more lines centred over each other, all starting elsewhere: a poem or a title page, every line stands for itself
    for l in [*lines, None]:
        if l and run and abs((l.x0 + l.x1 - run[-1].x0 - run[-1].x1) / 2) < max(2, .3 * l.size) and len(l.segs) == 1 and not depth: run.append(l); continue
        if len(run) > 3 and sum(abs(a.x0 - b.x0) > 3 for a, b in zip(run, run[1:])) > .6 * (len(run) - 1): verse |= set(map(id, run))
        run = [l]
    def flush():
        if cur: out.append(_shape(list(cur), left, right, usual, ctx, depth)); cur.clear()
    for l in lines:
        if cur:
            p = cur[-1]; gap = l.y - p.y; size = _main_size(p); edge = max([q.x1 for q in cur] + [right if len(cur) == 1 else 0])
            pitch = (p.y - cur[0].y) / (len(cur) - 1) if len(cur) > 1 else 0
            near = abs(gap - pitch) < max(1.5, .14 * pitch) if pitch else gap < max(usual * 1.3, p.size * 1.32) and gap < 2.6 * p.size
            full = p.x1 + _first_word(l) + p.size * .2 > min(edge, right) - (p.size * .5 if depth else 0)
            long = depth or p.x1 - p.x0 > .5 * width
            marked = len(p.segs) == 2 and len(cur) == 1 and (_BULLET.match("".join(s.text for s in p.segs[0].spans)) or p.segs[0].x1 - p.segs[0].x0 < 40)
            single = len(l.segs) == 1 and (len(p.segs) == 1 or marked)
            text0 = p.segs[1].x0 if marked else p.x0
            shift = l.x0 - (cur[1].x0 if len(cur) > 1 else text0); same = abs(shift) < l.size * .5 or len(cur) == 1 and (-90 < l.x0 - p.x0 < 60 and (l.x0 < p.x0 + 2 or _MARK.match(p.text) or abs(shift) < 60))
            if pitch and not near and not depth and .68 * pitch < gap < 1.32 * pitch and p.size * .9 < gap < 3 * p.size and abs(p.x1 - edge) < 2 and abs(shift) < 2 and not re.search(r"[।.:;?!]\W*$", p.text): near = True  # uneven line spacing: a line set to the right edge and ending in mid-sentence goes on
            figures = depth and not re.search(r"[^\W\d_]", p.text + l.text)  # numbers under each other in a cell are not one sentence
            code = figures or p.text.endswith("___") or p.segs[0].spans[0].font == "Courier New" and not depth and p.x1 < right - 40
            restyled = _all_bold(p) != _all_bold(l) and not l.segs[0].spans[0].bold == p.segs[-1].spans[-1].bold and p.x1 < right - l.size
            both = id(p) in verse and id(l) in verse or centred(p) and centred(l) and (p.x1 - p.x0 < .9 * width or l.x1 - l.x0 > p.x1 - p.x0 + 4)
            if not (full and long and single and same and near and not code and not both and not restyled and (abs(_main_size(l) - size) < max(1.1, .12 * size) or _sizes(l) & _sizes(p)) and not _MARK.match(l.text)): flush()
        cur.append(l)
    flush()
    for a, b in list(zip(out, out[1:])) + list(zip(out[1:], out)):  # one list, one shape: a short item follows its longer neighbour
        if a.first < -2 and len(a.lines[0].segs) == 2 and len(b.lines) == 1 and len(b.lines[0].segs) == 1 and b.align == "left" and abs(b.lines[0].x0 - a.lines[0].x0) < 3:
            _hang(b.lines[0], a.base + a.left)
            if len(b.lines[0].segs) == 2: b.left, b.first, b.tabs = a.left, a.first, [a.left]
    return _signature(out, left, right)


def _signature(ps, left, right):
    """A few lines centred over each other but away from the middle of the page: a signature block."""
    for a, b in zip(ps, ps[1:]):  # lines that begin under each other are set from the left, even if their ends meet as well
        if a.align == b.align == "right" and len(a.lines) == len(b.lines) == 1 and abs(a.lines[0].x0 - b.lines[0].x0) < 1.5:
            for p in (a, b): p.left = p.lines[0].x0 - left; p.right = 0; p._l = True
    for p in ps:
        if getattr(p, "_l", False): p.align = "left"
    i = 0; width = right - left
    one = lambda p: len(p.lines) == 1 and len(p.lines[0].segs) == 1 and p.align in ("left", "right") and p.lines[0].x1 - p.lines[0].x0 < .5 * width
    while i < len(ps):
        j = i; m = lambda p: (p.lines[0].x0 + p.lines[0].x1) / 2
        while j < len(ps) and one(ps[j]) and abs(m(ps[j]) - m(ps[i])) < 3 and (j == i or ps[j].y - ps[j - 1].y < 45): j += 1
        g = ps[i:j]
        if len(g) > 1 and max(p.lines[0].x0 for p in g) - min(p.lines[0].x0 for p in g) > 6 and max(p.lines[0].x1 for p in g) - min(p.lines[0].x1 for p in g) > 4:
            a, b = min(p.lines[0].x0 for p in g), max(p.lines[0].x1 for p in g); room = min(max(0, a - left), max(0, right - b), 15)
            for p in g: p.align, p.left, p.right, p.first, p.tabs = "center", max(0, a - left - room), max(0, right - b - room), 0, []
        i = max(j, i + 1)
    return ps


def _shape(ls, left, right, usual, ctx, depth=0):
    a, z = ls[0], ls[-1]; size = _main_size(a); width = right - left; _level(ls)
    p = Para(ls, y=a.y, base=left, edge=right); p.pitch = (z.y - a.y) / (len(ls) - 1) if len(ls) > 1 else 0
    natural = max(metrics.line_height(s.font) * s.size for g in a.segs for s in g.spans if s.text.strip())
    if not p.pitch: p.pitch = min(max(natural, usual), 1.6 * a.size) if usual and usual < 1.7 * a.size else natural
    p.pitch = max(p.pitch, 1.02 * max(s.size for g in a.segs for s in g.spans)) if len(ls) == 1 else p.pitch
    L, R = a.x0 - left, right - a.x1; tight = 3 if depth else size
    if len(ls) == 1:
        if len(a.segs) == 1 and L > (2 if depth else size * 1.2) and abs(L - R) < max(tight, .03 * width): p.align = "center"
        elif len(a.segs) == 1 and R < tight and L > (.12 if depth else .3) * width and L > R + 6: p.align = "right"; p.right = R if depth and R > 1 else 0
        else:
            p.left = L; ch = a.segs[0].chars
            if len(a.segs) == 1 and len(ch) > 3 and _BULLET.match(ch[0]["text"]) and (go := next((c for c in ch[1:4] if not c["text"].isspace()), None)) and go["x0"] - ch[0]["x1"] > .45 * size: p.left, p.first = go["x0"] - left, a.x0 - go["x0"]; _hang(a, go["x0"])
    elif all(abs((l.x0 - left) - (right - l.x1)) < size for l in ls) and any(l.x0 - left > size for l in ls) and max(l.x0 for l in ls) - min(l.x0 for l in ls) > 3: p.align = "center"
    else:
        p.left = min(l.x0 for l in ls[1:]) - left; p.first = a.x0 - left - p.left
        if abs(p.first) < 2: p.first = 0
        ends = [l.x1 for l in ls[:-1]]; flush = max(ends) - min(ends) < max(2.2, size * .25)
        p.align = "justify" if flush and (len(ls) > 2 or abs(right - a.x1) < 2.5 and ctx.justify) else "left"
        p.right = right - max(ends) if right - max(ends) > size * 1.5 and p.align == "justify" else 0
    if len(ls) > 1 and p.first < -2 and (p.align == "left" and len(a.segs) == 1 or p.align == "justify"): _hang(a, ls[1].x0)
    p.tabs = [s.x0 - left for l in ls[:1] for s in l.segs[1:]]
    for f in ctx.fills:  # a coloured bar behind the words
        if f[0] - 3 <= a.x0 and f[2] + 3 >= a.x1 and f[1] < a.y - a.size * .2 < f[3] and f[4] != WHITE and f[3] - f[1] < max(60, 6 * a.size) + (z.y - a.y):
            p.shade = f[4]
            if len(ls) == 1 and p.align == "left" and right - f[2] > 20 and f[2] - a.x1 > .06 * (a.x1 - a.x0): p.right = right - f[2]  # a small tag, not a band across the page
    return p


def _hang(line, x):
    """1. text -> number, tab, text, when the next line starts below the text."""
    g = line.segs[0]
    if len(line.segs) > 1 or not g.chars: return
    head = 0
    for i, c in enumerate(g.chars):
        if i and abs(c["x0"] - x) < 3.5 and not c["text"].isspace() and (g.chars[i - 1]["text"].isspace() or c["x0"] - g.chars[i - 1]["x1"] > .22 * c["size"]): head = i; break
    if not 0 < head < 12: return
    n = len("".join(c["text"] for c in g.chars[:head]).rstrip()); left = 0
    text = "".join(s.text for s in g.spans); cut = text.find(" ")
    if not 0 < cut <= n + 3 or not _BULLET.match(text[:cut]): return
    a, b, seen = [], [], 0
    for s in g.spans:
        k = min(max(cut - seen, 0), len(s.text)); seen += len(s.text)
        for t, box in ((s.text[:k], a), (s.text[k:] if b or k == len(s.text) else s.text[k:].lstrip(), b)):
            if t: box.append(Span(**{**s.__dict__, "text": t}))
    if b and b[0].text.strip() == "": b.pop(0)
    if a and b: line.segs = [Seg(g.x0, x - 2, g.y, g.size, a), Seg(x, g.x1, g.y, g.size, b)]


def _level(ls):
    """One size for a paragraph, unless a few words clearly differ. Hidden text behind scans gives every word its own size."""
    ss = [s for l in ls for g in l.segs for s in g.spans if s.text.strip() and not s.sup and s.text.strip("☐")]
    if not ss: return
    c = Counter()
    for s in ss: c[s.size] += len(s.text.strip())
    n = sum(c.values()); flips = sum(a.size != b.size for a, b in zip(ss, ss[1:]))
    if len(c) == 1: return
    mid, seen = 0, 0
    for k in sorted(c):
        seen += c[k]
        if seen >= n / 2: mid = k; break
    top, much = c.most_common(1)[0]
    if flips >= 3 and len(c) >= 3 and much < .8 * n:
        for s in ss: s.size = mid
    else:
        for s in ss:
            if abs(s.size - top) <= .6 or s.hindi and abs(s.size - top) <= .09 * top: s.size = top


# ---------- text without lines around it: tables and columns ----------
def _gaps_of(l): return [(a.x1, b.x0) for a, b in zip(l.segs, l.segs[1:])]


def _aligned(lines, i):
    """How many lines from i on share the same empty strips, and where those strips are."""
    gaps = _gaps_of(lines[i]); j = i + 1; multi = 1
    while j < len(lines) and lines[j].y - lines[j - 1].y < 3.2 * lines[j].size:
        new = []
        for a, b in gaps:
            for s in lines[j].segs:
                if s.x1 <= a or s.x0 >= b: continue
                if s.x0 - a > b - s.x1: b = min(b, s.x0)
                else: a = max(a, s.x1)
            if b - a > 5: new.append((a, b))
        if len(new) < len(gaps) and (len(new) < 1 or len(gaps) - len(new) > len(gaps) * .34 or multi > 2): break
        gaps = new; multi += len(lines[j].segs) > 1; j += 1
    while j - 1 > i and len(lines[j - 1].segs) == 1 and lines[j - 1].x0 < gaps[0][0]: j -= 1  # a plain line after the table
    return j, gaps, sum(len(l.segs) > 1 for l in lines[i:j])


def _unruled(lines, left, right, ctx):
    """Yield runs of lines: ("text", lines) or ("table", Table)."""
    i = 0; text = []
    while i < len(lines):
        if len(lines[i].segs) > 1:
            j, gaps, multi = _aligned(lines, i); rows = lines[i:j]; first = ["".join(s.text for s in l.segs[0].spans) for l in rows if len(l.segs) > 1]
            marks = sum(bool(_BULLET.match(t)) for t in first) >= .7 * len(first)
            dots = sum("....." in l.text or "____" in l.text for l in rows)
            good = len(gaps) >= 2 and multi >= 3 or len(gaps) == 1 and multi >= 3 and not marks
            if good and dots < .4 * len(rows) and multi >= .5 * len(rows):
                if text: yield "text", text; text = []
                yield "table", _loose(rows, gaps, left, right, ctx); i = j; continue
        text.append(lines[i]); i += 1
    if text: yield "text", text


def _loose(rows, gaps, left, right, ctx):
    x0 = min(l.x0 for l in rows); x1 = max(l.x1 for l in rows); starts = []
    for a, b in gaps:
        after = [s.x0 for l in rows for s in l.segs if s.x0 >= b - 1]; starts.append(max((a + b) / 2, min(after, default=b) - 6))
    xs = [min(x0, left if x0 - left < 6 else x0) - 3] + starts + [max(x1 + 8, min(right, x1 + 40))]
    cols = lambda l: {max(i for i in range(len(xs) - 1) if s.x0 >= xs[i] - 2 or i == 0) for s in l.segs}
    steps = [b.y - a.y for a, b in zip(rows, rows[1:])]; low = min(steps, default=0); groups = [[rows[0]]]
    for p, l in zip(rows, rows[1:]):
        more = len(cols(l)) <= len(xs) // 2 and 0 not in cols(l) and l.y - p.y < low * 1.3 + 1
        if more: groups[-1].append(l)
        else: groups.append([l])
    out = []; tops = [g[0].y - g[0].size * .95 for g in groups]; ends = tops[1:] + [rows[-1].y + rows[-1].size * .35]
    for g, t, e in zip(groups, tops, ends):
        row = []
        for i, (a, b) in enumerate(zip(xs, xs[1:])):
            segs = [s for l in g for s in l.segs if (s.x0 >= a - 2 or i == 0) and (s.x0 < b - 2 or i == len(xs) - 2)]
            row.append((_paras(_lines_again(segs), a + 3, b - 3, ctx, 1), 1, 1, None))
        out.append(row)
    t = Table(out, [b - a for a, b in zip(xs, xs[1:])], tops[0], ends[-1], borders=False, x0=xs[0], heights=[e - t for t, e in zip(tops, ends)]); _column_sides(t); return t


def _lines_again(segs):
    out = []
    for s in sorted(segs, key=lambda s: (s.y, s.x0)):
        if out and abs(out[-1].y - s.y) < max(2.5, s.size * .33): out[-1].segs.append(s)
        else: out.append(Line([s], s.y))
    for l in out: l.segs.sort(key=lambda s: s.x0)
    return out


def _column_sides(t):
    """Left, centre or right? One short cell cannot tell, but a whole column can."""
    for c in range(len(t.widths)):
        ps = [(r, b[0]) for r, row in enumerate(t.rows) for k, cell in enumerate(row) if k == c and cell and cell[1] == 1 for b in [cell[0]] if len(b) == 1 and isinstance(b[0], Para) and len(b[0].lines) == 1 and len(b[0].lines[0].segs) == 1]
        for part in (ps, ps[1:]):
            if len(part) < 2: continue
            xs = [(p.lines[0].x0, p.lines[0].x1) for _, p in part]; spread = lambda v: max(v) - min(v)
            s0, s1, m = spread([a for a, _ in xs]), spread([b for _, b in xs]), spread([(a + b) / 2 for a, b in xs])
            if max(s0, s1) < 3: continue
            best = "left" if s0 < 2.5 and s0 <= min(s1, m) else "right" if s1 < 2.5 else "center" if m < 4 else None
            if not best: continue
            for _, p in part:
                p.align = best; p.first = 0; p.left = max(0, p.lines[0].x0 - p.base) if best == "left" else 0; p.right = max(0, p.edge - p.lines[0].x1) if best == "right" else 0
            break


def _columns(items, box):
    """Split text set in newspaper columns. Yields ("wide", items) or ("cols", [items of each column])."""
    left, right = min(i.x0 for i in items), max(i.x1 for i in items); w = right - left
    top = lambda i: i.y if not isinstance(i, Seg) else i.y - i.size
    if w < 300 or len(items) < 14: return [("wide", items)]
    best = None
    for k in range(30, 71, 1):
        x = left + w * k / 100; cross = sum((i.x1 - i.x0) / w for i in items if i.x0 < x - 1 and i.x1 > x + 1)
        if best is None or cross < best[0] - .01 or abs(cross - best[0]) <= .01 and abs(k - 50) < abs(best[1] - 50): best = (cross, k, x)
    x = best[2]; out, band = [], []
    def flush():
        if not band: return
        a, b = [i for i in band if (i.x0 + i.x1) / 2 <= x], [i for i in band if (i.x0 + i.x1) / 2 > x]
        def running(q):  # do these look like lines of running text?
            rows = {}
            for i in q:
                if isinstance(i, Seg): r = rows.setdefault(round(i.y / 3), [i.x0, i.x1]); r[0], r[1] = min(r[0], i.x0), max(r[1], i.x1)
            lo, hi = (min(r[0] for r in rows.values()), max(r[1] for r in rows.values())) if rows else (0, 0); return len(rows) >= 6 and hi - lo > .22 * w and sum(r[1] - r[0] > .6 * (hi - lo) for r in rows.values()) >= .5 * len(rows)
        if running(a) and running(b):
            ya, yb = (min(map(top, a)), max(i.y for i in a)), (min(map(top, b)), max(i.y for i in b))
            if min(ya[1], yb[1]) - max(ya[0], yb[0]) > .4 * min(ya[1] - ya[0], yb[1] - yb[0]):
                late = max(ya[0], yb[0]); early = [i for i in band if i.y <= late + 1]  # the end of the text above, not yet a column
                if early and len({round(i.y) for i in early}) < 3:
                    a, b = [i for i in a if i.y > late + 1], [i for i in b if i.y > late + 1]
                    if out and out[-1][0] == "wide": out[-1][1].extend(early)
                    else: out.append(("wide", early))
                parts = []
                for q in (a, b):
                    sub = _columns(q, box) if max(i.x1 for i in q) - min(i.x0 for i in q) > 300 else [("wide", q)]
                    parts += sub[0][1] if len(sub) == 1 and sub[0][0] == "cols" else [q]
                out.append(("cols", parts)); band.clear(); return
        if out and out[-1][0] == "wide": out[-1][1].extend(band)
        else: out.append(("wide", list(band)))
        band.clear()
    for i in sorted(items, key=top):
        if i.x0 < x - 2 and i.x1 > x + 2:
            flush()
            if out and out[-1][0] == "wide": out[-1][1].append(i)
            else: out.append(("wide", [i]))
        else: band.append(i)
    flush(); return out


def _side_notes(segs):
    """Small notes printed in the margin beside the text, as in Acts. -> [lines of one note, ...]"""
    if len(segs) < 20: return []
    notes = []
    size = Counter(round(s.size * 2) / 2 for s in segs for _ in s.chars).most_common(1)[0][0]; wide = max(s.x1 for s in segs) - min(s.x0 for s in segs)
    for far, near, out in (("x1", "x0", 1), ("x0", "x1", -1), ("x1", "x0", 1)):  # notes on the right, on the left, then a few more on the right
        for x, n in Counter(round(getattr(s, near)) for s in segs if s.size <= .93 * size and s.x1 - s.x0 < .24 * wide).most_common(3):
            got = [s for s in segs if s.size <= .93 * size and (getattr(s, near) - x) * out > -4 and s.x1 - s.x0 < .24 * wide]; ids = set(map(id, got)); rest = [s for s in segs if id(s) not in ids]
            ends = [getattr(s, far) for s in rest]; side = [e for e in ends if 0 < (x - e) * out < 30]
            if n < (1 if notes else 3) or len(got) > .6 * len(rest) or len(side) < max(6, .3 * len(rest)) or sum((e - x) * out > 2 for e in ends) > .12 * len(rest): continue
            segs, old = rest, len(notes)
            for s in sorted(got, key=lambda s: (s.y, s.x0)):
                if len(notes) > old and s.y - notes[-1][-1].y < 2 * s.size: notes[-1].append(s)
                else: notes.append([s])
            break
    return notes


# ---------- everything in one area of the page ----------
@dataclass
class Area:
    kinds: dict; rules: list; fills: list; links: list; justify: bool = True


def arrange(segs, objs, box, ctx, depth=0, sides=None):
    """segs: text; objs: finished tables and pictures. -> blocks from top to bottom"""
    segs = _raise(segs + (_blanks(segs, ctx.rules, box) if depth < 2 else []))
    if not segs: return sorted(objs, key=lambda o: o.y)
    if not depth:
        parts = _columns(segs + objs, box)
        if any(k == "cols" for k, _ in parts):
            out = []
            for kind, q in parts:
                if kind == "wide": out += arrange([i for i in q if isinstance(i, Seg)], [i for i in q if not isinstance(i, Seg)], box, ctx, 2, sides); continue
                xs = [(min(i.x0 for i in c), max(i.x1 for i in c)) for c in q]; edge = [sorted(i.x1 for i in c if isinstance(i, Seg))[-max(1, len(c) // 12)] for c in q]
                got = [arrange([i for i in c if isinstance(i, Seg)], [i for i in c if not isinstance(i, Seg)], (a, box[1], b, box[3]), ctx, 2, (a, e)) for c, (a, b), e in zip(q, xs, edge)]
                ys = [i.y - (i.size if isinstance(i, Seg) else 0) for c in q for i in c]; out.append(Columns(got, xs, min(ys), max(i.bottom if not isinstance(i, Seg) else i.y + 3 for c in q for i in c)))
            return out
    left, right = sides or ((box[0] + 3, box[2] - 3) if depth == 1 else (min(s.x0 for s in segs), max(s.x1 for s in segs)))
    if not sides and depth != 1:
        ends = sorted(s.x1 for s in segs); full = len(ends) > 5 and right - left > .55 * (box[2] - box[0])
        if full: right = next((r for r in reversed(ends) if sum(abs(r - q) < 4 for q in ends) >= max(3, .2 * len(ends)) and sum(q > r + 4 for q in ends) <= max(2, .1 * len(ends))), right)
        near = 12 if full else 9999; tb = [o for o in objs if isinstance(o, Table)]; left, right = min([left] + [o.x0 for o in tb if o.x0 > left - near]), max([right] + [o.x1 for o in tb if o.x1 < right + near])
        if not full and right - left < .6 * (box[2] - box[0]):  # a page with a few words: give them the usual margins
            m = min(left, box[2] - right, 72); left, right = m, box[2] - m
    out, rest = [], list(segs); pics = [o for o in objs if isinstance(o, Picture)] if depth != 1 else []
    for o in pics:  # pictures standing side by side keep their places on the page
        o.floating = o.floating or any(q is not o and min(o.bottom, q.bottom) - max(o.y, q.y) > 3 for q in pics)
    for o in sorted(objs, key=lambda o: o.y):
        above = [s for s in rest if s.y - s.size * .3 < o.y]; beside = [s for s in rest if o.y <= s.y - s.size * .3 <= o.bottom]; gone = {id(s) for s in above + beside}; rest = [s for s in rest if id(s) not in gone]
        out += _text(above, left, right, ctx, depth)
        if beside and isinstance(o, Picture): o.floating = o.floating or depth != 1; out += [o] + _text(beside, left, right, ctx, depth); continue
        if beside:  # text next to a table: hold both side by side
            a, b = [s for s in beside if s.x1 <= o.x0 + 4], [s for s in beside if s.x1 > o.x0 + 4]; cells, widths, x = [], [], min([s.x0 for s in a] + [o.x0]) - 3; start = x
            if a: widths.append(o.x0 - x); cells.append((_text(a, x + 3, o.x0 - 3, ctx, 1), 1, 1, None)); x = o.x0
            widths.append(o.x1 - o.x0 + 6); cells.append(([o], 1, 1, None))
            if b: e = max(s.x1 for s in b) + 4; widths.append(max(20, e - o.x1 - 6)); cells.append((_text(b, o.x1 + 6, e, ctx, 1), 1, 1, None))
            out.append(Table([cells], widths, o.y, o.bottom, borders=False, x0=start)); continue
        out.append(o)
    return out + _text(rest, left, right, ctx, depth)


def _text(segs, left, right, ctx, depth):
    out = []
    if not segs: return out
    lines = _write(_lines(segs, left, right) if depth == 1 else _lines(segs), ctx)
    if not lines: return out
    for kind, got in _unruled(lines, left, right, ctx) if depth != 1 else [("text", lines)]: out += [got] if kind == "table" else _paras(got, left, right, ctx, depth == 1)
    return out


def baselines(page):
    """Give letters their baseline, and move a cropped page so that its visible corner is 0, 0."""
    if getattr(page, "_ready", False): return
    page._ready = True; x, y = float(page.bbox[0]), float(page.bbox[1])
    if abs(x) > .01 or abs(y) > .01:
        for kind in page.objects.values():
            for o in kind:
                for k, d in (("x0", x), ("x1", x), ("top", y), ("bottom", y)): o[k] -= d
                if o.get("pts"): o["pts"] = [(a - x, b - y) for a, b in o["pts"]]
    for c in page.chars:
        c["_y"] = c["bottom"]
        if c.get("matrix") and c.get("upright", True):
            c["_y"] = c["bottom"] + c["y0"] - c["matrix"][5]; tall = 2 * c["size"]
            if not c["top"] - tall < c["_y"] < c["bottom"] + tall: c["_y"] = c["bottom"] - .2 * c["size"]


def page_blocks(page, kinds, render=None, chars=None):
    baselines(page); W, H = float(page.width), float(page.height); read = chars is not None
    chars = list(page.chars if chars is None else chars); turned = [c for c in chars if not c.get("upright", True)]
    seen = [c for c in chars if c.get("upright", True) and -1 < (c["x0"] + c["x1"]) / 2 < W + 1 and -1 < c["_y"] < H + 6]
    shown = [m for m in page.images if (m["x1"] - m["x0"]) * (m["bottom"] - m["top"]) > .15 * W * H]
    if any(c.get("render_mode") == 3 for c in seen) and sum(c.get("render_mode") != 3 for c in seen) > 30: seen = [c for c in seen if c.get("render_mode") != 3]
    if not read and any((m["x1"] - m["x0"]) * (m["bottom"] - m["top"]) > .6 * W * H for m in page.images) and len({round(c["size"], 1) for c in seen}) > 12: _calm(seen); seen = [c for c in seen if "_drop" not in c]
    k = ink(page) if len(page.rects) + len(page.lines) + len(page.curves) < 60000 else Ink([], [], [], [])
    k.h = [b for b in k.h if b[1] > 0 and b[0] < W and 0 <= b[2] <= H]; k.v = [b for b in k.v if b[1] > 0 and b[0] < H and 0 <= b[2] <= W]
    k.fills = [f for f in k.fills if not any(m["x0"] - 1 <= f[0] and f[2] <= m["x1"] + 1 and m["top"] - 1 <= f[1] and f[3] <= m["bottom"] + 1 for m in shown)]  # colour that is part of a picture
    on = lambda c, b: b[0] <= c["x0"] + 1 and c["x1"] <= b[2] + 2 and b[1] <= c["_y"] - 1 <= b[3]; plain = []
    for c in seen:  # white letters show only on a dark ground; on bare paper nobody ever saw them
        if _color(c.get("non_stroking_color")) == WHITE and not c["text"].isspace():
            ground = [f[4] for f in k.fills if on(c, f)]
            if ground and _dark(ground[-1]): c["_white"] = WHITE
            elif not ground and not any(on(c, (m["x0"], m["top"], m["x1"], m["bottom"])) for m in page.images) and c.get("render_mode") != 2 and not k.odd: continue
        plain.append(c)
    seen = plain
    rim = None; marks = lambda x0, y0, x1, y1: max(x1 - x0, y1 - y0) < 40 and (x1 < .06 * W or x0 > .94 * W or y1 < .06 * H or y0 > .94 * H)  # a printer's cutting marks
    k.h = [q for q in k.h if not marks(q[0], q[2], q[1], q[2])]; k.v = [q for q in k.v if not marks(q[2], q[0], q[2], q[1])]
    for b in k.odd:  # one round-cornered line round all the words
        if b[2] - b[0] > .6 * W and b[3] - b[1] > .6 * H and seen and sum(b[0] < c["x0"] < b[2] and b[1] < c["_y"] < b[3] for c in seen) > .95 * len(seen): rim = (b[0], b[1], W - b[2], H - b[3], 1); k.odd = [q for q in k.odd if q != b]; break
    if len(k.odd) > 100 and seen and sum(b[0] > .1 * W and b[2] < .9 * W and b[1] > .1 * H and b[3] < .9 * H for b in k.odd) < 3:  # little ornaments all round the page
        l, t, r, d = (f(b[i] for b in k.odd) for i, f in enumerate((min, min, max, max))); edge = lambda x, y: x < .1 * W or x > .9 * W or y < .1 * H or y > .9 * H
        if r - l > .8 * W and d - t > .8 * H:
            rim = (l, t, W - r, H - d, 3); k.odd = []; k.boxes = [b for b in k.boxes if not edge(b[0], b[1])]
            k.h = [q for q in k.h if q[1] - q[0] > 30 or not edge(q[0], q[2])]; k.v = [q for q in k.v if q[1] - q[0] > 30 or not edge(q[2], q[0])]; k.fills = [q for q in k.fills if q[2] - q[0] > 30 and q[3] - q[1] > 30]
    for b in k.boxes:
        s = b[3] - b[1]; seen.append(dict(text="☐", x0=b[0], x1=b[2], _y=b[3] - s * .24, size=s, fontname="blank", _s=(max(6, round(s)), False, False, False, None, "Segoe UI Symbol", False, False, "", False)))
    gs, free, frame = grids(k, W, H); frame = frame or rim or False
    figs = figures(page, k, gs, seen, W, H, kinds) if render else []
    inside = lambda x, y, b: b[0] <= x <= b[2] and b[1] <= y <= b[3]
    gs = [g for g in gs if not any(b[0] - 3 <= g.x0 and g.x1 <= b[2] + 3 and b[1] - 3 <= g.y and g.bottom <= b[3] + 3 for b in figs)]
    bare = lambda c: kinds.get(c["fontname"]) == "legacy" and "+" not in c["fontname"]
    if figs:
        seen = [c for c in seen if not any(inside((c["x0"] + c["x1"]) / 2, c["_y"] - c["size"] * .3, b) for b in figs if b[3] - b[1] > 2 * c["size"] or not bare(c))]
        free = [r for r in free if not any(b[0] - 3 <= r[0] and r[1] <= b[2] + 3 and b[1] - 3 <= r[2] <= b[3] + 3 for b in figs)]
    bars = [f[:4] for f in k.fills if 5 <= f[3] - f[1] < 30 and 80 < f[2] - f[0] < .97 * W and not any(f[0] - 2 < (c["x0"] + c["x1"]) / 2 < f[2] + 2 and f[1] - 2 < c["_y"] < f[3] + c["size"] for c in seen)
            and not any(g.x0 - 4 < f[2] and f[0] < g.x1 + 4 and g.y - 4 < f[3] and f[1] < g.bottom + 4 and g.bottom - g.y > f[3] - f[1] + 3 for g in gs) and not any(q[:4] != f[:4] and q[0] < f[2] + 2 and f[0] < q[2] + 2 and q[1] < f[3] + 2 and f[1] < q[3] + 2 for q in k.fills)] if render else []  # a coloured bar on its own
    gs = [g for g in gs if not any(abs(g.x0 - b[0]) + abs(g.x1 - b[2]) + abs(g.y - b[1]) + abs(g.bottom - b[3]) < 8 for b in bars)]
    pics = [Picture(d, b[0], b[2] - b[0], b[3] - b[1], b[1], b[3], floating=True) for b in dict.fromkeys(bars[:12]) if (d := render(b))]
    pics += [Picture(d, b[0], b[2] - b[0], b[3] - b[1], b[1], b[3], floating=b[1] > .94 * H and b[3] - b[1] < .05 * H) for b in figs if (d := render(b))]
    if sum((b[2] - b[0]) * (b[3] - b[1]) for b in figs) > .5 * W * H and len(k.odd) > 100:  # a map or a poster: its words belong to the drawing
        whole = render((0, 0, W, H))
        if whole: return [Picture(whole, 0, W, H, 0, H, floating=True)], False
    ctx = Area(kinds, free, k.fills, [(u["uri"], u["x0"], u["top"], u["x1"], u["bottom"]) for u in page.hyperlinks if u.get("uri")] if hasattr(page, "hyperlinks") and not read else [])
    # hand every letter, picture and inner table to the smallest cell that holds it
    cells = [(gi, ci, g.box(c)) for gi, g in enumerate(gs) for ci, c in enumerate(g.cells)]; by_grid = sorted(range(len(gs)), key=lambda i: (gs[i].x1 - gs[i].x0) * (gs[i].bottom - gs[i].y))
    rows = {gi: [(ci, b) for g2, ci, b in cells if g2 == gi] for gi in range(len(gs))}
    def home(x, y, skip=()):
        for gi in by_grid:
            g = gs[gi]
            if gi in skip or not (g.x0 <= x <= g.x1 and g.y <= y <= g.bottom): continue
            for ci, b in rows[gi]:
                if inside(x, y, b): return gi, ci
        return None
    held = defaultdict(lambda: ([], [], [], []))  # letters, pictures, inner grids, rules
    word, homes = [], []
    def settle():
        if not word: return
        c = Counter(homes); best, n = c.most_common(1)[0]
        for ch, h in zip(word, homes): held[best if n >= .7 * len(word) else h][0].append(ch)
        word.clear(); homes.clear()
    for c in seen:
        if word and (c["text"].isspace() or abs(c["_y"] - word[-1]["_y"]) > 2 or not -c["size"] < c["x0"] - word[-1]["x1"] < c["size"] * .3): settle()
        word.append(c); homes.append(home((c["x0"] + c["x1"]) / 2, c["_y"] - c["size"] * .3) if gs else None)
        if c["text"].isspace(): settle()
    settle()
    for p in pics: held[home(p.x0 + p.w / 2, (p.y + p.bottom) / 2)][1].append(p)
    for gi, g in enumerate(gs): held[home((g.x0 + g.x1) / 2, (g.y + g.bottom) / 2, [i for i in by_grid if (gs[i].x1 - gs[i].x0) * (gs[i].bottom - gs[i].y) <= (g.x1 - g.x0) * (g.bottom - g.y)])][2].append(gi)
    for r in free: held[home((r[0] + r[1]) / 2, r[2] - .5)][3].append(r)
    body = [c for h, v in held.items() if h is None for c in v[0]]; lines = defaultdict(lambda: [W, 0])
    for c in body:
        if not c["text"].isspace(): l = lines[round(c["_y"])]; l[0] = min(l[0], c["x0"]); l[1] = max(l[1], c["x1"])
    ends = [round(b) for a, b in lines.values() if b - a > .5 * W]; ctx.justify = not ends or Counter(ends).most_common(1)[0][1] >= .3 * len(ends)
    def fill(place, box, depth):
        chs, ps, inner, rs = held[place]; objs = list(ps) + [t for gi in inner if (t := table(gi, place))]
        return arrange(_runs(chs, kinds), objs, box, Area(kinds, rs if depth else free if not gs else rs, ctx.fills if not depth else [], ctx.links, ctx.justify), depth)
    def table(gi, parent):
        g = gs[gi]; nr, nc = len(g.ys) - 1, len(g.xs) - 1; grid = [[None] * nc for _ in range(nr)]; words = False
        for ci, c in enumerate(g.cells):
            r, a, rs, cs, edges = c; b = g.box(c); area = (b[2] - b[0]) * (b[3] - b[1]); shade = None; got = fill((gi, ci), b, 1); words = words or bool(got)
            tint = Counter()
            for f in k.fills:  # later colours cover earlier ones; strips of one colour add up
                w, h = min(b[2], f[2]) - max(b[0], f[0]), min(b[3], f[3]) - max(b[1], f[1])
                if w > 0 and h > 0:
                    tint[f[4]] += w * h
                    if tint[f[4]] > .5 * area: shade = f[4]
            tilt = [t for t in turned if inside((t["x0"] + t["x1"]) / 2, (t["top"] + t["bottom"]) / 2, b)]; more = dict(edges=edges)
            if tilt and not got: got, more["turn"] = _sideways(tilt, kinds, ctx, b), "btLr" if tilt[0]["matrix"][1] > 0 else "tbRl"; words = True
            if shade == WHITE: shade = None
            grid[r][a] = (got, cs, rs, shade, more)
        if nr * nc == 1:
            if not words: return None if g.x1 - g.x0 > 30 or g.bottom - g.y > 30 else _tick(g)
        elif not words and nr * nc > 60: return None
        t = Table(grid, [b - a for a, b in zip(g.xs, g.xs[1:])], g.y, g.bottom, x0=g.x0, heights=[b - a for a, b in zip(g.ys, g.ys[1:])]); _column_sides(t); return t
    notes = []
    if not read:
        notes = _side_notes(_runs(held[None][0], kinds))
        if notes: gone = {id(c) for q in notes for s in q for c in s.chars}; held[None][0][:] = [c for c in held[None][0] if id(c) not in gone]
    out = fill(None, (0, 0, W, H), 0)
    for p in out:  # a heading line that reaches past the text, to the page number
        if notes and isinstance(p, Para) and len(p.lines) == 1 and p.edge is not None and p.x1 > p.edge + 3: p.edge = p.x1 + 2
    for q in notes:
        a, b = min(s.x0 for s in q), max(s.x1 for s in q) + 4; ps = _text(q, a, b, ctx, 1); out.append(Note(b"", a, b - a, q[-1].y - q[0].y + q[0].size, q[0].y - q[0].size, q[-1].y, floating=True, blocks=ps))
    _page_rules(out, held[None][3], frame, W)
    out.sort(key=lambda b: b.y - (b.pitch if isinstance(b, Para) else 0)); return out, frame


def _calm(chars):
    """Text hidden behind a scan has its own size and height for every word, and the paper lies a little askew.
    Put the words of a line on one level, give each line one size, and the body one size."""
    words, last = [], None
    for c in chars:
        if last is None or c["text"].isspace() or abs(c["_y"] - last["_y"]) > 1 or not -2 < c["x0"] - last["x1"] < 2: words.append([])
        words[-1].append(c); last = c
    words = [w for w in words if any(not c["text"].isspace() for c in w)]; body = .95 * st.median(c["size"] for w in words for c in w); rows = []
    for w in sorted(words, key=lambda w: w[0]["x0"]):  # left to right, each word joins the row whose latest word is level with it
        y = w[0]["_y"]; x0 = w[0]["x0"]; near = [r for r in rows if abs(r[-1][0]["_y"] - y) < .45 * body and r[-1][-1]["x1"] < x0 + 2]
        if near: min(near, key=lambda r: (abs(r[-1][0]["_y"] - y), -r[-1][-1]["x1"])).append(w)
        else: rows.append([w])
    few = [r for r in rows if sum(map(len, r)) <= 2]  # single letters one just under another: a slanting signature or date
    for r in few:
        if any(q is not r and abs(q[0][0]["_y"] - r[0][0]["_y"]) < .6 * body and abs(q[0][0]["x0"] - r[0][0]["x0"]) < 2 * body for q in few): rows.remove(r); [c.update(_drop=True) for w in r for c in w]
    for r in rows:
        cs = [c for w in r for c in w if not c["text"].isspace()]; size, y = st.median(c["size"] for c in cs), st.median(c["_y"] for c in cs)
        if len(cs) < 12 or .8 * body < size < 1.28 * body: size = body  # a few letters measure badly
        for w in r:
            for c in w: c["size"], c["_y"] = size, y


def _tick(g):
    s = g.bottom - g.y; y = g.bottom - s * .1; return Para([Line([Seg(g.x0, g.x1, y, s, [Span("☐", max(8, round(s)), font="Segoe UI Symbol")])], y)], y=y, pitch=s, left=0, base=g.x0, edge=g.x1)


def _sideways(chars, kinds, ctx, cell):
    """Text turned a quarter: read it along its own direction."""
    up = chars[0]["matrix"][1] > 0; out = []
    for c in chars:
        z = c["x1"] - c["x0"]; x0, x1, y = (-c["bottom"], -c["top"], c["x1"] - .22 * z) if up else (c["top"], c["bottom"], -c["x0"] - .22 * z); out.append({**c, "x0": x0, "x1": x1, "_y": y, "size": z, "matrix": None})
    ls = _write(_lines(_runs(out, kinds)), Area(kinds, [], [], [])); return [Para([l], align="center", y=l.y, pitch=l.size * 1.2, base=-cell[3] if up else cell[1], edge=-cell[1] if up else cell[3]) for l in ls]


def _page_rules(out, free, frame, W):
    """Rules across the text, under a header or over a footer, become paragraph borders."""
    ps = [p for p in out if isinstance(p, Para)]
    if not ps: return
    left, right = min(p.base for p in ps if p.base is not None), max(p.edge for p in ps if p.edge is not None)
    for x0, x1, y, *_ in free:
        if x1 - x0 < .75 * (right - left) or frame and x1 - x0 > .85 * W: continue
        up = [p for p in ps if -2 < y - p.lines[-1].y < 16]; dn = [p for p in ps if 0 < p.y - y < 26]
        if up and not any(x0 >= l.x0 - 6 and x1 <= l.x1 + 8 for l in up[-1].lines): up[-1].rule = "both" if up[-1].rule == "top" else "bottom"
        elif dn and not up: dn[0].rule = "top"
