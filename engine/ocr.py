"""Run Tesseract on a picture, within a time limit. engine/scan.py turns the words into a page."""
import csv, io, os, pathlib, shutil, subprocess, time

MODELS = os.getenv("TESSDATA", str(pathlib.Path(__file__).parents[1] / "models"))

LIMIT = float(os.getenv("OCR_SECONDS", "55"))  # for one run of the reader
BUDGET = float(os.getenv("OCR_BUDGET", "110"))  # for all runs on one file; the site stops a file after 150 seconds
_until = float("inf")


def start():
    global _until; _until = time.monotonic() + BUDGET  # one process converts one file


class TooSlow(Exception): pass


def ready(): return bool(shutil.which("tesseract")) and (pathlib.Path(MODELS) / "hin.traineddata").exists()


def _run(*a, **k):
    left = min(LIMIT, _until - time.monotonic())
    if left <= 0: raise TooSlow
    try: return subprocess.run(*a, **k, timeout=left)
    except subprocess.TimeoutExpired as e: raise TooSlow from e


def words(gray, scale, mode=3, langs="eng+hin"):  # English first: with Hindi first, Tesseract loses the digit 1 (1974 became 974)
    """Plain word boxes: (text, x, y, w, h, confidence, line)"""
    from PIL import Image
    b = io.BytesIO(); Image.fromarray(gray).save(b, "PNG", compress_level=1)
    p = _run(["tesseract", "-", "-", "--tessdata-dir", MODELS, "-l", langs, "--psm", str(mode), "--dpi", str(int(72 * scale)), "-c", "tessedit_create_tsv=1"], input=b.getvalue(), capture_output=True, env={**os.environ, "OMP_THREAD_LIMIT": "1"})
    rows = csv.DictReader(io.StringIO(p.stdout.decode("utf8", "ignore")), delimiter="\t", quoting=csv.QUOTE_NONE) if not p.returncode else ()
    return [(r["text"].strip(), *(int(r[k]) / scale for k in ("left", "top", "width", "height")), float(r["conf"]), (r["block_num"], r["par_num"], r["line_num"])) for r in rows if r.get("level") == "5" and (r.get("text") or "").strip()]
