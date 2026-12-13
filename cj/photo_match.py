#!/usr/bin/env python3
"""photo_match.py - automatic per-colour photo matcher (free, local CPU: open_clip ViT-B-32 + PIL heuristics). No API keys.
  python3 cj/photo_match.py features IN.jsonl OUT.jsonl [--shard i/n]   -> per-image features (download + CLIP + heuristics)
  python3 cj/photo_match.py decide FEAT.jsonl OUT.jsonl                 -> per-item verdict auto|review|drop + chosen photo URLs
IN rows: {key, colour (Depop colour or raw), siblings [raw colours of the same product], garment, cands [{src}] or photo_urls [..]}
Rules (Graham Dec 12 brief): one colour per listing, >=2 distinct clean real photos of that colour; no plain white backgrounds
(models on white included), collages, watermarks, text/logos, recolours or other colours mixed in."""
import sys, os, io, json, re, time, math, urllib.request, concurrent.futures as cf
from PIL import Image, ImageFilter, ImageStat

CANON = [("off[- ]?white|beige|ivory|apricot|cream|oatmeal|champagne|milk", "Cream"), ("black", "Black"), ("white", "White"), ("navy", "Navy"),
         ("teal|cyan|turquoise", "Teal"), ("sky ?blue|dark ?blue|light ?blue|baby ?blue|blue|denim", "Blue"), ("burgundy|wine|claret", "Burgundy"),
         ("rose ?red|red", "Red"), ("pink|rose", "Pink"), ("green|olive|mint|matcha", "Green"), ("yellow", "Yellow"), ("orange", "Orange"),
         ("purple|violet|lilac|lavender", "Purple"), ("coffee|brown|chocolate|caramel", "Brown"), ("camel|tan", "Tan"), ("khaki", "Khaki"),
         ("gr[ae]y", "Grey"), ("silver", "Silver"), ("gold", "Gold")]
def canon(n):
    n = (n or "").lower(); hits = []
    for pat, c in CANON:
        m = re.search(r"(" + pat + r")", n)
        if m and c not in hits: hits.append(c); n = n[:m.start()] + " " + n[m.end():]
    if hits[:2] == ["Navy", "Blue"] or hits[:2] == ["Blue", "Navy"]: return "Navy"
    if len(hits) == 2 and "Red" in hits and "Burgundy" in hits: return "Burgundy"
    if len(hits) == 2 and "Pink" in hits and "Red" in hits: return "Red"
    return hits[0] if len(hits) == 1 else None
PAL = {"Black": ["black"], "White": ["white"], "Cream": ["cream", "beige", "ivory", "apricot"], "Navy": ["navy blue"], "Teal": ["teal"],
       "Blue": ["blue", "light blue", "sky blue"], "Burgundy": ["burgundy"], "Red": ["red"], "Pink": ["pink"], "Green": ["green", "olive green"],
       "Yellow": ["yellow"], "Orange": ["orange"], "Purple": ["purple", "lavender"], "Brown": ["brown", "coffee brown"], "Tan": ["camel tan"],
       "Khaki": ["khaki"], "Grey": ["grey"], "Silver": ["silver"], "Gold": ["gold"]}
QUAL = [("model", "a photo of a woman model wearing the clothing"), ("detail", "a close-up photo of clothing fabric detail"),
        ("flat", "a photo of clothing laid flat or on a hanger"), ("whitebg", "a product photo on a plain white background"),
        ("collage", "a collage grid of several different photos"), ("text", "an advertisement image with large text, words and logos"),
        ("chart", "a size chart table with numbers"), ("swatch", "a colour swatch chart showing many colour options"),
        ("multi", "several identical garments in different colours side by side"), ("cjk", "an image with Chinese characters and text labels"),
        ("panels", "two or three photos placed side by side in one image")]
WM = ["a photo of a woman", "a photo of a woman with a brand name watermark written on the photo", "a photo of a woman with words written on it"]
GARMS = {"dress": "a dress", "skirt": "a skirt", "top": "a top or blouse", "sweater": "a knit sweater", "cardigan": "a cardigan", "jacket": "a jacket or coat",
         "pants": "a pair of trousers", "jeans": "a pair of jeans"}
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:133.0) Gecko/20100101 Firefox/133.0"}
def fetch(u):
    try:
        b = urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=25).read()
        im = Image.open(io.BytesIO(b)).convert("RGB")
        if max(im.size) > 1000: im.thumbnail((1000, 1000))
        return im
    except Exception:
        return None
def white_bg(im):
    s = im.resize((100, 100)); px = s.load(); n = wt = 0
    for x in range(100):
        for y in range(100):
            if x < 6 or x > 93 or y < 6 or y > 93:
                n += 1; r, g, b = px[x, y]
                if r > 232 and g > 232 and b > 232: wt += 1
    return wt / n
