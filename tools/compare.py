"""Side-by-side pictures, original | our Word file: python tools/compare.py out.png id [id ...]"""
import sys, subprocess, pathlib, pypdfium2 as P
from PIL import Image
R = pathlib.Path(__file__).parents[1]; T = pathlib.Path.home() / "Documents/hindi-pdf-test/pages"; ids = sys.argv[2:]
subprocess.run(["soffice", "--headless", "--convert-to", "pdf", "--outdir", str(R / "out"), *[str(R / f"out/{i}.docx") for i in ids]], capture_output=True, timeout=80)
W = 620; tiles = []
for i in ids:
    for f in (T / f"{i}.pdf", R / f"out/{i}.pdf"):
        d = P.PdfDocument(f); p = d[0]; im = p.render(scale=W / p.get_size()[0]).to_pil().convert("RGB"); tiles.append(im)
        if f.parent != T and len(d) > 1: print(i, "our file runs to", len(d), "pages")
cols = 4; h = max(t.height for t in tiles); o = Image.new("RGB", (cols * (W + 8), (len(tiles) + cols - 1) // cols * (h + 8)), "red")
for n, t in enumerate(tiles): o.paste(t, (n % cols * (W + 8), n // cols * (h + 8)))
o.save(sys.argv[1])
