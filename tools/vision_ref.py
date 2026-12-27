"""Apple Vision reader: python vision_ref.py OUTDIR FILE.pdf[=name] ... -> OUTDIR/name.json with line and word boxes in PDF points.
A check for scoring only; never part of the product. Needs pyobjc (own venv: ~/Documents/hindi-pdf-test/tools/vision-venv)."""
import io, json, pathlib, sys
import Vision, objc, pypdfium2 as pdfium
from Foundation import NSData

def read(png, W, H):
    r = Vision.VNRecognizeTextRequest.alloc().init(); r.setRecognitionLanguages_(["hi-IN", "en-US"]); r.setUsesLanguageCorrection_(True)
    h = Vision.VNImageRequestHandler.alloc().initWithData_options_(NSData.dataWithBytes_length_(png, len(png)), None); h.performRequests_error_([r], None)
    box = lambda b: [round(b.origin.x * W, 1), round((1 - b.origin.y - b.size.height) * H, 1), round((b.origin.x + b.size.width) * W, 1), round((1 - b.origin.y) * H, 1)]
    out = []
    for o in r.results() or []:
        c = o.topCandidates_(1)[0]; t = str(c.string()); ws, at = [], 0
        for w in t.split():
            i = t.index(w, at); at = i + len(w); n = lambda s: len(s.encode("utf-16-le")) // 2  # NSRange counts UTF-16 units
            b, _ = c.boundingBoxForRange_error_((n(t[:i]), n(w)), None)
            ws.append([w] + (box(b.boundingBox()) if b else box(o.boundingBox())))
        out.append(dict(t=t, conf=round(float(c.confidence()), 2), box=box(o.boundingBox()), words=ws))
    return out

if __name__ == "__main__":
    out = pathlib.Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)
    for a in sys.argv[2:]:
        f, _, name = a.partition("=")
        if (out / f"{name or pathlib.Path(f).stem}.json").exists(): continue  # done before; delete it to read again
        d = pdfium.PdfDocument(f); pages = []
        for p in d:
            with objc.autorelease_pool():
                W, H = p.get_size(); b = io.BytesIO(); p.render(scale=min(300 / 72, 4000 / max(W, H))).to_pil().convert("RGB").save(b, "PNG", compress_level=1)
                pages.append(dict(w=W, h=H, lines=read(b.getvalue(), W, H)))
        (out / f"{name or pathlib.Path(f).stem}.json").write_text(json.dumps(dict(pages=pages), ensure_ascii=False))