def collage(im):
    s = im.resize((200, 200)).convert("L"); px = s.load()
    for x in list(range(60, 141)):
        col = [px[x, y] for y in range(200)]
        if sum(1 for v in col if v > 235) >= 190 or max(col) - min(col) < 12: return True
        row = [px[y, x] for y in range(200)]
        if sum(1 for v in row if v > 235) >= 190 or max(row) - min(row) < 12: return True
    return False
def ahash(im):
    g = im.convert("L").resize((8, 8)); px = list(g.getdata()); m = sum(px) / 64
    return "%016x" % int("".join("1" if p > m else "0" for p in px), 2)
def ham(a, b): return bin(int(a, 16) ^ int(b, 16)).count("1")
def edge_text(im):
    """fraction of small high-contrast edge blobs in top/bottom bands (overlaid text/watermarks)"""
    g = im.convert("L").resize((300, 300)).filter(ImageFilter.FIND_EDGES); px = g.load(); hi = 0; n = 0
    for y in list(range(0, 45)) + list(range(255, 300)):
        for x in range(300):
            n += 1; hi += px[x, y] > 120
    return hi / n
def ocr_words(im):
    """words tesseract reads with confidence >= 70 (watermarks, shop names, slogans, size labels); None when tesseract is missing"""
    import subprocess, tempfile
    g0 = im.convert("L"); W, H = g0.size; out = []
    crops = [g0, g0.crop((0, 0, W, H // 4)).resize((W * 2, (H // 4) * 2)), g0.crop((0, 3 * H // 4, W, H)).resize((W * 2, (H - 3 * H // 4) * 2))]
    try:
        for g in crops:
            g = g.copy(); g.thumbnail((1600, 1600))
            with tempfile.NamedTemporaryFile(suffix=".png") as f:
                g.save(f.name)
                o = subprocess.run(["tesseract", f.name, "stdout", "--psm", "11", "tsv"], capture_output=True, text=True, timeout=30).stdout
            for l in o.splitlines()[1:]:
                c = l.split("	")
                if len(c) >= 12 and c[11].strip():
                    try: conf = float(c[10])
                    except ValueError: continue
                    w = re.sub(r"[^A-Za-z0-9]", "", c[11])
                    if (conf >= 70 and len(w) >= 3 or conf >= 45 and len(w) >= 5) and re.search(r"[A-Za-z]{3}", w): out.append(w)
    except Exception:
        return None
    return out
_m = None
def model():
    global _m
    if _m is None:
        import torch, open_clip
        torch.set_num_threads(os.cpu_count() or 2)
        m, _, pre = open_clip.create_model_and_transforms("ViT-B-32", pretrained="laion2b_s34b_b79k"); m.eval()
        tok = open_clip.get_tokenizer("ViT-B-32"); _m = (torch, m, pre, tok, {})
    return _m
def text_emb(prompts):
    torch, m, pre, tok, cache = model(); key = tuple(prompts)
    if key not in cache:
        with torch.no_grad():
            t = m.encode_text(tok(list(prompts))); cache[key] = t / t.norm(dim=-1, keepdim=True)
    return cache[key]
def clip_feats(im, garment):
    torch, m, pre, tok, _ = model()
    with torch.no_grad():
        e = m.encode_image(pre(im).unsqueeze(0)); e = e / e.norm(dim=-1, keepdim=True)
        g = garment or "clothing"
        names = [(c, w) for c, ws in PAL.items() for w in ws]
        ce = text_emb(tuple(f"a photo of a {w} {g}" for c, w in names))
        p = (100 * e @ ce.T).softmax(-1)[0].tolist(); col = {}
        for (c, w), v in zip(names, p): col[c] = col.get(c, 0) + v
        qe = text_emb(tuple(q for _, q in QUAL)); q = (100 * e @ qe.T).softmax(-1)[0].tolist(); q = dict(enumerate(q))
        we = text_emb(tuple(WM)); wp = (100 * e @ we.T).softmax(-1)[0].tolist(); q["wm"] = wp[1] + wp[2]
        ge = text_emb(tuple("a photo of a woman wearing " + v for v in GARMS.values())); gp = (100 * e @ ge.T).softmax(-1)[0].tolist()
        pe = text_emb(("a photo of a person wearing the clothes", "a product photo of clothing only with no person, a flat lay, hanger or mannequin")); pp = (100 * e @ pe.T).softmax(-1)[0].tolist()
        q["person"] = pp[0]
        strips = []
        w, h = im.size
        for box in ((0, 0, w // 3, h), (w // 3, 0, 2 * w // 3, h), (2 * w // 3, 0, w, h), (0, 0, w, h // 2), (0, h // 2, w, h)):
            se = m.encode_image(pre(im.crop(box)).unsqueeze(0)); se = se / se.norm(dim=-1, keepdim=True)
            sp = (100 * se @ ce.T).softmax(-1)[0].tolist(); sc = {}
            for (c, w2), v in zip(names, sp): sc[c] = sc.get(c, 0) + v
            strips.append({k: round(v, 3) for k, v in sc.items() if v >= 0.02})
    return {k: round(v, 4) for k, v in col.items()}, dict({k: round(q[i], 4) for i, (k, _) in enumerate(QUAL)}, wm=round(q["wm"], 4), person=round(q["person"], 4)), {k: round(v, 4) for k, v in zip(GARMS, gp)}, strips
def item_cands(r):
    if r.get("cands"): return [c["src"] for c in r["cands"]]
    return r.get("photo_urls") or []
def features(inp, outp, shard="0/1", budget=1500):
    i, n = map(int, shard.split("/")); t0 = time.time()
    rows = [json.loads(l) for l in open(inp) if l.strip()]
    rows = [r for j, r in enumerate(rows) if j % n == i]
    with open(outp, "a") as o:
        for r in rows:
            if time.time() - t0 > budget: break
            urls = item_cands(r)[:8]
            with cf.ThreadPoolExecutor(6) as ex: ims = list(ex.map(fetch, urls))
            imgs = []
            for u, im in zip(urls, ims):
                if im is None or min(im.size) < 300: imgs.append(dict(src=u, ok=False)); continue
                col, q, gp, strips = clip_feats(im, r.get("garment"))
                wb = white_bg(im); ccol = None
                if wb > 0.12:
                    W_, H_ = im.size; torch_, m_, pre_, tok_, _ = model()
                    with torch_.no_grad():
                        ce_ = im.crop((W_ // 4, H_ // 6, 3 * W_ // 4, 5 * H_ // 6)); ee = m_.encode_image(pre_(ce_).unsqueeze(0)); ee = ee / ee.norm(dim=-1, keepdim=True)
                        nm = [(c, w) for c, ws in PAL.items() for w in ws]; cet = text_emb(tuple(f"a photo of a {w} {r.get('garment') or 'clothing'}" for c, w in nm))
                        pc = (100 * ee @ cet.T).softmax(-1)[0].tolist(); ccol = {}
                        for (c, w), v in zip(nm, pc): ccol[c] = round(ccol.get(c, 0) + v, 4)
                imgs.append(dict(src=u, ok=True, w=im.size[0], h=im.size[1], white=round(wb, 3), ccol=ccol, collage=collage(im), ah=ahash(im),
                                 edge=round(edge_text(im), 4), ocr=ocr_words(im), col=col, q=q, gp=gp, strips=strips))
            o.write(json.dumps(dict(key=r["key"], colour=r.get("colour"), raw_colour=r.get("raw_colour") or r.get("supplier_colour"), siblings=r.get("siblings"),
                                    garment=r.get("garment") or r.get("garment_type"), label=r.get("label"), approved=r.get("approved"),
                                    anchor_first=bool(r.get("photo_urls")), imgs=imgs)) + "\n"); o.flush()
# ---------- decision ----------
VERSION = 2
T = dict(person=0.85, detail=0.25, other_max=0.35, white=0.20, q_bad=0.06, q_white=0.30, p_col=0.60, margin=0.35, dup=10, edge=0.13, review_p=0.40, strip_sib=0.25, garm=0.25, wm=0.25)
BAD = ("collage", "text", "chart", "swatch", "multi", "cjk", "panels")
NONCOLOUR = __import__("re").compile(r"short|long|sleeve|set|suit|piece|pcs|top|skirt|pants|dress|with|and|\+|&|/|stripe|print|flower|floral|plaid|\d", __import__("re").I)
def img_ok(im, tgt, t, sib, garm=None):
    if not im.get("ok"): return False, "download"
    q = im["q"]; plain = im["white"] > t["white"] or q["whitebg"] > t["q_white"]
    # v2 rule: a person wearing the garment on a plain/white studio background is fine; product-only / flat lay / mannequin on white is not
    if plain and not (q.get("person", 0) >= t["person"] and q["flat"] + q["detail"] < 0.3 and q["whitebg"] < 0.95): return False, "white bg, no person wearing it (person %.2f)" % q.get("person", 0)
    if im["collage"]: return False, "collage"
    if im["edge"] > t["edge"]: return False, "text band"
    if im.get("ocr") is None and "ocr" in im: return False, "ocr unavailable"
    if im.get("ocr"): return False, "text: " + " ".join(im["ocr"][:3])
    if q.get("wm", 0) > t.get("wm", 0.5): return False, "watermark/words (clip %.2f)" % q["wm"]
    if sum(q[k] for k in BAD) > t["q_bad"]: return False, "collage/text/chart/multi"
    col = (im.get("ccol") if plain and im.get("ccol") else None) or im["col"]; p = col.get(tgt, 0); other = max(v for k, v in col.items() if k != tgt)
    if p < t["p_col"] or p - other < t["margin"]: return False, "colour %s %.2f" % (max(col, key=col.get), p)
    for s in sib:   # another colour of the same product must not be likely, in the whole image or any third/half of it
        if s != tgt and col.get(s, 0) > 0.15: return False, "sibling colour %s" % s
        for st in im.get("strips") or []:
            if st.get(s, 0) > t["strip_sib"]: return False, "sibling colour %s in part of image" % s
    g = im.get("gp") or {}
    if garm and g and g.get(garm, 0) < t["garm"]: return False, "garment %s not shown (%.2f)" % (garm, g.get(garm, 0))
    return True, "ok p=%.2f" % p
def detail_ok(im, tgt, t, sib):
    """shared detail shot (fabric close-up / label / neckline): clean, no text/watermark/collage, shows no OTHER colour (neutral or the listed colour)"""
    if not im.get("ok"): return False, "download"
    q = im["q"]
    if im["collage"] or im["edge"] > t["edge"] or im.get("ocr") or im.get("ocr", 0) is None: return False, "text/collage"
    if q.get("wm", 0) > t["wm"] or sum(q[k] for k in BAD) > t["q_bad"]: return False, "watermark/collage"
    if q["detail"] < t["detail"]: return False, "not a detail shot"
    plain = im["white"] > t["white"] or q["whitebg"] > t["q_white"]
    if plain and q.get("person", 0) < t["person"]: return False, "plain-white product-only"
    col = (im.get("ccol") if plain and im.get("ccol") else None) or im["col"]
    for sname, v in col.items():
        if sname != tgt and v > t["other_max"]: return False, "detail shows other colour %s" % sname
    for s_ in sib:
        if col.get(s_, 0) > 0.10: return False, "detail shows sibling colour %s" % s_
        for st in im.get("strips") or []:
            if st.get(s_, 0) > t["strip_sib"]: return False, "detail shows sibling colour %s in part" % s_
    return True, "detail ok"
def decide_row(r, t=T):
    tgt = canon(r.get("colour") or "") or canon(r.get("raw_colour") or "")
    if not tgt or tgt in ("Teal",): return dict(v=VERSION, verdict="drop", why="colour not a single Depop colour", colour=None, photos=[])
    raw = r.get("raw_colour") or ""
    if NONCOLOUR.search(__import__("re").sub(r"(?i)light|dark|sky|navy|rose|wine|off|baby|army|coffee", "", raw)): return dict(v=VERSION, verdict="review", why="variant name has non-colour words: " + raw, colour=tgt, photos=[])
    garm = r.get("garment")
    sib = sorted({canon(s) for s in (r.get("siblings") or []) if canon(s)} - {tgt})
    good = []; hs = []; notes = []
    for im in r["imgs"]:
        ok, why = img_ok(im, tgt, t, sib, garm); notes.append(why)
        if not ok: continue
        if any(ham(im["ah"], h) <= t["dup"] for h in hs): notes[-1] = "near-duplicate"; continue
        hs.append(im["ah"]); good.append(im["src"])
    if len(good) >= 2: return dict(v=VERSION, verdict="auto", colour=tgt, photos=good[:6], notes=notes, rule="2+ colour photos")
    if len(good) == 1:
        for im in r["imgs"]:
            if im["src"] in good: continue
            ok2, why2 = detail_ok(im, tgt, t, sib)
            if ok2 and not any(ham(im["ah"], h) <= t["dup"] for h in hs):
                return dict(v=VERSION, verdict="auto", colour=tgt, photos=good + [im["src"]], notes=notes, rule="1 colour photo + shared detail shot")
    loose = dict(t, p_col=t["review_p"], margin=0.15, q_bad=0.4, q_white=0.45)
    n2 = sum(1 for im in r["imgs"] if img_ok(im, tgt, loose, sib, garm)[0])
    return dict(v=VERSION, verdict="review" if n2 >= 2 else "drop", colour=tgt, photos=good, notes=notes, why=f"{len(good)} strict / {n2} loose photos")
def decide(inp, outp):
    with open(outp, "w") as o:
        for l in open(inp):
            r = json.loads(l); d = decide_row(r); d["key"] = r["key"]; o.write(json.dumps(d) + "\n")
if __name__ == "__main__":
    a = sys.argv
    if a[1] == "features": features(a[2], a[3], a[a.index("--shard") + 1] if "--shard" in a else "0/1", int(os.environ.get("BUDGET", "1500")))
    elif a[1] == "decide": decide(a[2], a[3])
