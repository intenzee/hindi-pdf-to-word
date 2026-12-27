"""Choose the corpus and split it: python -I tools/corpus_build.py WORKDIR [--write]
WORKDIR holds cand*/ (from corpus_cut.py) and vis*/ (Apple Vision readings of them). Decisions made by eye are in <data>/corpus/labels.json.
Without --write it only prints the plan. Split is by publishing site, 60 dev / 40 held; anything already used for tuning is dev."""
import collections as C, csv, hashlib, json, pathlib, random, re, shutil, sys, unicodedata as ud, urllib.parse as U
import pypdfium2 as pdfium
T = pathlib.Path.home() / "Documents/hindi-pdf-test"; K = T / "corpus"; W = pathlib.Path(sys.argv[1]); LAB = json.loads((K / "labels.json").read_text()) if (K / "labels.json").exists() else {}
norm = lambda t: re.sub("[\u093c\u200c\u200d]", "", ud.normalize("NFD", t)); words = lambda t: C.Counter(w for w in re.findall("[\u0900-\u0963]+", norm(t)) if len(w) > 1)
# one organisation = one side of the split, whatever its address
SAME = [(r"(^|\.)nios\.ac\.in$", "nios"), (r"vmou\.ac\.in$", "vmou"), (r"rbi\.org\.in$", "rbi"), (r"ignou|egyankosh", "ignou"), (r"cbse|ctet\.nic", "cbse"), (r"(^|\.)mib\.gov\.in$", "mib"), (r"(^|\.)mu\.ac\.in$", "mu"), (r"sbi\.(bank|co)\.in$|bank\.sbi$", "sbi"), (r"cag\.gov|saiindia", "cag"),
        (r"rpsc\.raj", "rpsc"), (r"hcraj", "hcraj"), (r"isro\.gov", "isro"), (r"drishtiias", "drishtiias"), (r"jansunwai", "jansunwai"), (r"mlsu\.ac", "mlsu"), (r"mpa\.gov\.in$", "mpa"), (r"sansad", "sansad"), (r"pib\.gov\.in$", "pib"), (r"cbpbu", "cbpbu"), (r"ddugu", "ddugu"), (r"information\.up|shasanadesh", "up-information"), (r"bpsc\.bihar", "bpsc")]
BUCKET = {"s337a749d808e46495a8da1e5352d03cae": "bhopal.nic.in", "s3f770b62bc8f42a0b66751fe636fc6eb0": "dehradun.nic.in", "s34ffd0e19d2069412274bd3025b0e176c": "sssc.uk.gov.in"}
def org(host, url=""):
    b = re.search(r"s3waas\.gov\.in/(s3\w+)/", url); h = host.lower().split(":")[0].removeprefix("www.")
    if "s3waas" in h: h = BUCKET.get(b[1], b[1]) if b else h
    return next((n for r, n in SAME if re.search(r, h)), h)
def sources():
    s = {r[0]: (r[1], org(r[2], r[1]), False) for r in csv.reader(open(K / "raw.csv"))}
    for l in open(T / "full-sources.tsv"):
        if "\t" in l: p, u = l.rstrip("\n").split("\t"); s[pathlib.Path(p).stem] = (u, org(U.urlsplit(u).netloc, u), True)
    return s
def shape(ref):
    """Side-by-side columns: share of lines that have another line next to them, both of text width."""
    ls = [l["box"] for l in ref["lines"] if len(l["t"]) > 12 and l["box"][2] - l["box"][0] < .55 * ref["w"]]; n = sum(any(abs(a[1] - b[1]) < 6 and (a[2] < b[0] or b[2] < a[0]) for b in ls) for a in ls); return n / max(1, len(ref["lines"]))
def look(i, cut, ref, pdf):
    d = pdfium.PdfDocument(pdf); out = []
    for k, p in enumerate(ref["pages"]):
        t = " ".join(l["t"] for l in p["lines"]); dev = len(re.findall("[\u0900-\u097f]", t)); lat = len(re.findall("[A-Za-z]", t)); w = words(t); got = words(d[k].get_textpage().get_text_range()); kind = cut["kinds"][k]
        conf = sum(l["conf"] * len(l["t"]) for l in p["lines"]) / max(1, sum(len(l["t"]) for l in p["lines"]))
        out.append(dict(at=k, page=cut["pages"][k], kind=kind, n=len(t.split()), dev=round(dev / max(1, dev + lat), 2), agree=round(sum((w & got).values()) / max(1, sum(w.values())), 2), conf=round(conf, 2), question=bool(re.search(r"पूर्णांक|अधिकतम अंक|Maximum Marks|Max\. ?Marks|प्रश्न ?(पत्र|संख्या|[-–]? ?\d)|प्रश्नपत्रिका", t)), form=len(re.findall(r"\.{5,}|_{4,}|…{2,}", t)), cols=round(shape(p), 2), marathi=len(re.findall(r"(?<![\u0900-\u097f])(आहे|आणि|व|च्या|येथील|करण्यात|यांनी|नाही)(?![\u0900-\u097f])", t)) / max(1, len(t.split())), words=w))
    return out
