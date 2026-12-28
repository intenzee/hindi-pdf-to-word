"""Scanned pages must look retyped: no pasted strips, no junk, real tables, figures never changed quietly."""
import io, pathlib, re
import cv2, numpy as np, pytest
from docx import Document
from docx.oxml.ns import qn
from PIL import Image
from engine import layout, ocr, scan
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
    usual = int(order[1].styles.element.find(".//" + qn("w:docDefaults") + "//" + qn("w:sz")).get(qn("w:val"))) / 2; sizes = {r.font.size.pt if r.font.size else usual for p in ps[1:] for r in p.runs if r.text.strip()}; assert len(sizes) <= 2 and 9 <= min(sizes) <= max(sizes) <= 15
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


def test_punch_hole_goes_but_letters_near_the_edge_stay():
    im = np.full((1700, 1200, 3), 255, np.uint8); cv2.circle(im, (80, 90), 22, (60, 60, 60), -1)
    for i in range(8): cv2.putText(im, "HRBM"[i % 4], (400 + 32 * i, 120), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0, 0, 0), 9)
    ink = scan._clean(Image.fromarray(im), 2)[..., 0] < 128
    assert not ink[60:120, 50:110].any() and ink[80:130, 390:660].sum() > .9 * (im[80:130, 390:660, 0] < 128).sum()


def test_misread_list_number_is_corrected_by_its_neighbours():
    seg = lambda t: scan.layout.Seg(0, 9, 0, 9, [scan.layout.Span(t + " शब्द", 9)])
    s = [seg(t) for t in ("10.", "14.", "12,", "13.")]; scan._serials(s); assert [q.spans[0].text.split()[0] for q in s] == ["10.", "11.", "12,", "13."]
    s = [seg(t) for t in ("10.", "20.", "30.")]; scan._serials(s); assert s[1].spans[0].text.startswith("20.")


def test_dotted_blank_is_found():
    g = _page()
    for x in range(100, 400, 8): g[200:203, x:x + 3] = 0
    (x, _, w), = scan._dots(g, 2); assert abs(x - 50) < 2 and abs(w - 148) < 5 and (g == 255).all()


@needs_reader
def test_reader_out_of_time_keeps_the_page_as_a_picture(monkeypatch):
    monkeypatch.setattr(ocr, "LIMIT", .05); r = convert((HERE / "scan_strips.pdf").read_bytes())
    assert r.warnings == [dict(code="slow", pages=[1])] and r.read_pages == [] and len(Document(io.BytesIO(r.docx)).inline_shapes) == 1


def test_dense_page_is_cut_at_its_gutters():
    g = _page(1200, 900)
    for x in (60, 480):
        for y in range(60, 1100, 24):
            for w in range(0, 360, 60): g[y:y + 12, x + w:x + w + 48] = 0
    boxes = scan._pieces(g, 2); assert len(boxes) >= 2 and all(b[2] <= 226 or b[0] >= 205 for b in boxes)
    assert sum((g[int(b[1] * 2):int(b[3] * 2), int(b[0] * 2):int(b[2] * 2)] == 0).sum() for b in boxes) == (g == 0).sum()


def test_list_numbers_change_only_on_proof():
    def run(*texts):
        segs = [layout.Seg(50, 200, 100 + 20 * n, 12, [layout.Span(t, 12, False)]) for n, t in enumerate(texts)]; scan._serials(segs); return [s.spans[0].text for s in segs]
    assert run("10. a", "14. b", "12. c") == ["10. a", "11. b", "12. c"]
    assert run("5. a", "6. b", "8. c") == ["5. a", "6. b", "8. c"]  # the 7 was not read: 8 stays 8
    assert run("1. a", "2. b", "3. c", "1. d", "2. e") == ["1. a", "2. b", "3. c", "1. d", "2. e"]
    assert run("(i) a", "(11) b", "(iii) c", "(iv) d") == ["(i) a", "(ii) b", "(iii) c", "(iv) d"]
    assert run("(10) a", "(11) b", "(12) c") == ["(10) a", "(11) b", "(12) c"]


@needs_reader
def test_bold_run_ins_and_second_reading(order):
    runs = [r for p in [p for p in order[1].paragraphs if p.text.strip()][1:] for r in p.runs if r.text.strip()]; bold = " ".join(r.text.strip() for r in runs if r.bold)
    assert "नियम-4 उपनियम-1" in bold and "नियम-4 उपनियम-2" in bold and len(bold.split()) <= 6
    text = " ".join(p.text for p in order[1].paragraphs); assert text.count("टी0 सी0") == 2 and "मुल्यांकन" not in text and not re.search("[A-Za-z]{2}", text)
    sure = " ".join(r.text.strip() for r in runs if not r.font.highlight_color); assert "उ0प्र0" in sure and "495/" in sure and "/94-" in sure
    assert all(r.font.highlight_color for r in runs if re.search(r"\d[क-ह]-", r.text))  # 7र- is a misreading of 7-: marked, not guessed


