"""Typed pages whose hidden letters are wrong: many PDF makers save the shapes but lose or mix up the letters they stand for.

The shapes themselves are exact. A few pages are read as pictures, every word read is laid against the shapes drawn in
the same place, and from all those pairs we learn what each shape of the file's own font says. Reading slips are outvoted,
and the page keeps its real letters, places, sizes and styles."""
import re, unicodedata
from collections import Counter, defaultdict
from math import log
from PIL import Image
from . import layout
from .legacy import _VISARGA, I, REPH, settle

_C = "[\u0915-\u0939]\u093c?"
_SYLLABLE = re.compile(f"(र\u094d(?={_C}))?((?:{_C}\u094d)*{_C})([\u093e-\u094c\u0900-\u0903\u0945]*)")
_CLUSTER = re.compile(f"(?:{_C}\u094d)*{_C}\u094d?[\u093a-\u094c\u0900-\u0903\u0951-\u0957]*|.", re.S)
_HINDI = re.compile("[\u0900-\u097f]")
_BLANK = " \t\n\r\xa0\xad\u200b\u200c\u200d"
DEBUG = 0
_figure = lambda t: "".join(str(int(x)) for x in t or "" if x.isdecimal()) or None  # १ and 1 are the same figure
_DEVA = dict(zip("0123456789", "०१२३४५६७८९"))
_MIXED = re.compile("[\u0900-\u0963][A-Za-z]|[A-Za-z][\u0900-\u0963]")  # half Hindi, half English: the reader slipped
_ODD = re.compile(f"^\u094d{_C}.|{I}.|[\u0915-\u0939\u093e-\u094c\u0900-\u0903]{_C}")  # no one shape holds the end of a letter and the start of the next
_OLD_NAME = re.compile(r"(?<=[a-z])[-_ ]?\d+[a-z]*$|(?<=-dev)-\d+$|(?<=dev7)-.*$|(normal|light|medium|narrow)+$", re.I)
_LEADER = set("._…-")
_LEN = (.02, .012, .005, .004, .001, .001)


def _drawn(text, late):
    """A word in the order its shapes are drawn: ि before its letter, र् after it (late: after the vowel sign too)."""
    def one(m):
        r, body, signs = m[1], m[2], m[3]; pre = I if "ि" in signs else ""; signs = signs.replace("ि", ""); r = REPH if r else ""
        return pre + body + (signs + r if late else r + signs)
    return _SYLLABLE.sub(one, text)


_PARTS = str.maketrans({"ो": "ाे", "ौ": "ाै", "आ": "अा", "ओ": "अाे", "औ": "अाै", "ऑ": "अाॅ", "ॉ": "ाॅ", "ऐ": "एे", "ई": "इ" + REPH})


def _spelled(text, old):
    """The ways a word may be drawn. Old fonts build ो, आ, ई ... from two or three shapes."""
    ways = {_drawn(text, False), _drawn(text, True)}; return ways | {t.translate(_PARTS) for t in ways} if old else ways


def _clean(t): return unicodedata.normalize("NFC", t).replace("\u200d", "").replace("\u200c", "")


def _family(f): return re.sub(r"^[A-Z]{6}\+|[-, ]*(bold|italic|regular|mt)", "", f, flags=re.I)


def _homes(claim):
    """The cuts of one font that number their shapes alike share what is learned. -> font name: shared name"""
    said, home = defaultdict(dict), {}
    for (f, n), t in claim.items(): said[f][n] = t
    for f in sorted(said, key=lambda f: -len(said[f])):
        for g in [g for g in home if home[g] == g and _family(f) == _family(g)]:
            both = [n for n in said[f] if said[f][n] and said[g].get(n)]
            if len(both) >= 4 and sum(said[f][n] == said[g][n] for n in both) >= .7 * len(both): home[f] = g; break
        else: home[f] = f
    return home


def _key(c): return c["fontname"], c.get("cid")


