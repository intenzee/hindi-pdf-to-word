"""Cut candidate pages out of the downloads: python -I tools/corpus_cut.py SCAN.json OUTDIR PDFDIR ...
Up to 3 pages a file, varied, Hindi first. OUTDIR/<id>.pdf holds only those pages, OUTDIR/cut.json says which."""
import json, pathlib, re, sys
import pypdfium2 as pdfium
KRUTI = set("dk ds dh esa ls gS dks ij vkSj ugha fd;k gSa x;k foHkkx ;g fy, rFkk ;k jkT; }kjk vf/kdkjh vuqlkj fuEu Øe ,oa ljdkj izR;sd vFkok lwpuk vad".split()); ENGLISH = set("the of and to in is for be by or on with that this as are at from shall not no name date".split())
def letters(t):
    """How the letters of a text layer are stored, judged by the text itself, because font names are often hidden."""
    ws = t.split(); n = max(1, len(ws)); dev = len(re.findall("[\u0900-\u097f]", t)); lat = len(re.findall("[A-Za-z]", t))
    if sum(w.strip(".,¼½()") in KRUTI for w in ws) / n > .03: return "krutidev" if dev < .3 * (dev + lat) else "krutidev+unicode"
    if len(re.findall("·¤|·Ô|ãñ|ð´|æÚ|Âý|âð|¿|×ð", t)) / n > .06: return "chanakya"
    if len(re.findall(r"\b(ko|kI|maoM|hO|sao|AaOr|ka)\b", t)) / n > .04: return "shusha"
    if dev > .15 * (dev + lat): return "unicode"
    if sum(w.lower() in ENGLISH for w in ws) / n > .08 or n < 25: return "english"
    return "strange" if len(re.findall("[\u00a1-\u00ff\u0100-\u02ff\u2000-\u2fff]", t)) > .05 * len(t) else "names"
def kind(p, t):
    if p["chars"] < 40 or p["img_area"] > .8 and p["dev"] + p["lat"] < 150: return "scan" if p["dark"] > .002 else "blank"
    if p["img_area"] > .8: return "scan+text"
    k = letters(t); return p["old"] if p["old"] and k in ("strange", "names") else k
def choose(v, d, most=3):
    for p in v["looked"]: p["kind"] = kind(p, d[p["page"] - 1].get_textpage().get_text_range())
    ps = [p for p in v["looked"] if p["kind"] != "blank" and p["dark"] > .004]; hindi = [p for p in ps if p["kind"] not in ("english", "names")]; ps = hindi or ps[:1]
    full = sorted(ps, key=lambda p: -min(p["dark"], .12)); first = ps[:1]; out = first + [p for p in full if p not in first and (p["dark"] > .015)]
    return sorted(out[:most], key=lambda p: p["page"])
if __name__ == "__main__":
    scan = json.loads(pathlib.Path(sys.argv[1]).read_text()); out = pathlib.Path(sys.argv[2]); out.mkdir(parents=True, exist_ok=True); cut = out / "cut.json"; done = json.loads(cut.read_text()) if cut.exists() else {}
    for folder in sys.argv[3:]:
        for f in sorted(pathlib.Path(folder).glob("*.pdf")):
            v = scan.get(f.stem)
            if not v or "error" in v or f.stem in done: continue
            try:
                d = pdfium.PdfDocument(f); ps = choose(v, d)
                if not ps: continue
                n = pdfium.PdfDocument.new(); n.import_pages(d, [p["page"] - 1 for p in ps]); n.save(str(out / f"{f.stem}.pdf")); done[f.stem] = dict(pages=[p["page"] for p in ps], kinds=[p["kind"] for p in ps], of=v["pages"])
            except Exception as e: print(f.stem, repr(e)[:100])
    cut.write_text(json.dumps(done)); print(len(done), "files", sum(len(v["pages"]) for v in done.values()), "pages")
