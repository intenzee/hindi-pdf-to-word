"""How good does the Word file look and read, 0-100? Run from any clone: it uses the `engine` in the current folder.
  python tools/score.py --set dev [--quick] [--type T] | --set old | FILE.pdf ... [--docx FILE.docx] [--json out.json] [--sheet out.png] [--keep DIR]
--set held is the final exam: totals only, no file names, no pictures. Never tune on it.
Reads both the original and the rendered Word file with Apple Vision, so both sides are judged by the same eye."""
import argparse, collections as C, csv, difflib, hashlib, io, json, multiprocessing as mp, os, pathlib, re, shutil, statistics as S, subprocess, sys, tempfile, time, unicodedata as ud, zipfile
import numpy as np, pypdfium2 as pdfium
from lxml import etree
from PIL import Image, ImageDraw, ImageFilter
T = pathlib.Path.home() / "Documents/hindi-pdf-test"; REF = T / "ref"; VPY = T / "tools/vision-venv/bin/python"
VIS = next((p for p in (pathlib.Path(__file__).with_name("vision_ref.py"), T / "tools/vision_ref.py") if p.exists()), None)
W_ = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"; DPI = 100
WEIGHT = dict(recall=18, precision=14, num_recall=9, num_precision=7, layout=22, picture=6, graphics=8, yellow=4, font=6, tables=6)
# How far one fault alone can pull the page down, and the level under which it starts to: a person does not average, the worst thing spoils the page.
SPOILS = dict(recall=(.25, .9), precision=(.4, .88), num_recall=(.6, .8), num_precision=(.75, .8), layout=(.5, .6), picture=(.4, .8), graphics=(.65, .8), yellow=(.7, .85), font=(.6, .75), tables=(.55, .7))
clip = lambda v, a=0., b=1.: max(a, min(b, v))

# ---------- words
def norm(t): return re.sub("[\u093c\u200c\u200d]", "", ud.normalize("NFD", t)).replace("\u0901", "\u0902").translate(str.maketrans("०१२३४५६७८९", "0123456789"))
def hindi(t): return C.Counter(w for w in re.findall("[\u0900-\u0963]+|[a-z]+", norm(t).lower()) if len(w) > 1)  # English words count too: junk from signatures is Latin
def numbers(t): return C.Counter(re.findall(r"\d+", re.sub(r"(?<=\d),(?=\d)", "", norm(t))))
def overlap(ref, got, weight=lambda w: 1, near=False):
    """(recall, precision); a word one letter off earns half, because the reader also slips."""
    hit = ref & got; n = sum(weight(w) * k for w, k in hit.items())
    if near:
        a, b = ref - hit, got - hit; pool = C.defaultdict(list)
        for w in b: pool[w[0]].append(w)
        for w, k in a.items():
            if len(w) < 4: continue
            m = next((v for v in pool[w[0]] if b[v] and abs(len(v) - len(w)) <= 1 and difflib.SequenceMatcher(None, v, w).ratio() >= .82), None)
            if m: q = min(k, b[m]); b[m] -= q; n += .5 * q
    A, B = (sum(weight(w) * k for w, k in c.items()) for c in (ref, got))
    return (n / A if A else None), (n / B if B else (0. if A else None))

