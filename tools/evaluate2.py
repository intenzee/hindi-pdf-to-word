"""Score pages that are read as pictures. Apple's reader is the independent check."""
import sys, time, pathlib, concurrent.futures as F; sys.path.insert(0, "."); sys.path.insert(0, "tools")
import re, collections as C; import csv, statistics as S; from evaluate import T, O, words, text
def nums(t): return C.Counter(re.findall(r"\d+", t.translate(str.maketrans("०१२३४५६७८९", "0123456789"))))
def go(a):
    i, k = a; from engine.convert import convert, CannotConvert
    t = time.time()
    try: x = convert((T / f"pages/{i}.pdf").read_bytes())
    except CannotConvert as e: return i, k, "refused " + e.code, None, time.time() - t
    (O / f"{i}.docx").write_bytes(x.docx); ref, w = words((T / f"readers/{i}.vision.txt").read_text()), words(text(x.docx)); v, m = nums((T / f"readers/{i}.vision.txt").read_text()), nums(text(x.docx)); return i, k, x.read_pages, 100 * sum((ref & w).values()) / max(1, sum(ref.values())), time.time() - t, sum((v & m).values()), sum(v.values())
if __name__ == "__main__":
    rows = [(r["id"], r["type"]) for r in csv.DictReader(open(T / "results.csv")) if r["type"] != "oldfont" or r["id"] in ("a2f5166e", "85990093")]
    with F.ProcessPoolExecutor(3) as p: R = list(p.map(go, rows))
    for r in R: print(r[0], r[1], r[2], r[3] and round(r[3]), f"{r[4]:.1f}s", f"numbers {r[5]}/{r[6]}" if len(r) > 5 else "")
    v = [r[3] for r in R if r[3] is not None]; print("median", round(S.median(v)), "lowest", round(min(v)), "n", len(v))