def _words(chars, blank):
    """Letters in writing order -> words: stretches of shapes with no gap. blank: the true space of each font."""
    out, cur, end, y, lone, row, space = [], [], 0, 0, {}, [], None
    for c in [*chars, None]:
        if c and c["text"] in _LEADER and (not row or c["text"] == row[-1]["text"]): row.append(c); continue
        for q in row: lone[id(q)] = len(row) < 3 and q["text"] != "…"
        row = [c] if c and c["text"] in _LEADER else []
    for c in chars:
        if c["size"] <= 1: continue
        if _key(c) in blank and not c["text"].strip(_BLANK): space = c; continue
        if space: c["_word"] = c["x0"] > space["x0"] + .25 * (space["x1"] - space["x0"]) and abs(space["_y"] - c["_y"]) < 1; space = None  # some spaces are taken back: the next letter stands on them
        flat = c["x1"] - c["x0"] < .05 * c["size"]  # a sign over or under the letter before it
        dot = c["text"] in _LEADER; turn = cur and dot != (cur[-1]["text"] in _LEADER)  # a dotted or drawn blank stands alone, unless it is one full stop or dash
        if turn and (dot and lone[id(c)] or not dot and lone[id(cur[-1])]): turn = False
        if cur and not turn and not c.get("_word") and abs(c["_y"] - y) < c["size"] * (.6 if flat else .18) and -c["size"] * 1.6 < c["x0"] - end < c["size"] * (.6 if flat else .14): cur.append(c); end = max(end, c["x1"])
        else: cur = [c]; out.append(cur); end = c["x1"]
        if not flat or len(cur) == 1: y = c["_y"]
    return out


def _pairs(words, read):
    """Which word read from the picture is which run of shapes? Index in words -> word read (only clean matches)."""
    rows, got = defaultdict(list), {}
    for w in read:
        parts = [t for t in re.split(r"[._…]{2,}", w["text"]) if t.strip()]
        if len(parts) and parts[0] != w["text"]:  # "........पुत्र/पुत्री": the words between the dots, one by one
            hit = [i for i, r in enumerate(words) if abs(r[0]["_y"] - w["_y"]) < .45 * r[0]["size"] and min(r[-1]["x1"], w["x1"]) - max(r[0]["x0"], w["x0"]) > .7 * (r[-1]["x1"] - r[0]["x0"]) and not all(c["text"] in _LEADER for c in r)]
            if len(hit) == len(parts): got.update((i, {**w, "text": t}) for i, t in zip(hit, parts))
        elif w["text"].strip(): rows[round(w["_y"] / 8)].append(w)
    for i, w in enumerate(words):
        if i in got: continue
        x0, x1, y, z = min(c["x0"] for c in w), max(c["x1"] for c in w), w[0]["_y"], w[0]["size"]
        near = [r for k in (-1, 0, 1) for r in rows[round(y / 8) + k] if abs(r["_y"] - y) < .45 * z and min(x1, r["x1"]) - max(x0, r["x0"]) > .3 * min(x1 - x0, r["x1"] - r["x0"])]
        if len(near) == 1 and min(x1, near[0]["x1"]) - max(x0, near[0]["x0"]) > .8 * (max(x1, near[0]["x1"]) - min(x0, near[0]["x0"])) - 1: got[i] = near[0]
    return got


def _blanks(pages, read):
    """The files call lost shapes "space" too. A true space stands between the words read from the picture, not inside them."""
    inside, count = Counter(), Counter()
    for p, page in pages.items():
        layout.baselines(page); rows = defaultdict(list)
        for w in read.get(p, ()):
            if w["text"].strip(): rows[round(w["_y"] / 8)].append(w)
        for b, c, d in zip([None, *page.chars], page.chars, [*page.chars[1:], None]):
            if c["text"].strip(_BLANK) or not rows or c["x1"] - c["x0"] < .05 * c["size"]: continue
            x = (c["x0"] + c["x1"]) / 2; count[_key(c)] += 1; z = .12 * c["size"]
            inside[_key(c)] += not (b and d and re.match(r"[A-Za-z,.;:)][A-Za-z(]", b["text"][-1:] + d["text"][:1])) and any(r["x0"] + z < x < r["x1"] - z and abs(r["_y"] - c["_y"]) < .45 * c["size"] for k in (-1, 0, 1) for r in rows[round(c["_y"] / 8) + k])
    return {k for k, n in count.items() if inside[k] <= .4 * n} | {(k[0], 3) for k in count if k[1] == 3 and inside[k] < .7 * count[k]}


