import io, json, pathlib, re, docx, pytest
from fastapi.testclient import TestClient
from web import app as A
from web.content import LEGAL, PAGES
from web.quota import Quota
S = pathlib.Path(__file__).parent / "samples"
@pytest.fixture
def web(monkeypatch): monkeypatch.setattr(A, "quota", Quota(":memory:", "test")); return TestClient(A.app)
def send(web, name, data=None): return web.post("/api/convert", files={"file": (name, data if data is not None else (S / name).read_bytes(), "application/pdf")})

def test_every_page(web):
    titles = set()
    for lang in ("", "/hi"):
        for s in PAGES:
            r = web.get(f"{lang}/{s}".rstrip("/") or "/"); h = r.text; assert r.status_code == 200 and h.count("<h1>") == 1
            t = re.search("<title>(.*?)</title>", h)[1]; assert t not in titles; titles.add(t)
            assert 'hreflang="hi"' in h and 'rel="canonical"' in h; json.loads(re.search(r'ld\+json">(.*?)</script>', h, re.S)[1])
    for s in LEGAL: assert web.get("/" + s).status_code == 200
    assert web.get("/nope").status_code == 404 and web.get("/hi/privacy").status_code == 404
    r = web.get("/hi/", follow_redirects=False); assert r.status_code == 301 and r.headers["location"] == "/hi"
    assert web.get("//evil.com/", follow_redirects=False).headers.get("location", "/x")[1] != "/"
    assert web.get("/sitemap.xml").text.count("<loc>") == len(PAGES) * 2 + len(LEGAL) and "Disallow: /" in web.get("/robots.txt").text

def test_convert_and_limit(web):
    for n in (2, 1, 0):
        r = send(web, "form.pdf"); assert r.status_code == 200 and json.loads(r.headers["x-report"])["left"] == n
    assert "प्रमाणित" in "".join(p.text for p in docx.Document(io.BytesIO(r.content)).paragraphs)
    r = send(web, "form.pdf"); assert (r.status_code, r.json()["code"]) == (429, "limit")

def test_failures_are_free(web, monkeypatch):
    monkeypatch.setenv("TESSDATA", "/none")
    for n, c in (("scan.pdf", "scan"), ("court.pdf", "damaged")): assert send(web, n).json()["code"] == c
    assert send(web, "x.pdf", b"hi").json()["code"] == "not_pdf" and send(web, "x.pdf", b"%PDF-1.4 junk").json()["code"] == "broken"
    assert web.get("/api/left").json()["left"] == 3

def test_network_cap(web, monkeypatch):
    import web.quota as Q
    monkeypatch.setattr(Q, "PER_NET", 2)
    for ok in (200, 200, 429): web.cookies.clear(); assert send(web, "form.pdf").status_code == ok

def test_count_follows_the_browser_to_another_copy():
    a, b = Quota(":memory:", "same key"), Quota(":memory:", "same key")
    a.take("v", "1.1.1.1"); a.take("v", "1.1.1.1"); note = a.note("v")
    assert b.left("v", "2.2.2.2") == 3 and b.left("v", "2.2.2.2", note) == 1 and b.left("other", "2.2.2.2", note) == 3
    assert b.left("v", "2.2.2.2", "0" + note[1:]) == 3 and b.left("v", "2.2.2.2", "junk") == 3  # a changed note counts for nothing
    assert b.take("v", "2.2.2.2", note) and not b.take("v", "2.2.2.2", note)


def test_text(web):
    assert web.post("/api/text", content=json.dumps({"text": "ea=ky;\nvr%"})).json()["text"] == "मंत्रालय\nअतः"
    assert web.post("/api/text", content="[]").status_code == 400
def test_other_sites_blocked(web): assert web.post("/api/convert", files={"file": ("a.pdf", b"%PDF")}, headers={"sec-fetch-site": "cross-site"}).status_code == 403

def test_big_uploads_refused_and_never_on_disk(web, monkeypatch):
    import tempfile
    monkeypatch.setattr(tempfile.SpooledTemporaryFile, "rollover", lambda self: pytest.fail("upload was written to disk"))
    assert send(web, "x.pdf", b"%PDF-1.4 " + b"0" * 9_000_000).json()["code"] in ("broken", "failed")
    assert send(web, "x.pdf", b"0" * 17_000_000).status_code == 413


