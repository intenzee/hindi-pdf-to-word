"""Scanned page picture -> paragraphs, real tables and cropped pictures.
Everything here works on one straightened picture, so nothing is ever shown twice."""
import io, re, statistics as st
from types import SimpleNamespace
import cv2, numpy as np
from PIL import Image
from . import layout, ocr

cv2.setNumThreads(1)


def covered(page):
    """Share of the page under images; scans are often stored as many thin strips."""
    m = np.zeros((100, 100), bool); W, H = float(page.width), float(page.height)
    for i in page.images: m[max(0, int(i["top"] / H * 100)):max(0, int(np.ceil(i["bottom"] / H * 100))), max(0, int(i["x0"] / W * 100)):max(0, int(np.ceil(i["x1"] / W * 100)))] = True
    return float(m.mean())


def _comps(mask): n, _, s, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8); return s[1:]


def _grow(mask, w, h=None): return cv2.dilate(mask.astype(np.uint8), np.ones((max(1, int(h or w)), max(1, int(w))), np.uint8)) > 0


def _clean(image, k):
    """Even out the paper, straighten, drop punch holes and dark edges -> (colour picture, ink mask)"""
    a = np.asarray(image.convert("RGB")); small = cv2.resize(a, None, fx=.125, fy=.125, interpolation=cv2.INTER_AREA)
    paper = cv2.GaussianBlur(cv2.medianBlur(cv2.dilate(small, np.ones((5, 5), np.uint8)), 21), (0, 0), 5)
    paper = np.maximum(cv2.resize(paper, a.shape[1::-1]), 90)
    a = np.minimum(255, a.astype(np.float32) / paper * 255).astype(np.uint8); ink = a.min(2) < 150
    s = cv2.resize(ink.astype(np.float32), None, fx=.25, fy=.25, interpolation=cv2.INTER_AREA); h, w = s.shape
    turn = lambda q, t, bg, c: cv2.warpAffine(q, cv2.getRotationMatrix2D((c[1] / 2, c[0] / 2), t, 1), c[::-1], borderValue=bg)
    sharp = lambda t: float((np.diff(turn(s, t, 0, (h, w)).sum(1)) ** 2).sum()); t = max(np.arange(-4, 4.1, .25), key=sharp)
    if abs(t) >= .25 and sharp(t) > 1.05 * sharp(0): a = turn(a, float(t), (255,) * 3, a.shape[:2]); ink = a.min(2) < 150
    H, W = ink.shape
    for x, y, w, h, n in _comps(ink):
        edge = x <= 2 or y <= 2 or x + w >= W - 2 or y + h >= H - 2; side = min(x, y, W - x - w, H - y - h) < .13 * W
        if edge and (max(w, h) > 30 * k or n > .5 * w * h) or side and 7 * k < w < 28 * k and .6 < w / h < 1.6 and n > .55 * w * h: a[y:y + h, x:x + w][ink[y:y + h, x:x + w]] = 255
    return a, a.min(2) < 150


def _lines(ink, k):
    """Drawn lines (never the head-line that joins Hindi letters) -> horizontal and vertical boxes"""
    u = ink.astype(np.uint8); out = []
    for size in ((int(45 * k), 1), (1, int(20 * k))):
        got = cv2.morphologyEx(cv2.morphologyEx(u, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8)), cv2.MORPH_OPEN, np.ones(size[::-1], np.uint8)); keep = []
        for x, y, w, h, n in _comps(got):
            if min(w, h) > 4 * k: continue
            if w > h and ink[y + h + 1:y + h + int(5 * k), x:x + w].any(0).mean() > .45: continue
            keep.append((x, y, w, h))
        out.append(keep)
    return out


