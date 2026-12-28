"""Kruti Dev / DevLys text -> Unicode Hindi, and telling which fonts need it.

These fonts draw Hindi shapes on ordinary keyboard letters ("d" looks like क), so the
stored text is gibberish. One longest-match pass turns letters into Unicode, then the
signs typed out of spoken order (ि and the reph र्) are moved into place. Every step keeps
track of which letter each piece came from, so bold or colour that changes in mid-word survives.
"""
import functools, pathlib, re, unicodedata

I, IM, REPH = "\ue001", "\ue003", "\ue002"  # placeholders for "f" (ि), "Ç" (िं) and "Z" (र्) until they are moved

_TABLE = '''ñ ॰|å ०|ƒ १|„ २|… ३|† ४|‡ ५|ˆ ६|‰ ७|Š ८|‹ ९
¶+ फ़्|d+ क़|D+ क़्|[+k ख़|[+ ख़्|x+ ग़|X+ ग़्|T+ ज़्|t+ ज़|M+ ड़|<+ ढ़|Q+ फ़|;+ य़|j+ ऱ|u+ ऩ
Ùk त्त|Ù त्त्|Dr क्त|ä क्त|– दृ|— कृ|‟ कृ|é न्न|™ न्न्|=k त्रा|= त्र|f=k Iत्र|« त्र्|à ह्न|á ह्य|â हृ|ã ह्म|ºz ह्र|º ह्|í द्द|{k क्ष|{ क्ष्
Nî छ्य|Vî ट्य|Bî ठ्य|Mî ड्य|<î ढ्य|î ्य|¦ द्य|K ज्ञ|} द्व|J श्र|Vª ट्र|Mª ड्र|<ª ढ्र|Nª छ्र|ª ्र|Ø क्र|Ý फ्र|nzZ र्द्र|æ द्र|ç प्र|Á प्र|xz ग्र|# रु|: रू
v‚ ऑ|vkW ऑ|vks ओ|vkS औ|vk आ|v अ|b± ईं|Ã ई|bZ ई|b इ|m उ|Å ऊ|,s ऐ|, ए|_ ऋ
ô क्क|dz क्र|d क|Dk क|D क्|£ ख|[k ख|[ ख्|x ग|Xk ग|X ग्|Ä घ|?k घ|? घ्|³ ङ|p च|Pk च|P च्|N छ|t ज|Tk ज|T ज्|> झ|÷ झ्|¥ ञ
ê ट्ट|ë ट्ठ|V ट|B ठ|ì ड्ड|ï ड्ढ|M ड|< ढ|.k ण|. ण्|r त|Rk त|R त्|Fk थ|F थ्|) द्ध|n द|/k ध|èk ध|/ ध्|Ë ध्|è ध्|u न|Uk न|U न्
i प|Ik प|I प्|Q फ|¶ फ्|c ब|Ck ब|C ब्|Hk भ|H भ्|e म|Ek म|E म्|; य|¸ य्|j र|y ल|Yk ल|Y ल्|G ळ|o व|Ok व|O व्
'k श|' श्|“k श|“ श्|”k श|” श्|"k ष|" ष्|‘k ष|‘ ष्|’k ष|’ ष्|l स|Lk स|L स्|g ह
È ीं|z ्र|Ì द्द|Í ट्ट|Î ट्ठ|Ï ड्ड|Ñ कृ|Ò भ|Ó ्य|Ô ड्ढ|Ö झ्|Ük श|Ü श्
‚ ॉ|ks ो|kS ौ|kW ॉ|k ा|h ी|q ु|w ू|` ृ|s े|S ै|a ं|¡ ँ|% ः|W ॅ|~ ्|• ऽ|· ऽ|∙ ऽ|\\ ?|+ ़|^ ‘|* ’|Þ “|ß ”|¼ (|½ )|( ;|¿ {|À }|¾ =|A ।|- .|& -|µ –|Œ ॰|] ,|@ /'''
MAP = {}
for _part in _TABLE.replace("\n", "|").split("|"):
    _k, _v = _part.split(" ", 1)
    MAP[_k] = _v.replace("I", I)