class _Shapes:
    """What each shape says: votes for every reading, on top of what the file claims."""
    def __init__(s): s.votes, s.claim, s.memo, s.strict, s.kin = defaultdict(Counter), {}, {}, False, {}; s.flat, s.home, s.deva, s.old = set(), {}, set(), False  # flat: signs without a width of their own

    def prior(s, g, t):
        c = s.claim[g]; k = s.kin.get((s.home[g[0]], g[1]))
        if _ODD.search(t) and t != k: return .0001
        if not t and g not in s.flat: return .003
        if k: return .7 if t == k else .1 * _LEN[min(len(t), 5)]  # the bold or slanted cut of a font keeps the numbers of its shapes
        if c is None: return (.05, .03, .02, .015, .005, .005)[min(len(t), 5)]
        if t == c or t == _DEVA.get(c): return .6
        if not _HINDI.search(c.replace(I, "ि")): return .002 if t else .004
        return _LEN[min(len(t), 5)]

    def score(s, g, t):
        k = g, t
        if k in s.memo: return s.memo[k]
        v = s.votes[g]; n = sum(v.values())
        if s.strict and n: top = max(v.items(), key=lambda q: q[1]); s.memo[k] = log(top[1] / n if t == top[0] else .1 / n * (.5 + v[t] / n))  # one shape says one thing; the rarer shape gives way
        else: s.memo[k] = log((v[t] + 1.5 * s.prior(g, t)) / (n + 1.5))
        return s.memo[k]

    def fit(s, shapes, text):
        """Best way to share out the letters of text, in order, among the shapes -> (score, [letters of each shape])"""
        best = {0: (0, ())}
        for n, g in enumerate(shapes):
            new, left = {}, len(shapes) - n - 1
            for j, (v, way) in best.items():
                for k in range(min(6, len(text) - j + 1)):
                    if len(text) - j - k > 5 * left: continue
                    t = v + s.score(g, text[j:j + k])
                    if j + k not in new or t > new[j + k][0]: new[j + k] = (t, (way, text[j:j + k]))
            best = new
        if len(text) not in best: return None
        v, way = best[len(text)]; out = []
        while way: way, t = way; out.append(t)
        return v, out[::-1]

    def learn(s, pairs):
        for turn in range(9):
            s.strict = turn > 3
            votes = defaultdict(Counter)
            for (shapes, text), n in pairs.items():
                ways = [f for f in {t: s.fit(shapes, t) for t in _spelled(text, s.old)}.values() if f]
                if ways:
                    for g, t in zip(shapes, max(ways)[1]): votes[g][t] += min(n, 4)
            s.votes, s.memo = votes, {}; all_ = defaultdict(Counter)
            for g, v in votes.items(): all_[s.home[g[0]], g[1]].update(v)
            s.kin = {g: t for g, v in all_.items() for t, n in [v.most_common(1)[0]] if turn > 1 and n >= 3 and n > .7 * sum(v.values())}
        draws = Counter()  # does this font draw १२३ where the file says 123?
        for g, v in s.votes.items():
            if s.claim.get(g) in _DEVA: draws[g[0]] += v[_DEVA[s.claim[g]]] - v[s.claim[g]]
        s.deva = {f for f, n in draws.items() if n > 1}

    def says(s, g):
        """-> (its letters, are we sure). A figure is never changed quietly: whatever differs from the file's own figure is marked."""
        t, sure = s._says(g); c, v = s.claim.get(g), s.votes.get(g) or Counter(); mine, told = _figure(t), _figure(c)
        if sure and mine != told: n = v[t]; sure = n >= 5 and n > .8 * sum(v.values()) and (told is None and c is None or mine is None)
        return t, sure

    def _says(s, g):
        v = s.votes.get(g); c = s.claim.get(g)
        kin = s.kin.get((s.home[g[0]], g[1])); plain = c is not None and not (kin and _HINDI.search(kin.replace(I, "ि"))) and g not in s.flat and not _HINDI.search(c.replace(I, "ि"))
        if c and re.search("[ळऱ।॥]", c): return c, True  # letters and stops the picture reader does not know, or takes for a stroke
        if not v: return (kin, True) if kin else (c or "", plain)
        t = max({*v, c} - {None}, key=lambda t: (v[t] + .8 * s.prior(g, t)) * s.prior(g, t) ** .1 * (1 if t else .5)); n, all_ = v[t], sum(v.values())
        if t == ":" and c != ":": t = "ः"
        if c in _DEVA and (v[c] or v[_DEVA[c]] or n > 1 and not _HINDI.search(t.replace(I, "ि"))): return _DEVA[c] if g[0] in s.deva else c, True
        if plain and not (_HINDI.search(t.replace(I, "ि")) and (n >= 5 and n / all_ > .8 or not v[c])): return c, True  # English letters, figures and dots are nearly always told truly
        return t, n / all_ >= .7 and (n >= 2 or t in (c, kin)) or t == c and all_ < 2