def _tables(hs, vs, shape, k):
    m = np.zeros(shape, np.uint8); p = int(2 * k)
    for x, y, w, h in hs + vs: m[max(0, y - p):y + h + p, max(0, x - p):x + w + p] = 1
    out = []
    for X, Y, W, H, _ in _comps(m):
        inn = lambda q: [b for b in q if X <= b[0] < X + W and Y <= b[1] < Y + H]
        h, v = inn(hs), inn(vs)
        if len(h) < 2 or len(v) < 2 or W < 60 * k or H < 14 * k: continue
        def axis(q):
            o = []
            for c in sorted(q):
                if not o or c - o[-1] > 5 * k: o.append(c)
            return o
        xs, ys = axis([b[0] + b[2] / 2 for b in v]), axis([b[1] + b[3] / 2 for b in h]); cells, used = [], set()
        wall = lambda x, a, b: sum(max(0, min(b, q[1] + q[3]) - max(a, q[1])) for q in v if abs(q[0] + q[2] / 2 - x) < 5 * k) > .5 * (b - a)
        floor = lambda y, a, b: sum(max(0, min(b, q[0] + q[2]) - max(a, q[0])) for q in h if abs(q[1] + q[3] / 2 - y) < 5 * k) > .5 * (b - a)
        for i in range(len(ys) - 1):
            for j in range(len(xs) - 1):
                if (i, j) in used: continue
                e, d = j + 1, i + 1
                while e < len(xs) - 1 and (i, e) not in used and not wall(xs[e], ys[i], ys[i + 1]): e += 1
                while d < len(ys) - 1 and not floor(ys[d], xs[j], xs[e]): d += 1
                used |= {(r, c) for r in range(i, d) for c in range(j, e)}; cells.append(tuple(q / k for q in (xs[j], ys[i], xs[e], ys[d])))
        if len(cells) > 1: out.append(SimpleNamespace(cells=cells, bbox=tuple(q / k for q in (xs[0], ys[0], xs[-1], ys[-1]))))
    return out


def _wide(t):
    """Rough printed width of the text at 1 pt, to find the type size that fills the same line"""
    return sum(.27 if c == " " else 0 if c in "\u0901\u0902\u0941\u0942\u0943\u0947\u0948" else -.2 if c == "\u094d" else .27 if "\u093e" <= c <= "\u094c" else .62 if "\u0900" <= c <= "\u097f" else .55 if c.isalnum() else .3 for c in t)


def _photo(a, box, k):
    x0, y0, x1, y1 = (max(0, int(v)) for v in box); c = a[y0:y1, x0:x1].copy(); c[c.min(2) > 205] = 255
    b = io.BytesIO(); Image.fromarray(c).save(b, "PNG", optimize=True)
    return layout.Picture(b.getvalue(), x0 / k, (x1 - x0) / k, (y1 - y0) / k, y0 / k, y1 / k, floating=True)


