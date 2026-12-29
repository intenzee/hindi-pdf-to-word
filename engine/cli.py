"""Convert one PDF in its own process, so a bad file can never take the site down.
stdin: PDF. stdout: 4-byte length, JSON report, then the Word file."""
import json, os, struct, sys


def main():
    try:
        import resource
        most = max(120, int(os.getenv("CONVERT_SECONDS", "150"))); resource.setrlimit(resource.RLIMIT_CPU, (most, most + 5))
        if sys.platform == "linux": resource.setrlimit(resource.RLIMIT_AS, (1200 << 20, 1200 << 20))
    except (ImportError, ValueError, OSError): pass
    from .convert import CannotConvert, convert
    from .photo import as_pdf, is_photo
    doc = b""
    try:
        data = sys.stdin.buffer.read()
        if is_photo(data): data = as_pdf(data)
        r = convert(data, int(sys.argv[1]) if len(sys.argv) > 1 else 50)
        info, doc = dict(ok=True, pages=r.pages, fixed=r.fixed_pages, read=r.read_pages, mended=r.mended, warnings=r.warnings), r.docx
    except CannotConvert as e: info = dict(ok=False, code=e.code, **e.info)
    except MemoryError: info = dict(ok=False, code="too_big")
    except Exception as e: info = dict(ok=False, code="failed", kind=type(e).__name__)
    h = json.dumps(info).encode(); sys.stdout.buffer.write(struct.pack(">I", len(h)) + h + doc)


if __name__ == "__main__": main()