# ---------- the Word file
def read_docx(data):
    """One dict per section: text, share of yellow, tables with borders, picture shapes."""
    z = zipfile.ZipFile(io.BytesIO(data)); body = etree.fromstring(z.read("word/document.xml")).find(W_ + "body"); out = [[]]
    for e in body:
        if e.tag == W_ + "sectPr": continue
        out[-1].append(e)
        if e.tag == W_ + "p" and e.find(f"{W_}pPr/{W_}sectPr") is not None: out.append([])
    secs = []
    for els in out:
        txt, yel, tot, pics, tb, runs = [], 0, 0, [], 0, []
        for top in els:
            for e in top.iter():
                if not isinstance(e.tag, str): continue
                g = e.tag.split("}")[1]
                if g == "p": txt.append("\n")
                elif g in ("tab", "br") and e.getparent().tag == W_ + "r": txt.append(" ")
                elif g == "t" and e.tag.startswith(W_):
                    txt.append(e.text or ""); k = len((e.text or "").replace(" ", "")); tot += k; pr = e.getparent().find(W_ + "rPr")
                    if pr is not None and pr.find(W_ + "highlight") is not None: yel += k
                    z_ = pr.find(W_ + "sz") if pr is not None else None; runs.append((e.text or "", float(z_.get(W_ + "val")) / 2 if z_ is not None else 11.))
                elif g == "extent": pics.append((int(e.get("cx")) / 12700, int(e.get("cy")) / 12700))
                elif g == "tbl": tb += "TableGrid" in str([s.get(W_ + "val") for s in e.findall(f"{W_}tblPr/{W_}tblStyle")]) or e.find(f".//{W_}tblBorders") is not None or e.find(f".//{W_}tcBorders") is not None
        secs.append(dict(text="".join(txt), yellow=yel / max(1, tot), pics=pics, tables=tb, runs=runs, mixed=mixed(els)))
    return secs
def mixed(els):
    """Share of Hindi words set in another size than the rest of their paragraph (looks like cut-out letters)."""
    odd = n = 0
    for top in els:
        for p in top.iter(W_ + "p"):
            zs = []
            for q in p.iter(W_ + "r"):
                z = q.find(f"{W_}rPr/{W_}sz"); k = len(re.findall("[\u0900-\u0963]{2,}", "".join(x.text or "" for x in q.iter(W_ + "t")))); zs += [float(z.get(W_ + "val"))] * k if z is not None else []
            if len(zs) > 4: m = S.median(zs); n += len(zs); odd += sum(abs(v / m - 1) > .13 for v in zs)
    return odd / max(1, n)
def to_pdf(docx, folder):
    f = folder / "out.docx"; f.write_bytes(docx)
    subprocess.run(["soffice", "--headless", f"-env:UserInstallation=file://{folder}/profile", "--convert-to", "pdf", "--outdir", str(folder), str(f)], capture_output=True, timeout=150)
    return folder / "out.pdf"
def vision(out, pairs):
    r = subprocess.run([str(VPY), str(VIS), str(out)] + [f"{f}={n}" for f, n in pairs], capture_output=True, text=True, timeout=600)
    if r.returncode: raise RuntimeError("vision: " + r.stderr[-300:])

# ---------- pictures of pages
def shot(page):
    return page.render(scale=DPI / 72).to_pil().convert("RGB")