def test_two_readings_are_compared():
    row = lambda *v: [(t, 50 + 40 * n, 100, 34, 12, c, "a") for n, (t, c) in enumerate(v)]; page = np.full((400, 1200), 255, np.uint8)
    one = row(("दिनांक", 95), ("Ho", 72), ("2015", 90), ("495/", 53), ("के", 95), ("AT", 80), ("302", 95), ("में", 95), ("निम्न", 95)); two = row(("दिनांक", 95), ("सी0", 90), ("205", 0), ("495/", 40), ("के", 95), ("", 0), ("802", 90), ("में", 95), ("निम्न", 95))
    got = [(w[0], w[5]) for w in scan._second(one, page, 2, [w for w in two if w[0]])]
    assert [t for t, _ in got] == ["दिनांक", "सी0", "2015", "495/", "के", "AT", "302", "में", "निम्न"]  # figures are never replaced
    sure = dict(got); assert sure["2015"] == 90 and sure["495/"] >= 60 and sure["AT"] < 35 and sure["302"] < 60


def test_old_figures_and_latin_scraps_are_marked():
    row = lambda y, *v: [(t, 50 + 60 * n, y, 50, 12, c, f"r{y}") for n, (t, c) in enumerate(v)]; page = np.full((900, 1400), 255, np.uint8)
    ws = row(100, ("(9)", 95), ("नियम", 95), ("२५", 95)) + row(130, ("(२)", 95), ("के", 95), ("१०", 95)) + row(160, ("Bel", 80), ("Tad", 70), ("अधीन", 95), ("भूमि", 95), ("का", 95)) + row(190, *[("मूल्य", 95)] * 8) + row(220, *[("दर", 95)] * 8)
    got = scan._second(ws, page, 2, [w for w in ws if w[0] not in ("(9)", "Bel", "Tad")]); sure = {w[0]: w[5] for w in got}
    assert sure["(9)"] < 60 and sure["Bel"] < 35 and sure["Tad"] < 35 and sure["(२)"] > 60  # 9 for १ is the classic slip


def test_line_with_equal_space_in_its_cell_is_centred():
    from engine import scan_blocks as B
    one = lambda x0, x1: B.blocks([layout.Seg(x0, x1, 20, 12, [layout.Span("63000", 12)])], [], (0, 0, 100, 30), 1)[0].align
    assert one(12, 88) == "center" and one(5, 95) == "left" and one(5, 60) == "left"


@needs_reader
def test_typed_heading_over_a_pasted_scan_is_read():
    import pypdfium2 as pdfium
    page = pdfium.PdfDocument((HERE / "scan_strips.pdf").read_bytes())[0].render(scale=3).to_pil().convert("RGB"); w, h = page.size
    b = io.BytesIO(); page.crop((0, 0, w, int(h * .62))).save(b, "JPEG", quality=92)
    head = "Office of the Registrar, Lucknow"; art = io.BytesIO(b.getvalue()); im = Image.open(art)
    stream = f"q 560 0 0 {560 * im.height / im.width:.0f} 18 60 cm /I Do Q BT /F 14 Tf 60 800 Td ({head}) Tj ET".encode(); objs = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>", b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents 4 0 R/Resources<</Font<</F 5 0 R>>/XObject<</I 6 0 R>>>>>>",
        b"<</Length %d>>\nstream\n%s\nendstream" % (len(stream), stream), b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>", b"<</Type/XObject/Subtype/Image/Width %d/Height %d/ColorSpace/DeviceRGB/BitsPerComponent 8/Filter/DCTDecode/Length %d>>\nstream\n%s\nendstream" % (im.width, im.height, len(b.getvalue()), b.getvalue())]
    out, at = b"%PDF-1.4\n", []
    for n, o in enumerate(objs, 1): at.append(len(out)); out += b"%d 0 obj\n" % n + o + b"\nendobj\n"
    x = len(out); out += b"xref\n0 7\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % v for v in at) + b"trailer<</Size 7/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % x
    r = convert(out); text = "\n".join(p.text for p in Document(io.BytesIO(r.docx)).paragraphs)
    assert r.read_pages == [1] and "Registrar" in text and "मूल्यांकन" in text and "28.05.2013" in text