MAP.update({"|": "द्य", "f": I, "Z": REPH, "±": REPH + "ं", "Æ": "र्" + I, "Ç": IM, "É": "र्" + IM, "Ê": "ी" + REPH, "\xa0": " ", "\xad": ".", "\ue004": ".", "\ue005": "", "\ue012": "”", "\ue010": "ध", "\ue011k": "त्र", "\ue011": "त्र्"})

# C-DAC's DV fonts (Yogesh, Surekh ...) in their two layouts. A letter is typed as its left part, then an upright (Ö or É), and
# wide letters end in a tail (ü ú ...) that says nothing. Each code below was read off its drawn shape; I = ि, R = र् typed after its letter.
_DVB = '''Ö ा|Û क|\x8d क|Œ क्|Ü ख्|\x8f ख्|Ý ग्|÷ ग्|‘ घ्|’ ङ|“ च्|” छ|• ज्|— झ्|™ ट|š ठ|› ड|œ ढ|Þ ण्|(cid:27) ण्|Ÿ त्|£ थ्|¤ द|¬ ध्|® न्|\xad न्|− न्|¯ प्|± फ|° फ्|² ब्|³ भ्|´ म्
µ य्|¶ ्य|¸ र|· ऱ्|» ल्|ô ळ|¾ व्|¿ श्|À श्|Â ष्|Ã स्|Æ ह|Å ह्|õ क्ष्|¡ त्र्|– ज्ञ्|Á श्र्|Ä स्र्|¢ त्त्|ª द्य|« द्व|¨ द्ध|§ द्द|¦ द्र|© द्म|¥ दृ|¼ ट्ट|ø ड्ड|¹ रु|º रू|Ê ह्य|É ह्म|Ç हृ|½ ट्ठ|˜ ञ्
† अ|‡ इ|ˆ उ|‰ ऊ|Š ऋ|‹ ए|× I|Ø Iं|Ù RI|Ú RIं|ß ी|à ीं|á ीR|ã ु|æ ू|è ू|é ृ|ê े|ë ें|ì ेR|í ेंR|î ै|ï ैं|ð ैR|ò ॅ|Ó ं|Ñ ँ|Ô R|Õ Rं|Ï ्र|Î ्र|Ò ्र|Ð ्र|ç ्रू|Ì ़|Í ़|Ë ्|„ ः|… ।'''
_DVT = '''É ा|E क|C क्|J ख्|M ग्|P घ्|R ङ|S च्|U छ|V ज्|Z झ्|] ट|` ठ|b ड|f ढ|h ण्|i त्|l थ्|n द|v ध्|x न्|{ प्|¡ फ|¤ ब्|¦ भ्|¨ म्|ª य्|¬ ्य|® र|\xad ऱ्|± ल्|³ ळ|´ व्|¶ श्|¹ ष्|º स्|½ ह
I क्ष्|j त्र्|¸ श्र्|k त्त्|t द्य|u द्व|r द्ध|G क्र|¯ रु|° रू|+ अ|< इ|= उ|B ए|Ê I|Î I|Ë Iं|Ì RI|Ò ी|Ó ीं|Ô ीR|Õ ींR|Ö ु|Ú ू|Þ ृ|ä े|å ें|æ ेR|è ै|ì ॅ|Æ ं|Ç R|Å ्र'''

