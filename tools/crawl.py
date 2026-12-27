"""Collect public Hindi PDFs, politely: never more than 2 requests at a time to any server (many sites share one CDN), robots.txt obeyed, stops at a site that refuses.
Only one crawl runs at a time.
vision-venv/bin/python -I tools/crawl.py SEEDS.txt OUTDIR [per_site]   (SEEDS: one page or .pdf address per line)"""
import collections as C, concurrent.futures as F, csv, fcntl, hashlib, html, pathlib, random, re, sys, threading, time, urllib.parse as U, urllib.request as R, urllib.robotparser as RP, ssl
try: import truststore; truststore.inject_into_ssl()  # some state sites send half a certificate chain; macOS completes it as a browser does
except ImportError: pass
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"
out = pathlib.Path(sys.argv[2]); out.mkdir(parents=True, exist_ok=True); CAP = int(sys.argv[3]) if len(sys.argv) > 3 else 8; LOG = out.parent / "raw.csv"; lock = threading.Lock()
have = {r[1] for r in csv.reader(open(LOG))} if LOG.exists() else set()
class Refused(Exception): pass
hosts = C.defaultdict(lambda: threading.BoundedSemaphore(2)); robots = {}; REFUSED = out.parent / "refused.txt"  # servers that said no, for good
refused = dict(l.split() for l in open(REFUSED)) if REFUSED.exists() else {}; rlocks = C.defaultdict(threading.Lock)
class Stay(R.HTTPRedirectHandler):
    def redirect_request(self, *a): return None  # followed by hand, so the next server gets its own limit and robots check
opener = R.build_opener(Stay)
def raw_get(u, cap):
    """One request, to one server. Returns (bytes, address, next address or None)."""
    p = U.urlsplit(u); h = p.netloc.lower()
    with lock: gate = hosts[h]
    with gate:
        if h in refused: raise Refused(refused[h])
        try:
            with opener.open(R.Request(u, headers={"User-Agent": UA, "Accept-Language": "hi,en;q=0.8"}), timeout=25) as r:
                b = r.read(cap + 1); return (b if len(b) <= cap else b""), u, None
        except R.HTTPError as e:
            if e.code in (301, 302, 303, 307, 308) and e.headers.get("Location"): return b"", u, U.urljoin(u, e.headers["Location"])
            if e.code in (401, 403, 429, 503):
                refused[h] = e.code
                with lock: open(REFUSED, "a").write(f"{h} {e.code}\n")
                raise Refused(e.code)
            raise
        finally: time.sleep(1 + random.random())  # the pause is inside the gate
def clean(u): p = U.urlsplit(u); return U.urlunsplit((p.scheme, p.netloc, U.quote(U.unquote(p.path)), U.quote(U.unquote(p.query), safe="=&%/:+,"), ""))
def allowed(u):
    """robots.txt of the server really asked. No file (404) = allowed; a refusal (401/403/429/503) or no answer = not allowed."""
    p = U.urlsplit(u); h = p.netloc.lower()
    with lock: l = rlocks[h]
    with l:
        if h not in robots:
            rp = RP.RobotFileParser(); a = f"{p.scheme}://{h}/robots.txt"; b = b""
            try:
                for _ in range(5):
                    b, _u, a = raw_get(a, 500_000)
                    if not a: break
                rp.parse([] if b"<html" in b[:2000].lower() else b.decode("utf8", "replace").splitlines())
            except R.HTTPError as e:
                if e.code >= 500: refused[h] = e.code
                rp.parse([])
            except Refused: rp.disallow_all = True
            except Exception: refused[h] = "no answer"
            rp.modified(); robots[h] = rp
    if h in refused: raise Refused(refused[h])
    return robots[h].can_fetch("*", u)
def get(u, cap=20_000_000):
    u = clean(u)
    for _ in range(6):
        if not allowed(u): return b"", u
        b, at, nxt = raw_get(u, cap)
        if not nxt: return b, at
        u = clean(nxt)
    return b"", u
GOOD = re.compile(r"order|circular|notice|notif|result|press|tender|paper|syllab|exam|act|rule|report|form|publication|download|adesh|aadesh|suchna|vigyap|gazette|budget|scheme|आदेश|परिपत्र|सूचना|विज्ञ|परिणाम|प्रेस|निविदा|प्रश्न|पाठ्य|अधिनियम|नियम|प्रतिवेदन|प्रपत्र|प्रकाशन|डाउनलोड|राजपत्र|योजना|वार्षिक", re.I)
def site(host, seeds):
    got = n = 0; bad = 0
    try:
        todo = C.deque((s, 0) for s in seeds); seen = set(seeds); pdfs = [s for s in seeds if ".pdf" in s.lower()]
        def take(u):
            nonlocal got
            if u in have: return
            b, _ = get(u)
            if b"%PDF" not in b[:1024]: return
            i = hashlib.sha1(b).hexdigest()[:8]; f = out / f"{i}.pdf"
            if f.exists(): return
            f.write_bytes(b); got += 1
            with lock: csv.writer(open(LOG, "a")).writerow([i, u, host])
        while todo and n < 22 and got < CAP * 1.5:
            u, d = todo.popleft()
            if u in pdfs: 
                try: take(u)
                except Refused: raise
                except Exception: pass
                continue
            n += 1
            try: b, base = get(u, 3_000_000)
            except Refused: raise
            except Exception: bad += 1; time.sleep(1); continue
            t = b.decode("utf8", "replace"); links = []
            for m in re.finditer(r"""<a\b[^>]*?href\s*=\s*["']([^"'#]+)["'][^>]*>(.*?)</a>""", t, re.S | re.I): links.append((U.urljoin(base, html.unescape(m[1].strip())), re.sub("<[^>]+>", " ", m[2])))
            doc = [l for l, _ in links if re.search(r"\.pdf($|[?#])", l, re.I) and l not in seen]; random.shuffle(doc); k = 0
            for l in doc:
                if k >= 3 or got >= CAP * 1.5: break
                seen.add(l)
                if U.urlsplit(l).netloc.split(":")[0].removeprefix("www.") != host.removeprefix("www.") and "s3waas" not in l and "cdn" not in l: continue
                try: g0 = got; take(l); k += got > g0
                except Refused: raise
                except Exception: bad += 1
                if bad > 6: break
            if d < 2:
                nxt = [l for l, a in links if U.urlsplit(l).netloc == U.urlsplit(base).netloc and l not in seen and l.startswith("http") and GOOD.search(l + " " + a) and not re.search(r"\.(jpe?g|png|zip|docx?|xlsx?|mp4|pdf)|login|logout|signin", l, re.I)]
                for l in dict.fromkeys(nxt[:60]): seen.add(l); todo.append((l, d + 1))
        return host, got, n, "ok"
    except Refused as e: return host, got, n, f"refused {e}"
    except Exception as e: return host, got, n, type(e).__name__
if __name__ == "__main__":
    one = open(out.parent / ".crawl.lock", "w")
    try: fcntl.flock(one, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError: sys.exit("another crawl is running")
    by = C.defaultdict(list)
    for l in open(sys.argv[1]):
        l = l.strip()
        if l and l[0] != "#": by[U.urlsplit(l).netloc].append(l)
    with F.ThreadPoolExecutor(6) as ex:
        for r in F.as_completed([ex.submit(site, h, s) for h, s in by.items()]): print(*r.result(), flush=True)
    print("DONE")
