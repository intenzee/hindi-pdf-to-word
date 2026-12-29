import asyncio, json, os, pathlib, re, secrets, struct, sys, time, urllib.parse
from fastapi import FastAPI, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.formparsers import MultiPartParser
from engine.kruti import to_krutidev
from engine.legacy import to_unicode
from engine.photo import is_photo
from . import passes as P
from .content import LEGAL, PAGES, PASS, UI
from .quota import FREE, Quota
from .tally import Tally

HERE = pathlib.Path(__file__).parent
NAME = os.getenv("SITE_NAME", "Hindi PDF to Word"); SITE = os.getenv("SITE_URL", "http://localhost:8000").rstrip("/")
MAX_MB, MAX_PAGES, WAIT = int(os.getenv("MAX_MB", "15")), int(os.getenv("MAX_PAGES", "50")), int(os.getenv("CONVERT_SECONDS", "150"))
QUEUE = float(os.getenv("QUEUE_SECONDS", "45"))  # queue + conversion must end before the host cuts the request off
HOPS = int(os.getenv("PROXY_HOPS", "0"))  # how many trusted proxies sit in front of the app
MultiPartParser.spool_max_size = (MAX_MB + 2) * 1024 * 1024  # uploads stay in memory, as the privacy page promises
LIVE = SITE.startswith("https://"); SECRET = os.getenv("SECRET_KEY") or ""
if LIVE and len(SECRET) < 16: raise RuntimeError("Set SECRET_KEY (16+ characters) before going live")
quota = Quota(os.getenv("QUOTA_DB", ":memory:"), SECRET or secrets.token_hex(16)); busy = asyncio.Semaphore(int(os.getenv("WORKERS", "2"))); waiting = 0
tally = Tally(os.getenv("KV_REST_API_URL"), os.getenv("KV_REST_API_TOKEN")); passes = P.Passes(tally._call); SELL = bool(P.UPI and P.PAYEE and tally.url); OWNER = os.getenv("OWNER_KEY", ""); tries = {}
greeted = {}  # greeted: new visitors per network today, so nobody can pump the number up
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None); app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
view = Jinja2Templates(directory=HERE / "templates")
VERSION = str(int(max(f.stat().st_mtime for f in (HERE / "static").iterdir())))
CSP = "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'"


@app.middleware("http")
async def headers(request, call_next):
    size = request.headers.get("content-length", "")
    if request.method == "POST" and (not size.isdigit() or int(size) > (MAX_MB + 1) * 1024 * 1024): r = JSONResponse({"code": "too_big"}, 413)  # refuse before reading it
    else: r = await call_next(request)
    h = r.headers
    h["X-Content-Type-Options"] = "nosniff"; h["Referrer-Policy"] = "strict-origin-when-cross-origin"; h["Content-Security-Policy"] = CSP
    if LIVE: h["Strict-Transport-Security"] = "max-age=31536000"
    if request.url.path.startswith("/static/"): h["Cache-Control"] = "public, max-age=31536000, immutable" if request.query_params.get("v") else "public, max-age=3600"
    elif request.url.path.startswith("/api/"): h["Cache-Control"] = "no-store"
    return r


def ip_of(req):
    if HOPS:
        p = [x.strip() for x in req.headers.get("x-forwarded-for", "").split(",") if x.strip()]
        if len(p) >= HOPS: return p[-HOPS]
    return req.client.host if req.client else "?"


def visitor(req):
    v = req.cookies.get("vid", ""); return v if re.fullmatch(r"[0-9a-f]{32}", v) else ""


def remember(resp, vid, note=None):
    for k, v, age in (("vid", vid, 86400 * 365), ("used", note, 86400)):
        if v: resp.set_cookie(k, v, max_age=age, httponly=True, samesite="lax", secure=LIVE)


def holder(req, use):
    """use(code, today) for a visitor with a working pass, else None. A store that is down must not stop the free service."""
    code = req.cookies.get("pass", "")
    if not (SELL and code): return None
    try: return use(code, P.day())
    except Exception: return None


def often(req, what, most):
    """More than `most` tries today from one network?"""
    day, _, net = quota._keys("", ip_of(req)); k = day, what, net
    for old in [o for o in tries if o[0] != day]: tries.pop(old, None)
    tries[k] = tries.get(k, 0) + 1; return tries[k] > most