# Shree-Dev and its copies (ITRFK-Dev7, many fonts without a name): क is H + a tail $, ट is Q + a tail >. Read off the drawn shapes of four files.
_SHREE = '''A अ|B इ|C उ|D ऊ|F ऋ|E ए|H क|I ख|J ग|K घ|M च|N छ|O ज|P झ|Q ट|R ठ|S ड|T ढ|U ण|V त|W थ|X द|Y ध|Z न|n प|\\ फ|~ ब|^ भ|_ म|‘ म|` य|¶ य|a र|b ल|i ळ|d व|e श|f ष|g स|h ह|j क्ष|ú क्ष|k ज्ञ|l श्र
Š क्|³ क्|» ख्|½ ग्|¿ घ्|À च्|Á ज्|Ê ण्|Ë त्|Ï थ्|Ü ध्|Ý न्|ß प्|â फ्|ã ब्|å म्|æ य्|ç ्य|è ऱ्|ë ल्|ù ळ्|ì व्|í श्|î ष्|ñ स्|û श्र्|ü श्च्|à प्र|Ì त्र|Ð द्र|ò स्र|ó स्त्र|Î त्त्|º क्त|¸ क्क|ƒ च्च|‚ ज्ज|á प्त|Þ न्न|„ ल्ल|Å ट्ट|Ç ठ्ठ|Ô द्द|Õ द्ध|Ø द्भ|Ú द्य|Û द्व|Ñ दृ|œ श्व
ï ष्ट|ð ष्ठ|÷ ह्म|ø ह्य|é रु|ê रू|m ा|{ I|p I|[ I|q Iं|r ी|s ी|t ीं|u ीR|w ु|þ ु|y ू|ÿ ू|¥ ृ|o े|| ें|} ेR|¡ ै|¢ ैं|£ ैR|° ॅ|§ ं|¨ ं|ª Rं|± ँ|© R|« ्र|´ ्र|— ्र|² ्|‹ ़|… ः|& ।|" ‘|' ’'''


def _dv(table, tails, same, base):
    """-> (the letters of a layout as private codes, what each code says)"""
    m = {k: v.replace("RI", "र्I").replace("Iं", IM).replace("R", REPH).replace("I", I) for k, v in (x.split(" ", 1) for x in re.split(r"\n|(?<! )\|(?! )|(?<=\S)\|(?=\| )", table))}
    m = {**{c: c for c in same + "0123456789"}, **dict.fromkeys(tails, ""), **m}
    return {k: chr(base + i) for i, k in enumerate(m)}, {chr(base + i): v for i, v in enumerate(m.values())}


DVB, _m1 = _dv(_DVB, "üúûýþ", "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz.,:;/()[]-+%_~<>\"?&=#@", 0xE100)
DVT, _m2 = _dv(_DVT, "ùúûüýþòóôõöø÷", ".,:;/()-|", 0xE200)
MAP.update(_m1); MAP.update(_m2)
MAP[DVT["|"]] = "प्र्"
SHREE, _m3 = _dv(_SHREE, "$>Ÿ", ".,:-()/?*!", 0xE400); MAP.update(_m3); MAP.update({SHREE["‹"] + SHREE[a]: b for a, b in (("S", "ड़"), ("T", "ढ़"))}); MAP["\ue328"] = "फ"
MAP.update({chr(0xE300 + i): "०१२३४५६७८९"[i] for i in range(10)})
# Walkman-Chanakya905 is Kruti Dev's layout with a few keys of its own, again read off the drawn shapes.
_WALKMAN = dict(zip("_¹º¶¸¼Ä×/=", [*map(chr, range(0xE320, 0xE328)), "\ue010", "\ue011"])); MAP.update(zip(_WALKMAN.values(), (";", "[", "]", "“", "”", "द्ध", "ङ", "ञ्")))
_WALKMAN_OK = set(map(chr, range(33, 127))) | set(_WALKMAN) | set("ÙªÑíèâñ")
# "f" + "=k" is त्रि, while a bare "=k" is त्रा
_KEYS = re.compile("|".join(sorted(map(re.escape, MAP), key=len, reverse=True)))

