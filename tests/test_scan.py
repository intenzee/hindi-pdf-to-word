"""Scanned pages must look retyped: no pasted strips, no junk, real tables, figures never changed quietly."""
import io, pathlib, re
import cv2, numpy as np, pytest
from docx import Document
from docx.oxml.ns import qn
from PIL import Image
from engine import ocr, scan
from engine.convert import convert

HERE = pathlib.Path(__file__).parent / "samples"
needs_reader = pytest.mark.skipif(not ocr.ready(), reason="needs tesseract and its models")


@pytest.fixture(scope="module")
def order():
    r = convert((HERE / "scan_strips.pdf").read_bytes()); return r, Document(io.BytesIO(r.docx))


@needs_reader
def test_scan_made_of_strips(order):
    r, d = order; text = "\n".join(p.text for p in d.paragraphs)
    assert r.pages == 1 and r.read_pages == [1] and len(d.sections) == 1
    for date in ("28.05.2013", "01.12.2015", "01.08.2025", "04.06.2026"): assert date in text
    assert not re.search(r"\bbe\b|\bWN\b", text)  # signatures once came out as words


@needs_reader
def test_strips_are_not_pasted_but_signatures_are_kept(order):
    page = order[1].sections[0].page_width; pics = order[1].element.body.findall(".//" + qn("wp:extent"))
    assert 1 <= len(pics) <= 5 and all(int(p.get("cx")) < .3 * page for p in pics)
    assert not order[1].inline_shapes  # pinned to the page, so they cannot push the text


@needs_reader
def test_title_and_paragraphs(order):
    ps = [p for p in order[1].paragraphs if p.text.strip()]; title = ps[0]
    assert title.alignment == 1 and any(r.bold for r in title.runs) and any(r.underline for r in title.runs)
    assert 4 <= len(ps) <= 9 and max(len(p.text) for p in ps) > 300  # whole paragraphs, not single lines
    sizes = {r.font.size.pt for p in ps[1:] for r in p.runs if r.font.size}; assert len(sizes) <= 2 and 9 <= min(sizes) <= max(sizes) <= 15
    runs = [r for p in ps for r in p.runs if r.text.strip()]; assert sum(len(r.text.split()) for r in runs if r.font.highlight_color) < .03 * sum(len(r.text.split()) for r in runs)


@needs_reader
def test_ruled_table_becomes_a_word_table():
    r = convert((HERE / "scan_table.pdf").read_bytes()); d = Document(io.BytesIO(r.docx)); assert d.tables
    t = max(d.tables, key=lambda t: len(t._cells)); cells = {c.text.strip() for c in t._cells}
    assert len(t.rows) >= 18 and {"63000", "35000", "16800", "187", "826", "228"} <= cells


def _page(h=900, w=700): return np.full((h, w), 255, np.uint8)


def test_table_lines_and_letter_headline():
    g = _page()
    for y in (100, 200, 300): g[y:y + 3, 50:650] = 0
    for x in (50, 350, 647): g[100:303, x:x + 3] = 0
    hs, vs = ([b for b, _ in q] for q in scan._lines(g, 2)); assert len(hs) == 3 and len(vs) == 3
    (t,) = scan._tables(hs, vs, g.shape, 2); assert len(t.cells) == 4
    word = _page(); word[400:404, 100:260] = 0
    for x in range(105, 255, 14): word[404:430, x:x + 4] = 0
    assert scan._lines(word, 2) == [[], []]  # the bar joining Hindi letters is not a drawn line


def test_faint_broken_line_is_joined():
    g = _page()
    for x in range(50, 640, 100): g[200 + x // 200:203 + x // 200, x:x + 88] = 170
    assert len(scan._lines(g, 2)[0]) == 1


def test_word_fixes():
    row = lambda *t: [(w, 10 + 40 * i, 10, 30, 12, 90, "a") for i, w in enumerate(t)]
    assert [w[0] for w in scan._tidy(row("गई", "थी", "|"))] == ["गई", "थी।"]
    assert [w[0] for w in scan._tidy(row("थी।", "|", "1-...", "495,/"))] == ["थी।", "1-", "495/"]


def test_page_is_covered_by_strips():
    class P: width = 600; height = 800; images = [dict(x0=20, x1=580, top=i * 32, bottom=i * 32 + 32) for i in range(25)]
    assert scan.covered(P) > .85