def ink(im, by=55):
    """1 where there is print, whatever the paper colour."""
    im = im.convert("L"); a = np.asarray(im, np.float32); bg = np.asarray(im.resize((max(1, im.width // 8), max(1, im.height // 8))).filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.GaussianBlur(4)).resize(im.size), np.float32)
    return bg - a > by
def cloud(mask, size=(120, 160)):
    im = Image.fromarray((mask * 255).astype(np.uint8)).resize(size, Image.BOX); return np.asarray(im.filter(ImageFilter.GaussianBlur(2.8)), np.float32)
def drawn(im, page, cells=(42, 56)):
    """Parts of the page with something that is not text: signature, stamp, emblem, photo, coloured band."""
    m = ink(im); hsv = np.asarray(im.convert("HSV")); m = m | (hsv[..., 1] > 90) & (hsv[..., 2] > 40) & (np.asarray(im.convert("L")) < 190); H, W = m.shape; m = m.copy(); kx, ky = W / page["w"], H / page["h"]
    for l in page["lines"]:
        x0, y0, x1, y1 = l["box"]; h = (y1 - y0) * .25; big = (y1 - y0) > .06 * page["h"]
        if l["conf"] >= .3 and not big: m[max(0, int((y0 - h) * ky)):int((y1 + h) * ky), max(0, int((x0 - h) * kx)):int((x1 + h) * kx)] = 0
    e = int(.04 * W); m[:e] = m[-e:] = 0; m[:, :e] = m[:, -e:] = 0  # scanner edges
    for a in (m, m.T): a[(a.mean(1) > .25) & (np.roll(a, 4, 0).mean(1) < .1)] = 0  # ruled lines are the table's business
    return np.asarray(Image.fromarray((m * 255).astype(np.uint8)).resize(cells, Image.BOX), np.float32) / 255 > .07
def near(m):
    o = m.copy()
    for dy in (-2, -1, 0, 1, 2):
        for dx in (-2, -1, 0, 1, 2): o |= np.roll(np.roll(m, dy, 0), dx, 1)
    return o
def grid(im):
    """Ruled table: (rows, columns) seen as long straight lines that cross. A line is darker than the paper just beside it, on both sides."""
    a = np.asarray(im.convert("L"), np.int16)
    def lines(a, need):
        d = np.minimum(np.roll(a, 5, 0), np.roll(a, -5, 0)) - a > 22; d[:5] = d[-5:] = 0
        m = d | np.roll(d, 1, 0) | np.roll(d, -1, 0); out = []
        for y in np.flatnonzero(m.sum(1) >= need * .8):
            row = m[y].astype(np.int8); e = np.flatnonzero(np.diff(np.concatenate([[0], row, [0]]))); s0, s1 = list(e[::2]), list(e[1::2]); runs = []
            for p, q in zip(s0, s1):
                if runs and p - runs[-1][1] <= 3: runs[-1][1] = q
                else: runs.append([p, q])
            runs = [r for r in runs if r[1] - r[0] >= need]
            if runs: lo, hi = min(r[0] for r in runs), max(r[1] for r in runs)
            else: continue
            if out and y - out[-1][1] <= 3: g = out[-1]; g[1] = y; g[2] = min(g[2], lo); g[3] = max(g[3], hi)
            else: out.append([y, y, lo, hi])
        return [g for g in out if g[1] - g[0] <= 14]
    H, W = a.shape; hs, vs = lines(a, W * .1), lines(a.T, H * .022); T_ = 6
    meet = lambda h, v: h[2] - T_ <= v[1] and v[0] <= h[3] + T_ and v[2] - T_ <= h[1] and h[0] <= v[3] + T_
    for _ in range(2): hs = [h for h in hs if sum(meet(h, v) for v in vs) >= 2]; vs = [v for v in vs if sum(meet(h, v) for h in hs) >= 2]
    r, c = len(hs) - 1, len(vs) - 1
    return (r, c) if r >= 1 and c >= 1 and r * c >= 2 else (0, 0)

# ---------- one page
def page_score(ref, got, a, b, sec, pics):
    """ref/got: Vision pages; a/b: page pictures; sec: text of the Word page; pics: picture boxes on the rendered page (shares of the page)."""
    s, seen = {}, {}; rt = "\n".join(l["t"] for l in ref["lines"]); dt = sec["text"]
    s["recall"], s["precision"] = overlap(hindi(rt), hindi(dt), near=True)
    long = lambda w: min(len(w), 4) if len(w) > 1 else .3
    s["num_recall"], s["num_precision"] = overlap(numbers(rt), numbers(dt), long)
    ma, mb = ink(a), ink(b); ca, cb = cloud(ma), cloud(mb); inky = float(np.minimum(ca, cb).sum() / max(1., np.maximum(ca, cb).sum()))
    words = lambda p: [(norm(w[0]), (w[1] + w[3]) / 2 / p["w"], (w[2] + w[4]) / 2 / p["h"], (w[3] - w[1]) / p["w"], (w[4] - w[2]) / p["h"]) for l in p["lines"] for w in l["words"] if len(w[0]) > 1]
    A, B = words(ref), words(got); pool = C.defaultdict(list); place, size, wide = [], [], []
    for w in B: pool[w[0]].append(w)
    for w in A:
        if not pool[w[0]]: continue
        m = min(pool[w[0]], key=lambda v: abs(v[1] - w[1]) + abs(v[2] - w[2])); pool[w[0]].remove(m)
        place.append(clip(1 - (max(0, abs(m[2] - w[2]) - .012) / .08)) * .6 + clip(1 - max(0, abs(m[1] - w[1]) - .02) / .15) * .4); size.append(((m[3] / max(1e-4, w[3])) * (m[4] / max(1e-4, w[4]))) ** .5)
        if len(w[0]) > 3: wide.append(m[3] / max(1e-4, w[3]))
    pos = S.mean(place) if len(place) >= 5 else None; found = len(place) / max(1, len(A))
    s["layout"] = clip((inky - .12) / .5) if pos is None else .5 * clip((inky - .12) / .5) + .5 * pos * clip(.4 + found)
    seen.update(ink=round(inky, 2), place=pos and round(pos, 2))
    doc = hindi(dt) + numbers(dt); inside = [w[0] for w in B if any(x0 <= w[1] <= x1 and y0 <= w[2] <= y1 for x0, y0, x1, y1 in pics)]
    twice = sum(any(k in doc for k in hindi(w)) for w in inside) / max(8, len(A)); strips = sum((x1 - x0) > .3 and (x1 - x0) > 6 * (y1 - y0) * ref["h"] / ref["w"] for x0, y0, x1, y1 in pics)
    s["picture"] = clip(1 - 4 * max(0, twice - .02)) * (1 if strips < 3 else clip(1 - strips / 6)); seen.update(twice=round(twice, 2), strips=strips)
    s["yellow"] = clip(1 - max(0, sec["yellow"] - .02) / .3); seen["yellow_share"] = round(sec["yellow"], 2)
    q = S.median(size) if len(size) >= 5 else None; seen["size_ratio"] = q and round(q, 2)
    tall = lambda y: max([w[4] for w in A if abs(w[2] - y) < .05] + [S.median(w[4] for w in A) if A else .02])
    sizes = sorted(z for q, z in sec.get("runs", []) for _ in q.split()); usual = sizes[len(sizes) // 2] if sizes else 0; known = hindi(rt)
    giant = sum(z >= 1.6 * usual and any(k not in known for k in hindi(q)) for q, z in sec.get("runs", [])) or sum(w[4] > 1.7 * tall(w[2]) and not any(x0 <= w[1] <= x1 and y0 <= w[2] <= y1 for x0, y0, x1, y1 in pics) for w in B); seen["giant"] = giant
    s["font"] = None if q is None and not giant else clip(1 - max(0, abs(np.log(q or 1)) - .12) / .45) * clip(1 - .25 * giant)
    jump = float(np.percentile(wide, 85) / max(.01, np.percentile(wide, 15))) if len(wide) >= 20 else 1.; seen["uneven"] = [round(jump, 2), round(sec.get("mixed", 0), 2)]
    if s["font"] is not None: s["font"] *= clip(1 - max(0, sec.get("mixed", 0) - .05) / .35)
    da, db = drawn(a, ref), drawn(b, got); gone = int((da & ~near(db | (np.asarray(Image.fromarray((mb * 255).astype(np.uint8)).resize((42, 56), Image.BOX)) > 60))).sum()); seen["drawn"] = [int(da.sum()), gone]
    s["graphics"] = clip(1 - max(0, gone - 3) / 30) if da.sum() > 3 else None
    g, h = grid(a), grid(b); seen["grid"] = [g, h, sec["tables"]]
    if g[0]: n, m = sum(g), sum(h); s["tables"] = (.4 + .6 * min(n, m) / max(n, m)) if sec["tables"] else 0.
    elif sec["tables"]: s["tables"] = .5
    else: s["tables"] = None
    return {k: v if v is None else float(v) for k, v in s.items()}, seen
def total(s, same_pages):
    """Weighted mean, then pulled down by the worst thing a person would notice first."""
    on = {k: w for k, w in WEIGHT.items() if s.get(k) is not None}; mean = sum(s[k] * w for k, w in on.items()) / max(1, sum(on.values()))
    for k, (floor, ok) in SPOILS.items():
        if s.get(k) is not None: mean *= floor + (1 - floor) * min(1, s[k] / ok)
    return 100 * mean * (1 if same_pages else .75)

# ---------- one file
def score_file(job):
    path, docx, keep = job; path = pathlib.Path(path); t0 = time.time(); tmp = pathlib.Path(tempfile.mkdtemp(prefix="score")); r = dict(id=path.stem, file=str(path), score=0., pages=[])
    try:
        data = path.read_bytes(); key = hashlib.sha1(data).hexdigest()[:16]
        if docx: out = pathlib.Path(docx).read_bytes()
        else:
            sys.path.insert(0, os.getcwd()); from engine.convert import convert, CannotConvert
            try: x = convert(data)
            except CannotConvert as e: r["refused"] = e.code; return r
            out = x.docx; r["warnings"] = [w["code"] if isinstance(w, dict) else str(w) for w in getattr(x, "warnings", [])]
        r["convert_s"] = round(time.time() - t0, 1); pdf = to_pdf(out, tmp)
        if keep: pathlib.Path(keep).mkdir(parents=True, exist_ok=True); shutil.copy(tmp / "out.docx", f"{keep}/{path.stem}.docx"); shutil.copy(pdf, f"{keep}/{path.stem}.pdf")
        vision(tmp, [(pdf, "render")])
        if not (REF / f"{key}.json").exists(): vision(tmp, [(path, key)]); REF.mkdir(exist_ok=True); shutil.move(tmp / f"{key}.json", REF / f"{key}.json")
        ref = json.loads((REF / f"{key}.json").read_text())["pages"]; got = json.loads((tmp / "render.json").read_text())["pages"]
        a, b, secs = pdfium.PdfDocument(path), pdfium.PdfDocument(pdf), read_docx(out); n, m = len(ref), len(got); r["page_count"] = [n, m]
        bag = [hindi("\n".join(l["t"] for l in p["lines"])) for p in ref]; bagb = [hindi("\n".join(l["t"] for l in p["lines"])) for p in got]; home, at = [], 0
        for j in range(m):  # which original page does each rendered page belong to?
            if n == m: home.append(j); continue
            near = {i: sum((bag[i] & bagb[j]).values()) for i in range(at, min(n, at + 3))}; best = max(near, key=near.get); at = best if near[best] else at; home.append(at)
        for i in range(n):
            js = [j for j, h in enumerate(home) if h == i]
            if not js: r["pages"].append(dict(page=i + 1, score=0., missing=True)); continue
            j = js[0]; whole = len(secs) == n
            sec = secs[i] if whole else dict(text="\n".join(l["t"] for k in js for l in got[k]["lines"]), yellow=S.mean(q["yellow"] for q in secs), tables=sum(q["tables"] for q in secs), pics=[])
            pg = b[j]; PW, PH = pg.get_size(); pics = []
            for o in pg.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE], max_depth=4): x0, y0, x1, y1 = o.get_bounds() if hasattr(o, "get_bounds") else o.get_pos(); pics.append((x0 / PW, 1 - y1 / PH, x1 / PW, 1 - y0 / PH))
            s, seen = page_score(ref[i], got[j], shot(a[i]), shot(pg), sec, pics); r["pages"].append(dict(page=i + 1, score=round(total(s, len(js) == 1), 1), extra_pages=len(js) - 1, **{k: v if v is None else round(v, 2) for k, v in s.items()}, seen=seen))
        r["score"] = round(S.mean(p["score"] for p in r["pages"]) * (1 if n == m else .9), 1)
        for k in WEIGHT: v = [p[k] for p in r["pages"] if p.get(k) is not None]; r[k] = round(S.mean(v), 2) if v else None
        ims = []
        for d, q in ((a, 0), (b, 0)) + (((b, 1),) if m > n else ()):
            im = d[q].render(scale=1).to_pil().convert("RGB"); im.thumbnail((620, 800)); ims.append(im)
        sheet = Image.new("RGB", (sum(i.width + 8 for i in ims), max(i.height for i in ims) + 16), "#888"); x = 0
        for im in ims: sheet.paste(im, (x, 16)); x += im.width + 8
        ImageDraw.Draw(sheet).text((3, 2), f"{path.stem}  {r['score']}  " + " ".join(f"{k}={r[k]}" for k in WEIGHT), fill="white"); r["_sheet"] = sheet
    except Exception as e: r["error"] = f"{type(e).__name__}: {e}"[:300]
    finally: shutil.rmtree(tmp, ignore_errors=True); r["seconds"] = round(time.time() - t0, 1)
    return r

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("files", nargs="*"); ap.add_argument("--set", choices=["dev", "held", "old"], help="dev, held (final check only), old (the 44 pages used before)"); ap.add_argument("--quick", action="store_true", help="a fixed varied sample of dev, up to 4 files of each type"); ap.add_argument("--docx", help="score this Word file instead of running the engine (one PDF)")
    ap.add_argument("--json"); ap.add_argument("--sheet"); ap.add_argument("--keep", help="folder for the docx and rendered pdf"); ap.add_argument("--workers", type=int, default=1, help="1 or 2"); ap.add_argument("--type", help="one type or tag of corpus/index.csv, e.g. krutidev, table, marathi"); o = ap.parse_args(); kind = {}
    files = [str(pathlib.Path(f).expanduser().resolve()) for f in o.files]
    held = o.set == "held"
    if o.set == "old": files += sorted(map(str, (T / "pages").glob("*.pdf")))
    elif o.set:
        if held and (o.sheet or o.keep or o.type): sys.exit("held files are not to be looked at: --sheet, --keep and --type are off for them")
        rows = [r for r in csv.DictReader(open(T / "corpus/index.csv")) if r["split"] == o.set and (not o.type or o.type in [r["type"], *r["tags"].split()])]
        if o.quick:
            n = C.Counter(); some = []
            for r in sorted(rows, key=lambda r: hashlib.sha1(r["id"].encode()).hexdigest()):
                if n[r["type"]] < (2 if r["type"] == "newspaper" else 4): n[r["type"]] += 1; some.append(r)
            rows = some
        files += [str(T / f"corpus/{o.set}/{r['id']}.pdf") for r in rows]; kind = {r["id"]: r["type"] for r in rows}
    if o.docx and len(files) != 1: sys.exit("--docx needs exactly one PDF")
    res, sheets = [], []
    with mp.get_context("spawn").Pool(min(2, max(1, o.workers)), maxtasksperchild=8) as pool:
        for r in pool.imap_unordered(score_file, [(f, o.docx, o.keep) for f in files]):
            im = r.pop("_sheet", None); r["type"] = kind.get(r["id"], ""); res.append(r)
            if im and o.sheet: im.thumbnail((900, 560)); sheets.append((r["score"], im))
            if held: print(".", end="", flush=True)
            else: print(f"{r['id'][:28]:28} {r['score']:5.1f} ", "refused: " + r["refused"] if r.get("refused") else r.get("error") or " ".join(f"{k[:3] if k[:3] != 'num' else 'n' + k[4:7]}={r.get(k)}" for k in WEIGHT) + f" pages={r['page_count']} {r['seconds']}s", flush=True)
            if o.json: pathlib.Path(o.json).write_text(json.dumps(sorted(res, key=lambda r: r["score"]), ensure_ascii=False, indent=1))
    v = [r["score"] for r in res]; print(f"\nfiles {len(v)}  mean {S.mean(v):.1f}  median {S.median(v):.1f}  under 40: {sum(x < 40 for x in v)}  refused {sum('refused' in r for r in res)}  errors {sum('error' in r for r in res)}" if v else "nothing to score")
    for k in sorted(set(kind.values())): q = [r["score"] for r in res if r["type"] == k]; q and print(f"  {k:22} n={len(q):3} mean {S.mean(q):5.1f} median {S.median(q):5.1f}")
    if sheets:
        sheets.sort(key=lambda s: s[0]); cols = 2; rows = [sheets[i:i + cols] for i in range(0, len(sheets), cols)]; big = Image.new("RGB", (900 * cols, sum(max(i.height for _, i in r) + 6 for r in rows)), "white"); y = 0
        for r in rows:
            for c, (_, im) in enumerate(r): big.paste(im, (900 * c, y))
            y += max(i.height for _, i in r) + 6
        big.save(o.sheet)
if __name__ == "__main__": main()
