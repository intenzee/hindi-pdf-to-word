"""Scanned page picture -> paragraphs, real tables and cropped pictures.
Everything here works on one straightened picture, so nothing is ever shown twice."""
import bisect, io, pathlib, re, statistics as st
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
import cv2, numpy as np
from PIL import Image
from . import layout, scan_blocks, ocr

cv2.setNumThreads(1)
WORDS = frozenset((pathlib.Path(__file__).parent / "hindi_words.txt").read_text("utf8").split())  # from the Hindi Tesseract model, Apache 2.0


def _known(t): return re.sub(r"[^\u0900-\u0963]", "", t) in WORDS


def covered(page):
    """Share of the page under images; scans are often stored as many thin strips."""
    m = np.zeros((100, 100), bool); W, H = float(page.width), float(page.height)
    for i in page.images: m[max(0, int(i["top"] / H * 100)):max(0, int(np.ceil(i["bottom"] / H * 100))), max(0, int(i["x0"] / W * 100)):max(0, int(np.ceil(i["x1"] / W * 100)))] = True
    return float(m.mean())


def hidden_text(data, number):
    """True if the page looks the same without its text: a scan with somebody's reading laid behind it"""
    import pypdfium2 as pdfium
    from pypdfium2 import raw
    d = pdfium.PdfDocument(data); p = d[number]; f = 700 / max(p.get_size()); a = np.asarray(p.render(scale=f).to_pil().convert("L")).astype(int); text = [o for o in p.get_objects(max_depth=1) if o.type == raw.FPDF_PAGEOBJ_TEXT]
    for o in text: p.remove_obj(o)
    same = (np.abs(a - np.asarray(p.render(scale=f).to_pil().convert("L"))) > 60).sum() < .02 * max(1, (a < 128).sum()); d.close(); return bool(text) and same


def _comps(mask): n, _, s, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8); return s[1:]


def _grow(mask, w, h=None): return cv2.dilate(mask.astype(np.uint8), np.ones((max(1, int(h or w)), max(1, int(w))), np.uint8)) > 0


