import io, pathlib, zipfile, docx, pytest
from engine.convert import CannotConvert, convert
from engine import layout, legacy, ocr
from engine.legacy import convert as convert_letters, font_kind, looks_damaged, to_unicode
S = pathlib.Path(__file__).parent / "samples"

@pytest.mark.parametrize("old,new", [
    ("vfrfjDr dykdkj ds uke", "अतिरिक्त कलाकार के नाम"), ("vkWMh'ku", "ऑडीशन"), ("dk;Zdkjh", "कार्यकारी"),
    ("izns”k", "प्रदेश"), ("d`f\"k", "कृषि"), ("ik=rk", "पात्रता"), ("f=dks.k", "त्रिकोण"), ("ea=ky;", "मंत्रालय"),
    ("fnukad% 20-07-2026", "दिनांक: 20.07.2026"), ("vr% nq%[k", "अतः दुःख"), ("fLFkfr", "स्थिति"), ("¼1½ ;g gSA", "(1) यह है।"),
    ("fo|ky;", "विद्यालय"), ("lafo/kku( vkSj", "संविधान; और"), ("\uf064\uf073", "के"),
    ("okÆ\"kd", "वार्षिक"), ("'kkWÇix", "शॉपिंग"), ("uÉlax", "नर्सिंग"), ("QtÊ", "फर्जी"), ("fu;qfä", "नियुक्ति"), ("ikBîØe", "पाठ्यक्रम"), ("lq„<+ dj", "सुदृढ़ कर"), ("dk;ks± dks", "कार्यों को"),
    ("(eSuqvy&3)", "(मैनुअल-3)"), ("gS( rFkk", "है; तथा"), ("izfl) O;fDr", "प्रसिद्ध व्यक्ति"), ("jk\"Vªh;", "राष्ट्रीय"), ("dqÙkk", "कुत्ता"), ("czãk", "ब्रह्मा"), ("fo}ku~", "विद्वान्"), ("lkeF;Z", "सामर्थ्य")])
def test_letters(old, new): assert to_unicode(old) == new

def test_letters_remember_where_they_came_from():
    s = "fuekZ.k"; t, at = convert_letters(s)
    assert t == "निर्माण" and len(at) == len(t) and s[at[0]] == "u" and s[at[1]] == "f" and s[at[2]] == "Z"

def test_fonts():
    assert font_kind("ABCDEF+KrutiDev010", "") == "legacy" and font_kind("DevLys-010", "") == "legacy"
    assert font_kind("F1", "eSa izekf.kr djrk gwa fd vkids }kjk vkosnu esa fn;s x;s gSa ds fy, dk") == "legacy"
    assert font_kind("F2", "This is to certify that the candidate has passed in the examination") == "plain"
    assert font_kind("Chanakya", "") == "old_other" and font_kind("Mangal", "यह हिंदी है") == "plain"

def test_damaged():
    assert looks_damaged("और प्रसतवादाी-रोशन सिवंह को नोक्टि पर अपना जवाब दााज नहीं रखल करन.का अविर कदाया गया। दाायर ककी गई")
    assert not looks_damaged("और प्रतिवादी को नोटिस पर अपना जवाब दाखिल करने का अवसर दिया गया। आपत्ति 25.5.1974 को दायर की गई थी और आदेश दिया गया।")

def _doc(name): r = convert((S / name).read_bytes()); return r, docx.Document(io.BytesIO(r.docx))
def test_form():
    r, d = _doc("form.pdf"); t = "\n".join(p.text for p in d.paragraphs)
    assert r.fixed_pages == 1 and "मैं प्रमाणित करता हूं कि मैंने आपके द्वारा आवेदन पत्र में" in t and "दल नेता के हस्ताक्षर____" in t
    assert "pgBorders" in d.element.xml and any(x.bold for p in d.paragraphs for x in p.runs)
def test_table():
    r, d = _doc("table.pdf"); assert len(d.tables) == 2 and "प्रतियोगी परीक्षा-2024" in "\n".join(p.text for p in d.paragraphs)
    assert [c.text for c in d.tables[0].rows[1].cells] == ["Gen. (UR)", "GEN.", "105.73", "20-02-1999"]
@pytest.mark.parametrize("name,code", [("scan.pdf", "scan"), ("court.pdf", "damaged")])
def test_refuses_without_reader(name, code, monkeypatch):
    monkeypatch.setattr("engine.ocr.ready", lambda: False)
    with pytest.raises(CannotConvert) as e: convert((S / name).read_bytes())
    assert e.value.code == code
def test_bad_files():
    for data, code in ((b"hello", "not_pdf"), (b"%PDF-1.4 rubbish", "broken"), (b"", "not_pdf")):
        with pytest.raises(CannotConvert) as e: convert(data)
        assert e.value.code == code
    with pytest.raises(CannotConvert) as e: convert((S / "form.pdf").read_bytes(), max_pages=0)
    assert e.value.code == "too_long"