def _claim(c):
    """What the file says of a shape; nothing if it is unusable (some programs give the whole syllable to its first shape)."""
    t = _clean(c["text"]); return None if re.search("[\u0915-\u0939].*[\u093e-\u094c\u0900-\u0903]", t) or t.startswith("(cid:") or not t.strip(_BLANK) or "\ue000" <= t[0] <= "\uf8ff" or t == "\ufffd" else t.replace("ि", I)


def second_look(places, shot, reader):
    """Words in rare shapes, cut out of the page and set one under the other on one sheet, read again. places: [(page number, box)] -> their texts"""
    cuts, top, scale = [], 40, 1
    for p, (x0, y0, x1, y1) in places:
        im, scale = shot(p); cuts.append(im.convert("L").crop([int(v * scale) for v in (x0 - 1, y0 - 2, x1 + 1, y1 + 2)]))
    sheet = Image.new("L", (max(c.width for c in cuts) + 200, sum(c.height + 30 for c in cuts) + 80), 255); rows = []
    for c in cuts: sheet.paste(c, (100, top)); rows.append((top / scale, (top + c.height) / scale)); top += c.height + 30
    got = reader(sheet, scale)[0]
    return ["".join(w["text"] for w in got if a - 4 < w["_y"] - w["size"] * .3 < b + 4 and w["text"].strip()) for a, b in rows]


def _rare(s, runs, match):
    """Words with shapes we are not sure of: up to three for each such shape."""
    seen, out = Counter(), []
    for p, ws in runs.items():
        for i, w in enumerate(ws):
            new = {_key(c) for c in w if not s.says(_key(c))[1]}
            if new and len(w) < 30 and any(seen[g] < 3 for g in new) and (i not in match[p] or match[p][i].get("_unsure")): seen.update(new); out.append((p, i))
    return out[:60]