_C = "[\u0915-\u0939\u0958-\u095f]\u093c?"
_CL = f"(?:{_C}\u094d)*{_C}"
_SIGN = "[\u093e-\u094c\u0901\u0902\u0945]"
_SWAPS = [re.compile(p) for p in (
    f"([{I}{IM}])({_CL})",            # the sign ि is typed before its letter
    f"({_CL}[\u093e-\u094c\u0901\u0902\u0945{I}{IM}]*\u094d?)({REPH})",       # and र् after it
    "([\u0901\u0902])([\u093e-\u094c])",  # dot typed before the vowel sign
    "([\u093e-\u094c\u0901\u0902]+)(\u093c)", "([\u0941-\u0948])(\u094d\u0930)")]
_FIX = [("आॅ", "ऑ"), ("ाॅ", "ॉ"), ("अॉ", "ऑ"), ("अाे|आे", "ओ"), ("अाै|आै", "औ"), ("ाॅ", "ॉ"), ("ॉॅ", "ॉ"), ("अो", "ओ"), ("अौ", "औ"), ("अा", "आ"), ("ाे", "ो"), ("ाै", "ौ"), ("एे", "ऐ"), ("इर्", "ई"), ("र््र", "र्र"), ("ेा", "ो"), ("ैा", "ौ"), ("ाा", "ा"), ("ॅा", "ॉ"), ("ोे", "ो"), ("ौै", "ौ"), ("[ेै]ै|ैे", "ै"), ("‘‘", "“"), ("’’", "”")]
_HALF_LEG = re.compile("(?<=[\u0915-\u0939])\u094d([\u0941-\u0948\u0901\u0902]*)\u093e")  # a half letter + its upright, with a sign typed in between
_TWICE = re.compile("([\u0901\u0902\u0941-\u094d\u093c])\\1+")
# ":" and visarga share a key. Mid-word it is visarga; at a word's end only in words like these.
_VISARGA = re.compile("(?:^|[^\u0900-\u097f])(?:अत|प्रात|पुन|प्राय|क्रमश|स्वत|अंतत|अन्तत|मुख्यत|सामान्यत|विशेषत|पूर्णत|मूलत|संभवत|सम्भवत|अंशत|वस्तुत|अक्षरश|छ|नम|साधारणत|आंशिकत|फलत|शब्दश|कोटिश|शतश|शान्ति|शांति|अन्त|अंत|तप|दु|नि)$")


def _splice(t, ix, rx, make):
    """Rewrite each match with make(match) -> list of (piece, where it came from)."""
    out, at, end = [], [], 0
    for m in rx.finditer(t):
        out.append(t[end:m.start()]); at += ix[end:m.start()]; end = m.end()
        for piece, src in make(m): out.append(piece); at += src
    return "".join(out) + t[end:], at + ix[end:]


def convert(s: str):
    """-> (Unicode text, for each of its characters the position in s it came from)"""
    s = "".join(chr(ord(c) - 0xF000) if 0xF020 <= ord(c) <= 0xF0FF else c for c in s)  # symbol-encoded copies
    s = re.sub(r"(?<=[0-9])\.(?=[0-9\s]|$)", "\ue004", s)  # a real full stop after a number
    s = re.sub(r"(?<![^\s])\((?=[^\s()])([^()]{0,90}?)\)(?=[\s\]&A]|$)", lambda m: "¼" + m[1] + "½", s)  # fonts of this family that kept ordinary brackets
    s = re.sub("(?<=Z)([sSkhaqw~]*)Z|(?<=([zª]))[zª]", lambda m: (m[1] or "") + "\ue005", s)  # a stroke typed twice looks like one
    s = re.sub("\ue012(?=[A-Za-z;])", "'", s)  # before a letter it is half of श, not a closing quote
    s = re.sub("(?<=[A-Za-z~+])„(?=[A-Za-z<])", "–", s)
    t, ix = _splice(s, list(range(len(s))), _KEYS, lambda m: [(MAP[m[0]], [min(m.start() + i, m.end() - 1) for i in range(len(MAP[m[0]]))])])
    t, ix = settle(t, ix); t = list(t)
    for i, ch in enumerate(t):
        if ch == "ः" and not (i + 1 < len(t) and "\u0904" <= t[i + 1] <= "\u0939") and not _VISARGA.search("".join(t[max(0, i - 14):i])): t[i] = ":"
    return "".join(t), ix