@pytest.mark.skipif(not ocr.ready(), reason="Tesseract or its Hindi model is missing")
@pytest.mark.parametrize("name,has", [("court.pdf", "प्रतिवादी-रोशन सिंह को नोटिस पर अपना जवाब दाखिल करने का"), ("odd.pdf", "चुनौती")])
def test_wrong_letters_put_right(name, has):  # the shapes are exact, only their letters are lost: learned from the picture, places and sizes kept
    r, d = _doc(name); t = "\n".join(p.text for p in d.paragraphs) + "".join(c.text for x in d.tables for w in x.rows for c in w.cells)
    assert not r.read_pages and has in t and "प्रसतवादाी" not in t


def test_shapes_learn_their_letters():
    from engine import glyphs
    f = "F"; code = {"क": 1, "ा": 2, "म": 3, "न": 4, "ि": 5, "र": 6, "1": 7}; s = glyphs._Shapes()
    claim = {1: "क", 2: "प", 3: None, 4: "न", 5: "त", 6: "र", 7: "1"}  # the file's own claims: some lost, some false
    s.claim = {(f, n): t for n, t in claim.items()}; s.home = glyphs._homes(s.claim)
    words = ["काम", "नाम", "मकान", "नमक", "किनारा", "कमरा", "निकाम", "मान", "काका", "नाना1", "मिरा"]
    s.learn({(tuple((f, code[c.replace(glyphs.I, "ि")]) for c in glyphs._drawn(w, False)), w): 1 for w in words})
    assert {c: s.says((f, n))[0].replace(glyphs.I, "ि") for c, n in code.items()} == {c: c for c in code}

@pytest.mark.skipif(not ocr.ready(), reason="Tesseract or its Hindi model is missing")
def test_keeps_every_date():
    t = "\n".join(p.text for p in _doc("court.pdf")[1].paragraphs)
    for n in "25.5.1974 14.1.1980 8.4.1982 17.2.1984 1908 23.3.1984 30.3.1984 3.4.1984 24/1984 21.8.1984 17464/1984".split(): assert n in t, n


def test_signs_typed_out_of_order_or_twice():
    from engine.legacy import to_unicode, variant
    for old, new in (("lfoZl", "सर्विस"), ("dkfrZd", "कार्तिक"), ("fufeZr", "निर्मित"), ("LiksV~Zl", "स्पोर्ट्स"), ("vH;fFkZ;kssa", "अभ्यर्थियों"), ("[qkysxk", "खुलेगा"),
                     ("o\"kksZsZa", "वर्षों"), ("flapkbZZ", "सिंचाई"), ("dsk", "को"), ("izzeq[k", "प्रमुख")): assert to_unicode(old) == new
    # PDF makers disagree on the curly quotes: the width of the shape tells श from ष
    assert variant({"u": .492, "\u2019": .371})["\u2019"] == "'" and variant({"u": .492, "\u2019": .229})["\u2019"] == '"'


def test_other_old_fonts():
    """C-DAC's two layouts and Walkman-Chanakya, checked against words an independent reader saw on real pages."""
    def read(name, raw): m = legacy.own_codes(name, set(raw)); return legacy.to_unicode("".join(m.get(c, c) for c in raw))
    for raw, want in (("´ÖÆüÖ¸üÖÂ™Òü ¿ÖÖÃÖ®Ö", "महाराष्ट्र शासन"), ("×®ÖÙ´ÖŸÖ", "निर्मित"), ("Ûëú¦ü", "केंद्र"), ("¾ÖÂÖÖí", "वर्षों"), ("ÃÖÖò°™ü¾ÖêµÖ¸ü", "सॉफ्टवेयर"), ("²ÖÎÉ ²ÖÖÊ", "ब्रह्म बाह्य"), ("Ûú´Öá¤ü»Ö 19/7", "कर्मीदल 19/7")):
        assert read("ABCDEF+DVBWTTYogeshENNormal", raw) == want
    for raw, want in (("¨É½þÉ®úÉ¹]Åõ ¶ÉÉºÉxÉ", "महाराष्ट्र शासन"), ("ËEò´ÉÉ", "किंवा"), ("|Énù\u00cc\u00b6ÉiÉ", "प्रदर्शित"), ("+ÉìMÉº]õ 21", "ऑगस्ट २१")):
        assert read("DV-TTSurekh,Bold", raw) == want
    assert read("Walkman-Chanakya905Bold", "Hkkjr dk lafo/ku_ jk\"Vªèot fo#¼ ¹Lora=krkº") == "भारत का संविधान; राष्ट्रध्वज विरुद्ध [स्वतंत्रता]"
    assert legacy.own_codes("DVBWTTYogeshNormal", "Öž") is None and legacy.own_codes("Kruti Dev 010", "k") is False  # a letter nobody has checked: read the page instead


