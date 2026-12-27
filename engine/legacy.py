"""Kruti Dev / DevLys text -> Unicode Hindi, and telling which fonts need it.

These fonts draw Hindi shapes on ordinary keyboard letters ("d" looks like क), so the
stored text is gibberish. One longest-match pass turns letters into Unicode, then the
two signs typed out of spoken order (ि and the reph र्) are moved into place.
"""
import re

I, REPH = "\ue001", "\ue002"  # placeholders for "f" (ि) and "Z" (र्) until they are moved

_TABLE = '''ñ ॰|å ०|ƒ १|„ २|… ३|† ४|‡ ५|ˆ ६|‰ ७|Š ८|‹ ९
¶+ फ़्|d+ क़|[+k ख़|[+ ख़्|x+ ग़|T+ ज़्|t+ ज़|M+ ड़|<+ ढ़|Q+ फ़|;+ य़|j+ ऱ|u+ ऩ
Ùk त्त|Ù त्त्|Dr क्त|– दृ|— कृ|é न्न|™ न्न्|=k त्रा|= त्र|f=k Iत्र|« त्र्|à ह्न|á ह्य|â हृ|ã ह्म|ºz ह्र|º ह्|í द्द|{k क्ष|{ क्ष्
Nî छ्य|Vî ट्य|Bî ठ्य|Mî ड्य|<î ढ्य|¦ द्य|K ज्ञ|} द्व|J श्र|Vª ट्र|Mª ड्र|<ª ढ्र|Nª छ्र|Ø क्र|Ý फ्र|nzZ र्द्र|æ द्र|ç प्र|Á प्र|xz ग्र|# रु|: रू
v‚ ऑ|vkW ऑ|vks ओ|vkS औ|vk आ|v अ|b± ईं|Ã ई|bZ ई|b इ|m उ|Å ऊ|,s ऐ|, ए|_ ऋ
ô क्क|dz क्र|d क|Dk क|D क्|[k ख|[ ख्|x ग|Xk ग|X ग्|Ä घ|?k घ|? घ्|³ ङ|p च|Pk च|P च्|N छ|t ज|Tk ज|T ज्|> झ|÷ झ्|¥ ञ
ê ट्ट|ë ट्ठ|V ट|B ठ|ì ड्ड|ï ड्ढ|M ड|< ढ|.k ण|. ण्|r त|Rk त|R त्|Fk थ|F थ्|) द्ध|n द|/k ध|èk ध|/ ध्|Ë ध्|è ध्|u न|Uk न|U न्
i प|Ik प|I प्|Q फ|¶ फ्|c ब|Ck ब|C ब्|Hk भ|H भ्|e म|Ek म|E म्|; य|¸ य्|j र|y ल|Yk ल|Y ल्|G ळ|o व|Ok व|O व्
'k श|' श्|“k श|“ श्|”k श|” श्|"k ष|" ष्|‘k ष|‘ ष्|’k ष|’ ष्|l स|Lk स|L स्|g ह
È ीं|z ्र|Ì द्द|Í ट्ट|Î ट्ठ|Ï ड्ड|Ñ कृ|Ò भ|Ó ्य|Ô ड्ढ|Ö झ्|Ük श|Ü श्
‚ ॉ|ks ो|kS ौ|kW ॉ|k ा|h ी|q ु|w ू|` ृ|s े|S ै|a ं|¡ ँ|% ः|W ॅ|~ ्|\\ ?|+ ़|^ ‘|* ’|Þ “|ß ”|¼ (|½ )|( ;|¿ {|À }|¾ =|A ।|- .|& -|Œ ॰|] ,|@ /'''
MAP = {}
for _part in _TABLE.replace("\n", "|").split("|"):
    _k, _v = _part.split(" ", 1)
    MAP[_k] = _v.replace("I", I)
MAP.update({"|": "द्य", "f": I, "Z": REPH, "±": REPH + "ं", "Æ": REPH + I, "\xa0": " ", "\xad": "."})
# "f" + "=k" is त्रि, while a bare "=k" is त्रा
_KEYS = re.compile("|".join(sorted(map(re.escape, MAP), key=len, reverse=True)))

_C = "[\u0915-\u0939\u0958-\u095f]\u093c?"
_CL = f"(?:{_C}\u094d)*{_C}"
_MOVE_I = re.compile(f"{I}({_CL})")
_MOVE_R = re.compile(f"({_CL}[\u093e-\u094c\u0901\u0902\u0945]*){REPH}")
_FIX = [("आॅ", "ऑ"), ("ाॅ", "ॉ"), ("अो", "ओ"), ("अौ", "औ"), ("अा", "आ"), ("ाे", "ो"), ("ाै", "ौ"), ("एे", "ऐ"), ("इर्", "ई")]
# ":" and visarga share a key. Mid-word it is visarga; at a word's end only in words like these.
_VISARGA = re.compile("(?:^|[^\u0900-\u097f])(?:अत|प्रात|पुन|प्राय|क्रमश|स्वत|अंतत|अन्तत|मुख्यत|सामान्यत|विशेषत|पूर्णत|मूलत|संभवत|सम्भवत|अंशत|वस्तुत|अक्षरश|छ|नम|साधारणत|आंशिकत|फलत)$")