def settle(t, ix):
    """Letters in the order they are drawn -> the order they are spoken. ix follows each letter's origin."""
    t, ix = _splice(t, ix, _HALF_LEG, lambda m: [(m[1], ix[m.start(1):m.end(1)])])
    for rx in _SWAPS: t, ix = _splice(t, ix, rx, lambda m: [(m[2], ix[m.start(2):m.end(2)]), (m[1], ix[m.start(1):m.end(1)])])
    t, ix = _splice(t, ix, re.compile(f"[{I}{IM}{REPH}]"), lambda m: [({I: "ि", IM: "िं", REPH: "र्"}[m[0]], [ix[m.start()]] * (1 if m[0] == I else 2))])
    t, ix = _splice(t, ix, _TWICE, lambda m: [(m[1], [ix[m.start()]])])
    t, ix = _splice(t, ix, _HALF_LEG, lambda m: [(m[1], ix[m.start(1):m.end(1)])])
    for a, b in _FIX: t, ix = _splice(t, ix, re.compile(a), lambda m: [(b, ix[m.start():m.start() + len(b)])])
    return t, ix


_OWN = re.compile(r"dvb?w?[-_ ]?tt[-_ ]?(?:yogesh|surekh)|walkman[-_ ]?chanakya", re.I)


def own_codes(name, letters):
    """For the fonts above: letter -> private code, or None when the file uses a letter nobody has checked. False for all other fonts."""
    n = name.split("+")[-1]
    if re.search(r"shree[-_ ]?dev|itrfk", n, re.I) or _shree(letters):
        table = {**SHREE, **({"’": "\ue328"} if re.search("itrfk", n, re.I) else {}), **({str(i): chr(0xE300 + i) for i in range(10)} if re.search("shree|itrfk", n, re.I) else {})}
        return None if any(t not in table for t in letters if t.strip()) else table
    if not _OWN.search(n): return False
    if n.lower().startswith("w"): return _WALKMAN if all(t in _WALKMAN_OK for t in letters if t.strip()) else None
    table = DVB if re.match("dvb", n, re.I) else DVT
    if any(t not in table for t in letters if t.strip()): return None
    return table if re.search("en(?![a-z])|en(?=normal|bold|italic)", n, re.I) else {**table, **{str(i): chr(0xE300 + i) for i in range(10)}}  # "EN" fonts draw 123, the others १२३


def variant(wide):
    """Sister fonts put a different shape on a few keys. The width of the shape tells: wide[letter] at size 1."""
    n = wide.get("u") or 0; r = lambda k: wide[k] / n if n and k in wide else None; out = {}
    if r("/") and r("/") > .9: out["/"] = "\ue010"  # a whole ध, not its half
    if r("=") and r("=") < .75: out["="] = "\ue011"  # half of त्र
    if r("(") and r(")") and r("(") > .5 and r(")") < .9: out.update({"(": "¼", ")": "½"})  # ordinary brackets
    for q in "‘’“”'\"":  # some PDF makers name the keys ' and " the other way round; श is wide, ष narrow
        w = wide.get(q, 0) / (n or .492)
        if w and (q not in "'\"" or .35 < w < 1.1): out[q] = "\ue012" if w > 1.5 else "'" if w > .61 else '"'
    return out


def to_unicode(s: str) -> str: return convert(s)[0]