def test_isro_sample_is_now_text():
    r, d = _doc("isro.pdf"); assert not r.read_pages and "अंतरिक्ष" in d.element.xml


def _pdf(draw, page="", more=""):
    """A one-page file drawn with the given PDF commands; F1 Helvetica."""
    body = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>", f"<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]{page}/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>{more}>>>>".encode(),
            b"<</Length %d>>\nstream\n" % len(draw) + draw.encode() + b"\nendstream", b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica/Encoding/WinAnsiEncoding>>"]
    out, at = b"%PDF-1.4\n", []
    for i, o in enumerate(body): at.append(len(out)); out += b"%d 0 obj\n" % (i + 1) + o + b"\nendobj\n"
    x = len(out); return out + b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % a for a in at) + b"trailer<</Size 6/Root 1 0 R>>startxref\n%d\n%%%%EOF" % x


def _say(x, y, t, size=11, first=""): return f"BT {first} /F1 {size} Tf {x} {y} Td ({t}) Tj ET\n"
def _made(draw, **k): return zipfile.ZipFile(io.BytesIO(convert(_pdf(draw, **k)).docx)).read("word/document.xml").decode()


def test_shree_dev_letters():  # known answers, read off the printed pages
    f = lambda t: to_unicode("".join(legacy.SHREE.get(c, c) for c in t))
    for old, new in (("H$m`©", "कार्य"), ("CÎmrU©", "उत्तीर्ण"), ("{ejmWu", "शिक्षार्थी"), ("AÝVam©ï´>r¶", "अन्तर्राष्ट्रीय"), ("Ñ‹T>Vm", "दृढ़ता"), ("ì`{º$", "व्यक्ति"), ("Zht", "नहीं"), ("{dÚmÏ¶mªMm", "विद्यार्थ्यांचा")): assert f(old) == new, old
    assert legacy.own_codes("ABCDEF+SHREE-DEV-0702", "H$§") and legacy.own_codes("ABCDEF+SHREE-DEV-0702", "H$§\u2206") is None  # one letter nobody checked: leave the font to the reader
    assert not legacy._shree("The HR team spent H$ 40 on Q>A and other plain English words " * 5)


def test_a_figure_is_never_changed_quietly():
    from collections import Counter
    from engine import glyphs
    s = glyphs._Shapes(); s.home = {"F": "F"}; s.claim = {("F", 1): "3", ("F", 2): "4", ("F", 3): None, ("F", 4): None}
    s.votes = {("F", 1): Counter({"8": 9}), ("F", 2): Counter({"4": 1}), ("F", 3): Counter({"7": 3}), ("F", 4): Counter({"7": 9})}
    for n, sure in ((1, False), (2, True), (3, False), (4, True)):
        t, b = s.says(("F", n)); assert b == sure or t == s.claim["F", n], (n, t, b)


def test_print_colours():
    from engine.layout import _color, _inks
    from pdfminer.psparser import LIT
    assert _color((0, 0, 0, 1)) is None and _color((0, 0, 0, 0)) == "FFFFFF" and _color((1, .2, 0, 0)) == "0995DC"
    assert _inks([LIT("Separation"), LIT("All"), LIT("DeviceGray"), dict(FunctionType=2, C0=[1], C1=[0], N=1)]) == ("tint", ([1], [0]))  # no ink is white, not black


def test_right_edge_is_where_the_text_ends():  # a dozen short year headings once made a page 70 points wide
    draw = "".join(_say(80, 800 - 60 * i, 1960 + i) + _say(80, 780 - 60 * i, "This line tells what happened in that year, at some length and in plain words") for i in range(12)); x = _made(draw)
    left, right = (int(x.split(f'w:{k}="')[1].split('"')[0]) for k in ("left", "right")); assert left + right < 5500


def test_crop_box_spaced_letters_and_blanks():
    x = _made(_say(100, 700, "NOTICE BOARD", 14, "6 Tc") + _say(100, 650, "Name of the candidate as in the certificate " + "_" * 70, 11, "0 Tc") + _say(20, 30, "beyond"), page="/CropBox[60 60 595 842]")
    assert "beyond" not in x and "NOTICE BOARD" in x and "<w:spacing w:val=" in x and "certificate " + "_" * 20 in x and "<w:sz " not in x.split("Name of the candidate")[0].split("NOTICE BOARD")[1]


def test_a_poem_keeps_its_lines():
    lines = ["The river ran below the hill and sang", "a song of rain", "that every child who heard it learned at last", "and sang again", "until the river and the song were one long sound", "beside the plain"]
    from engine import metrics
    x = _made("".join(_say(297 - 5.5 * metrics.width(t, "Arial", False), 700 - 16 * i, t) for i, t in enumerate(lines))); assert all(f">{t}<" in x for t in lines)