@app.get("/pass", response_class=HTMLResponse)
@app.get("/hi/pass", response_class=HTMLResponse)
def plans(req: Request):
    if not SELL: return HTMLResponse(view.get_template("404.html").render(name=NAME, v=VERSION), 404)
    lang = "hi" if req.url.path.startswith("/hi") else "en"; ref = secrets.token_hex(3).upper(); fill = dict(price=P.PRICE, days=P.DAYS, n=P.PER_DAY)
    t = {k: v.format(**fill) if isinstance(v, str) else v for k, v in PASS[lang].items()}
    return view.TemplateResponse(req, "plans.html", dict(name=NAME, v=VERSION, lang=lang, home="/hi" if lang == "hi" else "/", t=t, ref=ref, qr=P.qr(ref), link=P.link(ref), upi=P.UPI, payee=P.PAYEE, contact=P.CONTACT))


@app.post("/api/pass")
async def buy(req: Request):
    if not SELL: return JSONResponse({"code": "failed"}, 404)
    try: q = json.loads((await req.body())[:2000]); utr, ref, code = (str(q.get(k) or "") for k in ("utr", "ref", "code"))
    except (ValueError, AttributeError): return JSONResponse({"code": "failed"}, 400)
    if often(req, "code" if code else "utr", 20 if code else 5): return JSONResponse({"code": "often"}, 429)
    try:
        if not code:
            if not re.fullmatch(r"\d{12}", utr): return JSONResponse({"code": "utr"}, 400)
            code = await asyncio.to_thread(passes.claim, utr, re.sub("[^0-9A-F]", "", ref)[:6])
            if not code: return JSONResponse({"code": "used"}, 409)
        s = await asyncio.to_thread(passes.state, code)
    except Exception: return JSONResponse({"code": "failed"}, 503)
    if not s: return JSONResponse({"code": "unknown"}, 404)
    r = JSONResponse({**s, "pass": code})
    if s["state"] != "ended": r.set_cookie("pass", code, max_age=86400 * 400, httponly=True, samesite="lax", secure=LIVE)
    return r


@app.get("/owner", response_class=HTMLResponse)
def owner(req: Request): return view.TemplateResponse(req, "owner.html", dict(v=VERSION)) if SELL and len(OWNER) >= 20 else HTMLResponse(view.get_template("404.html").render(name=NAME, v=VERSION), 404)


@app.post("/api/owner")
async def orders(req: Request):
    if not (SELL and len(OWNER) >= 20): return JSONResponse({"code": "failed"}, 404)
    if not secrets.compare_digest(req.headers.get("x-owner-key", "").encode(), OWNER.encode()):
        often(req, "key", 0); await asyncio.sleep(1); return JSONResponse({"code": "key"}, 403)
    try:
        q = json.loads((await req.body())[:2000] or b"{}")
        if q.get("code"): await asyncio.to_thread(passes.decide, str(q["code"]), q.get("ok") is True)
        return {"orders": await asyncio.to_thread(passes.orders)}
    except Exception: return JSONResponse({"code": "failed"}, 503)


def url(slug, lang): return SITE + ("/hi" if lang == "hi" else "") + ("/" + slug if slug else "/" if lang == "en" else "")


