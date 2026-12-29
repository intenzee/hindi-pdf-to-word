"""Unicode Hindi -> Kruti Dev 010 keys, the way typists press them. The opposite of legacy.to_unicode."""
import re, unicodedata

V = "\u094d"  # the sign that halves a letter
_FULL = dict(p.split() for p in """क d|ख [k|ग x|घ ?k|ङ ³|च p|छ N|ज t|झ >|ञ ¥|ट V|ठ B|ड M|ढ <|ण .k|त r|थ Fk|द n|ध /k|न u|प i|फ Q|ब c|भ Hk|म e|य ;|र j|ल y|ळ G|व o|श 'k|ष "k|स l|ह g
क़ d+|ख़ [k+|ग़ x+|ज़ t+|ड़ M+|ढ़ <+|फ़ Q+|य़ ;+|ऱ j+|ऩ u+""".replace("\n", "|").split("|"))
_HALF = dict(p.split() for p in """क D|ख [|ग X|घ ?|च P|ज T|झ ÷|ण .|त R|थ F|ध /|न U|प I|फ ¶|ब C|भ H|म E|य ¸|ल Y|व O|श '|ष "|स L|ज़ T+|ख़ [+|ग़ X+|फ़ ¶+|क़ D+""".replace("\n", "|").split("|"))
_JOINED = dict(p.split() for p in """क्ष {k|त्र =|ज्ञ K|श्र J|क्र Ø|प्र iz|फ्र Ý|द्र nz|ह्र ºz|ट्र Vª|ड्र Mª|ठ्र Bª|ढ्र <ª|छ्र Nª|त्त Ùk|क्त Dr|द्ध )|द्द í|द्व }|ट्ट ê|ट्ठ ë|ड्ड ì|ड्ढ ï|ह्न à|ह्य á|ह्म ã
ट्य Vî|ठ्य Bî|ड्य Mî|ढ्य <î|छ्य Nî""".replace("\n", "|").split("|")); _JOINED["द्य"] = "|"
_JOINED_HALF = {"क्ष": "{", "त्त": "Ù", "त्र": "«"}
_WHOLE = {"रु": "#", "रू": ":", "हृ": "â", "कृ": "—", "दृ": "–"}
_VOWEL = dict(p.split() for p in "अ v|आ vk|इ b|ई bZ|उ m|ऊ Å|ऋ _|ए ,|ऐ ,s|ओ vks|औ vkS|ऑ vkW|ऍ ,W".split("|"))
_SIGN = {"ा": "k", "ी": "h", "ु": "q", "ू": "w", "ृ": "`", "े": "s", "ै": "S", "ो": "ks", "ौ": "kS", "ॉ": "kW", "ॅ": "W", "ि": "", "": ""}
_DOT = {"ं": "a", "ँ": "¡", "ः": "%"}
_MARK = {"।": "A", "॥": "AA", ",": "]", ".": "-", "-": "&", "–": "&", "—": "&", ":": "%", ";": "(", "?": "\\", "/": "@", "(": "¼", ")": "½", "‘": "^", "’": "*", "“": "^^", "”": "**", "=": "¾", "॰": "Œ", "ऽ": "·", "+": "$", "|": "A", "_": "&",
         **dict(zip("०१२३४५६७८९", "åƒ„…†‡ˆ‰Š‹"))}
_C = "[\u0915-\u0939]\u093c?"
_SYLLABLE = re.compile(f"(र{V}(?={_C}))?((?:{_C}{V})*{_C})({V}?)([\u093e-\u0949\u094b\u094c\u0945]?)([\u0901-\u0903]*)|([\u0905-\u0914])([\u0901-\u0903]*)")
_KEEP = re.compile(r"[^\s\u0900-\u097f]*[A-Za-z][^\s\u0900-\u097f]*")  # English words, e-mail and web addresses


def _letters(cluster, halved):
    """Joined letters -> keys. `halved`: the last one ends in the halving sign too."""
    parts = re.findall(_C, cluster); out = ""; i = 0
    while i < len(parts):
        two = V.join(parts[i:i + 2]) if i + 1 < len(parts) else ""; last = i + 2 >= len(parts)
        if two in _JOINED and (last and not halved or two in _JOINED_HALF):
            out += _JOINED[two] if last and not halved else _JOINED_HALF[two]; i += 2; continue
        c, last = parts[i], i + 1 >= len(parts)
        if out and c == "र" and last and not halved: out += "ª" if parts[i - 1] in ("ट", "ठ", "ड", "ढ", "छ") else "z"; i += 1; continue
        after_r = last is False and parts[i + 1] == "र" and i + 2 == len(parts) and not halved
        out += _FULL[c] if last and not halved or after_r else _FULL[c] + "~" if last else _HALF.get(c) or _FULL[c] + "~"; i += 1  # एवम्: a whole letter with the sign below
    return out


def _keys(m):
    if m[6]: return _VOWEL.get(m[6], m[6]) + "".join(_DOT[d] for d in m[7])
    reph, cluster, halved, sign, dots = m[1], m[2], m[3], m[4], "".join(_DOT[d] for d in m[5])
    if not halved and cluster + sign in _WHOLE: return _WHOLE[cluster + sign] + ("Z" if reph else "") + dots
    return ("f" if sign == "ि" else "") + _letters(cluster, halved) + _SIGN[sign] + ("Z" if reph else "") + dots


def to_krutidev(text: str) -> str:
    """English words stay as they are: they need an English font in the document, as typists do."""
    text = unicodedata.normalize("NFC", text).replace("\u200c", "").replace("\u200d", "")
    text = re.sub("[\u0958-\u095f\u0929\u0931]", lambda m: unicodedata.normalize("NFD", m[0]), text)
    out, at, quote = [], 0, {"'": 0, '"': 0}
    def hindi(s):
        def mark(ch):
            if ch in quote: quote[ch] ^= 1; ch = {"'": "’‘", '"': "”“"}[ch][quote[ch]]
            return _MARK.get(ch, ch)
        done, end = [], 0
        for m in _SYLLABLE.finditer(s): done += [mark(c) for c in s[end:m.start()]] + [_keys(m)]; end = m.end()
        return "".join(done + [mark(c) for c in s[end:]])
    for m in _KEEP.finditer(text): out += [hindi(text[at:m.start()]), m[0]]; at = m.end()
    return "".join(out) + hindi(text[at:])