_SUPPORTED = re.compile(r"kruti\s*-?dev|krutidev|k(?:ruti)?\s*dev\s*0?\d\d|devlys|dev\s*lys|kruti\s*pad", re.I)
_OTHER_OLD = re.compile(r"asees|anmol\s*lipi|gurbani|chanakya|shusha|shivaji|walkman|dvb|dv[-_ ]?tt|akruti|4c\s*gandhi|aps[-_ ]?dv|bhaskar|naidunia|agra\b|kundli|shree[-_ ]?dev|sdl[-_ ]?dev|yogesh|surekh|itrfk|mitra\d|patrika", re.I)
_ENGLISH = set("the of and to in is for on by with as be or this that are at from it was not an which shall will may no any all has have been under his her their such other date name if can also than more page yes who you your we".split())
_HINDI_WORDS = set("""जनवरी फरवरी मार्च अप्रैल मई जून जुलाई सितम्बर सितंबर अक्टूबर नवम्बर नवंबर दिसम्बर दिसंबर सोमवार मंगलवार बुधवार गुरुवार शुक्रवार शनिवार रविवार कुल प्रश्न क्या बताने कृपा अध्याय परिचय तालिका परिशिष्ट विधान सभा मंत्री श्री श्रीमती अध्यक्ष
के की में को से है का पर द्वारा किया एवं कि कर गया विभाग हेतु और लिए तथा दिनांक करने हैं तक एक भी जा राज्य अन्य आवश्यक सेवा रूप जाने संख्या सरकार होने यह गई ही पत्र इस ने
साथ दिया हुए नहीं जिला किये मुख्य स्तर वाले विभिन्न समय प्रदान हो आयोग या अनुसार सभी अतिरिक्त परीक्षा प्रदेश था करना विकास किए किसी गए करते उपलब्ध जारी अधिकारी प्राप्त
संबंधित उनके आदेश लोक आधार सचिव आयोजित अपने कार्य आवेदन उत्तर पदों गये इसके आर्थिक समस्त प्रति जो उक्त जिसमें प्रमाण अभ्यर्थियों इन चयन अन्तर्गत प्रस्तुत जाएगा नियम सूचना
शासन प्रकार जाता वर्ष कार्यों सुनिश्चित नियमों प्रमुख निर्धारित पूर्ण जाना होगा शिक्षा भूमि अधिनियम निर्माण तैयार अनिवार्य क्षेत्र थी पद प्रक्रिया कार्यालय नाम समिति कोई
रही सकता लागू माध्यम बाद राष्ट्रीय तहत संशोधन भारत करता ऐसे अवधि थे संलग्न अधिक संशोधित दिए सम्मिलित संबंध पत्रों अपनी निर्देश पूर्व वाली दी अभ्यर्थी महिला विज्ञापन धारा
तिथि विज्ञान योजना प्रारंभिक अथवा राजस्थान शामिल द्वितीय स्थित कारण यदि तो निर्णय आरक्षित राजस्व शाखा करेंगे सम्बन्ध उसके विवरण पालन प्रशासन कार्यक्रम प्रावधान उप तकनीकी
महत्वपूर्ण ध्यान दो गठन सुविधा वे जहाँ अंतर्गत न्यायालय सम्बन्धित जिसके सुरक्षा आवश्यकता होगी विस्तृत आरक्षण बिहार विभागों नगर जाती संयुक्त प्रणाली लखनऊ अंतिम मूल जाति
भर्ती पात्रता अनुमोदित स्थिति नियुक्ति सूची श्रेणी न्यूनतम जनपद अधीन सामान्य विद्यालय सहायक आलोक सहित आदि अनुपालन अगस्त व्यवस्था गयी भवनों दिये बिना प्रत्येक कार्यवाही
उसे बजे जांच निर्देशों परिषद स्वीकृत उपयोग बारे जानकारी लोगों बनाने रहा कम नोट घोषित वांछित गठित आणि आहे या यांनी यांच्या करण्यात येत आहेत असून त्या मध्ये शासन निर्णय
किंवा व महाराष्ट्र यांचे करावे""".split())


def _letters_give_it_away(sample, sure=False):
    """Do these keyboard letters turn into everyday Hindi words? sure: the file already has another old font."""
    w = [x for x in sample.split() if re.search("[A-Za-z]", x)][:4000]
    if not w: return False
    e = sum(x.strip(".,;:()'\"").lower() in _ENGLISH for x in w); hits = [x for x in map(to_unicode, w) if x.strip(".,:;-()।?\"'“”") in _HINDI_WORDS]
    if sure and len(w) < 40: return bool(hits) and not e and len(hits) >= len(w) * .15
    return len(set(hits)) >= 2 and len(hits) > e * 2 and len(hits) >= len(w) * .08