def show(req, slug, lang, status=200):
    p = PAGES.get(slug, LEGAL.get(slug)); c = p[lang] if lang in p else p["en"]
    faq = c.get("faq", [])
    if not SELL: c = {**c, "body": [b for b in c["body"] if b[0] != "If you buy a pass"]}
    data = [{"@type": "WebSite", "name": NAME, "url": SITE + "/"}]
    if p.get("tool"): data.append({"@type": "WebApplication", "name": f"{NAME}: {c['h1']}", "url": url(slug, lang), "applicationCategory": "UtilitiesApplication", "operatingSystem": "Any", "inLanguage": lang, "offers": {"@type": "Offer", "price": "0", "priceCurrency": "INR"}})
    if faq: data.append({"@type": "FAQPage", "mainEntity": [{"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faq]})
    ld = json.dumps({"@context": "https://schema.org", "@graph": data}, ensure_ascii=False).replace("<", "\\u003c")
    pre = "/hi" if lang == "hi" else ""
    return view.TemplateResponse(req, "page.html", dict(name=NAME, c=c, ui={**UI[lang], **c.get("ui", {})}, lang=lang, slug=slug, tool=p.get("tool"), ld=ld, canon=url(slug, lang), en=url(slug, "en"), hi=url(slug, "hi"), both="hi" in p,
        pre=pre, home=pre or "/", nav=[(pre + "/" + s if s else pre or "/", PAGES[s][lang]["nav"], s == slug, PAGES[s].get("top", True)) for s in PAGES], site=SITE, verify=os.getenv("GOOGLE_VERIFY"), v=VERSION, free=FREE, mb=MAX_MB, pages=MAX_PAGES, sell=SELL and PASS[lang]["buy"].format(price=P.PRICE, days=P.DAYS), js=json.dumps(UI[lang]["js"], ensure_ascii=False).replace("<", "\\u003c")), status_code=status)


@app.api_route("/google91e6bb2f288e2b61.html", methods=["GET", "HEAD"])  # proves to Google Search Console who owns the site; keep it
def google(): return HTMLResponse("google-site-verification: google91e6bb2f288e2b61.html")


@app.api_route("/healthz", methods=["GET", "HEAD"])
def health():
    """ok, then how long this server has run and its memory, to see restarts and shortages"""
    def of(name):
        try: return " ".join(pathlib.Path("/sys/fs/cgroup", name).read_text().split())
        except OSError: return "-"
    try: free = " ".join(l.split()[1] for l in open("/proc/meminfo") if l.startswith(("MemTotal", "MemAvailable")))
    except OSError: free = "-"
    return PlainTextResponse(f"ok {BORN[1]} {time.monotonic() - BORN[0]:.0f}s kb {free} cgroup {of('memory.current')} {of('memory.max')} {of('memory.events')}")


BORN = time.monotonic(), secrets.token_hex(2)


@app.api_route("/robots.txt", methods=["GET", "HEAD"])
def robots(): return PlainTextResponse(f"User-agent: *\nDisallow: /api/\nAllow: /\n\nSitemap: {SITE}/sitemap.xml\n" if LIVE else "User-agent: *\nDisallow: /\n")


@app.api_route("/sitemap.xml", methods=["GET", "HEAD"])
def sitemap():
    alt = lambda s: "".join(f'<xhtml:link rel="alternate" hreflang="{l}" href="{url(s, k)}"/>' for l, k in (("en", "en"), ("hi", "hi"), ("x-default", "en")))
    rows = "".join(f"<url><loc>{url(s, l)}</loc>{alt(s)}</url>" for s in PAGES for l in ("en", "hi")) + "".join(f"<url><loc>{url(s, 'en')}</loc></url>" for s in LEGAL)
    return Response(f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:xhtml="http://www.w3.org/1999/xhtml">{rows}</urlset>', media_type="application/xml")


@app.get("/api/left")
def left(req: Request):
    n = holder(req, passes.left)
    if n is not None: return {"left": n, "free": FREE, "pass": True}
    vid, used = visitor(req), req.cookies.get("used"); r = JSONResponse({"left": quota.left(vid or "new", ip_of(req), used), "free": FREE})
    if vid: remember(r, vid, quota.note(vid, used))
    return r


@app.post("/api/visit")
def visit(req: Request):
    """The totals. A browser is counted once: its cookie says only "1", nothing about who it is."""
    new = not req.cookies.get("seen") and "nocount" not in req.cookies
    if new:
        day, _, net = quota._keys("", ip_of(req))
        for k in [k for k in greeted if k[0] != day]: greeted.pop(k, None)
        greeted[day, net] = greeted.get((day, net), 0) + 1; new = greeted[day, net] <= 50
    r = JSONResponse(tally.get("visitors" if new else None) or {})
    if "nocount" not in req.cookies: r.set_cookie("seen", "1", max_age=86400 * 365, httponly=True, samesite="lax", secure=LIVE)
    return r


@app.post("/api/want")
def want(req: Request):
    """One click on "Want more than 3 a day?". Only a total is kept, one per browser."""
    if "want" not in req.cookies and "nocount" not in req.cookies and tally.url and not often(req, "want", 20):
        try: tally._call(["INCR", "total:want"])
        except Exception: return JSONResponse({"code": "failed"}, 503)
    r = JSONResponse({"ok": True}); r.set_cookie("want", "1", max_age=86400 * 365, httponly=True, samesite="lax", secure=LIVE); return r


@app.get("/api/want")
def wanted():
    """How many people want more: for the owner to look at"""
    try: return {"want": int(tally._call(["GET", "total:want"])[0] or 0)} if tally.url else {}
    except Exception: return JSONResponse({"code": "failed"}, 503)


@app.post("/api/text")
async def text(req: Request):
    b = await req.body()
    if len(b) > 400_000: return JSONResponse({"code": "too_big"}, 413)
    try: q = json.loads(b); t = q["text"]; assert isinstance(t, str)
    except (ValueError, KeyError, TypeError, AssertionError): return JSONResponse({"code": "failed"}, 400)
    return {"text": "\n".join(map(to_krutidev if q.get("to") == "krutidev" else to_unicode, t.replace("\r", "").split("\n")))}


async def run(data):
    p = await asyncio.create_subprocess_exec(sys.executable, "-m", "engine.cli", str(MAX_PAGES), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, cwd=HERE.parent)
    try: out, _ = await asyncio.wait_for(p.communicate(data), WAIT)
    except asyncio.TimeoutError: return {"ok": False, "code": "too_slow"}, b""
    finally:
        if p.returncode is None: p.kill(); await p.wait()
    if len(out) < 4: return {"ok": False, "code": "too_big" if p.returncode else "failed"}, b""
    n = struct.unpack(">I", out[:4])[0]; info = json.loads(out[4:4 + n])
    if info.get("kind"): print("conversion failed:", info["kind"], file=sys.stderr, flush=True)  # the kind of error only, nothing from the file
    return info, out[4 + n:]


@app.post("/api/stream")
async def stream(req: Request, file: UploadFile):
    """The same as /api/convert, but sends a space every few seconds while working: networks drop connections that stay silent.
    Then one line of JSON (status, report) and the Word file."""
    vid = visitor(req) or secrets.token_hex(16); job = asyncio.ensure_future(answer(req, file, await file.read(MAX_MB * 1024 * 1024 + 1), vid))
    async def beat():
        try:
            while not (await asyncio.wait({job}, timeout=4))[0]: yield b" "
            r = job.result(); ok = r.status_code == 200
            yield (json.dumps({"status": 200, "report": json.loads(r.headers["x-report"])} if ok else {"status": r.status_code, **json.loads(r.body)}) + "\n").encode()
            if ok:
                async for part in r.body_iterator: yield part
        except Exception: yield b'{"status": 500, "code": "failed"}\n'
        finally: job.cancel()
    r = StreamingResponse(beat(), media_type="application/octet-stream", headers={"X-Accel-Buffering": "no"}); remember(r, vid); return r


@app.post("/api/convert")
async def convert(req: Request, file: UploadFile): return await answer(req, file, await file.read(MAX_MB * 1024 * 1024 + 1), visitor(req) or secrets.token_hex(16))


async def answer(req, file, data, vid):
    global waiting
    site = req.headers.get("sec-fetch-site")
    if site and site not in ("same-origin", "none"): return JSONResponse({"code": "failed"}, 403)
    ip = ip_of(req); used = req.cookies.get("used")
    def no(code, status, **x): r = JSONResponse({"code": code, **x}, status); remember(r, vid); return r
    if len(data) > MAX_MB * 1024 * 1024: return no("too_big", 413)
    if b"%PDF" not in data[:1024] and not is_photo(data): return no("not_pdf", 415)
    if waiting >= 12: return no("busy", 503)
    # a browser without our cookie yet is counted against its network, so clearing cookies is not endless
    today = P.day(); paid = await asyncio.to_thread(holder, req, passes.take); ticket = None if paid is not None else quota.take(vid, ip, used)
    if paid is None and not ticket: return no("limit", 429)
    done = False; waiting += 1
    try:
        try: await asyncio.wait_for(busy.acquire(), QUEUE)
        except asyncio.TimeoutError: return no("busy", 503)
        try: info, doc = await run(data)
        finally: busy.release()
        done = info["ok"]
    finally:
        waiting -= 1
        if not done and ticket: quota.give_back(ticket)
        elif not done: await asyncio.to_thread(holder, req, lambda code, _: passes.give_back(code, today))
    if not done: return no(info["code"], 422, pages=info.get("pages"), limit=MAX_PAGES)
    if "nocount" not in req.cookies: await asyncio.to_thread(tally.get, "documents")  # our own tests send this cookie
    base = re.sub(r"\.(pdf|jpe?g|png|webp)$", "", pathlib.PurePath(file.filename or "document.pdf").name, flags=re.I)[:80] or "document"
    r = StreamingResponse((doc[i:i + 65536] for i in range(0, len(doc), 65536)), media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")  # in pieces: some hosts cap the size of an answer sent whole
    r.headers["Content-Disposition"] = "attachment; filename=\"converted.docx\"; filename*=UTF-8''" + urllib.parse.quote(base + ".docx")
    r.headers["X-Report"] = json.dumps({"pages": info["pages"], "fixed": info["fixed"], "read": info["read"], "mended": info["mended"], "warnings": info["warnings"], "left": quota.left(vid, ip) if paid is None else paid})
    remember(r, vid, quota.note(vid)); return r


@app.api_route("/{path:path}", methods=["GET", "HEAD"], response_class=HTMLResponse)
def page(req: Request, path: str):
    lang, slug = ("hi", path[3:]) if path == "hi" or path.startswith("hi/") else ("en", path)
    if path.endswith("/") and (slug or lang == "hi"): return RedirectResponse("/" + path.rstrip("/").lstrip("/"), 301)
    if slug in PAGES or slug in LEGAL and lang == "en": return show(req, slug, lang)
    return HTMLResponse(view.get_template("404.html").render(name=NAME, v=VERSION), 404)