def test_long_queue_says_busy_and_costs_nothing(web, monkeypatch):
    import asyncio
    from web import app as site
    monkeypatch.setattr(site, "QUEUE", .05); monkeypatch.setattr(site, "busy", asyncio.Semaphore(0))
    before = web.get("/api/left").json()["left"]; r = send(web, "x.pdf", b"%PDF-1.4 x")
    assert r.status_code == 503 and r.json()["code"] == "busy" and web.get("/api/left").json()["left"] == before


def test_stream_keeps_talking_then_gives_the_file(web, monkeypatch):
    import json
    from web import app as site
    r = web.post("/api/stream", files={"file": ("a.pdf", (S / "form.pdf").read_bytes(), "application/pdf")}); head, _, doc = r.content.partition(b"\n")
    assert r.status_code == 200 and json.loads(head)["report"]["pages"] == 1 and doc[:2] == b"PK"
    n = json.loads(head)["report"]["left"]; assert web.get("/api/left").json()["left"] == n
    r = web.post("/api/stream", files={"file": ("a.pdf", b"hello", "application/pdf")}); assert json.loads(r.content) == {"status": 415, "code": "not_pdf"}
    assert web.get("/api/left").json()["left"] == n


def test_google_can_check_the_owner(web):
    r = web.get("/google91e6bb2f288e2b61.html"); assert r.status_code == 200 and r.text == "google-site-verification: google91e6bb2f288e2b61.html"


class Store:
    """Stands in for the Redis store"""
    def __init__(self): self.n, self.z = {}, {}
    def __call__(self, *commands): return [getattr(self, c[0])(*c[1:]) for c in commands]
    def INCR(self, k): self.n[k] = int(self.n.get(k, 0)) + 1; return self.n[k]
    def DECR(self, k): self.n[k] = int(self.n.get(k, 0)) - 1; return self.n[k]
    def EXPIRE(self, k, s): return 1
    def GET(self, k): return None if k not in self.n else str(self.n[k])
    def MGET(self, *ks): return [self.GET(k) for k in ks]
    def SET(self, k, v, *o):
        if "NX" in o and k in self.n: return None
        self.n[k] = v; return "OK"
    def ZADD(self, k, score, m): self.z.setdefault(k, {})[m] = score; return 1
    def ZREVRANGE(self, k, a, b): return sorted(self.z.get(k, {}), key=self.z.get(k, {}).get, reverse=True)[a:b + 1]


def test_totals_count_each_browser_once_and_each_finished_file(web, monkeypatch):
    t = A.Tally("https://store", "x"); store = Store(); monkeypatch.setattr(t, "_call", store); monkeypatch.setattr(A, "tally", t); monkeypatch.setattr(A, "greeted", {})
    for _ in range(3): assert web.post("/api/visit").json() == {"visitors": 1, "documents": 0}
    send(web, "form.pdf"); send(web, "x.pdf", b"%PDF-1.4 junk"); assert web.post("/api/visit").json() == {"visitors": 1, "documents": 1}
    other = TestClient(A.app); assert other.post("/api/visit").json()["visitors"] == 2 and other.cookies["seen"] == "1"
    for _ in range(60): TestClient(A.app).post("/api/visit")
    assert store.n["total:visitors"] == 50  # one network cannot pump the number up
    quiet = TestClient(A.app, cookies={"nocount": "1"}); quiet.post("/api/visit"); send(quiet, "form.pdf"); assert store.n == {"total:visitors": 50, "total:documents": 1}


def test_site_works_without_the_store(web, monkeypatch):
    assert A.Tally("", "").get("visitors") is None
    t = A.Tally("https://store", "x"); monkeypatch.setattr(t, "_call", lambda *c: 1 / 0); monkeypatch.setattr(A, "tally", t); monkeypatch.setattr(A, "greeted", {})
    assert web.post("/api/visit").json() == {} and send(web, "form.pdf").status_code == 200


def test_scan_page_shows_a_scan_and_the_rest_do_not(web):
    for lang in ("", "/hi"):
        h = web.get(lang + "/scanned-hindi-pdf-to-word").text; assert "scan-before.webp" in h and "scan-after.webp" in h and "other.webp" not in h
        assert "other.webp" in web.get(lang or "/").text
    for f in ("scan-before", "scan-after"): assert web.get(f"/static/{f}.webp").status_code == 200


KEY = {"X-Owner-Key": "k" * 24}


@pytest.fixture
def shop(web, monkeypatch):
    for k, v in dict(SELL=True, OWNER="k" * 24, passes=A.P.Passes(Store()), tries={}).items(): monkeypatch.setattr(A, k, v)
    monkeypatch.setattr(A.P, "UPI", "test@bank"); monkeypatch.setattr(A.P, "PAYEE", "Test Name"); return web