def _shree(letters):
    """क typed H$ and ट typed Q> give the Shree-Dev keys away whatever the font is called."""
    t = "".join(letters); n = len(re.findall(r"H[$or]|[QRST]>", t)); w = t.split(); return t.count("H$") > 1 and n > .015 * len(t) and sum(x.lower() in _ENGLISH for x in w) < .1 * len(w)


def _gibberish(t):
    """Signs in the middle of most words ("n[aM`_yb", "÷Ê⁄UÃËÿ"): the letters of some old font, whatever it is called."""
    w = [x for x in re.findall(r"\S{3,}", t) if not re.search(r"\(cid:|www|https?:|@\w+\.|[A-Za-z]{2}\.[a-z]{2}", x)]
    return len(w) > 30 and sum(any(c in "`{}[]^_|~$<>\\@" or c > "\x7f" and unicodedata.category(c)[0] in "SPC" and c not in "\u2013\u2014\u2018\u2019\u201c\u201d\u2022\u2026\xad\xa0₹" for c in x.strip("()[]{}<>|_~.,:;-")) for x in w) > .3 * len(w)


def font_kind(name: str, sample: str, sure=False) -> str:
    """legacy (we can fix it) | old_other (old font we do not support yet) | plain"""
    n = name.split("+")[-1]
    if re.search("[\u0900-\u097f]", sample): return "plain"  # already Unicode, whatever the font is called
    if _SUPPORTED.search(n) or _letters_give_it_away(sample, sure): return "legacy"
    return "old_other" if _OTHER_OLD.search(n) or _shree(sample) or _gibberish(sample) else "plain"


_COMMON = set("के का की में है को से और ने पर यह कि एक नहीं हैं भी या एवं तथा इस द्वारा लिए किया गया जो तो ही कर हो था थी थे वह गई साथ अपने".split())


def looks_damaged(text: str, least=40) -> bool:
    """Unicode Hindi whose hidden text is scrambled: signs doubled up or with no letter to sit on."""
    n = len(re.findall("[\u0904-\u0939]", text))
    bad = len(re.findall("[\u093e-\u094c]{2,}|(?:^|[\\s(\\-.])[\u093e-\u094d]|\u094d[\u093e-\u094c]|[\u0901-\u0903][\u093e-\u094c]", text))
    bad += text.count("(cid:")
    words = re.findall("[\u0900-\u0963]+", text)
    known = sum(w in _COMMON for w in words)
    return n > least and (bad / n > .012 or len(words) > 60 and known / len(words) < .1)


def doubtful(text: str) -> bool:
    """Hindi that passes the quick check but has too few everyday words; worth checking against the page itself."""
    w = re.findall("[\u0900-\u0963]+", text)
    return len(w) > 60 and sum(x in _COMMON for x in w) / len(w) < .2


def strange(text: str) -> bool:
    """A page with only a few Hindi words, half of them in no word list: a slide or title whose hidden letters may be wrong."""
    w = re.findall("[\u0900-\u0963]{2,}", text)
    return 5 <= len(w) <= 60 and sum(x in _COMMON or x in _known() for x in w) / len(w) < .6


@functools.lru_cache(1)
def _known(): return frozenset(pathlib.Path(__file__).with_name("hindi_words.txt").read_text("utf8").split())


def reads_well(text: str) -> bool:
    """True when hidden text behind a scan is real Hindi or English rather than recognition noise."""
    hi = re.findall("[\u0900-\u0963]+", text); en = re.findall("[A-Za-z]+", text)
    if len(hi) >= len(en): return len(hi) > 20 and sum(w in _COMMON for w in hi) / len(hi) >= .1
    return len(en) > 20 and sum(w.lower() in _ENGLISH for w in en) / len(en) >= .12