def test_one_odd_page_does_not_lose_the_file(monkeypatch):
    f = next(p for p in sorted((pathlib.Path(__file__).parent / "samples").glob("*.pdf")) if "scan" not in p.name); real = layout.page_blocks
    def fails(page, *a, **k):
        if page.page_number == 1: raise IndexError
        return real(page, *a, **k)
    monkeypatch.setattr(layout, "page_blocks", fails); r = convert(f.read_bytes())
    assert dict(code="layout", pages=[1]) in r.warnings and len(r.docx) > 5000


def test_two_lines_in_one_place_one_without_a_colour(): assert layout._join([(10, 90, 50, 1, None), (10, 90, 50, 1, "FF0000")])


def test_raised_three_is_not_a_number():
    from engine import glyphs
    assert glyphs._figure("m³") is None and glyphs._figure("१२") == "12"


def test_strange_words_on_a_slide():
    assert legacy.strange("URN जनयेि होने के फाद print रे रे कपय ऩय स्लरक कये")
    assert not legacy.strange("राज्य लोक सेवा अभिकरण के पत्र के अनुसार जिले में केंद्र को पुनः संचालित करने हेतु")


def test_text_keeps_its_place_when_word_needs_fewer_lines():
    from engine import word
    from engine.layout import Line, Para, Seg, Span
    p = lambda y, *t: Para([Line([Seg(70, 520, y + 20 * i, 11, [Span(x, 11)])], y + 20 * i) for i, x in enumerate(t)], y=y, pitch=20, base=70, edge=520)
    a, b = p(100, "छोटा वाक्य", "यहाँ"), p(200, "नीचे")
    word._stack([a, b], 450, 80)
    assert a.n == 1 and abs(b.before - (b.top - a.top - a.n * a.pitch)) < .5


def test_header_wider_than_the_text_stays_on_one_line():
    from engine import word
    from engine.layout import Line, Para, Seg, Span
    b = Para([Line([Seg(70, 180, 50, 11, [Span("[2024:RJ-JP:31125]", 11)]), Seg(300, 310, 50, 11, [Span("6", 11)]), Seg(400, 520, 50, 11, [Span("[CW-11363/2024]", 11)])], 50)], y=50, pitch=16, base=70, edge=480, tabs=[230, 330])
    word._height(b, 410); assert b.n == 1 and not b.squeeze
    assert word._para(b, word.Out(docx.Document()), (0, 0), None, 6).right < -40


def test_unicode_to_krutidev_and_back():
    import re, unicodedata
    from engine.kruti import to_krutidev as k
    from engine.legacy import to_unicode as u
    assert k("राष्ट्रीय विद्यालय, हृदय कर्मों एवम् (हिन्दी) में।") == "jk\"Vªh; fo|ky;] ân; deksZa ,oe~ ¼fgUnh½ esaA"
    assert k("mail me at a.b@c.in पर") == "mail me at a.b@c.in ij"
    words = [w for w in (S.parent.parent / "engine/hindi_words.txt").read_text("utf8").split() if re.fullmatch("[\u0904-\u094d\u0901\u0902]+", w)]
    wrong = [w for w in words if u(k(w)) != unicodedata.normalize("NFC", w)]; assert len(words) > 10000 and len(wrong) < len(words) * .001, wrong[:20]


def test_photo_becomes_one_a4_page():
    from PIL import Image
    from engine.photo import as_pdf, is_photo
    import pypdfium2
    for kind in ("JPEG", "PNG", "WEBP"):
        b = io.BytesIO(); Image.new("RGB", (900, 1273), "white").save(b, kind); assert is_photo(b.getvalue())
        w, h = pypdfium2.PdfDocument(as_pdf(b.getvalue()))[0].get_size(); assert abs(h - 842) < 3 and abs(w - 595) < 3
    with pytest.raises(CannotConvert): as_pdf(b"\xff\xd8\xffjunk")


def test_desk_around_a_photographed_page_is_cut_away():
    from PIL import Image, ImageDraw
    from engine.photo import sheet
    desk = Image.new("RGB", (1500, 2000), (95, 75, 60)); ImageDraw.Draw(desk).polygon([(150, 120), (1330, 180), (1300, 1850), (110, 1790)], fill=(235, 235, 230)); page = sheet(desk)
    assert min(page.convert("L").getdata()) > 200 and 1150 < page.width < 1230 and 1640 < page.height < 1700
    whole = Image.new("RGB", (900, 1273), "white"); ImageDraw.Draw(whole).rectangle((100, 100, 800, 400), fill="black"); assert sheet(whole).size == whole.size
