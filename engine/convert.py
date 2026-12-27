"""One call: PDF bytes in, Word bytes and a plain report out."""
import io, os, re
from dataclasses import dataclass, field
import pdfplumber, pypdfium2 as pdfium
from pdfminer.pdfdocument import PDFPasswordIncorrect
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from . import layout, legacy, ocr, scan, word

OCR_PAGES = int(os.getenv("OCR_PAGES", "10"))  # reading a picture takes seconds, so cap it per file


class CannotConvert(Exception):
    def __init__(self, code, **info): super().__init__(code); self.code, self.info = code, info


@dataclass
class Result:
    docx: bytes; pages: int; fixed_pages: int; read_pages: list = field(default_factory=list); warnings: list = field(default_factory=list)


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
        img = pdfium.PdfDocument(data); out, warn, fixed, scans, old, hurt, odd, art = [], [], 0, [], [], [], [], set()
        for i, page in enumerate(pdf.pages):
            used = [c for c in page.chars if c["text"].strip()]
            text = "".join(c["text"] for c in page.chars)
            big = scan.covered(page) > .6; art |= {i + 1} if big else set()
            if len(used) < 15 and page.images or big and len(used) < 40: scans.append(i + 1)
            elif big and scan.hidden_text(data, i): scans.append(i + 1)
            elif sum(kinds[c["fontname"]] == "old_other" for c in used) > .2 * max(1, len(used)): old.append(i + 1)
            elif legacy.looks_damaged(text): hurt.append(i + 1)
            elif big and not any(kinds[c["fontname"]] == "legacy" for c in used) and not legacy.reads_well(text): scans.append(i + 1)  # a scan with junk text hidden behind it
            elif legacy.doubtful(text) and not any(kinds[c["fontname"]] == "legacy" for c in used): odd.append((i + 1, text))
            fixed += any(kinds[c["fontname"]] == "legacy" for c in used)
        if odd and ocr.ready():  # read one doubtful page as a picture and see whether its hidden text agrees
            p, text = odd[0]
            try: words, sure = ocr.read(img[p - 1].render(scale=3).to_pil(), 3)
            except ocr.TooSlow: words, sure = [], 0
            a, b = (set(re.findall("[\u0900-\u0963]{2,}", t)) for t in (" ".join(c["text"] for c in words), text))
            if sure > 70 and len(a) > 30 and len(a & b) / len(a) < .7: hurt += [p for p, _ in odd]
        scans += [p for p in old + hurt if p in art]; old, hurt = ([p for p in g if p not in art] for g in (old, hurt))  # wrong text over artwork: rebuilt from the picture
        picture = set(scans); shrink = lambda p: max(img[p - 1].get_size()) / 842 if p in picture and max(img[p - 1].get_size()) > 1200 else 1
        bad = sorted(scans + old + hurt); seen, turns, slow = {}, {}, []; whole = []  # whole: artwork shown as it is, its words not typed
        if bad and ocr.ready():
            ocr.start()
            def shoot(p):  # 300 dots an inch; phone apps save pages metres wide, which are read as A4
                big = max(img[p - 1].get_size()); k = 3508 / big if p in scans and big > 1200 else 300 / 72 if big < 1100 else 2; pic = img[p - 1].render(scale=k).to_pil(); turns[p] = scan.turned(pic) if p in scans else 0; return p, pic.rotate(turns[p], expand=True) if turns[p] else pic, k * shrink(p)
            lock = Lock()
            def look(p):
                with lock: _, pic, k = shoot(p)  # pdfium does one thing at a time, and only pages being read are held in memory
                try: return (p, *scan.read(pic, k)) if p in scans else (p, None, *ocr.read(pic, k, scan.words))
                except ocr.TooSlow: slow.append(p); return p, None, [], 0
            with ThreadPoolExecutor(int(os.getenv("OCR_THREADS", "2"))) as pool: got = list(pool.map(look, bad[:OCR_PAGES]))
            for p, made, words, sure in got:
                if made and len(words) >= 8 and sure >= 45: seen[p] = made; whole += [p] * (len(made) == 1 and isinstance(made[0], layout.Picture)); continue
                if made is None and sum(c["text"] != " " for c in words) >= 8 and sure >= 55:
                    if p in hurt + old: layout.baselines(pdf.pages[p - 1]); ocr.borrow_style(words, pdf.pages[p - 1].chars)
                    seen[p] = words
            scans, old, hurt = ([p for p in g if p not in seen] for g in (scans, old, hurt)); bad = sorted(scans + old + hurt); kinds["ocr"] = "plain"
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
            if i + 1 in bad:  # cannot read it yet: keep the page as a picture so nothing goes missing
                W, H = float(page.width), float(page.height); k = min((W - 30) / W, (H - 40) / H); pic = render((0, 0, W, H))
                out.append(dict(width=W, height=H, blocks=[layout.Picture(pic, 15, W * k, H * k, 15, H)] if pic else [], border=False, left=15, right=W - 15, top=15, bottom=H - 15)); continue
            got = seen.get(i + 1); ready = got if got and not isinstance(got[0], dict) else None
            bs, border = (ready, False) if ready else layout.page_blocks(page, kinds, None if got and scan.covered(page) > .6 else render, got)
            W, H = (v / shrink(i + 1) for v in img[i].get_size()) if ready else (float(page.width), float(page.height))  # scans: the size that is shown, turned and cropped
            if ready and turns.get(i + 1, 0) % 180: W, H = H, W
            xs = [(s.x0, s.x1) for b in bs if isinstance(b, layout.Para) for l in b.lines for s in l.segs]
            tb = [b for b in bs if isinstance(b, layout.Table)]
            left = min([a for a, _ in xs] + [W - 20] + [t.x0 for t in tb if ready]) if xs or tb and ready else 50
            if tb and not xs and not ready: left = (W - min(W - 40, sum(tb[0].widths))) / 2
            right = max([b for _, b in xs] + [left + max((sum(t.widths) for t in tb), default=0)]) if xs or tb else W - 50
            if ready and not tb: right = scan.edge([b for _, b in xs]) if xs else W - 50
            if ready and tb: right = max([scan.edge([b for _, b in xs])] + [t.x0 + sum(t.widths) for t in tb])
            ys = [b.y - (b.pitch if isinstance(b, layout.Para) else 0) for b in bs if not getattr(b, "floating", False)]
            out.append(dict(width=W, height=H, blocks=bs, border=border, left=max(14, left), right=min(W - 14, max(right, left + 100)), top=max(14, min(ys, default=50)), bottom=max([H - 50] + [b.y + b.pitch * len(b.lines) if isinstance(b, layout.Para) else b.bottom for b in bs if not getattr(b, "floating", False)])))
        if whole: warn.append(dict(code="scan", pages=whole))
        return Result(word.build(out), n, fixed, sorted(set(seen) - set(whole)), warn)
