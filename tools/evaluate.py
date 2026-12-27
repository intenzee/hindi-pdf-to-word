"""Score the converter on the public sample pages: python tools/evaluate.py [id ...]"""
import csv, collections as C, io, re, sys, time, unicodedata as ud, pathlib, subprocess, statistics as S
sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
import docx; from engine.convert import convert, CannotConvert
T = pathlib.Path.home() / "Documents/hindi-pdf-test"; O = pathlib.Path(__file__).parents[1] / "out"; O.mkdir(exist_ok=True)
def words(t):
    t = re.sub("[\u093c\u200c\u200d]", "", ud.normalize("NFD", t)).replace("\u0901", "\u0902"); return C.Counter(w for w in re.findall("[\u0900-\u0963]+", t) if len(w) > 1)
def text(b):
    d = docx.Document(io.BytesIO(b)); return "".join(("\n" if e.tag.endswith("}p") else " " if e.tag.endswith("}tab") else e.text or "") for e in d.element.body.iter() if e.tag.split("}")[1] in ("t", "p", "tab"))
if __name__ == "__main__":
    got = []
    for r in csv.DictReader(open(T / "results.csv")):
        i = r["id"]
        if sys.argv[1:] and i not in sys.argv[1:]: continue
        t = time.time()
        try: x = convert((T / f"pages/{i}.pdf").read_bytes())
        except CannotConvert as e: print(i, r["type"], "-> refused:", e.code); continue
        (O / f"{i}.docx").write_bytes(x.docx); w = words(text(x.docx)); f = T / f"readers/{i}.vision.txt"
        ref = words(f.read_text()) if f.exists() else None
        s = 100 * sum((ref & w).values()) / max(1, sum(ref.values())) if ref else -1; got.append((r["type"], s))
        print(i, r["type"], "score %.0f" % s, f"{time.time()-t:.2f}s", [v["code"] for v in x.warnings])
    v = [s for k, s in got if k == "oldfont"]; print("old-font median %.0f, lowest %.0f, n=%d" % (S.median(v), min(v), len(v)) if v else "")