def read(image, k):
    """image: PIL picture at k pixels per point -> (blocks, words, confidence)"""
    a, ink = _clean(image, k); hs, vs = _lines(ink, k); tabs = _tables(hs, vs, ink.shape, k); text = a.min(2).copy(); drawn = np.zeros(ink.shape, bool)
    for x, y, w, h in hs + vs: drawn[max(0, y - 2):y + h + 2, max(0, x - 2):x + w + 2] = True
    text[drawn] = 255; tint = ink & (a.max(2).astype(int) - a.min(2) > 60); marks = []
    if 0 < tint.sum() < .4 * ink.sum():  # pen and stamp ink: coloured, unless it reads well as print
        only = np.where(_grow(tint, 3), text, 255).astype(np.uint8); blobs = [b for b in _comps(_grow(tint, 9 * k)) if b[4] and tint[b[1]:b[1] + b[3], b[0]:b[0] + b[2]].sum() > 12 * k * k]
        good = [w for w in ocr.words(only, k) if w[5] > 80 and len(w[0]) > 2] if blobs else []
        for x, y, w, h, _ in blobs:
            if sum(q[3] for q in good if x / k <= q[1] + q[3] / 2 <= (x + w) / k and y / k <= q[2] + q[4] / 2 <= (y + h) / k) < .45 * w / k:
                marks.append((x + 4 * k, y + 4 * k, x + w - 4 * k, y + h - 4 * k)); z = text[y:y + h, x:x + w]; z[_grow(tint[y:y + h, x:x + w], 5)] = 255
    ws = ocr.words(text, k)
    if not ws: return [], [], 0
    tall = st.median(w[4] for w in ws if len(w[0]) > 1 or len(ws) < 9) if any(len(w[0]) > 1 for w in ws) else 12
    ws = [w for w in ws if not (w[4] > 1.9 * tall and w[5] < 75 or w[5] < 25 or not re.search(r"\w|[\u0900-\u097f]", w[0]) and w[5] < 60)]
    left = ink & ~drawn & ~_grow(tint, 5)
    for w in ws: left[int((w[2] - 3) * k):int((w[2] + w[4] + 3) * k), max(0, int((w[1] - 3) * k)):int((w[1] + w[3] + 3) * k)] = False
    for x, y, w, h, _ in _comps(_grow(left, 7 * k)):  # what nobody could read: photos, emblems, black signatures
        if min(w, h) > 20 * k and left[y:y + h, x:x + w].sum() > 20 * k * k: marks.append((x + 3 * k, y + 3 * k, x + w - 3 * k, y + h - 3 * k))
    # words -> lines, with thickness for bold and drawn lines for underline
    thick = {}
    for w in ws:
        z = ink[int(w[2] * k):int((w[2] + w[4]) * k), int(w[1] * k):int((w[1] + w[3]) * k)]; d = cv2.distanceTransform(z.astype(np.uint8), cv2.DIST_L2, 3) if z.size else np.zeros(1); thick[id(w)] = float(np.percentile(d[d > 0], 80)) / w[4] ** .5 if (d > 0).any() else 0
    usual = st.median(thick.values()); rows = {}
    for w in ws: rows.setdefault(w[6], []).append(w)
    fit = lambda r: max(6, min(40, (r[-1][1] + r[-1][3] - r[0][1]) / max(.5, _wide(" ".join(w[0] for w in r)))))
    long = [fit(r) for r in rows.values() if len(r) > 4] or [fit(r) for r in rows.values()]; body = round(st.median(long) * 2) / 2; segs = []
    for r in rows.values():
        r.sort(key=lambda w: w[1]); h = st.median(w[4] for w in r); size = body if h < 1.3 * tall else round(body * h / tall); y = st.median(w[2] + w[4] for w in r) - size * .2; parts = [[r[0]]]
        for p, w in zip(r, r[1:]): parts.append([w]) if w[1] - p[1] - p[3] > 2.2 * size else parts[-1].append(w)
        for q in parts:
            fat = st.median(thick[id(w)] for w in q) > 1.22 * usual; spans = []
            for n, w in enumerate(q):
                und = any(x / k < w[1] + w[3] / 2 < (x + l) / k and -2 < yy / k - y < .5 * size for x, yy, l, _ in hs)
                spans.append(layout.Span(w[0] + (" " if n < len(q) - 1 else ""), size, fat, underline=und, hindi=bool(re.search("[\u0900-\u097f]", w[0])), unsure=w[5] < (55 if re.search(r"\d", w[0]) else 35)))
            segs.append(layout.Seg(q[0][1], q[-1][1] + q[-1][3], y, size, spans))
    out = []; free = segs
    for t in tabs:
        x0, y0, x1, y1 = t.bbox; inside = [s for s in free if x0 < (s.x0 + s.x1) / 2 < x1 and y0 < s.y - s.size * .3 < y1]
        tb = inside and layout._table(t, inside, [])
        if tb: out.append(tb); free = [s for s in free if all(s is not q for q in inside)]
    H, W = ink.shape; edges = [0] + [v for t in sorted(out, key=lambda t: t.y) for v in (t.y, t.bottom)] + [H / k]
    if free:
        x0 = min(s.x0 for s in free); x1 = max(s.x1 for s in free)
        for p, q in zip(edges[::2], edges[1::2]): out += layout.blocks([s for s in free if p <= s.y - s.size * .3 < q], [], (x0, p, x1, q), edges=(x0, x1))
    out.sort(key=lambda b: b.y)
    return [_photo(a, m, k) for m in marks[:20]] + out, ws, st.mean(w[5] for w in ws)