def test_nothing_is_sold_until_it_is_switched_on(web):
    assert web.get("/pass").status_code == web.get("/owner").status_code == web.post("/api/pass", content="{}").status_code == web.post("/api/owner", content="{}").status_code == 404 and "/pass" not in web.get("/").text and "buy a pass" not in web.get("/privacy").text


def test_pay_by_upi_convert_and_confirm(shop):
    h = shop.get("/pass").text; assert "<svg" in h and "upi://pay?pa=test%40bank" in h and "am=49.00" in h and 'href="/pass"' in shop.get("/").text and shop.get("/hi/pass").status_code == 200
    for bad in ("12345", "abcdefabcdef", ""): assert shop.post("/api/pass", json=dict(utr=bad)).status_code == 400
    A.tries.clear(); r = shop.post("/api/pass", json=dict(utr="412345678901", ref="AB12CD")).json(); assert r["state"] == "new"
    for n in (49, 48, 47, 46): assert json.loads(send(shop, "form.pdf").headers["x-report"])["left"] == n  # more than the 3 free ones
    assert send(shop, "x.pdf", b"%PDF-1.4 junk").status_code == 422 and shop.get("/api/left").json() == {"left": 46, "free": 3, "pass": True}  # a failure costs nothing
    assert TestClient(A.app).post("/api/pass", json=dict(utr="412345678901")).json()["code"] == "used"
    phone = TestClient(A.app); assert phone.post("/api/pass", json=dict(code=r["pass"])).status_code == 200 and phone.get("/api/left").json()["left"] == 46
    assert shop.post("/api/owner", json={}).status_code == 403 and shop.post("/api/owner", json={}, headers={"X-Owner-Key": "wrong"}).status_code == 403
    o = shop.post("/api/owner", json={}, headers=KEY).json()["orders"]; assert [(x["utr"], x["ref"], x["state"]) for x in o] == [("412345678901", "AB12CD", "new")]
    shop.post("/api/owner", json=dict(code=r["pass"], ok=True), headers=KEY); s = A.passes.state(r["pass"]); assert s["state"] == "paid" and 29 < (s["until"] - __import__("time").time()) / 86400 <= 30
    shop.post("/api/owner", json=dict(code=r["pass"], ok=False), headers=KEY); assert shop.post("/api/pass", json=dict(code=r["pass"])).json()["state"] == "ended" and shop.get("/api/left").json()["left"] == 3


def test_unconfirmed_pass_ends_after_a_day_and_guessing_is_limited(shop, monkeypatch):
    code = shop.post("/api/pass", json=dict(utr="412345678902")).json()["pass"]; now = A.P.time.time(); monkeypatch.setattr(A.P.time, "time", lambda: now + 90000); assert A.passes.state(code)["state"] == "ended"
    assert [TestClient(A.app).post("/api/pass", json=dict(code="0" * 16)).status_code for _ in range(21)][-1] == 429


def test_store_down_still_leaves_the_free_service(shop, monkeypatch):
    shop.post("/api/pass", json=dict(utr="412345678903")); monkeypatch.setattr(A.passes, "call", lambda *c: 1 / 0)
    assert send(shop, "form.pdf").status_code == 200 and shop.post("/api/pass", json=dict(utr="412345678904")).status_code == 503


def test_wanting_more_is_counted_once_per_browser(web, monkeypatch):
    t = A.Tally("https://store", "x"); monkeypatch.setattr(t, "_call", Store()); monkeypatch.setattr(A, "tally", t); monkeypatch.setattr(A, "tries", {})
    assert 'id="want"' in web.get("/").text and web.get("/api/want").json() == {"want": 0}
    for _ in range(3): assert web.post("/api/want", content="{}").status_code == 200
    TestClient(A.app).post("/api/want", content="{}"); TestClient(A.app, cookies={"nocount": "1"}).post("/api/want", content="{}"); assert web.get("/api/want").json() == {"want": 2}
    monkeypatch.setattr(t, "_call", lambda *c: 1 / 0); assert TestClient(A.app).post("/api/want", content="{}").status_code == 503


def test_every_page_links_to_the_maker(web):
    for p in ["/", "/hi", "/privacy", "/nope"] + ["/" + s for s in PAGES if s]: assert 'Made by <a href="https://tanmayroy.vercel.app" rel="author">Tanmoy Roy</a>' in web.get(p).text