def mend(pages, read, look=None, old=()):
    """pages: {number: page} with wrong letters; read: {number: words read from its picture}; look: reads cut-out words again; old: fonts whose letters mean nothing.
    Puts right the letters it can. -> numbers done"""
    s, runs, match, pairs = _Shapes(), {}, {}, Counter()
    blank = _blanks(pages, read); s.old = bool(old)
    for p, page in pages.items():
        layout.baselines(page)
        for c in page.chars:
            if c["fontname"] in old and not c["text"].isspace(): c["cid"], c["text"], c["_was"] = c["text"], "(cid:0)", c["text"]  # cuts and brothers of an old font share its keys
        runs[p] = _words([c for c in page.chars if c.get("upright", True)], blank); match[p] = _pairs(runs[p], read.get(p, ()))
        for w in runs[p]:
            for c in w:
                s.claim.setdefault(_key(c), _claim(c))
                if c["x1"] - c["x0"] < .05 * c["size"]: s.flat.add(_key(c))
        for i, r in match[p].items():
            t = _clean(r["text"])
            if len(runs[p][i]) < 30 and len(t) <= 5 * len(runs[p][i]) and not r.get("_unsure") and not _MIXED.search(t): pairs[tuple(map(_key, runs[p][i])), t] += 1
    s.home = _homes(s.claim)
    for f in s.home:
        if f in old: s.home[f] = _OLD_NAME.sub("", _family(f))
    odd, seen = Counter(), Counter()  # English letters in the middle of Hindi words are not English letters
    hindi = lambda c: (t := s.claim[_key(c)]) and _HINDI.search(t.replace(I, "ि"))
    for w in (w for ws in runs.values() for w in ws):
        for a, c, b in zip([None, *w], w, [*w[1:], None]):
            t = s.claim[_key(c)]
            if t and not hindi(c): seen[_key(c)] += 1; odd[_key(c)] += bool(a and b and hindi(a) and hindi(b)) or bool(b and s.claim[_key(b)] and re.match("[\u093e-\u094d\u0900-\u0903]", s.claim[_key(b)])) or t.isalpha() and any(q and hindi(q) for q in (a, b)) and not any(q and (s.claim[_key(q)] or "0").isalpha() and not hindi(q) for q in (a, b))
    for k, n in odd.items():
        if n >= .5 * seen[k]: s.claim[k] = None
    if sum(pairs.values()) < 25: return []
    s.learn(dict(pairs.most_common(4000))); done = []
    hindi = lambda gs: any(b and _HINDI.search(t) for t, b in map(s.says, gs))
    slips = [k for k in pairs if re.search("[A-Za-z]", k[1]) and hindi(k[0])]  # a Hindi word taken for an English one
    for k in slips: del pairs[k]
    if slips: s.learn(dict(pairs.most_common(4000)))
    if look and (rare := _rare(s, runs, match)):
        for (p, i), t in zip(rare, look([(p, (min(c["x0"] for c in w), w[0]["_y"] - w[0]["size"], max(c["x1"] for c in w), w[0]["_y"] + .42 * w[0]["size"])) for p, i in rare for w in [runs[p][i]]])):
            if DEBUG: print("".join(c.get("_was", c["text"]) for c in runs[p][i]), "->", t)
            if (t := _clean(t)) and not _MIXED.search(t) and (_HINDI.search(t) or not any(_HINDI.search(c["text"]) for c in runs[p][i])): pairs[tuple(map(_key, runs[p][i])), t] += 1; match[p][i] = {"text": t}
        s.learn(dict(pairs.most_common(4000)))
    for p, page in pages.items():
        new, same, tried, sure = {}, 0, 0, 0
        for i, w in enumerate(runs[p]):
            says = [s.says(_key(c)) for c in w]; r = match[p].get(i); ok = all(b for _, b in says); sure += ok
            if r and not ok and not (re.search("[A-Za-z]", r["text"]) and any(b and _HINDI.search(t) for t, b in says)):  # shapes we do not know well take their letters from this very word
                fit = max((f for t in _spelled(_clean(r["text"]), s.old) if (f := s.fit([_key(c) for c in w], t))), default=None)
                if fit: says = [a if a[1] else (b, _figure(b) == _figure(s.claim.get(_key(c)))) for a, b, c in zip(says, fit[1], w)]
            t, ix = settle("".join(a for a, _ in says), [n for n, (a, _) in enumerate(says) for _ in a]); doubt = not all(b for _, b in says) or not ok and r.get("_unsure", False)
            if r and _HINDI.search(r["text"]) and ok: tried += 1; same += t == _clean(r["text"]) or len(set(t) & set(r["text"])) > .7 * len(set(t) | set(r["text"]))
            if t.endswith(":") and _VISARGA.search(t[:-1]): t = t[:-1] + "ः"
            new[i] = t, ix, doubt
        if DEBUG: print(p, len(runs[p]), sure, tried, same)
        if not runs[p] or sure < .6 * len(runs[p]) or tried and same < .8 * tried: continue
        out = []
        for i, w in enumerate(runs[p]):
            t, ix, doubt = new[i]; made = []
            for m in _CLUSTER.finditer(t):
                a, b = min(ix[m.start():m.end()]), max(ix[m.start():m.end()])
                if made and a <= made[-1][2]: made[-1] = (made[-1][0] + m[0], min(a, made[-1][1]), max(b, made[-1][2]))
                else: made.append((m[0], a, b))
            for k, (text, a, b) in enumerate(made):
                a = 0 if not k else a; b = made[k + 1][1] - 1 if k + 1 < len(made) else len(w) - 1; q = w[a:b + 1]
                out.append({**max(q, key=lambda c: c["x1"] - c["x0"]), "text": text, "x0": min(c["x0"] for c in q), "x1": max(c["x1"] for c in q), "_unsure": doubt})
            if i + 1 < len(runs[p]):
                n = runs[p][i + 1][0]; gap = n["x0"] - out[-1]["x1"] if out else 0
                if out and abs(n["_y"] - out[-1]["_y"]) < 1 and (0 < gap or n.get("_word")) and gap < 1.5 * n["size"]: out.append({**out[-1], "text": " ", "x0": min(out[-1]["x1"], n["x0"]), "x1": n["x0"], "_unsure": False})
        page.objects["char"][:] = out + [c for c in page.chars if not c.get("upright", True)]; done.append(p)
    for p in set(pages) - set(done):
        for c in pages[p].chars:
            if "_was" in c: c["text"] = c["_was"]
    return done
