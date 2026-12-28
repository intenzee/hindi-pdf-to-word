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