def turned(image):
    """Quarter turns (anticlockwise, in degrees) that put a sideways or upside-down page upright"""
    full = g = np.asarray(image.convert("L")); f = 1600 / max(g.shape); g = cv2.resize(g, None, fx=f, fy=f, interpolation=cv2.INTER_AREA); g = np.minimum(255, g / np.maximum(60, cv2.blur(cv2.dilate(g, np.ones((25, 25), np.uint8)), (25, 25))) * 255).astype(np.uint8)
    u = (g < 150).astype(np.uint8); rule = cv2.morphologyEx(u, cv2.MORPH_OPEN, np.ones((1, 60), np.uint8)) | cv2.morphologyEx(u, cv2.MORPH_OPEN, np.ones((60, 1), np.uint8)); ink = (u & ~_grow(rule, 3)).astype(np.float32); ink = ink[40:-40, 40:-40]; rows, cols = (float((np.diff(ink.sum(i)) ** 2).mean()) / ink.shape[i] for i in (1, 0))
    def crop():  # the densest part of the page at full sharpness, without the long lines of tables
        side = 640; s = cv2.boxFilter(np.pad(ink, 40), -1, (side, side), normalize=False, borderType=cv2.BORDER_CONSTANT); y, x = np.unravel_index(int(s.argmax()), s.shape); y, x = (int(np.clip(v - side // 2, 0, max(0, n - side))) for v, n in zip((y, x), g.shape))
        z = cv2.resize(full[int(y / f):int((y + side) / f), int(x / f):int((x + side) / f)], None, fx=1.6 * f, fy=1.6 * f, interpolation=cv2.INTER_AREA if f < .625 else cv2.INTER_CUBIC); d = (z < 170).astype(np.uint8)
        z = z.copy(); z[_grow(cv2.morphologyEx(d, cv2.MORPH_OPEN, np.ones((1, 260), np.uint8)) | cv2.morphologyEx(d, cv2.MORPH_OPEN, np.ones((260, 1), np.uint8)), 3) > 0] = 255; return z
    def reads(t):  # letters in real words; figures and noise prove nothing
        r = ocr.words(np.ascontiguousarray(np.rot90(box, t // 90)), 1.6 * 1600 / 842, 6, "hin"); return sum(len(w[0]) for w in r if len(w[0]) > 2 and (_known(w[0]) and w[5] > 50 or re.fullmatch("[A-Za-z]{4,}[,.]?", w[0]) and w[5] > 85))
    if cols <= rows and _upright(g): return 0
    box = crop(); turns = (0, 90, 270) if cols > rows else (0, 180)
    with ThreadPoolExecutor(2) as pool: got = dict(zip(turns, pool.map(reads, turns)))
    best = max(got, key=got.get); return best if got[best] > 20 + 2 * got[0] else 0  # turn only on clear proof


def _upright(g):
    """Hindi letters hang from a bar, so ink is densest near the top of each line; upside down it is near the bottom"""
    p = (g < 150).sum(1).astype(float); p = np.convolve(p, np.ones(3) / 3, "same"); on = p > .15 * np.percentile(p, 98); up = down = 0; i = 0
    while i < len(p):
        j = i
        while j < len(p) and on[j]: j += 1
        if 10 < j - i < 60: top = int(np.argmax(p[i:j])) < (j - i) / 2; up += top; down += not top
        i = j + 1
    return up >= 1.2 * down or up + down < 4


def _round(m):
    """A disc: solid in the middle, nothing in the four corners of its box"""
    h, w = m.shape; a, b = max(1, h // 8), max(1, w // 8)
    return m[h // 3:-(h // 3), w // 3:-(w // 3)].mean() > .9 and not any(m[p, q].any() for p in (slice(0, a), slice(-a, None)) for q in (slice(0, b), slice(-b, None)))


def _clean(image, k, shades=None):
    """Even out the paper, straighten, drop punch holes and dark edges -> (colour picture, ink mask)"""
    a = np.asarray(image.convert("RGB")); small = cv2.resize(a, None, fx=.125, fy=.125, interpolation=cv2.INTER_AREA)
    paper = cv2.medianBlur(cv2.dilate(small, np.ones((5, 5), np.uint8)), 21); u = k / 8; low = paper.min(2).astype(int); page = np.percentile(low, 75)
    for x, y, w, h, n in _comps((low < .9 * page).astype(np.uint8)):  # a shaded header is not a shadow: it is a box with sharp edges
        if w < 60 * u or h < 24 * u or n < .85 * w * h or h > .5 * low.shape[0]: continue
        full = np.flatnonzero((low[y:y + h, x:x + w] < .9 * page).mean(1) > .6); y, h = y + int(full[0]), int(full[-1] - full[0]) + 1
        q = int(6 * u) + 1; z = lambda r, c: low[max(0, r[0]):max(0, r[1]), max(0, c[0]):max(0, c[1])]; own = np.median(low[y:y + h, x:x + w]); mid, tall = (x + w // 5, x + w - w // 5), (y + h // 5, y + h - h // 5)
        rings = [r for r in (z((y - 2 * q, y - q), mid), z((y + h + q, y + h + 2 * q), mid), z(tall, (x - 2 * q, x - q)), z(tall, (x + w + q, x + w + 2 * q))) if r.size]
        if len(rings) < 3 or sum(np.median(r) > own + .7 * (page - own) for r in rings) < 3: continue
        if shades is not None: shades.append((x * 8, y * 8, (x + w) * 8, (y + h) * 8, np.full(3, 255. * own / page)))
    paper = cv2.GaussianBlur(paper, (0, 0), 5)
    paper = np.maximum(cv2.resize(paper, a.shape[1::-1]), 90)
    a = np.minimum(255, a.astype(np.float32) / paper * 255); m = int(9 * k); d = 255 - a.min(2)[m:-m, m:-m]; d = d[d > 45]; dark = np.percentile(d, 80) if d.size else 255
    if dark < 190: a = 255 - np.clip((255 - a - 12) * 215 / max(dark, 80), 0, 255)  # a faint scan: bring its ink to full strength, or points and commas are lost
    a = a.astype(np.uint8); ink = a.min(2) < 150
    loose = ink & ~_grow(cv2.morphologyEx(ink.astype(np.uint8), cv2.MORPH_OPEN, np.ones((int(7 * k),) * 2, np.uint8)), 5 * k)  # tilt is judged on text, not on banners
    s = cv2.resize(loose.astype(np.float32), None, fx=.25, fy=.25, interpolation=cv2.INTER_AREA); h, w = s.shape
    turn = lambda q, t, bg, c: cv2.warpAffine(q, cv2.getRotationMatrix2D((c[1] / 2, c[0] / 2), t, 1), c[::-1], borderValue=bg)
    sharp = lambda t: float((np.diff(turn(s, t, 0, (h, w)).sum(1)) ** 2).sum()); t = max(np.arange(-4, 4.1, .25), key=sharp)
    if abs(t) >= .25 and sharp(t) > 1.05 * sharp(0): a = turn(a, float(t), (255,) * 3, a.shape[:2]); ink = a.min(2) < 150
    a = _plumb(_flatten(a, k), k); ink = a.min(2) < 150
    H, W = ink.shape; _, lab, stats, _ = cv2.connectedComponentsWithStats(ink.astype(np.uint8), connectivity=8)
    dust = stats[:, 4] < .5 * k * k
    if dust.sum() > 1500: a[_grow(dust[lab], 3) & ~_grow((~dust)[lab] & ink, 3)] = 255  # a photocopy full of specks
    for i, (x, y, w, h, n) in enumerate(stats[1:], 1):
        edge = (x <= 2 or x + w >= W - 2) and w < .1 * W or (y <= 2 or y + h >= H - 2) and h < .08 * H; side = min(x, y, W - x - w, H - y - h) < .13 * W
        hole = side and 7 * k < w < 28 * k and .6 < w / h < 1.6 and n > .62 * w * h and ink[max(0, y - int(6 * k)):y + h + int(6 * k), max(0, x - int(6 * k)):x + w + int(6 * k)].sum() < 1.15 * n and _round(lab[y:y + h, x:x + w] == i) and np.ptp(a[y + h // 2, x + w // 2].astype(int)) < 60
        if edge and (max(w, h) > 30 * k and n > .25 * w * h or n > .7 * w * h) or hole: a[y:y + h, x:x + w][_grow(lab[y:y + h, x:x + w] == i, 5)] = 255
    return a


def _plumb(a, k):
    """Table walls that lean although the lines are level: push the page back until they stand straight"""
    s = cv2.resize((a.min(2) < 150).astype(np.float32), None, fx=.25, fy=.25, interpolation=cv2.INTER_AREA); h, w = s.shape
    walls = cv2.morphologyEx((s > .2).astype(np.uint8), cv2.MORPH_OPEN, np.ones((int(5 * k), 1), np.uint8)).astype(np.float32)  # upright strokes longer than a letter
    if walls.sum() < 1.5 * h: return a
    lean = lambda z, t, bg: cv2.warpAffine(z, np.float32([[1, t, -t * z.shape[0] / 2], [0, 1, 0]]), z.shape[1::-1], borderValue=bg)
    sharp = lambda t: float((lean(walls, t, 0).sum(0) ** 2).sum()); t = max(np.arange(-.04, .0401, .002), key=sharp)
    return lean(a, float(t), (255,) * 3) if abs(t) >= .004 and sharp(t) > 1.2 * sharp(0) else a


def _flatten(a, k):
    """A photo of a curled page leans differently from top to bottom: measure the lean band by band and take it out"""
    s = cv2.resize((a.min(2) < 150).astype(np.float32), None, fx=.25, fy=.25, interpolation=cv2.INTER_AREA); h, w = s.shape; n = 7; lean = []; tries = np.arange(-.04, .0401, .004)
    for i in range(n):
        z = s[int(h * i / (n + 1)):int(h * (i + 2) / (n + 1))]; ink = z.sum()
        def sharp(t): return float((np.diff(cv2.warpAffine(z, np.float32([[1, 0, 0], [-t, 1, t * w / 2]]), (w, z.shape[0])).sum(1)) ** 2).sum())
        got = [sharp(t) for t in tries]; j = int(np.argmax(got)); lean.append(float(tries[j]) if ink > .004 * z.size and got[j] > 1.15 * np.median(got) else None)
    known = [(i, t) for i, t in enumerate(lean) if t is not None]
    if len(known) < 3 or max(t for _, t in known) - min(t for _, t in known) < .008: return a
    v = np.interp(np.arange(n), *zip(*known)); v = np.convolve(np.r_[v[0], v, v[-1]], [.25, .5, .25], "valid"); H, W = a.shape[:2]
    t = np.interp(np.arange(H) / H, (np.arange(n) + 1) / (n + 1), v)[:, None]; x = np.arange(W, dtype=np.float32)[None]
    return cv2.remap(a, np.repeat(x, H, 0), (np.arange(H)[:, None] + t * (x - W / 2)).astype(np.float32), cv2.INTER_LINEAR, borderValue=(255,) * 3)


def _panels(a, k):
    """Coloured bands become plain paper so their words can be read -> (grey picture, bands, photos)"""
    g = a.min(2).copy(); solid = cv2.morphologyEx((g < 215).astype(np.uint8), cv2.MORPH_OPEN, np.ones((int(7 * k),) * 2, np.uint8)); bands, photos = [], []
    wide = cv2.morphologyEx(solid, cv2.MORPH_CLOSE, np.ones((1, int(80 * k)), np.uint8))  # white letters must not cut a band into pieces
    for x, y, w, h, n in _comps(wide):
        if w < 14 * k or h < 8 * k: continue
        if (g[y:y + h, x:x + w] < 215).mean() > .6: solid[y:y + h, x:x + w] = 1
        elif solid[y:y + h, x:x + w].mean() < .3: continue
        z = a[y:y + h, x:x + w].astype(int); on = solid[y:y + h, x:x + w] > 0; tone = np.median(z[on], 0); far = np.abs(z - tone).max(2)
        steps = [0] + [i for i in range(2, h - 2) if np.abs(tones[i + 1] - tones[i - 2]).max() > 60 and np.abs(tones[i + 1] - tones[i]).max() > 20] + [h] if h > 16 * k and w > 60 * k and len(tones := [np.median(z[i][on[i]], 0) if on[i].any() else tone for i in range(h)]) else [0, h]
        strips = [(p, q) for p, q in zip(steps, steps[1:]) if q - p > 7 * k]
        if len(strips) > 1 and all((np.abs(z[p:q] - np.median(z[p:q][on[p:q]], 0)).max(2)[on[p:q]] < 45).mean() > .6 for p, q in strips if on[p:q].any()):
            for p, q in strips:
                t = np.median(z[p:q][on[p:q]], 0); f = np.abs(z[p:q] - t).max(2); g[y + p:y + q, x:x + w][on[p:q]] = (255 - np.minimum(255, f * 1.4))[on[p:q]].astype(np.uint8); bands.append((x, y + p, x + w, y + q, t))
        elif (far[on] < 45).mean() > .6: g[y:y + h, x:x + w][on] = (255 - np.minimum(255, far * 1.4))[on].astype(np.uint8); bands.append((x, y, x + w, y + h, tone))
        elif min(w, h) > 22 * k: photos.append((x, y, x + w, y + h))
    return g, bands, photos


def _lines(grey, k):
    """Drawn lines (never the head-line that joins Hindi letters) -> horizontal and vertical boxes"""
    ink = grey < 185; out = []
    for flat in (True, False):
        u = (ink if flat else ink.T).astype(np.uint8); H, W = u.shape; fat = cv2.dilate(u, np.ones((3, 1), np.uint8)); keep, side = [], {}
        for x, y, w, h, n in _comps(cv2.morphologyEx(cv2.morphologyEx(fat, cv2.MORPH_CLOSE, np.ones((1, int(1.5 * k)), np.uint8)), cv2.MORPH_OPEN, np.ones((1, int((24 if flat else 16) * k)), np.uint8))):
            if h > max(5 * k, .03 * w): continue
            under = u[min(H - 1, y + h + 1):y + h + int(2.2 * k), x:x + w]  # Hindi letters hang from their head-line; nothing hangs from a drawn line
            if flat and w < 200 * k and under.size and under.any(0).mean() > .16: continue
            if not flat: side[x, y] = max(u[max(0, y - int(2 * k)):max(1, y - 1), x:x + w].any(0).mean(), under.any(0).mean() if under.size else 0)
            keep.append((x, y + h / 2, x + w, y + h / 2, h))
        joined = []
        for q in sorted(keep):  # faint or slanted lines come in pieces
            o = next((o for o in joined if -6 * k < q[0] - o[2] < 14 * k and abs(q[1] - o[3]) < 2.2 * k), None)
            if o: o[2], o[3], o[4] = max(o[2], q[2]), q[1], max(o[4], q[4])
            else: joined.append(list(q))
        done = []
        for x0, y0, x1, y1, h in joined:
            if x1 - x0 < (40 if flat else 18) * k or not flat and x1 - x0 < 60 * k and side.get((int(x0), int(y0 - h / 2)), 0) > .2: continue  # a letter's stem has the letter beside it
            b = (int(x0), int((y0 + y1) / 2 - 1), int(x1 - x0), 3); done.append((b, [q for q in keep if x0 <= q[0] and q[2] <= x1 and min(y0, y1) - 2 * k <= q[1] <= max(y0, y1) + 2 * k]))
        out.append([(b if flat else (b[1], b[0], b[3], b[2]), [(int(q[0]), int(q[1] - q[4] / 2), int(q[2] - q[0]), int(q[4])) if flat else (int(q[1] - q[4] / 2), int(q[0]), int(q[4]), int(q[2] - q[0])) for q in bits]) for b, bits in done])
    return out  # (straight line, the pieces of ink it is made of)


def _frame(hs, vs, shape, k):
    """A box drawn round the page that no table line touches -> its lines"""
    H, W = shape; tall = [v for v in vs if v[3] > .5 * H]
    if len(tall) < 2 or max(v[0] for v in tall) - min(v[0] for v in tall) < .7 * W: return []
    L, R = min(v[0] for v in tall), max(v[0] for v in tall); own = [v for v in tall if min(v[0] - L, R - v[0]) < 8 * k]; top, end = min(v[1] for v in own), max(v[1] + v[3] for v in own)
    flat = [h for h in hs if h[2] > .85 * (R - L) and min(abs(h[1] - top), abs(h[1] - end)) < 12 * k]
    touch = [h for h in hs if h not in flat and top + 12 * k < h[1] < end - 12 * k and (abs(h[0] - L) < 5 * k or abs(h[0] + h[2] - R) < 5 * k)]
    return [] if len(touch) > 1 else own + flat


def _tables(hs, vs, shape, k):
    m = np.zeros(shape, np.uint8); p = int(3 * k)
    for x, y, w, h in hs + vs: m[max(0, y - p):y + h + p, max(0, x - p):x + w + p] = 1
    out = []
    for X, Y, W, H, _ in _comps(m):
        inn = lambda q: [b for b in q if X <= b[0] < X + W and Y <= b[1] < Y + H]
        h, v = inn(hs), inn(vs); met = lambda b: sum(q[0] - 12 * k <= b[0] <= q[0] + q[2] + 12 * k and b[1] - 6 * k < q[1] < b[1] + b[3] + 6 * k for q in h)
        v = [b for b in v if met(b) + (b[3] > 60 * k) >= 2]  # a wall runs from line to line; letter stems do not
        if len(h) > 2 and v:  # rules that all end at one place had a wall there, even if it is too faint to see
            for spot in (st.median(q[0] for q in h), st.median(q[0] + q[2] for q in h)):
                same = [q for q in h if min(abs(q[0] - spot), abs(q[0] + q[2] - spot)) < 5 * k]
                if len(same) > .6 * len(h) and all(abs(b[0] - spot) > 9 * k for b in v): v.append((int(spot), int(min(q[1] for q in same)), 3, int(max(q[1] for q in same) - min(q[1] for q in same))))
            for side, ends in ((1, [q[0] + q[2] for q in h]), (-1, [-q[0] for q in h])):  # three rules that end together beyond the last wall had a wall there too
                far = max(side * b[0] for b in v) + 15 * k; past = sorted(e for e in ends if e > far); at = past[len(past) // 2] if past else 0; same = [q for q, e in zip(h, ends) if abs(e - at) < 5 * k]
                if len(same) >= 3 and len(same) >= .7 * len(past): v.append((int(side * at), int(min(q[1] for q in same)), 3, int(max(q[1] for q in same) - min(q[1] for q in same))))
        if len(h) > 1 and len(v) > 2:  # walls that run on past the last rule: the table goes on to the next page
            low, high = max(q[1] for q in h), min(q[1] for q in h); ends = [b[1] + b[3] for b in v if b[1] + b[3] > low + 18 * k]; tops = [b[1] for b in v if b[1] < high - 18 * k]; L, R = min(b[0] for b in v), max(b[0] for b in v)
            if len(ends) > max(1, .6 * len(v)): h.append((L, int(st.median(ends)), R - L, 3))
            if len(tops) > max(1, .6 * len(v)): h.append((L, int(st.median(tops)), R - L, 3))
        near = lambda q, x: any(abs(b[0] - x) <= 2.5 * k and b[1] - 6 * k <= q[1] <= b[1] + b[3] + 6 * k for b in v)
        h = [q for q in h if not v or near(q, q[0]) or near(q, q[0] + q[2]) or q[2] > .8 * W]  # an underline stops short of the walls
        if len(h) < 2 or len(v) < 2 or W < 60 * k or H < 14 * k: continue
        def axis(q, gap=5):
            o = []
            for c in sorted(q):
                if not o or c - o[-1] > gap * k: o.append(c)
            return o
        xs, ys = axis([b[0] + b[2] / 2 for b in v], 9), axis([b[1] + b[3] / 2 for b in h]); cells, used = [], set()
        wall = lambda x, a, b: sum(max(0, min(b, q[1] + q[3]) - max(a, q[1])) for q in v if abs(q[0] + q[2] / 2 - x) < 9 * k) > .5 * (b - a)
        floor = lambda y, a, b: sum(max(0, min(b, q[0] + q[2]) - max(a, q[0])) for q in h if abs(q[1] + q[3] / 2 - y) < 5 * k) > .5 * (b - a)
        for i in range(len(ys) - 1):
            for j in range(len(xs) - 1):
                if (i, j) in used: continue
                e, d = j + 1, i + 1
                while e < len(xs) - 1 and (i, e) not in used and not wall(xs[e], ys[i], ys[i + 1]): e += 1
                while d < len(ys) - 1 and not floor(ys[d], xs[j], xs[e]): d += 1
                used |= {(r, c) for r in range(i, d) for c in range(j, e)}; cells.append(tuple(q / k for q in (xs[j], ys[i], xs[e], ys[d])))
        if len(cells) > 1: out.append(SimpleNamespace(cells=cells, bbox=tuple(q / k for q in (xs[0], ys[0], xs[-1], ys[-1]))))
    both = lambda p, q: max(0, min(p[2], q[2]) - max(p[0], q[0])) * max(0, min(p[3], q[3]) - max(p[1], q[1]))
    return [t for t in out if not any(len(o.cells) > len(t.cells) and both(t.bbox, o.bbox) > .3 * (t.bbox[2] - t.bbox[0]) * (t.bbox[3] - t.bbox[1]) for o in out)]


def edge(ends):
    """The right edge most lines share; a page number or scanner stamp further out does not count"""
    ends = sorted(ends, reverse=True); return next((e for e in ends if sum(abs(e - q) < 7 for q in ends) >= max(2, len(ends) * .15)), ends[0]) if ends else 0


def _dots(text, k):
    """Dotted blanks to fill in: wiped from the picture and returned as (x, bottom, width) in points"""
    small = np.zeros(text.shape, np.uint8); n, lab, s, _ = cv2.connectedComponentsWithStats((text < 170).astype(np.uint8), connectivity=8)
    ok = (s[:, 2] < 2.6 * k) & (s[:, 3] < 2.6 * k) & (s[:, 4] > .15 * k * k); ok[0] = False; small[ok[lab]] = 1; out = []
    for x, y, w, h, _ in _comps(cv2.morphologyEx(small, cv2.MORPH_CLOSE, np.ones((1, int(2.5 * k) * 2 + 1), np.uint8))):
        if w < 18 * k or h > 4.5 * k: continue
        d = _comps(small[y:y + h, x:x + w]); at = np.sort(d[:, 0] + d[:, 2] / 2); step = np.diff(at)
        if len(d) >= max(6, w / k / 6) and step.std() < .45 * step.mean() and (d[:, 1] + d[:, 3] / 2).std() < .5 * k: text[y:y + h, x:x + w][small[y:y + h, x:x + w] > 0] = 255; out.append((x / k, (y + h) / k, w / k))
    return out


def _wide(t): return max(.25, _sum(t))


def _sum(t):
    """Rough printed width of the text at 1 pt, to find the type size that fills the same line"""
    return sum(.27 if c == " " else .5 if c == "_" else 0 if c in "\u0901\u0902\u0941\u0942\u0943\u0947\u0948" else -.2 if c == "\u094d" else .27 if "\u093e" <= c <= "\u094c" else .62 if "\u0900" <= c <= "\u097f" else .46 if c.islower() else .68 if c.isupper() else .5 if c.isdigit() else .3 for c in t)


def _tone(c): return "%02X%02X%02X" % tuple(int(min(255, round(v / 32) * 32)) for v in c)


def _photo(a, box, k, own=None, white=205):
    x0, y0, x1, y1 = (max(0, int(v)) for v in box); c = a[y0:y1, x0:x1].copy()
    if min(c.shape[:2]) < 3: return None
    x1, y1 = x0 + c.shape[1], y0 + c.shape[0]; c[c.min(2) > white] = 255
    if own is not None: c[~own[y0:y1, x0:x1]] = 255
    b = io.BytesIO(); Image.fromarray(c).save(b, "PNG", optimize=True)
    return layout.Picture(b.getvalue(), x0 / k, (x1 - x0) / k, (y1 - y0) / k, y0 / k, y1 / k, floating=True)


def _sane(ws, tall, sure=25):
    """Drop words that are really pen strokes, specks or bits of a stamp"""
    rows = {}
    for w in ws: rows.setdefault(w[6], []).append(w)
    solid = {n for n, r in rows.items() if any(w[5] > 70 and (len(w[0]) > 2 or w[0].isdigit()) for w in r) or st.mean(w[5] for w in r) > 60}
    serial = lambda w: re.fullmatch(r"\(?\d{1,3}[.)]*", w[0]) and w[5] >= 25 and w[4] < 1.5 * tall  # a list number often stands alone
    return [w for w in ws if serial(w) or w[6] in solid and (w[5] >= sure or sure < 60 and len(w[0]) > 3 and re.search(r"\w{2}", w[0])) and not (w[4] > 1.9 * tall and w[5] < 75) and (re.search(r"\w|[\u0900-\u097f]", w[0]) or w[5] >= 60)]


def _second(ws, text, k, new=None):
    """English is read first to keep digits, so short Hindi can come out as "Ho" or "FOE". A Hindi-only reading of the whole page is laid beside it:
    where both agree a word is safe, where they differ the better one is taken or the word is marked. Figures are compared, never replaced."""
    if new is None: new = ocr.words(text, k, 3, "hin")
    latin = lambda t: bool(re.search("[A-Za-z]", t)); deva = lambda t: bool(re.search("[\u0904-\u0939]", t)); web = lambda t: bool(re.search(r"http|www|@|\.(in|com|org)", t))
    score = lambda t, sure: sure + 25 * _known(t) - 25 * latin(t); rows = {}; at = {}; out = []; n_eng = 0
    for w in ws: rows.setdefault(w[6], []).append(w)
    for n in new: at.setdefault(int(n[2] // 20), []).append(n)
    hindi = {i for i, r in rows.items() if len(r) > 1 and sum(deva(w[0]) for w in r) > .5 * sum(deva(w[0]) or latin(w[0]) for w in r)}; old = sum(bool(re.search("[०-९]", w[0])) for w in ws) >= 3  # the page counts १२३
    page = sum(deva(w[0]) for w in ws) > .9 * sum(deva(w[0]) or latin(w[0]) for w in ws); stray = {i for i, r in rows.items() if page and i not in hindi and any(latin(w[0]) for w in r) and all(len(w[0]) < 6 for w in r)}; hindi |= stray  # a short "TAT - 3" on a Hindi page
    def twin(w, loose=4):
        near = [n for b in range(int(w[2] // 20) - 1, int(w[2] // 20) + 2) for n in at.get(b, ()) if abs(n[1] - w[1]) < loose and abs(n[1] + n[3] - w[1] - w[3]) < 2.3 * loose and min(n[2] + n[4], w[2] + w[4]) - max(n[2], w[2]) > .5 * w[4]]
        return min(near, key=lambda n: abs(n[1] - w[1]) + abs(n[1] + n[3] - w[1] - w[3]), default=None)
    for w in ws:
        t, c = w[0], w[5]; hit = twin(w) if w[6] in hindi or deva(t) else None; digits = re.sub("[^0-9]", "", t)
        if hit:
            u, v = hit[0], hit[5]; also = re.sub("[^0-9]", "", u)
            if old and re.fullmatch(r"\W*\w{1,4}\W*", t) and (digits or latin(t)) and re.fullmatch(r"\W*[०-९]{1,4}\W*", u) and v > 40: t, c = u, max(v, 61)  # on such pages the first reader takes १ for 9
            elif re.fullmatch(r"\(?[23]0?[0-9]?[90]0\)?", t) and STATE.match(u): t, c = "उ0प्र0" if "उ" in u else "म0प्र0", 80  # 3090 is how it sees उ0प्र0
            elif latin(t) and c < 60 and re.fullmatch(r"\W*[उम]0?प्र0?\W*", u): t, c = "उ0प्र0" if "उ" in u else "म0प्र0", 33
            elif digits.strip("0"):
                if digits == also and (len(digits) > 1 or t == u) and v > 15: c = max(c, 61)
                elif digits.replace("1", "") != also.replace("1", "") and v > 60: c = min(c, 50)  # the Hindi reader drops the figure 1, so that alone is no difference
            elif t == u: c = max(c, 61) if v > 25 else c
            elif not web(t) and not re.search("[A-Za-z]{9}", t) and not (re.fullmatch(r"\W*[A-Z]{3,}\W*", t) and c > 80 and w[6] not in stray) and deva(u) and not also.strip("0") and not re.search(r"(?<![\u0900-\u097f])0|[A-Za-z]", u) and len(re.findall("[\u0900-\u0963]", u)) > .4 * len(u):
                gain = score(u, v) - score(t, c); clash = latin(t) and v > 60 and len(u) > 2
                if gain > 4 and v > 40: t, c = u, v if _known(u) or v > 80 else min(v, 33)
                elif abs(gain) < 25 and re.sub(r"\W", "", t) != re.sub(r"\W", "", u) and not (_known(t) and not _known(u)) or clash: c = min(c, 33)
            elif latin(t) and not web(t) and _known(u) and v > 60: c = min(c, 33)  # capitals, but the Hindi reader sees a real word
        if old and digits and len(digits) < 4 and re.search("[0-9]", t): c = min(c, 45)  # a 9 on a page that counts १२३ is most likely a १
        if c < 55 and len(t) > 9 and n_eng < 3 and w[6] in hindi and not digits:  # web and mail addresses come out right only in English
            n_eng += 1; q = text[max(0, int((w[2] - 2) * k)):int((w[2] + w[4] + 2) * k), max(0, int((w[1] - 3) * k)):int((w[1] + w[3] + 3) * k)]; r = ocr.words(cv2.copyMakeBorder(q, 30, 30, 30, 30, cv2.BORDER_CONSTANT, value=255), k, 7, "eng"); x = "".join(p[0] for p in r)
            if web(x): t, c = x, max(56, st.mean(p[5] for p in r))
        out.append((t, *w[1:5], c, w[6]))
    flat = lambda t: re.sub(r"[^\u0900-\u0963]", "", t).translate(str.maketrans("ूीँ", "ुिं")); seen = {}  # one spelling per page: मुल्यांकन beside three मूल्यांकन is a slip
    for w in out:
        if deva(w[0]) and not digits_in(w[0]): b = re.sub(r"[^\u0900-\u0963]", "", w[0]); c = seen.setdefault(flat(b), {}); c[b] = c.get(b, 0) + 1
    for n, w in enumerate(out):
        t = w[0]; b = re.sub(r"[^\u0900-\u0963]", "", t); kin = seen.get(flat(b), {}) if len(b) > 4 and not digits_in(t) else {}; best = max(kin, key=kin.get, default=b)
        if best != b and b in t and kin[best] >= 2 and kin.get(b, 9) == 1 and not _known(b): t = t.replace(b, best)
        c = w[5]; beside = [q for q in out[max(0, n - 1):n] + out[n + 1:n + 2] if q[6] == w[6]]
        if w[6] in hindi and latin(t) and not web(t) and (page and c < 88 or not any(latin(q[0]) for q in beside)) and (c < 88 or w[6] in stray or len(re.findall("[A-Za-z]", t)) < 3): c = min(c, 33)  # a lone Latin scrap in a Hindi line
        if re.search(r"[0-9][\u0904-\u0939][-/.]", t): c = min(c, 45)  # a letter stuck to a figure
        out[n] = (t, *w[1:5], c, w[6])
    return out


def digits_in(t): return bool(re.search("[0-9०-९]", t))


def _rupee(ws, ink, k):
    """The reader has no rupee sign and turns it into a figure (₹50 became 250). The sign has two bars across its top; no figure has."""
    out = []
    for w in ws:
        if re.search(r"^\W?[^\W_][0-9]", w[0]) and w[5] < 93 and not re.fullmatch(r"\d{1,3}[.)]", w[0]):  # not a serial number
            z = ink[max(0, int((w[2] - 1) * k)):int((w[2] + w[4] + 1) * k), max(0, int((w[1] - 1) * k)):int((w[1] + w[3] + 1) * k)]; c = [b for b in _comps(z) if b[3] > .45 * z.shape[0]] if z.size else []
            if len(c) > 1:
                x, y, u, h, _ = min(c, key=lambda b: b[0]); top = z[y:y + int(.42 * h), x:x + u].mean(1) > .8; starts = np.flatnonzero(np.diff(np.r_[0, top.astype(int)]) == 1)
                if len(starts) >= 2 and starts[0] < .08 * h and .14 * h < starts[1] < .36 * h and .5 * h < u < h: w = (re.sub(r"[^\W_]", "₹", w[0], count=1), *w[1:])
        out.append(w)
    return out


STATE = re.compile(r"^\W*[उम]0?\s?प्र[0०]?")


def _serials(segs):
    """A list number is corrected only when the numbers just before and after it leave one answer (10, 14, 12 -> 11)"""
    first = [(s, m) for s in segs if (m := re.match(r"^(\(?)(\d{1,3})([.,)])(?!\d)", s.spans[0].text))]; num = [int(m[2]) for _, m in first]
    old = sum("०" <= m[2][0] <= "९" for _, m in first) > .5 * len(first)  # the list is numbered १, २, ३
    for i in range(1, len(first) - 1):
        s, m = first[i]; n = num[i - 1] + 1; same = all(first[q][1][1] == m[1] for q in (i - 1, i + 1))
        if not same or num[i + 1] != n + 1 or n == num[i] and (not old or m[2][0] >= "०"): continue
        s.spans[0].text = m[1] + (str(n).translate(str.maketrans("0123456789", "०१२३४५६७८९")) if old else str(n)) + m[3] + s.spans[0].text[m.end():]; num[i] = n
    lead = [(s, int(m[1])) for s in segs if (m := re.match(r"^\(?(\d{1,3})[.,)-](?!\d)", s.spans[0].text)) and len(s.spans[0].text) < 7]
    for i, (s, n) in enumerate(lead):  # neighbours in step prove each other
        if any(0 <= j < len(lead) and lead[j][1] - n == j - i for j in (i - 1, i + 1)): s.spans[0].unsure = False
    form = lambda m: m[1] + m[2].replace("1", "i").replace("l", "i") + m[3]; roman = [(s, m) for s in segs if (m := re.match(r"^(\()([ivxIVX1l]{1,6})(\))", s.spans[0].text))]
    if sum(bool(re.search("[ivxIVX]", m[2])) for _, m in roman) < 3: return  # (i), (ii), (iii): the reader takes a small i for 1
    word = lambda n: "x" * (n // 10) + ("", "i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix")[n % 10]; order = {word(n): n for n in range(1, 40)}; at = [order.get(form(m)[1:-1].lower()) for _, m in roman]
    for i, (s, m) in enumerate(roman):
        t = form(m)
        if 0 < i < len(roman) - 1 and at[i - 1] and at[i + 1] == at[i - 1] + 2 and at[i] != at[i - 1] + 1: t = f"({word(at[i - 1] + 1)})"; at[i] = at[i - 1] + 1
        s.spans[0].text = t + s.spans[0].text[m.end():]
        if i and at[i] and at[i - 1] and at[i] == at[i - 1]: s.spans[0].unsure = True  # (ii) twice: one of them is (iii)


def _tidy(ws):
    """Full stops and list marks as a typist would write them"""
    out = []
    for w in ws:
        if re.search("[0-9]", w[0]) and re.search("[०-९]", w[0]): w = (w[0].translate(str.maketrans("०१२३४५६७८९", "0123456789")), *w[1:5], min(w[5], 40), w[6])  # half १ half 1: one of the two is misread
        t = w[0]; before = out[-1] if out and out[-1][6] == w[6] else None; hindi = before and re.search("[\u0900-\u097f][0)\"']*$", before[0])
        if t in ("|", "।", "I", "l") and (t != "I" and t != "l" or hindi and w[5] < 80):
            if hindi and not before[0].endswith("।"): out[-1] = (before[0] + "।", before[1], before[2], w[1] + w[3] - before[1], *before[4:])
            continue
        t = re.sub(r"(?<=[\u0900-\u0965])[|]+$", "।", t).replace(",/", "/").replace("//", "/" if not "http" in t else "//").replace("।।", "।"); t = re.sub(r"(?<=[\u0900-\u097f)])\.{3}$|^\.{3}$", "", t); t = re.sub(r"^\(24.7\)", "(24x7)", t); t = re.sub(r"^(\(?\d{1,2})[-—–]+[.,]*$", r"\1-", t); out += [(t, *w[1:])] if t else []
    return out


def _pieces(page, k):
    """Cut a dense page at its blank gutters and bands -> boxes with a fair share of the print each"""
    ink = cv2.resize((page < 150).astype(np.float32), None, fx=1 / k, fy=1 / k, interpolation=cv2.INTER_AREA) > .08; u = ink.astype(np.uint8)
    ink = ink & ~_grow(cv2.morphologyEx(u, cv2.MORPH_OPEN, np.ones((40, 1), np.uint8)) | cv2.morphologyEx(u, cv2.MORPH_OPEN, np.ones((1, 90), np.uint8)) | cv2.morphologyEx(u, cv2.MORPH_OPEN, np.ones((14, 14), np.uint8)), 3)  # rules between columns and photos are not print
    share = max(1, ink.sum() / 6); out = []; todo = [(0, 0, ink.shape[1], ink.shape[0])]
    while todo:
        x0, y0, x1, y1 = todo.pop(); z = ink[y0:y1, x0:x1]
        if not z.any(): continue
        best = None
        if z.sum() > share:
            for axis, least in ((0, 5), (1, 3)):  # gutters first: a band across all columns is rarer
                blank = np.r_[False, z.sum(axis) <= (.004 * z.shape[axis] if axis == 0 else 0), False]; e = np.flatnonzero(np.diff(blank.astype(int))); total = z.sum()
                for a, b in zip(e[::2], e[1::2]):
                    m = (a + b) // 2; part = (z[:, :m] if axis == 0 else z[:m]).sum() / total
                    if b - a >= least and .08 < part < .92 and (best is None or b - a > best[0]): best = (b - a, axis, m)
        if not best: out.append((x0, y0, x1, y1))
        elif best[1] == 0: todo += [(x0 + best[2], y0, x1, y1), (x0, y0, x0 + best[2], y1)]
        else: todo += [(x0, y0 + best[2], x1, y1), (x0, y0, x1, y0 + best[2])]
    return out


def _dense(page, k): return cv2.connectedComponents((cv2.resize(page, None, fx=1.5 / k, fy=1.5 / k, interpolation=cv2.INTER_AREA) < 170).astype(np.uint8))[0] > 2600


def _page(page, k):
    """All words of a page. A dense page is read in pieces, two at a time, so that no single run takes too long"""
    boxes = _pieces(page, k) if _dense(page, k) else []
    if len(boxes) < 2: return ocr.words(page, k)
    def one(n):
        x0, y0, x1, y1 = boxes[n]; z = page[int(y0 * k):int(y1 * k), int(x0 * k):int(x1 * k)]
        return [(w[0], w[1] - 6 + x0, w[2] - 6 + y0, *w[3:6], (f"piece{n}", *w[6])) for w in ocr.words(cv2.copyMakeBorder(z, *[int(6 * k)] * 4, cv2.BORDER_CONSTANT, value=255), k)]
    with ThreadPoolExecutor(2) as pool: return [w for v in pool.map(one, range(len(boxes))) for w in v]


def _stack(tabs, text, k):
    """Small table cells confuse a page reader: cut them out and stack them in one tall strip -> (page without them, strip, places, dashes)"""
    todo = [c for t in tabs if len(t.cells) > 5 for c in t.cells if c[2] - c[0] < .45 * text.shape[1] / k and c[3] - c[1] < 90]; strip, spots, dashes, y, page = [], [], [], int(6 * k), text.copy()
    for c in todo:
        at = slice(int((c[1] + 1.6) * k), int((c[3] - 1.6) * k)), slice(int((c[0] + 1.6) * k), int((c[2] - 1.6) * k)); z = text[at]; dark = z < 150
        if dark.sum() < k * k: continue
        r, q = np.flatnonzero(dark.any(1)), np.flatnonzero(dark.any(0)); y0, y1, x0, x1 = r[0], r[-1] + 1, q[0], q[-1] + 1; spot = (c[0] + 1.6 + x0 / k, c[1] + 1.6 + y0 / k)
        if y1 - y0 < 3 * k and x1 - x0 > 1.8 * (y1 - y0) and x1 - x0 < 16 * k: dashes.append(("–", *spot, (x1 - x0) / k, 6, 99, ("dash", *c)))  # a dash means nil
        else: strip.append(z[y0:y1, x0:x1].copy()); spots.append((y, y + y1 - y0, c, spot)); y += y1 - y0 + int(11 * k)
        page[at] = 255
    if len(strip) < 4: return text, None, [], []
    big = np.full((y, max(z.shape[1] for z in strip) + int(24 * k)), 255, np.uint8)
    for z, (a, b, *_) in zip(strip, spots): big[a:b, int(12 * k):int(12 * k) + z.shape[1]] = z
    return page, big, spots, dashes


def _cells(tabs, got, big, spots, k):
    """Words of the stacked cells. Doubtful cells are read again by a second reader; figures on which the two differ are marked doubtful"""
    digits = lambda v: "".join(re.findall(r"\d", " ".join(w[0] for w in sorted(v, key=lambda w: (round(w[2] / 6), w[1]))))); roman = lambda t: bool(re.search("[A-Za-z]{2}", t))
    pick = lambda got, a, b, c, at: [(w[0], w[1] - 12 + at[0], w[2] - a / k + at[1], *w[3:6], ("cell", *c, w[6])) for w in got if a / k - 3 < w[2] + w[4] / 2 < b / k + 3 and w[5] > 15]
    first = {q[2]: pick(got, *q) for q in spots}; cols = {}
    for t in tabs:
        for c in t.cells: cols.setdefault((id(t), round(c[0] / 6)), []).append(c)
    noise = lambda col: (v := [w[0] for c in col for w in first.get(c, [])]) and sum(_known(t) and len(t) > 2 for t in v) > 1 and st.median([len(t) for t in v if roman(t)] or [9]) < 4  # हाँ looks like "Bl"
    english = {c for col in cols.values() if not noise(col) and len(n := [roman(w[0]) for c in col for w in first.get(c, []) if re.search(r"[^\W\d_]", w[0])]) > 3 and sum(n) > .6 * len(n) for c in col}
    sure = lambda v, c: sum((w[5] + (0 if c in english else 12 * _known(w[0]) - 15 * roman(w[0]))) * len(w[0]) for w in v) / max(1, sum(len(w[0]) for w in v))
    ask = {"eng": [], "hin": []}
    for q in spots:
        v = first[q[2]]; plain = not re.search("[\u0900-\u097f]", "".join(w[0] for w in v))
        if not v or min(w[5] for w in v) < (88 if digits(v) else 75) or roman(" ".join(w[0] for w in v)) and q[2] not in english: ask["eng" if v and digits(v) and plain or q[2] in english else "hin"].append(q)
    out = []
    for lang, qs in ask.items():
        if not qs: continue
        m = np.full(big.shape, 255, np.uint8)
        for q in qs: m[q[0] - 6:q[1] + 6] = big[q[0] - 6:q[1] + 6]
        new = ocr.words(m, k, 6, lang)
        for q in qs:
            c = q[2]; a, b = first[c], pick(new, *q); best = a if a and (not b or sure(a, c) >= sure(b, c)) else b
            if len(digits(best)) < max(len(digits(a)), len(digits(b))): best = max(a, b, key=lambda v: len(digits(v)))  # never lose a figure
            if digits(a) != digits(b) and digits(best) and not (sure(best, c) > 90 and best is a): best = [(*w[:5], min(w[5], 30), w[6]) if re.search(r"\d", w[0]) else w for w in best]  # readers disagree: show it as doubtful
            first[c] = best
    for col in cols.values():  # a few Latin scraps in a column of Hindi are misreadings
        said = [w[0] for c in col for w in first.get(c, []) if re.search(r"[^\W\d_]", w[0])]
        if len(said) > 3 and 0 < sum(map(roman, said)) < .3 * len(said):
            for c in col: first[c] = [(*w[:5], min(w[5], 33), w[6]) if roman(w[0]) and re.search("[\u0900-\u097f]", "".join(said)) else w for w in first.get(c, [])]
    return [w for v in first.values() for w in v]


def _listed(tabs, ws, tall):
    """Long lists of roll numbers prove themselves too: all have one length and most rise. A figure that breaks the pattern is marked, never changed"""
    groups = {}
    for i, w in enumerate(ws):
        if len(re.findall(r"\d", w[0])) < 4: continue
        x, y = w[1] + w[3] / 2, w[2] + w[4] / 2; groups.setdefault(next((c for t in tabs for c in t.cells if c and c[0] < x < c[2] and c[1] < y < c[3]), None), []).append((y, w[1], i))
    bad = set()
    for g in groups.values():
        g.sort(); lines = []
        for y, x, i in g:
            if lines and y - lines[-1][-1][2] < .6 * tall: lines[-1].append((x, i, y))
            else: lines.append([(x, i, y)])
        num = [(n, i) for l in lines for _, i, _ in sorted(l) for n in re.split(r"[^0-9]+", ws[i][0]) if n]
        if len(num) < 12: continue
        size = st.mode(len(n) for n, _ in num); good = [(int(n), i) for n, i in num if len(n) == size]
        if size < 4 or len(good) < .85 * len(num): continue
        bad |= {i for n, i in num if len(n) != size}
        if sum(b > a for (a, _), (b, _) in zip(good, good[1:])) > .85 * (len(good) - 1):  # a rising list
            best = []; back = [-1] * len(good); ends = []  # the longest rising run; whatever is not in it stands out
            for j, (n, _) in enumerate(good):
                q = bisect.bisect_left([good[e][0] for e in ends], n); back[j] = ends[q - 1] if q else -1; ends[q:q + 1] = [j]
            j = ends[-1]
            while j >= 0: best.append(j); j = back[j]
            bad |= {i for j, (_, i) in enumerate(good) if j not in set(best)}
    return [(*w[:5], min(w[5], 45), w[6]) if i in bad else w for i, w in enumerate(ws)]


def _counted(tabs, ws):
    """A column of serial numbers proves itself: 7, ?, 9 can only be 8"""
    for t in tabs:
        cols = {}
        for c in sorted(t.cells, key=lambda c: c[1]): cols.setdefault(round(c[0] / 6), []).append([w for w in ws if _in(w, c)])
        for col in cols.values():
            num = [int(m[1]) if len(v) == 1 and (m := re.fullmatch(r"\(?0?(\d{1,3})[.)]?", v[0][0])) else None for v in col]
            for i, v in enumerate(col):
                near = [(num[j], j - i) for j in (i - 2, i - 1, i + 1, i + 2) if 0 <= j < len(num) and num[j] is not None]; want = [n - d for n, d in near]
                if len(v) == 1 and len(want) > 2 and max(map(want.count, want)) > 2:
                    n = max(want, key=want.count); at = next(q for q, w in enumerate(ws) if w is v[0]); same = num[i] == n
                    if same or v[0][5] < 60 and len(v[0][0]) < 4: ws[at] = (v[0][0] if same else str(n), *v[0][1:5], 90, v[0][6])
                    else: ws[at] = (*v[0][:5], 30, v[0][6])  # its neighbours say otherwise: shown as doubtful
    return ws


def _in(w, c): return c[0] <= w[1] + w[3] / 2 <= c[2] and c[1] <= w[2] + w[4] / 2 <= c[3]


def _joined(boxes, gap):
    """Pieces of one picture that touch or nearly touch become one box"""
    out = []
    for b in boxes:
        near = [o for o in out if b[0] - gap < o[2] and o[0] - gap < b[2] and b[1] - gap < o[3] and o[1] - gap < b[3]]
        out = [o for o in out if o not in near]; q = near + [b]; q = (min(v[0] for v in q), min(v[1] for v in q), max(v[2] for v in q), max(v[3] for v in q)); out.append(q)
    return out if len(out) == len(boxes) else _joined(out, gap)


def _strike(left, ws, k):
    for w in ws: left[max(0, int((w[2] - 3) * k)):int((w[2] + w[4] + 3) * k), max(0, int((w[1] - 3) * k)):int((w[1] + w[3] + 3) * k)] = False


def _cells_of(t): return [(i, c, sum(t.widths[j:j + c[1]]) - 7.5) for i, r in enumerate(t.rows) for j, c in enumerate(r) if c and c[0]]


def _gutter(rows):
    """x of a narrow empty strip that many printed lines share: two columns of text"""
    spans = [sorted((w[1], w[1] + w[3]) for w in r) for r in rows if r]; good = {}
    if len(spans) < 10: return None
    lo, hi = min(s[0][0] for s in spans), max(s[-1][1] for s in spans)
    for x in np.arange(lo + .25 * (hi - lo), lo + .75 * (hi - lo), 2):
        two = cross = 0
        for s in spans:
            a = max((e for b, e in s if e <= x + 1), default=None); c = min((b for b, e in s if b >= x - 1), default=None)
            if any(b < x - 1 and e > x + 1 for b, e in s) or a is not None and c is not None and c - a < 7: cross += 1
            elif a is not None and c is not None and c - a < 60: two += 1
        if two >= 10 and two > 4 * cross: good.setdefault(two - 3 * cross, []).append(float(x))
    return st.median(good[max(good)]) if good else None


def _scrawl(ws, tall, tabs=()):
    """Lines that were read but make no sense: handwriting, smudged stamps. They stay as pictures"""
    rows = {}
    for w in ws:
        x, y = w[1] + w[3] / 2, w[2] + w[4] / 2; cell = next(((i, j) for i, t in enumerate(tabs) for j, c in enumerate(t.cells) if c and c[0] < x < c[2] and c[1] < y < c[3]), None)  # each cell is judged by itself
        if w[6][0] not in ("cell", "dash", "dots"): rows.setdefault((w[6], cell), []).append(w)
    for r in rows.values():
        n = sum(len(w[0]) for w in r); true = sum(len(w[0]) for w in r if w[5] > 85 or w[5] > 50 and len(w[0]) > 2 and _known(w[0]) or re.search(r"\d{2}", w[0]) and w[5] > 60) / n; sure = sum(w[5] * len(w[0]) for w in r) / n; high = st.median(w[4] for w in r)
        if n > 3 and (true < .3 and sure < 55 or high > 1.6 * tall and true < .5 and sure < 75): yield r


def read(image, k):
    """image: PIL picture at k pixels per point -> (blocks, words, confidence)"""
    shades = []; a = _clean(image, k, shades); text, bands, photos = _panels(a, k); ink = text < 150
    hs, vs = _lines(text, k); bits = {b: q for b, q in hs + vs}; hs, vs = [b for b, _ in hs], [b for b, _ in vs]
    frame = _frame(hs, vs, ink.shape, k); hs, vs = [b for b in hs if b not in frame], [b for b in vs if b not in frame]
    tabs = _tables(hs, vs, ink.shape, k)
    rowed = [b for b in bands if b[2] - b[0] > 60 * k and any(t.bbox[0] * k - 9 <= b[0] and b[2] <= t.bbox[2] * k + 9 and t.bbox[1] * k - 60 < b[1] < t.bbox[3] * k for t in tabs)]
    for x0, y0, x1, y1, _ in rowed: hs += [(x0, y0, x1 - x0, 1), (x0, y1 - 1, x1 - x0, 1)]  # a coloured row has edges too
    if rowed: tabs = _tables(hs, vs, ink.shape, k)
    for t in list(tabs):  # white letters on a black banner are artwork, not a table
        x0, y0, x1, y1 = (int(v * k) for v in t.bbox)
        if len(t.cells) < 9 and y1 - y0 > 40 * k and (a[y0:y1, x0:x1].max(2) < 110).mean() > .45: tabs.remove(t); photos.append((x0, y0, x1, y1)); bands = [b for b in bands if not (x0 - 9 < (b[0] + b[2]) / 2 < x1 + 9 and y0 - 9 < (b[1] + b[3]) / 2 < y1 + 9)]
    drawn = np.zeros(ink.shape, bool)
    intable = lambda b: any(t.bbox[0] * k < (b[0] + b[2]) / 2 < t.bbox[2] * k and t.bbox[1] * k < (b[1] + b[3]) / 2 < t.bbox[3] * k for t in tabs)
    loose = [b for b in bands if not intable(b) and b[3] - b[1] < 40 * k and b[2] - b[0] > .25 * ink.shape[1]]; bands = [b for b in bands if b not in loose]  # a banner with words becomes a shaded row
    photos += [b[:4] for b in bands if not intable(b) and (b[2] - b[0]) * (b[3] - b[1]) < .5 * ink.size]; bands = [b for b in bands if intable(b)]
    marks = [(x0 - 2 * k, y0 - 2 * k, x1 + 2 * k, y1 + 2 * k) for x0, y0, x1, y1 in photos if not any(o != (x0, y0, x1, y1) and o[0] <= x0 and o[1] <= y0 and o[2] >= x1 and o[3] >= y1 for o in photos)]
    for x0, y0, x1, y1 in marks: text[max(0, y0 := int(y0)):int(y1), max(0, int(x0)):int(x1)] = 255; ink = text < 150
    vs = [b for b in vs if b[3] > 60 * k or any(t.bbox[0] - 4 <= b[0] / k <= t.bbox[2] + 4 and t.bbox[1] - 4 <= b[1] / k <= t.bbox[3] + 4 for t in tabs)]  # shorter ones are letter stems
    for x, y, w, h in [q for b in hs + vs + frame for q in bits.get(b, [b])]: drawn[max(0, y - 2):y + h + 2, max(0, x - 2):x + w + 2] = True
    text[drawn] = 255; shots = [_photo(a, m, k) for m in marks]; marks = []
    for x, y, w, h in frame: shots.append(_photo(a, (x - 3 * k, y - 3 * k, x + w + 3 * k, y + h + 3 * k), k, drawn))  # a frame round the page, side by side
    tint = ink & ~drawn & ((hue := a.max(2).astype(int) - a.min(2)) > max(48, min(62, (np.median(hue[ink]) if ink.any() else 0) + 36)))
    if tint.any():  # a pen stroke is one piece, even where the ink looks black
        _, lab = cv2.connectedComponents((ink & ~drawn).astype(np.uint8)); size = np.bincount(lab.ravel()); part = np.bincount(lab.ravel(), tint.ravel()) / np.maximum(1, size); part[0] = 0; mixed = (q := part[1:][size[1:] > 30]).size and ((q > .1) & (q < .85)).mean() > .12  # a pen colours whole strokes; print that is part coloured everywhere is only the scanner
        tint = (part > (.85 if mixed else .3))[lab] & ~((part < .85)[lab] & (a.max(2) < 105) & (hue < 40))  # but black letters under a pen stroke stay letters
    for x0, y0, x1, y1, _ in bands + loose: tint[y0:y1, x0:x1] = False

    pen = np.zeros(ink.shape, bool)
    if 0 < tint.sum() < .4 * ink.sum():  # pen and stamp ink: coloured, unless it reads well as print
        only = np.where(_grow(tint, 3), text, 255).astype(np.uint8); blobs = [b for b in _comps(_grow(tint, 9 * k)) if b[4] and tint[b[1]:b[1] + b[3], b[0]:b[0] + b[2]].sum() > 3 * k * k]
        good = [w for w in ocr.words(only, k) if w[5] > 80 and len(w[0]) > 2] if blobs else []
        for x, y, w, h, _ in blobs:
            if sum(q[3] * q[4] for q in good if x / k <= q[1] + q[3] / 2 <= (x + w) / k and y / k <= q[2] + q[4] / 2 <= (y + h) / k) < .3 * max(1, w / k - 9) * max(1, h / k - 9):  # print fills its box with words; a stamp or signature does not
                marks.append((x + 4 * k, y + 4 * k, x + w - 4 * k, y + h - 4 * k)); z = text[y:y + h, x:x + w]; z[_grow(tint[y:y + h, x:x + w], 5)] = 255; pen[y:y + h, x:x + w] = tint[y:y + h, x:x + w]
    tint = pen  # the rest of the coloured ink is print
    leaders = _dots(text, k); ink &= text < 150 if leaders else True
    page, big, spots, dashes = _stack(tabs, text, k)
    with ThreadPoolExecutor(2) as pool:
        cut = spots[len(spots) // 2][0] - int(5 * k) if spots else 0; parts = [pool.submit(ocr.words, z, k, 6) for z in ((big[:cut], big[cut:]) if spots else ())]; hin = None if _dense(page, k) else pool.submit(ocr.words, page, k, 3, "hin"); ws = _page(page, k)
        cw = _cells(tabs, parts[0].result() + [(*w[:2], w[2] + cut / k, *w[3:6], ("low", *w[6])) for w in parts[1].result()], big, spots, k) + dashes if spots else []
    if not ws and not cw: return [], [], 0
    ws = ws + cw
    tall = st.median(w[4] for w in ws if len(w[0]) > 1 or len(ws) < 9) if any(len(w[0]) > 1 for w in ws) else 12
    ws = _sane(ws, tall)
    ws = [w for w in ws if w[6][0] not in ("cell", "dash")]; ws = (_second(ws, page, k, hin.result()) if hin else ws) + cw; left = ink & ~drawn & ~_grow(tint, 5)
    _strike(left, ws, k); lost = sum(n for *_, n in _comps(left) if n > 1.5 * k * k)
    if lost > (.04 if hin else .12) * ink.sum():  # the first look skipped some print: read just what is left
        more = _sane(ocr.words(np.where(_grow(left, 3), text, 255).astype(np.uint8), k, 11), tall, 60)
        if sum(bool(re.search("[\u0904-\u0939]", w[0])) for w in ws) > .8 * len(ws): more = [(*w[:5], min(w[5], 33), w[6]) if re.search("[A-Za-z]{2}", w[0]) and w[5] < 95 else w for w in more if not re.fullmatch(r"\W*[A-Za-z]{1,2}\W*", w[0])]  # a scrap, or a list number like २
        ws += [(*w[:6], ("more", *w[6])) for w in more]; _strike(left, more, k)
    def touched(w): box = slice(max(0, int(w[2] * k)), int((w[2] + w[4]) * k)), slice(max(0, int((w[1] - 8) * k)), int((w[1] + w[3] + 8) * k)); return pen[box].sum() > .1 * max(1, ink[box].sum())
    if pen.any(): ws = [(*w[:5], min(w[5], 45), w[6]) if re.search(r"\d", w[0]) and touched(w) else w for w in ws]  # a pen stroke over or beside a figure may have taken part of it
    for r in list(_scrawl(ws, tall, tabs)):
        ws = [w for w in ws if w not in r]
        for w in r: box = slice(max(0, int(w[2] * k)), int((w[2] + w[4]) * k)), slice(max(0, int(w[1] * k)), int((w[1] + w[3]) * k)); left[box] |= ink[box] & ~drawn[box]
    again = 0
    for x, y, w, h, n in sorted(_comps(_grow(left, 7 * k, 1.5 * k)), key=lambda c: -c[4]):  # a line of print nobody read is looked at by itself
        if again > 15 or w < 1.5 * tall * k or not .7 * tall * k < h < 2.4 * tall * k or left[y:y + h, x:x + w].sum() < .06 * w * h: continue
        again += 1; z = np.where(_grow(left[y:y + h, x:x + w], 3), text[y:y + h, x:x + w], 255).astype(np.uint8); m = int(12 * k); got = ocr.words(cv2.copyMakeBorder(z, m, m, m, m, cv2.BORDER_CONSTANT, value=255), k, 7)
        got = [(q[0], q[1] - 12 + x / k, q[2] - 12 + y / k, *q[3:6], ("again", again, *q[6])) for q in got if re.search(r"\w", q[0])]
        fine = _sane(got, tall); size = lambda v: sum(len(q[0]) for q in v)
        if got and np.mean([q[5] for q in got]) > 45 and size(fine) >= .8 * size(got): ws += fine; _strike(left, fine, k)
        elif left[y:y + h, x:x + w].sum() > 6 * tall * k * k: marks.append((x + 3 * k, y, x + w - 3 * k, y + h)); left[y:y + h, x:x + w] = False
    for x, y, w, h, _ in _comps(_grow(left, 7 * k)):  # what nobody could read: photos, emblems, black signatures
        if min(w, h) > 20 * k and left[y:y + h, x:x + w].sum() > 20 * k * k: marks.append((x + 3 * k, y + 3 * k, x + w - 3 * k, y + h - 3 * k))
    kept = np.zeros(ink.shape, bool); real = [w for w in ws if w[6][0] != "dots" and re.search("[A-Za-z\u0904-\u0939]", w[0])]; n = sum(len(w[0]) for w in real)
    for m in marks: kept[max(0, int(m[1])):int(m[3]), max(0, int(m[0])):int(m[2])] = True
    good = sum(len(w[0]) for w in real if w[5] > 80 or w[5] > 50 and _known(w[0])); gone = (left & ~kept).sum() / max(1, (ink & ~drawn).sum()); blurred = gone > .1 or n > 60 and good < .5 * n  # too much print neither read nor kept: better the page as it is
    art = [m for m in marks if min(m[2] - m[0], m[3] - m[1]) > 24 * k]; inside = lambda w, m: m[0] < (w[1] + w[3] / 2) * k < m[2] and m[1] < (w[2] + w[4] / 2) * k < m[3]
    for m in art:  # letters found inside an emblem or a signature belong to the picture
        got = [w for w in ws if inside(w, m)]; box = slice(max(0, int(m[1])), int(m[3])), slice(max(0, int(m[0])), int(m[2]))
        if got and sum(len(w[0]) for w in got) < 12 and max(w[5] * (len(w[0]) > 3) for w in got) < 85: ws = [w for w in ws if w not in got]; left[box] |= ink[box]
    if tabs: ws = _counted(tabs, ws); _strike(left, ws, k)
    starts = {}; tries = 0; old = sum(bool(re.search("[०-९]", w[0])) for w in ws) >= 3
    for w in ws: starts[w[6]] = min(starts.get(w[6], w), w, key=lambda v: v[1])
    for x, y, w, h, n in _comps(_grow(left, 4 * k)):  # a list number standing alone is easily overlooked
        x, y, w, h = x / k + 2, y / k + 2, w / k - 4, h / k - 4; mate = next((v for v in starts.values() if 2 < v[1] - x - w < 45 and v[2] - 3 < y + h / 2 < v[2] + v[4] + 3), None)
        if tries < 12 and mate and .4 * tall < h < 1.5 * tall and w < 3 * tall and n > 2 * k * k:
            tries += 1; z = text[max(0, int((y - 2) * k)):int((y + h + 2) * k), max(0, int((x - 2) * k)):int((x + w + 2) * k)]; v = ocr.words(cv2.copyMakeBorder(z, 40, 40, 40, 40, cv2.BORDER_CONSTANT, value=255), k, 7, "hin" if old else "eng"); t = "".join(u[0] for u in v)
            if re.fullmatch(r"\(?([0-9०-९]{1,3}|[a-z]|[ivx]{1,4})[.)]{1,2}", t) and v[0][5] > 30: ws.append((t, x, mate[2], w, mate[4], v[0][5], mate[6])); _strike(left, ws[-1:], k)
    for x, y, w, h, n in _comps(left):  # round dots before a line are list marks
        if 1.8 * k < w < 7 * k and .7 < w / h < 1.4 and n > .6 * w * h:
            mate = min((v for v in ws if 3 < v[1] - (x + w) / k < 32 and v[2] < (y + h / 2) / k < v[2] + v[4]), key=lambda v: v[1], default=None)
            if mate and not any(t.bbox[1] < mate[2] < t.bbox[3] for t in tabs) and not any(v is not mate and v[6] == mate[6] and v[1] < mate[1] for v in ws): ws.append(("•", x / k, mate[2], w / k, mate[4], 99, mate[6]))
    ws.sort(key=lambda w: (str(w[6]), w[1])) if any(w[0] == "•" for w in ws) else None
    own = _grow(left | tint, 4 * k) & ~drawn  # a cut-out shows everything in its place but the words and lines that are typed
    for w in ws: own[max(0, int((w[2] - 3) * k)):int((w[2] + w[4] + 3) * k), max(0, int((w[1] - 3) * k)):int((w[1] + w[3] + 3) * k)] = False
    for m in marks:  # an emblem or photo with no typed words in it is kept whole
        if not any(inside(w, m) for w in ws): own[max(0, int(m[1])):int(m[3]), max(0, int(m[0])):int(m[2])] = True
    own &= ~drawn; own |= _grow(tint, 3) & ~drawn; ws = _listed(tabs, _tidy(_rupee(ws, ink, k)), tall)
    if not ws: return [], [], 0
    marks = _joined(marks, 6 * k)
    art = sum((m[2] - m[0]) * (m[3] - m[1]) for m in marks + photos) / ink.size
    if art > .22 and len(ws) < 25 or art > .35 and (len(ws) < 40 or len(ws) < 60 and st.mean(w[5] for w in ws) < 88): return [_photo(np.asarray(image.convert("RGB")), (0, 0, ink.shape[1], ink.shape[0]), k, white=254)], ws, 99  # words on artwork that cannot be read well: show the page itself
    for x, y, w in leaders:
        mate = min((v for v in ws if v[0][0] != "." and v[2] + .5 * v[4] < y < v[2] + 1.25 * v[4]), key=lambda v: max(v[1] - x - w, x - v[1] - v[3]), default=None)
        top, h, line = (mate[2], mate[4], mate[6]) if mate else (y - tall, tall, ("dots", y)); ws.append(("." * max(5, int(w / 3.2)), x, top, w, h, 99, line))
    many = sum(bool(re.search("[\u0904-\u0939]", w[0])) for w in ws) > 8 * sum(bool(re.search("[A-Za-z]", w[0])) for w in ws)  # a Hindi page: weakly read Latin is most likely misread Hindi
    ws = [(*w[:5], min(w[5], 33), w[6]) if re.search("[A-Za-z]", w[0]) and w[5] < (75 if many else 50) and not re.search(r"http|www|@", w[0]) else w for w in ws]
    # words -> lines, with thickness for bold and drawn lines for underline
    thick = {}; noise = 0
    for w in ws:
        z = (255 - text[max(0, int(w[2] * k) - 2):int((w[2] + w[4]) * k) + 2, max(0, int(w[1] * k)):int((w[1] + w[3]) * k)]).astype(np.float32) / 255; line = sum(cv2.arcLength(c, True) for c in cv2.findContours((z > .4).astype(np.uint8), cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE)[0]) if z.size else 0
        thick[id(w)] = 2 * float(z.sum()) / line / w[4] ** .5 if line else 0  # ink over outline is the stroke width, finer than a pixel
    for kind in (True, False):  # figures and letters have different stroke widths, so each is judged against its own kind
        of = [w for w in ws if bool(re.search("[\u0900-\u097f]", w[0])) == kind and len(w[0]) > 1]; v = [thick[id(w)] for w in of]
        if len(v) > 30 and (near := [abs(thick[id(p)] - thick[id(q)]) for p, q in zip(of, of[1:]) if p[6] == q[6]]): noise = max(noise, st.median(near) / max(.01, st.median(v)))  # worn print: strokes differ from word to word
        lo, hi = np.percentile(v, (20, 80)) if v else (1, 1); mid = (lo * 1.08 if hi > 1.35 * lo and noise < .1 else st.median(v)) if len(v) > 5 else 0  # two clear groups: the thin one is the normal one
        for w in ws:
            if mid and bool(re.search("[\u0900-\u097f]", w[0])) == kind: thick[id(w)] /= mid
            elif len(v) <= 5 and bool(re.search("[\u0900-\u097f]", w[0])) == kind: thick[id(w)] = 1
    usual = 1 + 3 * max(0, noise - .07);
    rows = {}
    cells = [c for t in tabs for c in t.cells]
    for w in ws:  # a line of words is cut at the walls of table cells
        x, y = w[1] + w[3] / 2, w[2] + w[4] / 2; home = next((i for i, c in enumerate(cells) if c[0] <= x <= c[2] and c[1] <= y <= c[3]), -1); rows.setdefault((home, w[6]), []).append(w)
    level = lambda r: st.median(w[2] + w[4] / 2 for w in r); names = sorted(rows, key=lambda n: level(rows[n]))
    for n, q in enumerate(names):  # pieces of one printed line that were read apart
        for p in names[max(0, n - 6):n]:
            if p in rows and q in rows and p[0] == q[0] and abs(level(rows[p]) - level(rows[q])) < .3 * tall and all(u[1] + u[3] <= v[1] + 2 or v[1] + v[3] <= u[1] + 2 for u in rows[p] for v in rows[q]): rows[q] = rows.pop(p) + rows[q]
    fit = lambda r: max(6, min(40, (r[-1][1] + r[-1][3] - r[0][1]) / max(.5, _wide(" ".join(w[0] for w in r)))))
    wordwise = lambda r: st.median(q) if (q := [w[3] / max(.5, _wide(w[0])) for w in r if len(w[0]) > 2]) else 99  # letter size by the width of single words, whatever the gaps between them
    long = [fit(r) for r in rows.values() if len(r) > 4]; high = lambda w: w[4] * (1 if re.search("[\u0900-\u097f]", w[0]) else 1.3); usual_high = st.median(high(w) for w in ws)  # figures are shorter than Hindi letters of the same size
    body = max(6, min(30, round(2 * min(1.35 * usual_high, max(.95 * usual_high, st.median(long) if len(long) > 2 else 1.1 * usual_high))) / 2)); segs = []
    flat = [b for b in hs if not any(t.bbox[0] - 3 <= b[0] / k and (b[0] + b[2]) / k <= t.bbox[2] + 3 and t.bbox[1] - 3 <= b[1] / k <= t.bbox[3] + 3 for t in tabs)]
    H, W = ink.shape; lo, hi = min(w[1] for w in ws), edge([max(w[1] + w[3] for w in r) for (home, _), r in rows.items() if home < 0] or [max(w[1] + w[3] for w in r) for r in rows.values()])
    gut = _gutter([r for (home, _), r in rows.items() if home < 0])
    if gut:  # a dash or bullet of the right column caught by the last word of the left one
        for n, r in rows.items():
            for i, w in enumerate(r):
                if n[0] < 0 and w[1] < gut - 9 and gut < w[1] + w[3] < gut + min(25, .6 * w[3]): r[i] = (*w[:3], gut - 2 - w[1], *w[4:]); ws.append(r[i]); thick[id(r[i])] = thick[id(w)]; ws[:] = [v for v in ws if v is not w]
    main = [min(w[1] for w in r) for (home, _), r in rows.items() if home < 0 and sum(len(w[0]) for w in r) > 12]; side = np.percentile(main, 25) if len(main) > 3 else 0
    for key, r in list(rows.items()) if side else ():  # punch holes and specks beside the text
        if key[0] >= 0: continue
        for out in ([w for w in r if w[1] + w[3] < side - 6], [w for w in r if w[1] > hi + 6]):
            if out and sum(len(w[0]) for w in out) < 4 and all(w[5] < 60 or not re.search(r"\w", w[0]) for w in out): r[:] = [w for w in r if all(w is not o for o in out)]; ws[:] = [w for w in ws if all(w is not o for o in out)]
        if not r: del rows[key]
    inn = {}  # one type size per table, so cells look alike
    for (home, _), r in rows.items():
        if home >= 0: inn.setdefault(next(n for n, t in enumerate(tabs) if cells[home] in t.cells), []).extend(high(w) for w in r if len(w[0]) > 1 and re.search(r"\w", w[0]))
    for (home, _), r in rows.items():
        r.sort(key=lambda w: w[1]); h = st.median([w[4] for w in r if w[5] > 60 and len(w[0]) > 1] or [w[4] for w in r]); n = len(" ".join(w[0] for w in r)); size = max(6, round(2 * body * low / usual_high) / 2) if n > 5 and (low := st.median(high(w) for w in r)) < .74 * usual_high and fit(r) < .85 * body else body if h < 1.25 * tall else round(max(6, min(fit(r), 1.2 * wordwise(r), body * h / tall * 1.15))) if n > 5 else round(body * h / tall) if h > 1.6 * tall and min(w[5] for w in r) > 80 else body; size = min(size, body if h < 1.9 * tall else 99, max(6, round(2 * wordwise(r)) / 2) if wordwise(r) < .82 * body else 99) if home < 0 and (len(r) > 1 or n > 3) and max(len(w[0]) for w in r) < 9 and all(b[1] - a[1] - a[3] > 2 * body for a, b in zip(r, r[1:])) else size; y = st.median(w[2] + w[4] for w in r) - size * .2; parts = [[r[0]]]
        full = home < 0 and r[0][1] < lo + 6 * size and r[-1][1] + r[-1][3] > hi - 2 * size  # a justified line has wide gaps, but it is one line
        for p, w in zip(r, r[1:]): parts.append([w]) if gut and home < 0 and p[1] + p[3] <= gut + 1 and w[1] >= gut - 1 and w[1] - p[1] - p[3] > 6 or w[1] - p[1] - p[3] > (4 if full and sum(len(v[0]) for v in parts[-1]) > 5 else 2.2) * size else parts[-1].append(w)
        if home >= 0: v = inn[next(n for n, t in enumerate(tabs) if cells[home] in t.cells)]; size = min(body, max(6, round(2 * body * st.median(v) / usual_high) / 2)) if v else body; size = max(6, .75 * size, min(size, int(2 * (cells[home][2] - cells[home][0] - 9) / 1.06 / max(_wide(" ".join(w[0] for w in q)) for q in parts)) / 2)); size = max(4.5, min(size, int(2 * (cells[home][2] - cells[home][0] - 8.5) / 1.15 / max(_wide(w[0]) for w in r)) / 2))  # a cell's line must fit the cell
        if home < 0 and n > 5: size = max(6, min(size, max(body if h < 1.25 * tall else 6, int(2 * (hi + 4 - r[0][1]) / _wide(" ".join(w[0] for w in r)) / 1.03) / 2)))
        for q in parts:
            fat = st.median(thick[id(w)] for w in q) > 1.2 * usual; heavy = [thick[id(w)] > 1.22 * max(usual, st.median(thick[id(v)] for v in q) if len(q) < 4 else sorted(thick[id(v)] for v in q)[len(q) // 3]) and len(w[0]) > 1 for w in q]; spans = []
            line = [any(x / k < w[1] + w[3] / 2 < (x + l) / k and -2 < yy / k - y < .5 * size for x, yy, l, _ in flat) for w in q]; allund = sum(line) >= .5 * len(q)
            for n, w in enumerate(q):
                bold = fat or heavy[n] and (n and heavy[n - 1] or n + 1 < len(q) and heavy[n + 1])  # one thick word alone is noise
                box = slice(int(w[2] * k), int((w[2] + w[4]) * k)), slice(int(w[1] * k), int((w[1] + w[3]) * k)); tone = np.median(a[box][ink[box]], 0) if ink[box].any() else (0,) * 3
                spans.append(layout.Span(w[0] + (" " if n < len(q) - 1 else ""), size, bool(bold), underline=allund or line[n], color=_tone(tone) if np.ptp(tone) > 70 or min(tone) > 180 else None, hindi=bool(re.search("[\u0900-\u097f]", w[0])), unsure=w[5] < (60 if re.search(r"\d", w[0]) else 35)))
            segs.append(layout.Seg(q[0][1], q[-1][1] + q[-1][3], y, size, spans))
    segs.sort(key=lambda s: s.y); _serials(segs); rules = [(x / k, (x + w) / k, y / k) for x, y, w, _ in flat if w > .3 * W and not any(s.x0 < (x + w / 2) / k < s.x1 and -2 < y / k - s.y < .5 * s.size and w / k < 1.3 * (s.x1 - s.x0) for s in segs)]; out = []; free = segs
    for t in tabs:
        x0, y0, x1, y1 = t.bbox; inside = [s for s in free if x0 < (s.x0 + s.x1) / 2 < x1 and y0 < s.y - s.size * .3 < y1]
        tb = inside and scan_blocks._table(t, inside, [], [(dict(x0=b[0] / k, top=b[1] / k, x1=b[2] / k, bottom=b[3] / k), _tone(b[4])) for b in bands + shades])
        if tb: out.append(tb); free = [s for s in free if all(s is not q for q in inside)]
    for b in loose:
        x0, y0, x1, y1 = (v / k for v in b[:4]); inside = [s for s in free if x0 < (s.x0 + s.x1) / 2 < x1 and y0 < s.y - s.size * .3 < y1]
        if not inside: shots.append(_photo(a, b[:4], k)); continue
        out.append(layout.Table([[(scan_blocks.blocks(inside, [], (x0, y0, x1, y1), 1), 1, 1, _tone(b[4]))]], [x1 - x0], y0, y1, borders=False, x0=x0, heights=[y1 - y0])); free = [s for s in free if all(s is not q for q in inside)]
    H, W = ink.shape; edges = [0] + [v for t in sorted(out, key=lambda t: t.y) for v in (t.y, t.bottom)] + [H / k]
    if free:
        wide = [t for t in out if t.bottom - t.y > 30]; x0 = min([s.x0 for s in free] + [t.x0 for t in wide]); x1 = max([edge([s.x1 for s in free])] + [t.x0 + sum(t.widths) for t in wide])
        for p, q in zip([0] + edges[1:-1:2], edges[1::2]): out += scan_blocks.blocks([s for s in free if p <= s.y - s.size * .3 < q], [], (x0, p, x1, q), edges=(x0, x1))
    for p in [b for b in out if isinstance(b, layout.Para)]: p.fixed = True; p.pitch = max(p.pitch, 1.2 * p.lines[0].size)
    for t in [b for b in out if isinstance(b, layout.Table)]:
        fit = (H / k - 56 * min(1, H / k / 842) - .7 * len(t.rows) - max(14, t.y)) / (t.bottom - t.y)
        if fit < 1: t.tops = [sum(t.heights[:i]) for i in range(len(t.heights))]; t.heights = [v * fit for v in t.heights]  # a frame as tall as the paper must leave room for margins
        for i, row in enumerate(t.rows):
            of = lambda c: [v for p in c[0] if isinstance(p, layout.Para) for l in p.lines for g in l.segs for v in g.spans]
            for group, most in [([c], 1.7) for c in row if c and c[0]] + [([c for c in row if c and c[0]], 1.45)]:  # one letter size in a cell, and along a row unless they clearly differ
                sp = [v for c in group for v in of(c)]; sizes = sorted(v.size for v in sp for _ in v.text)
                if sizes and max(sizes) < most * min(sizes):
                    for v in sp: v.size = sizes[len(sizes) // 3]
            for c in [c for c in row if c and c[0]]:  # text must not make its row taller than it was
                room = sum(t.heights[i:i + c[2]]) / sum(len(p.lines) for p in c[0]) if t.heights else 999  # two columns of text have no fixed rows
                for p in c[0]: p.fixed = True; p.pitch = max(p.lines[0].size, min(p.pitch, room - .5))
    for p in [b for b in out if isinstance(b, layout.Para) and len(b.lines) == 1 and b.align == "left"]: p.right = -max(0, min(30, W / k - hi - 16))  # a short line may run into the margin rather than wrap
    ps = [b for b in out if isinstance(b, layout.Para)]
    for x0, x1, y in rules:  # long rules under a letterhead or over a footer
        up = [p for p in ps if -2 < y - (p.y + p.pitch * (len(p.lines) - 1)) < 22]; dn = [p for p in ps if 0 < p.y - y < 30]
        if up and not up[-1].rule: up[-1].rule = "bottom"
        elif dn and not dn[0].rule: dn[0].rule = "top"
    out.sort(key=lambda b: b.y)
    held = [_photo(a, m, k, own) for m in marks[:20]]
    for i, p in enumerate(held):  # a cell's shading would hide a picture that lies under it
        if p and (b := next((b for b in bands + shades if b[0] / k < p.x0 + p.w / 2 < b[2] / k and b[1] / k < p.y + p.h / 2 < b[3] / k), None)):
            c = np.array(Image.open(io.BytesIO(p.data)).convert("RGB")); g = c.min(2).astype(int); see = np.clip((min(b[4]) - 25 - g) * 3, 0, 255); f = io.BytesIO(); Image.fromarray(np.dstack([c, see]).astype(np.uint8), "RGBA").save(f, "PNG", optimize=True); p.data, p.front = f.getvalue(), True
    return [p for p in shots[:20] + held if p] + out, ws, 0 if blurred else st.mean(w[5] for w in ws)
