"""Look at every downloaded PDF and describe each candidate page: python -I tools/corpus_scan.py RAWDIR OUT.json  (safe to repeat)"""
import collections as C, json, pathlib, re, sys
import numpy as np, pypdfium2 as pdfium, pypdfium2.raw as raw, ctypes
from PIL import Image, ImageFilter
OLD = {"krutidev": r"kruti|devlys|dev ?lys|kundli", "chanakya": r"chanak|walkman|wkchan", "shusha": r"shusha", "dvtt": r"dv-?tt|dvb|dv_|yogesh|dvbw|surekh", "shree": r"shree|shrdv|shr-?d", "gandhi4c": r"4c ?gandhi|gandhi", "otherold": r"aps-?|agra|bhaskar|richa|naidunia|jagran|amar ?ujala|marathi-|kiran|akruti|akshar|susha|hemant|himalaya|webdunia|hindi ?saral|ankit|aman|maya|arjun|narad"}
def fonts(tp):
    n = tp.count_chars(); c = C.Counter()
    for i in range(0, n, max(1, n // 250)):
        b = ctypes.create_string_buffer(200); f = ctypes.c_int(); k = raw.FPDFText_GetFontInfo(tp, i, b, 200, f); c[b.value.decode("utf8", "replace").split("+")[-1] if k else "?"] += 1
    return c
def look(im):
    """skew in degrees, paper unevenness, colour share, ruled lines"""
    g = im.convert("L"); a = np.asarray(g, np.float32); small = g.resize((g.width // 2, g.height // 2)); best = (0, -1.)
    b = 255 - np.asarray(small, np.float32); b[b < 90] = 0; base = Image.fromarray(b.astype(np.uint8))
    for t in np.arange(-5, 5.1, .5):
        v = float(np.var(np.asarray(base.rotate(t, resample=Image.BILINEAR), np.float32).sum(1)))
        if v > best[1]: best = (float(t), v)
    paper = np.asarray(small.filter(ImageFilter.MaxFilter(9)).resize((24, 32), Image.BOX), np.float32); hsv = np.asarray(im.convert("HSV").resize((im.width // 3, im.height // 3)))
    return best[0], float(np.percentile(paper, 95) - np.percentile(paper, 8)), float((hsv[..., 1] > 90).mean()), float((a < 128).mean())
def scan(f):
    d = pdfium.PdfDocument(f); N = len(d); want = sorted({0, 1, 2, N // 3, N // 2, 2 * N // 3, N - 1} & set(range(N))); out = []
    for i in want:
        p = d[i]; W, H = p.get_size(); tp = p.get_textpage(); t = tp.get_text_range(); fs = fonts(tp) if tp.count_chars() else C.Counter(); names = " ".join(fs).lower(); area = 0; n_im = 0
        for o in p.get_objects(filter=[raw.FPDF_PAGEOBJ_IMAGE], max_depth=3):
            try: x0, y0, x1, y1 = o.get_bounds() if hasattr(o, "get_bounds") else o.get_pos()
            except Exception: continue
            n_im += 1; area += max(0, min(W, x1) - max(0, x0)) * max(0, min(H, y1) - max(0, y0))
        im = p.render(scale=min(100 / 72, 1400 / max(W, H))).to_pil().convert("RGB"); sk, uneven, colour, dark = look(im)
        dev = len(re.findall("[\u0900-\u097f]", t)); lat = len(re.findall("[A-Za-z]", t)); tot = sum(fs.values()) or 1
        old = {k: sum(v for n, v in fs.items() if re.search(r, n.lower())) / tot for k, r in OLD.items()}
        out.append(dict(page=i + 1, w=round(W), h=round(H), chars=len(t.strip()), dev=dev, lat=lat, old=max(old, key=old.get) if max(old.values()) > .15 else "", imgs=n_im, img_area=round(min(1, area / (W * H)), 2), skew=sk, uneven=round(uneven), colour=round(colour, 2), dark=round(dark, 3), fonts=[n for n, _ in fs.most_common(4)], sample=t.strip()[:160]))
    return dict(pages=N, looked=out)
if __name__ == "__main__":
    o = pathlib.Path(sys.argv[2]); res = json.loads(o.read_text()) if o.exists() else {}
    for f in sorted(pathlib.Path(sys.argv[1]).glob("*.pdf")):
        if f.stem in res: continue
        try: res[f.stem] = scan(f)
        except Exception as e: res[f.stem] = dict(error=repr(e)[:120])
        o.write_text(json.dumps(res, ensure_ascii=False))
    print(len(res), "files", sum("error" in v for v in res.values()), "unreadable")
