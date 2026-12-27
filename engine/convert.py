"""One call: PDF bytes in, Word bytes and a plain report out."""
import io, os, re
from dataclasses import dataclass, field
import pdfplumber, pypdfium2 as pdfium
from pdfminer.pdfdocument import PDFPasswordIncorrect
from concurrent.futures import ThreadPoolExecutor
from . import glyphs, layout, legacy, ocr, word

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
        img = pdfium.PdfDocument(data); out, warn, fixed, scans, old, hurt, odd = [], [], 0, [], [], [], []
        for i, page in enumerate(pdf.pages):
            used = [c for c in page.chars if c["text"].strip()]
            text = "".join(c["text"] for c in page.chars)
            big = any((m["x1"] - m["x0"]) * (m["bottom"] - m["top"]) > .6 * page.width * page.height for m in page.images)
            if len(used) < 15 and page.images or big and len(used) < 40: scans.append(i + 1)
            elif sum(kinds[c["fontname"]] == "old_other" for c in used) > .2 * max(1, len(used)): old.append(i + 1)
            elif legacy.looks_damaged(text, 40 if any(kinds[c["fontname"]] == "legacy" for c in used) else 12): hurt.append(i + 1)
            elif big and not any(kinds[c["fontname"]] == "legacy" for c in used) and not legacy.reads_well(text): scans.append(i + 1)  # a scan with junk text hidden behind it
            elif legacy.doubtful(text) and not any(kinds[c["fontname"]] == "legacy" for c in used): odd.append((i + 1, text))
            fixed += any(kinds[c["fontname"]] == "legacy" for c in used)
        if odd and ocr.ready():  # read one doubtful page as a picture and see whether its hidden text agrees
            p, text = odd[0]; words, sure = ocr.read(img[p - 1].render(scale=3).to_pil(), 3)
            a, b = (set(re.findall("[\u0900-\u0963]{2,}", t)) for t in (" ".join(c["text"] for c in words), text))
            if sure > 70 and len(a) > 30 and len(a & b) / len(a) < .7: hurt += [p for p, _ in odd]
        bad = sorted(scans + old + hurt); seen = {}
        if bad and ocr.ready():
            shots = [(p, img[p - 1].render(scale=300 / 72 if max(img[p - 1].get_size()) < 1100 else 2).to_pil(), 300 / 72 if max(img[p - 1].get_size()) < 1100 else 2) for p in bad[:OCR_PAGES]]
            with ThreadPoolExecutor(int(os.getenv("OCR_THREADS", "2"))) as pool: got = list(pool.map(lambda s: (s[0], *ocr.read(s[1], s[2])), shots))
            big = lambda p: any((m["x1"] - m["x0"]) * (m["bottom"] - m["top"]) > .6 * pdf.pages[p - 1].width * pdf.pages[p - 1].height for m in pdf.pages[p - 1].images)
            mended = glyphs.mend({p: pdf.pages[p - 1] for p in hurt if not big(p)}, {p: words for p, words, sure in got if sure >= 55}, lambda places: glyphs.second_look(places, dict((p, (im, k)) for p, im, k in shots).get, ocr.read))  # typed pages: only the letters are wrong
            if mended: hurt = [p for p in hurt if p not in mended]; got = [g for g in got if g[0] not in mended]; kinds = layout.fonts_of(pdf.pages)
            typed = lambda p: [c for c in pdf.pages[p - 1].chars if c["text"].strip()]
            low = {p for p, words, sure in got if p in hurt and not big(p) and sum(any(w["x0"] - 2 < c["x0"] < w["x1"] + 2 and w["top"] - 4 < (c["top"] + c["bottom"]) / 2 < w["bottom"] + 4 for w in words) for c in typed(p)) < .6 * len(typed(p))}  # the reader missed much of the page: a misspelt line beats a lost one
            hurt = [p for p in hurt if p not in low]; got = [g for g in got if g[0] not in low]
            for p, words, sure in got:
                if sum(c["text"] != " " for c in words) >= 8 and sure >= 55:
                    if p in hurt + old: layout.baselines(pdf.pages[p - 1]); ocr.borrow_style(words, pdf.pages[p - 1].chars)
                    seen[p] = words
            scans, old, hurt = ([p for p in g if p not in seen] for g in (scans, old, hurt)); bad = sorted(scans + old + hurt); kinds["ocr"] = "plain"
        if len(bad) == n: raise CannotConvert("scan" if len(scans) >= n / 2 else "old_font" if len(old) >= n / 2 else "damaged", pages=n)
        for code, pg in (("scan", scans), ("old_font", old), ("damaged", hurt)):
            if pg: warn.append(dict(code=code, pages=pg))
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
            bs, border = layout.page_blocks(page, kinds, render, seen.get(i + 1))
            W, H = float(page.width), float(page.height)
            xs = [(s.x0, s.x1) for b in bs if isinstance(b, layout.Para) for l in b.lines for s in l.segs]
            tb = [b for b in bs if isinstance(b, layout.Table)]
            if xs: xs += [(b.x0, b.x0 + b.w) for b in bs if isinstance(b, layout.Picture) and not b.floating and b.w > .4 * W]  # a wide picture in the text needs its room
            left = min([a for a, _ in xs] + [W - 20]) if xs else 50
            if tb and not xs: left = (W - min(W - 40, sum(tb[0].widths))) / 2
            right = max([b for _, b in xs] + [left + max((sum(t.widths) for t in tb), default=0)]) if xs or tb else W - 50
            ys = [b.y - (b.pitch if isinstance(b, layout.Para) else 0) for b in bs]
            out.append(dict(width=W, height=H, blocks=bs, border=border, left=max(14, left), right=min(W - 14, max(right, left + 100)), top=max(14, min(ys, default=50)), bottom=max([H - 50] + [b.y + b.pitch * len(b.lines) if isinstance(b, layout.Para) else b.bottom for b in bs])))
        return Result(word.build(out), n, fixed, sorted(seen), warn)
