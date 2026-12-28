"""One call: PDF bytes in, Word bytes and a plain report out."""
import io, os, re, statistics as st
from dataclasses import dataclass, field
import numpy as np, pdfplumber, pypdfium2 as pdfium
from pdfminer.pdfdocument import PDFPasswordIncorrect
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from . import glyphs, layout, legacy, ocr, scan, word

OCR_PAGES = int(os.getenv("OCR_PAGES", "10"))  # reading a picture takes seconds, so cap it per file


class CannotConvert(Exception):
    def __init__(self, code, **info): super().__init__(code); self.code, self.info = code, info


@dataclass
class Result:
    docx: bytes; pages: int; fixed_pages: int; read_pages: list = field(default_factory=list); warnings: list = field(default_factory=list); mended: list = field(default_factory=list)  # mended: typed pages whose hidden letters were wrong


def convert(data: bytes, max_pages: int = 50) -> Result:
    if b"%PDF" not in data[:1024]: raise CannotConvert("not_pdf")
    try: pdf = pdfplumber.open(io.BytesIO(data))
    except Exception as e:
        raise CannotConvert("password" if isinstance(e, PDFPasswordIncorrect) or "assword" in repr(e) else "broken") from e
    with pdf:
        n = len(pdf.pages)
        if n == 0: raise CannotConvert("broken")
        if n > max_pages: raise CannotConvert("too_long", pages=n, limit=max_pages)
        try: kinds = layout.fonts_of(pdf.pages)
        except Exception as e: raise CannotConvert("broken") from e
        img = pdfium.PdfDocument(data); out, warn, fixed, scans, old, hurt, odd, half, short = [], [], 0, [], [], [], [], [], []
        for i, page in enumerate(pdf.pages):
            used = [c for c in page.chars if c["text"].strip()]
            text = "".join(c["text"] for c in page.chars)
            big = scan.covered(page) > .6
            if len(used) < 15 and page.images or big and len(used) < 40: scans.append(i + 1)
            elif big and scan.hidden_text(data, i): scans.append(i + 1)
            elif sum(kinds[c["fontname"]] == "old_other" for c in used) > .2 * max(1, len(used)): old.append(i + 1)
            elif legacy.looks_damaged(text, 40 if any(kinds[c["fontname"]] == "legacy" for c in used) else 12): hurt.append(i + 1)
            elif big and not any(kinds[c["fontname"]] == "legacy" for c in used) and not legacy.reads_well(text): scans.append(i + 1)  # a scan with junk text hidden behind it
            elif legacy.strange(text) and not any(kinds[c["fontname"]] == "legacy" for c in used): short.append((i + 1, text))
            elif legacy.doubtful(text) and not any(kinds[c["fontname"]] == "legacy" for c in used): odd.append((i + 1, text))
            if i + 1 not in scans and len(used) < 200 and scan.covered(page) > .3: half.append(i + 1)  # a typed heading over a pasted scan?
            fixed += any(kinds[c["fontname"]] == "legacy" for c in used)
        for p, text in short[:3] if ocr.ready() else ():  # a few words, most of them unknown: compare with the page itself
            try: words = ocr.words(np.asarray(img[p - 1].render(scale=3).to_pil().convert("L")), 3)
            except ocr.TooSlow: break
            a, b = (set(re.findall("[\u0900-\u0963]{2,}", t)) for t in (" ".join(w[0] for w in words if w[5] > 60), text))
            if len(a) >= 4 and len(a & b) / len(a) < .6: hurt.append(p)
        if odd and ocr.ready():  # read one doubtful page as a picture and see whether its hidden text agrees
            p, text = odd[0]
            try: words = ocr.words(np.asarray(img[p - 1].render(scale=3).to_pil().convert("L")), 3)
            except ocr.TooSlow: words = []
            sure = st.mean(w[5] for w in words) if words else 0
            a, b = (set(re.findall("[\u0900-\u0963]{2,}", t)) for t in (" ".join(w[0] for w in words), text))
            if sure > 70 and len(a) > 30 and len(a & b) / len(a) < .7: hurt += [p for p, _ in odd]
        picture = set(scans); shrink = lambda p: max(img[p - 1].get_size()) / 842 if p in picture and max(img[p - 1].get_size()) > 1200 else 1
        bad = sorted(scans + old + hurt); seen, made, turns, slow, whole, mended = {}, {}, {}, [], [], ()  # whole: artwork shown as it is, its words not typed
        half = [p for p in half if p not in bad][:max(0, OCR_PAGES - len(bad))]
        if (bad or half) and ocr.ready():
            ocr.start(); first = bad[:OCR_PAGES]; drawn = [p for p in first if p in picture or scan.covered(pdf.pages[p - 1]) > .6] + half; typed = [p for p in first if p not in drawn]; lock = Lock()
            def shoot(p):  # 300 dots an inch; phone apps save pages metres wide, which are read as A4
                big = max(img[p - 1].get_size()); k = 3508 / big if p in picture and big > 1200 else min(300 / 72, 4400 / big); pic = img[p - 1].render(scale=k).to_pil(); turns[p] = scan.turned(pic) if p in picture else 0; return pic.rotate(turns[p], expand=True) if turns[p] else pic, k * shrink(p)
            def look(p):
                try:  # finding out which way up a page is takes the reader too, so it can also run out of time
                    with lock: pic, k = shoot(p)  # pdfium does one thing at a time, and only pages being read are held in memory
                    return (p, *scan.read(pic, k))
                except ocr.TooSlow: slow.append(p); return p, None, [], 0
            def letters(p):
                with lock: k = 300 / 72 if max(img[p - 1].get_size()) < 1100 else 2; pic = shots[p] = (img[p - 1].render(scale=k).to_pil(), k)
                try: return (p, *ocr.read(*pic))
                except ocr.TooSlow: slow.append(p); return p, [], 0
            shots = {}
            with ThreadPoolExecutor(int(os.getenv("OCR_THREADS", "2"))) as pool: pages, got = list(pool.map(look, drawn)), list(pool.map(letters, typed))
            for p, blocks, words, sure in pages:
                if p in half and (sure < 70 or sum(len(w[0]) for w in words) < 3 * sum(bool(c["text"].strip()) for c in pdf.pages[p - 1].chars) + 100): continue  # just a photo or a drawing
                if blocks and len(words) >= 8 and sure >= 45: made[p] = blocks; whole += [p] * (len(blocks) == 1 and isinstance(blocks[0], layout.Picture))
            def again(*a):
                try: return ocr.read(*a)
                except ocr.TooSlow: return [], 0
            try: mended = glyphs.mend({p: pdf.pages[p - 1] for p in typed if p in hurt}, {p: words for p, words, sure in got if sure >= 55}, lambda places: glyphs.second_look(places, shots.get, again)) if typed else ()  # typed pages: only the letters are wrong
            except (ValueError, KeyError, IndexError, TypeError, ZeroDivisionError): mended = ()  # then those pages are read as pictures
            if mended: hurt = [p for p in hurt if p not in mended]; got = [g for g in got if g[0] not in mended]; kinds = layout.fonts_of(pdf.pages)
            on = lambda p: [c for c in pdf.pages[p - 1].chars if c["text"].strip()]
            low = {p for p, words, sure in got if p in hurt and p not in slow and sum(any(w["x0"] - 2 < c["x0"] < w["x1"] + 2 and w["top"] - 4 < (c["top"] + c["bottom"]) / 2 < w["bottom"] + 4 for w in words) for c in on(p)) < .6 * len(on(p))}  # the reader missed much of the page: a misspelt line beats a lost one
            hurt = [p for p in hurt if p not in low]
            for p, words, sure in got:
                if p not in low and sum(c["text"] != " " for c in words) >= 8 and sure >= 55: layout.baselines(pdf.pages[p - 1]); ocr.borrow_style(words, pdf.pages[p - 1].chars); seen[p] = words
            shots.clear(); slow = [p for p in slow if p not in mended and p not in half]; done = set(seen) | set(made); scans, old, hurt = ([p for p in g if p not in done] for g in (scans, old, hurt)); bad = sorted(scans + old + hurt); kinds["ocr"] = "plain"
        if len(bad) == n and not slow: raise CannotConvert("scan" if len(scans) >= n / 2 else "old_font" if len(old) >= n / 2 else "damaged", pages=n)
        for code, pg in (("scan", scans), ("old_font", old), ("damaged", hurt)):
            if pg := [p for p in pg if p not in slow]: warn.append(dict(code=code, pages=pg))
        if slow: warn.append(dict(code="slow", pages=sorted(slow)))
        for i, page in enumerate(pdf.pages):
            shot = []
            def render(box, i=i, shot=shot):
                try:
                    if not shot: shot.append(img[i].render(scale=2).to_pil().convert("RGB"))
                    b = io.BytesIO(); shot[0].crop([int(v * 2) for v in box]).save(b, "JPEG", quality=85); return b.getvalue()
                except Exception: return None
            ready = made.get(i + 1); bs = None
            if i + 1 not in bad:
                try: bs, border = (ready, False) if ready else layout.page_blocks(page, kinds, render, seen.get(i + 1))
                except Exception: warn.append(dict(code="layout", pages=[i + 1])); seen.pop(i + 1, None)  # one odd page must not lose the whole file
            if bs is None:  # cannot read it yet: keep the page as a picture so nothing goes missing
                W, H = float(page.width), float(page.height); k = min((W - 30) / W, (H - 40) / H); pic = render((0, 0, W, H))
                out.append(dict(width=W, height=H, blocks=[layout.Picture(pic, 15, W * k, H * k, 15, H)] if pic else [], border=False, left=15, right=W - 15, top=15, bottom=H - 15)); continue
            W, H = (v / shrink(i + 1) for v in img[i].get_size()) if ready else (float(page.width), float(page.height))  # scans: the size that is shown, turned and cropped
            if ready and turns.get(i + 1, 0) % 180: W, H = H, W
            xs = [(s.x0, s.x1) for b in bs if isinstance(b, layout.Para) for l in b.lines for s in l.segs]
            tb = [b for b in bs if isinstance(b, layout.Table)]
            if xs: xs += [(b.x0, b.x0 + b.w) for b in bs if isinstance(b, layout.Picture) and not b.floating and b.w > .4 * W]  # a wide picture in the text needs its room
            left = min([a for a, _ in xs] + [W - 20] + [t.x0 for t in tb if ready]) if xs or tb and ready else 50
            if tb and not xs and not ready: left = (W - min(W - 40, sum(tb[0].widths))) / 2
            right = max([b for _, b in xs] + [left + max((sum(t.widths) for t in tb), default=0)]) if xs or tb else W - 50
            if ready and not tb: right = scan.edge([b for _, b in xs]) if xs else W - 50
            if ready and tb: right = max([scan.edge([b for _, b in xs])] + [t.x0 + sum(t.widths) for t in tb])
            ys = [b.y - (b.pitch if isinstance(b, layout.Para) else 0) for b in bs if not getattr(b, "floating", False)]
            out.append(dict(width=W, height=H, blocks=bs, border=border, left=max(14, left), right=min(W - 14, max(right, left + 100)), top=max(14, min(ys, default=50)), bottom=max([H - 50] + [b.y + b.pitch * len(b.lines) if isinstance(b, layout.Para) else b.bottom for b in bs if not getattr(b, "floating", False)])))
        if whole: warn.append(dict(code="scan", pages=whole))
        return Result(word.build(out), n, fixed, sorted((set(seen) | set(made)) - set(whole)), warn, sorted(mended))