def _drawn_table(shade=200, rows=30):
    """A ruled page-high table with a shaded header, drawn at 200 dots an inch; one header cell has scrawl and an emblem"""
    k = 200 / 72; W, H = int(595 * k), int(842 * k); a = np.full((H, W, 3), 245, np.uint8); x = [int(v * k) for v in (60, 200, 340, 540)]; y = [int(v * k) for v in [50, 110] + [110 + 22 * i for i in range(1, rows + 1)]]
    a[y[0]:y[1], x[0]:x[-1]] = shade
    for v in x: a[y[0]:y[-1], v - 2:v + 2] = 20
    for v in y: a[v - 2:v + 2, x[0]:x[-1]] = 20
    put = lambda t, i, j: cv2.putText(a, t, (x[j] + 30, y[i] + int(17 * k)), cv2.FONT_HERSHEY_DUPLEX, 1.15, (20, 20, 20), 2, cv2.LINE_AA)
    for j, t in enumerate(("Village", "Area")): put(t, 0, j)
    pts = np.array([[x[2] + 40 + 9 * i, y[0] + 30 + int(12 * np.sin(i * 1.7) + 9 * np.cos(i * 2.9))] for i in range(22)], np.int32); cv2.polylines(a, [pts], False, (20, 20, 20), 3, cv2.LINE_AA)
    c = (x[3] - 130, (y[0] + y[1]) // 2); cv2.circle(a, c, 60, (20, 20, 20), 5); cv2.circle(a, c, 38, (20, 20, 20), 9); cv2.line(a, (c[0] - 38, c[1]), (c[0] + 38, c[1]), (20, 20, 20), 7)
    for i in range(1, rows + 1): put(f"UP0{1350 + i}", i, 0); put(f"{i}.25", i, 1)
    return Image.fromarray(a), k


def test_shaded_header_survives_the_clean_up():
    im, k = _drawn_table(); shades = []; scan._clean(im, k, shades); assert len(shades) == 1
    x0, y0, x1, y1 = (v / k for v in shades[0][:4]); assert abs(x0 - 60) < 12 and abs(y0 - 50) < 12 and abs(x1 - 540) < 12 and abs(y1 - 110) < 12
    plain, k = _drawn_table(shade=245); shades = []; scan._clean(plain, k, shades); assert not shades


@needs_reader
def test_page_high_table_keeps_its_letters_and_loses_nothing():
    from engine import word
    im, k = _drawn_table(); bs, ws, sure = scan.read(im, k); t = next(b for b in bs if isinstance(b, layout.Table)); assert len(t.rows) == 31 and t.rows[0][0][3]
    held = [b for b in bs if isinstance(b, layout.Picture)]; assert any(p.front and p.x0 > 440 and p.h > 30 for p in held)  # the emblem lies over the shading
    assert any(p.front and p.x0 < 420 for p in held) or any(w[2] < 90 and 340 < w[1] < 430 and w[5] < 60 for w in ws)  # scrawl: kept as a picture or marked as doubtful, never just gone
    size = lambda: [s.size for r in t.rows for c in r if c for p in c[0] for l in p.lines for g in l.segs for s in g.spans]; before = size()
    word.LOG = []
    try: word._stack([t], 480, 50); first = sum(t.tall); word._stack([t], 480, 50)
    finally: word.LOG = None
    assert abs(sum(t.tall) - first) < 1 and first < 760 and size() == before  # measured twice, the same height


def test_neat_header_is_not_taken_for_handwriting():
    w = lambda t, x, h, sure: (t, x, 60, 40, h, sure, ("1", "1", "1")); from types import SimpleNamespace as N
    ws = [w("ग्राउण्ड", 10, 15, 81), w("ट्रूथिंग", 55, 14, 84), w("xq", 210, 15, 20), w("zzk", 250, 15, 25)]; tab = N(cells=[(0, 50, 200, 90), (200, 50, 400, 90)])
    assert [[v[0] for v in r] for r in scan._scrawl(ws, 9, [tab])] == [["xq", "zzk"]]


def test_figure_that_breaks_a_list_is_marked():
    num = [100079 + 137 * i for i in range(30)]; txt = [f"{n}," for n in num]; txt[7] = "2904609,"; txt[13] = "695809,"  # one letter too many; out of order
    ws = [(t, 10 + 45 * (i % 5), 20 + 14 * (i // 5) + (i % 3) * .4, 40, 9, 95, ("1", "1", str(i // 5))) for i, t in enumerate(txt)]
    assert [i for i, w in enumerate(scan._listed([], ws, 9)) if w[5] < 60] == [7, 13] and [w[0] for w in scan._listed([], ws, 9)] == txt
    mixed = [(str(7 ** (i % 6 + 3)), 10 + 45 * (i % 5), 20 + 14 * (i // 5), 40, 9, 95, ("1", "1", str(i // 5))) for i in range(30)]; assert scan._listed([], mixed, 9) == mixed  # ordinary figures are left alone


@needs_reader
def test_no_time_left_to_find_the_way_up_still_gives_a_file(monkeypatch):
    def late(image): raise ocr.TooSlow
    monkeypatch.setattr(scan, "turned", late); r = convert((HERE / "scan_strips.pdf").read_bytes())
    assert r.warnings == [dict(code="slow", pages=[1])] and len(Document(io.BytesIO(r.docx)).inline_shapes) == 1
