"""Read a page as a picture, for scans and for PDFs whose hidden text is wrong.
Returns words shaped like PDF letters, so the normal layout code handles them."""
import csv, io, os, pathlib, re, shutil, statistics as st, subprocess

MODELS = os.getenv("TESSDATA", str(pathlib.Path(__file__).parents[1] / "models"))

LIMIT = float(os.getenv("OCR_SECONDS", "55"))  # for one run of the reader


class TooSlow(Exception): pass


def ready(): return bool(shutil.which("tesseract")) and (pathlib.Path(MODELS) / "hin.traineddata").exists()


def _run(*a, **k):
    try: return subprocess.run(*a, **k)
    except subprocess.TimeoutExpired as e: raise TooSlow from e


def read(image, scale):
    """image: PIL picture of the page at `scale` pixels per point -> (letters, confidence 0-100)"""
    b = io.BytesIO(); image.convert("L").save(b, "PNG", compress_level=1)
    p = _run(["tesseract", "-", "-", "--tessdata-dir", MODELS, "-l", "eng+hin", "--psm", "3", "--dpi", str(int(72 * scale)), "-c", "tessedit_create_tsv=1"], input=b.getvalue(), capture_output=True, timeout=LIMIT, env={**os.environ, "OMP_THREAD_LIMIT": "1"})
    if p.returncode: return [], 0
    # English first: with Hindi first, Tesseract loses the digit 1 (1974 became 974)
    lines = {}
    for r in csv.DictReader(io.StringIO(p.stdout.decode("utf8", "ignore")), delimiter="\t", quoting=csv.QUOTE_NONE):
        t = (r.get("text") or "").strip()
        if r.get("level") != "5" or not t: continue
        if not re.search(r"\w|[\u0900-\u097f]", t) and float(r["conf"]) < 60 or len(t) == 1 and float(r["conf"]) < 30: continue  # specks and stamps
        x, y, w, h = (int(r[k]) / scale for k in ("left", "top", "width", "height"))
        lines.setdefault((r["block_num"], r["par_num"], r["line_num"]), []).append((t, x, y, w, h, float(r["conf"])))
    if not lines: return [], 0
    height = lambda ws: st.median(w[4] for w in ws if len(w[0]) > 1) if any(len(w[0]) > 1 for w in ws) else st.median(w[4] for w in ws)
    sizes = {k: height(ws) * .82 for k, ws in lines.items()}
    body = st.median(s for k, s in sizes.items() for _ in lines[k]); out = []
    for k, ws in lines.items():
        s = body if abs(sizes[k] - body) < body * .22 else sizes[k]; s = min(60, max(6, round(s * 2) / 2))
        y = st.median(w[2] + w[4] for w in ws) - s * .2; prev = None
        for t, x, top, w, h, sure in ws:
            if prev and x - prev < s * 1.4: out.append(_c(" ", prev, x, y, s))
            out.append(_c(t, x, x + w, y, s)); prev = x + w
            out[-1]["_unsure"] = sure < (75 if any(c.isdigit() for c in t) else 50)
    conf = [w[5] for ws in lines.values() for w in ws]
    return out, st.mean(conf)


def _c(t, x0, x1, y, s): return dict(text=t, x0=x0, x1=max(x0, x1), top=y - s * .9, bottom=y + s * .2, size=s, fontname="ocr", _y=y, upright=True)


def words(gray, scale, mode=3, langs="eng+hin"):
    """Plain word boxes for engine/scan.py: (text, x, y, w, h, confidence, line)"""
    from PIL import Image
    b = io.BytesIO(); Image.fromarray(gray).save(b, "PNG", compress_level=1)
    p = _run(["tesseract", "-", "-", "--tessdata-dir", MODELS, "-l", langs, "--psm", str(mode), "--dpi", str(int(72 * scale)), "-c", "tessedit_create_tsv=1"], input=b.getvalue(), capture_output=True, timeout=LIMIT, env={**os.environ, "OMP_THREAD_LIMIT": "1"})
    rows = csv.DictReader(io.StringIO(p.stdout.decode("utf8", "ignore")), delimiter="\t", quoting=csv.QUOTE_NONE) if not p.returncode else ()
    return [(r["text"].strip(), *(int(r[k]) / scale for k in ("left", "top", "width", "height")), float(r["conf"]), (r["block_num"], r["par_num"], r["line_num"])) for r in rows if r.get("level") == "5" and (r.get("text") or "").strip()]


def borrow_style(words, chars):
    """The hidden text may be wrong, but its size and boldness are right: copy them across."""
    real = [c for c in chars if c["text"].strip()]
    for w in words:
        if w["text"] == " ": continue
        on = [c for c in real if w["x0"] - 1 <= (c["x0"] + c["x1"]) / 2 <= w["x1"] + 1 and abs(c["_y"] - w["_y"]) < w["size"] * .5]
        if on:
            w["size"] = st.median(c["size"] for c in on)
            if sum(c.get("render_mode") == 2 or "bold" in c["fontname"].lower() for c in on) > len(on) / 2: w["_bold"] = True
            w["_y"] = st.median(c["_y"] for c in on)
    prev = None
    for w in words:
        if w["text"] == " " and prev: w["size"], w["_y"] = prev["size"], prev["_y"]
        prev = w
    return words