def _visarga(t):
    out = []
    for i, ch in enumerate(t):
        if ch == "ः" and not (i + 1 < len(t) and "\u0904" <= t[i + 1] <= "\u0939") and not _VISARGA.search(t[max(0, i - 14):i]):
            ch = ":"
        out.append(ch)
    return "".join(out)


def to_unicode(s: str) -> str:
    s = "".join(chr(ord(c) - 0xF000) if 0xF020 <= ord(c) <= 0xF0FF else c for c in s)  # symbol-encoded copies
    s = re.sub(r"(?<=[0-9])\.(?=[0-9\s]|$)", "\xad", s)  # a real full stop after a number
    t = _KEYS.sub(lambda m: MAP[m.group()], s)
    t = _MOVE_I.sub(r"\1ि", t)
    t = _MOVE_R.sub(r"र्\1", t)
    t = t.replace(I, "ि").replace(REPH, "र्")
    t = re.sub("([\u0901\u0902])([\u093e-\u094c])", r"\2\1", t)
    for a, b in _FIX:
        t = t.replace(a, b)
    return _visarga(t)


_SUPPORTED = re.compile(r"kruti\s*-?dev|krutidev|devlys|dev\s*lys|kruti\s*pad", re.I)
_OTHER_OLD = re.compile(r"chanakya|shusha|shivaji|walkman|dvb|dv[-_ ]?tt|akruti|4c\s*gandhi|aps[-_ ]?dv|bhaskar|naidunia|agra\b|kundli|shree[-_ ]?dev|sdl[-_ ]?dev|yogesh|surekh", re.I)
_KRUTI_WORDS = set("ds dh dk gS esa ls dks ,oa fd ij vkSj gSA Fkk Hkh rFkk ;k gks u ;g ,d fd;k }kjk dj x;k gsrq vius gSa fy, bl dh dks fdlh ugha tks rks".split())
_ENGLISH = set("the of and to in is for on by with as be or this that are at from it was not an which".split())


def font_kind(name: str, sample: str) -> str:
    """legacy (we can fix it) | old_other (old font we do not support yet) | plain"""
    n = name.split("+")[-1]
    if _SUPPORTED.search(n):
        return "legacy"
    if _OTHER_OLD.search(n):
        return "old_other"
    if re.search("[\u0900-\u097f]", sample):
        return "plain"
    w = sample.split()
    k, e = sum(x in _KRUTI_WORDS for x in w), sum(x.lower() in _ENGLISH for x in w)
    if k >= 2 and k > e * 2 and k >= len(w) * .06:
        return "legacy"  # the font's name was hidden, but the letters give it away
    return "plain"


_COMMON = set("के का की में है को से और ने पर यह कि एक नहीं हैं भी या एवं तथा इस द्वारा लिए किया गया जो तो ही कर हो था थी थे वह गई साथ अपने".split())


def looks_damaged(text: str) -> bool:
    """Unicode Hindi whose hidden text is scrambled: signs doubled up or with no letter to sit on."""
    n = len(re.findall("[\u0904-\u0939]", text))
    bad = len(re.findall("[\u093e-\u094c]{2,}|(?:^|[\\s(\\-.])[\u093e-\u094d]|\u094d[\u093e-\u094c]|[\u0901-\u0903][\u093e-\u094c]", text))
    bad += text.count("(cid:")
    words = re.findall("[\u0900-\u0963]+", text)
    known = sum(w in _COMMON for w in words)
    return n > 40 and (bad / n > .012 or len(words) > 60 and known / len(words) < .1)


def doubtful(text: str) -> bool:
    """Hindi that passes the quick check but has too few everyday words; worth checking against the page itself."""
    w = re.findall("[\u0900-\u0963]+", text)
    return len(w) > 60 and sum(x in _COMMON for x in w) / len(w) < .2


def reads_well(text: str) -> bool:
    """True when hidden text behind a scan is real Hindi or English rather than recognition noise."""
    hi = re.findall("[\u0900-\u0963]+", text); en = re.findall("[A-Za-z]+", text)
    if len(hi) >= len(en): return len(hi) > 20 and sum(w in _COMMON for w in hi) / len(hi) >= .1
    return len(en) > 20 and sum(w.lower() in _ENGLISH for w in en) / len(en) >= .12
