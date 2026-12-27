import io, pathlib, zipfile, docx, pytest
from engine.convert import CannotConvert, convert
from engine import legacy, ocr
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