def ruled(pdf, k):
    sys.path.insert(0, str(pathlib.Path(__file__).parent)); from score import grid, shot
    r, c = grid(shot(pdfium.PdfDocument(pdf)[k])); return r >= 3 and c >= 2
def kind_of(p):
    k = p["kind"]
    if p["dev"] < .2 and k in ("scan", "scan+text"): return "english_scan"
    if k in ("english", "names", "strange") and p["dev"] < .2: return "english"
    if k == "scan+text": return "scan_with_text"
    if k in ("unicode", "names", "english"): return "unicode" if p["agree"] >= .5 else "scrambled"
    if k in ("dvtt", "otherold", "shree", "gandhi4c", "shusha", "strange"): return "oldfont_other"
    return "scan_clean" if k == "scan" else k
def plan():
    src = sources(); docs = {}
    for cdir in sorted(W.glob("cand*")):
        cut = json.loads((cdir / "cut.json").read_text())
        for i, c in cut.items():
            v = W / ("vis" + cdir.name[4:]) / f"{i}.json"
            if i not in src or i in docs or i in LAB.get("drop", {}) or not v.exists(): continue
            url, o, old = src[i]
            if o in LAB.get("drop_sites", {}): continue
            ps = look(i, c, json.loads(v.read_text()), cdir / f"{i}.pdf"); keep = LAB.get("pages", {}).get(i)
            good = [p for p in ps if (p["page"] in keep if keep else p["n"] >= 35)]
            if not keep and any(kind_of(p) not in ("english", "english_scan") for p in good): good = [p for p in good if kind_of(p) not in ("english", "english_scan")]
            if not good: continue
            if LAB.get("type", {}).get(i) == "newspaper": good = sorted(sorted(good, key=lambda p: p["n"])[-1:], key=lambda p: p["at"])
            if len(good) > 2 and int(i, 16) % 4: good.remove(min(good, key=lambda p: p["n"]))  # mostly 2 pages a file, some 3
            ty = LAB.get("type", {}).get(i) or C.Counter(kind_of(p) for p in good).most_common(1)[0][0]; docs[i] = dict(id=i, url=url, org=o, old=old, type=ty, pages=good, cand=str(cdir / f"{i}.pdf"), vis=str(v), of=c["of"], tags=set(LAB.get("tags", {}).get(i, "").split()))
    return docs
def tag(docs):
    for d in docs.values():
        if any(ruled(d["cand"], p["at"]) for p in d["pages"]): d["tags"].add("table")
        if sum(p["marathi"] for p in d["pages"]) / len(d["pages"]) > .03: d["tags"].add("marathi")
        if max(p["cols"] for p in d["pages"]) > .45: d["tags"].add("columns")
        if any(p["question"] for p in d["pages"]): d["tags"].add("question")
        if sum(p["form"] for p in d["pages"]) >= 5: d["tags"].add("form")
CAP = dict(english=12, english_scan=10, scan_clean=80, scan_poor=50, krutidev=64, scrambled=60, unicode=46, scan_with_text=28); PER_ORG = 3  # files of one type from one organisation
def same(a, b): u = sum((a | b).values()); return sum((a & b).values()) / u if u else 0
def choose(docs):
    rnd = random.Random(7); ids = sorted(docs); rnd.shuffle(ids); ids.sort(key=lambda i: (not docs[i]["old"], i not in LAB.get("want", []))); got, n, per, bags = [], C.Counter(), C.Counter(), []
    if LAB.get("frozen"): return [i for i in ids if docs[i]["old"] or i in LAB["want"]]  # the set is final: only labels.json can change it
    for i in ids:
        d = docs[i]; k = (d["org"], d["type"]); bag = sum((p["words"] for p in d["pages"]), C.Counter())
        if not d["old"] and i not in LAB.get("want", []) and (per[k] >= PER_ORG or n[d["type"]] >= CAP.get(d["type"], 999)): continue
        twin = next((j for j, b in bags if sum(bag.values()) > 30 and same(b, bag) > .6), None)
        if twin and not d["old"]: print("near copy:", i, "of", twin); continue
        got.append(i); n[d["type"]] += 1; per[k] += 1; bags.append((i, bag))
    return got
