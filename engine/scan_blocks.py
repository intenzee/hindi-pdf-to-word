"""Words read from a picture -> paragraphs and tables. Scans have no fonts or exact places to go by, so this stays simpler than layout.py."""
import re, statistics as st
from .layout import Line, Para, Seg, Span, Table

LEGACY_SCALE = .76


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


def _paras(lines, left, right, cell=False):
    out = []; gaps = [b.y - a.y for a, b in zip(lines, lines[1:]) if 0 < b.y - a.y < 3 * a.size]
    usual = st.median(gaps) if gaps else 0
    cur, last = [], None
    def flush():
        if cur: out.append(_shape(list(cur), left, right, usual, cell)); cur.clear()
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


def _shape(ls, left, right, usual, cell=False):
    a, z = ls[0], ls[-1]; size = a.size; width = right - left
    p = Para(ls, y=a.y); p.pitch = (z.y - a.y) / (len(ls) - 1) if len(ls) > 1 else min(usual or size * 1.25, size * 1.6)
    p.pitch = max(p.pitch, 1.15 * max(s.size for s in a.segs[0].spans))
    L, R = a.x0 - left, right - a.x1
    if len(ls) == 1:
        if cell and len(a.segs) == 1 and min(L, R) > size * .25 and abs(L - R) < max(size * .4, .03 * width): p.align = "center"  # the same space on both sides
        elif len(a.segs) == 1 and L > size * 1.5 and abs(L - R) < max(size, .05 * width): p.align = "center"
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
    if not g: return _paras(lines, left, right, bool(depth))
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
