"""Run every full PDF in a folder and report crashes and slow files."""
import sys, time, pathlib, traceback, concurrent.futures as F; sys.path.insert(0, ".")
def go(f):
    from engine.convert import convert, CannotConvert
    t = time.time()
    try: r = convert(f.read_bytes(), 300); return f.name, f"ok {r.pages}p fixed {r.fixed_pages} {time.time()-t:.1f}s {[(w['code'], len(w['pages'])) for w in r.warnings]}"
    except CannotConvert as e: return f.name, f"refused {e.code} {time.time()-t:.1f}s"
    except Exception as e: return f.name, "CRASH " + traceback.format_exc()[-300:]
if __name__ == "__main__":
    with F.ProcessPoolExecutor(3) as p:
        for x in p.map(go, sorted(pathlib.Path(sys.argv[1]).glob("*.pdf"))): print(*x, flush=True)