def split(docs, ids):
    """Whole organisations to one side; each step takes the side that keeps every type nearest to 60/40."""
    by = C.defaultdict(list); [by[docs[i]["org"]].append(i) for i in ids]; total = C.Counter(docs[i]["type"] for i in ids); side = {o: "dev" for o in by if any(docs[i]["old"] for i in by[o])} | {o: s for o, s in LAB.get("side", {}).items() if o in by}; have = {"dev": C.Counter(), "held": C.Counter()}
    for o, s in side.items(): have[s].update(docs[i]["type"] for i in by[o])
    off = lambda h: sum((h["dev"][t] - .6 * n) ** 2 / n + (h["held"][t] - .4 * n) ** 2 / n + (4 if n > 3 and not h["held"][t] else 0) for t, n in total.items())
    rest = sorted((o for o in by if o not in side), key=lambda o: (-len(by[o]), hashlib.sha1(o.encode()).hexdigest()))
    for o in rest:
        c = C.Counter(docs[i]["type"] for i in by[o]); room = lambda s: sum(c[t] * ((.6 if s == "dev" else .4) * total[t] - have[s][t]) / total[t] for t in c); s = max(("held", "dev"), key=room); side[o] = s; have[s].update(c)
    for _ in range(6):  # then move single organisations while that helps
        for o in rest:
            c = C.Counter(docs[i]["type"] for i in by[o]); a, b = side[o], "held" if side[o] == "dev" else "dev"; new = {a: have[a] - c, b: have[b] + c}
            if off(new) < off(have) - 1e-9: have = new; side[o] = b
    return side
def main():
    docs = plan(); ids = choose(docs); tag({i: docs[i] for i in ids}); side = split(docs, ids); rows = []
    for i in ids: d = docs[i]; rows.append(dict(id=i, type=d["type"], split=side[d["org"]], tags=" ".join(sorted(t for t in d["tags"])), pages=" ".join(str(p["page"]) for p in d["pages"]), pages_in_original=d["of"], site=d["org"], used_before="yes" if d["old"] else "", url=d["url"]))
    t = C.defaultdict(lambda: [0] * 4)
    for r in rows: k = r["split"] == "held"; n = len(r["pages"].split()); t[r["type"]][k] += 1; t[r["type"]][2 + k] += n
    print(f"{'type':16} dev held  | pages dev held"); [print(f"{k:16} {a:3} {b:4}  | {c:8} {e:4}") for k, (a, b, c, e) in sorted(t.items())]; print("total", len(rows), "files", [sum(v[x] for v in t.values()) for x in range(4)], "sites", C.Counter(side.values()))
    if "--write" not in sys.argv: return docs, rows
    for s in ("dev", "held"): (K / s).mkdir(exist_ok=True)
    (T / "ref").mkdir(exist_ok=True); old = {p.name for s in ("dev", "held") for p in (K / s).glob("*.pdf")}
    was = {r["id"]: r for r in csv.DictReader(open(K / "index.csv"))} if (K / "index.csv").exists() else {}
    for r in rows:
        w = was.get(r["id"]); f = K / r["split"] / f"{r['id']}.pdf"
        if w and w["pages"] == r["pages"] and w["split"] == r["split"] and f.exists() and (T / "ref" / f"{w['ref']}.json").exists(): r["ref"] = w["ref"]; continue  # same pages: keep the very same file
        d = docs[r["id"]]; f = K / r["split"] / f"{r['id']}.pdf"; at = [p["at"] for p in d["pages"]]; other = K / ("held" if r["split"] == "dev" else "dev") / f.name
        if other.exists(): other.unlink()
        if len(at) == d["pages"][-1]["at"] + 1 == len(json.loads(pathlib.Path(d["vis"]).read_text())["pages"]): shutil.copy(d["cand"], f)
        else: a = pdfium.PdfDocument(d["cand"]); n = pdfium.PdfDocument.new(); n.import_pages(a, at); n.save(str(f))
        ref = json.loads(pathlib.Path(d["vis"]).read_text())["pages"]; key = hashlib.sha1(f.read_bytes()).hexdigest()[:16]; r["ref"] = key; (T / "ref" / f"{key}.json").write_text(json.dumps(dict(pages=[ref[k] for k in at]), ensure_ascii=False))
    for name in old - {r["id"] + ".pdf" for r in rows}: [(K / s / name).unlink(missing_ok=True) for s in ("dev", "held")]
    with open(K / "index.csv", "w", newline="") as o: w = csv.DictWriter(o, list(rows[0])); w.writeheader(); w.writerows(sorted(rows, key=lambda r: (r["split"], r["type"], r["id"])))
if __name__ == "__main__": main()
