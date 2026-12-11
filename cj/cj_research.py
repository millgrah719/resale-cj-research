#!/usr/bin/env python3
"""cj_research.py - CJdropshipping supplier research (API only, no browser). Same rules as AliExpress research.

Key: env CJ_API_KEY (CJ account > API page > API Key). Never printed, never written to disk. The access token is cached in
/workspace/box_research/cj/.token.json (mode 600).

  CJ_API_KEY=... python3 cj_research.py search [--keywords "mini skirt,maxi skirt"] [--pages 2] [--max-products 60] [--out DIR] [--enqueue]
  CJ_API_KEY=... python3 cj_research.py recheck --pid PID --vid VID      -> prints JSON with a live C (CAD) for one variant (used by rc cj-recheck)
  python3 cj_research.py selftest                                         -> runs the whole pipeline on canned data (no key, no network except FX)

Per colour variant:  C = qty-1 variantSellPrice (USD) + cheapest freightCalculate CN->CA (USD), x live USD->CAD  (Bank of Canada Valet, fallback price4.USD_CAD)
Rules: C <= 100; Depop P (.99, max 145.99) and Poshmark Pp (whole $, max 154) from price4.py (0.84P-C>=22.50 / 0.80Pp-C>=22.50); >= 2 images of the colour;
       NWT; no lingerie-looking (satin/cami/slip/sheer/...); not branded.
Output: <out>/<id>/item.json + 1.jpg.. (id = cj_<pid>_<colour-slug>). Default out = /workspace/box_research/cj/out (staging).
        Use --out /workspace/queue_depop/ready --enqueue to put items in the posting queue (appends ready.jsonl). Nothing is enqueued by default.
CJ points: 50,000/day; listV2 = 50, product/query = 10, freightCalculate = 10; 1 request/second on a free account. The script spaces calls >= 1.1 s and
stops when pointsInfo.remaining < --reserve (default 3000).
"""
import argparse, datetime, json, math, os, re, sys, time, urllib.request, urllib.error, urllib.parse, importlib.util

B = '/workspace/box_research'; CJD = f'{B}/cj'
BASE = 'https://developers.cjdropshipping.com/api2.0/v1'
sys.path.insert(0, B)
spec = importlib.util.spec_from_file_location('price4', f'{B}/price4.py'); p4 = importlib.util.module_from_spec(spec); spec.loader.exec_module(p4)
try:
    import ready_build as rb
except Exception:
    rb = None

C_CAP = 100.00   # Dec 10 4 PM (Graham): raised 70 -> 100; Depop max 145.99 / Poshmark max 154 in price4.py; $22.50 listing floor since Dec 10 4:06 PM
# Dec 10 keyword refresh (same list as /workspace/cj_curate/auto_research.sh): boost terms first; pants/wide-leg/flare dropped.
# Dec 10 14:45 (points efficiency): coats/jackets first (photo-check pass rate ~25%/product vs 7% for sweaters), sweater terms dropped, more jacket/dress/skirt terms.
# Previous list (restore if wanted): faux leather jacket women, faux fur coat women, wool coat women, wrap dress, wrap top, plaid dress, sequin dress, lace blouse, lace trim top,
#   black blouse, collar blouse, striped shirt, plaid skirt, wool blend sweater, zip cardigan, cropped cardigan, oversized sweater, turtleneck sweater, black midi dress, puffer vest
KEYWORDS = ['faux leather jacket women', 'faux fur coat women', 'wool coat women', 'trench coat women', 'blazer women', 'suede jacket women', 'denim jacket women',
            'puffer jacket women', 'teddy coat women', 'bomber jacket women', 'wrap dress', 'plaid dress', 'sequin dress', 'black midi dress', 'sweater dress', 'shirt dress',
            'lace trim top', 'lace blouse', 'collar blouse', 'black blouse', 'plaid skirt', 'pleated skirt', 'leather skirt', 'zip cardigan', 'cropped cardigan', 'puffer vest',
            # Dec 10 5 PM (Graham: 666 listings today, 999/day after): widened to tops, blouses, knit sweaters, cardigans, dresses, skirts. Sets and accessories (bags/scarves/hats)
            # are NOT added: the Depop/Poshmark poster has no category flow for them yet (ready_build.G / DEP_OPT), so they could not be queued.
            'knit sweater women', 'cable knit sweater', 'turtleneck sweater women', 'oversized sweater women', 'mohair sweater women', 'long cardigan women', 'button cardigan women',
            'knitted cardigan women', 'chiffon blouse women', 'puff sleeve blouse', 'button up shirt women', 'ribbed knit top women', 'square neck top women', 'long sleeve top women',
            'knit dress women', 'mini dress women', 'long sleeve dress women', 'party dress women', 'a line dress women', 'velvet dress women', 'midi skirt women', 'mini skirt women',
            'denim skirt women', 'maxi skirt women', 'knit skirt women', 'tweed skirt women']
# keywords that earlier runs already walked through pages 1-4 (their results are all in the seen cache): their page cursor starts at 5, not 1
LEGACY_KW = {'faux leather jacket women', 'faux fur coat women', 'wool coat women', 'wrap dress', 'plaid dress', 'sequin dress', 'lace blouse', 'black blouse', 'collar blouse',
             'plaid skirt', 'zip cardigan', 'cropped cardigan', 'black midi dress', 'puffer vest'}
# Printed/patterned titles failed the photo check 94 times of 560 fails (Dec 8-10): skip them before spending any product/detail/freight points
PRINTED = re.compile(r'floral|flower|polka|\bdots?\b|dotted|\bprint(ed|s)?\b|tie[- ]?dye|zebra|leopard|animal|graffiti|cartoon|\bhearts?\b|\bstars?\b|fruit|paisley|camo|geometric|abstract|butterfl|cherry|slogan|\bletters?\b|\bink\b|gradient|snake|cow\b', re.I)
# CJ points reset to the full quota at 00:00 UTC (7 PM Toronto) and regenerate ~total/1440 per minute (~35/min); unspent points are forfeited at the reset.
# So in the last RESET_WINDOW_H hours before the reset the research reserve is lowered from 3000 to LOW_RESERVE (rechecks need only >= 500: cmd_recheck --reserve 500).
# Before Dec 10 14:45 the reserve was always 3000 (restore: set RESET_WINDOW_H = 0). Dec 10 14:50: LOW_RESERVE 1200 -> 1000, 14:55: -> 800 at Graham's request (rechecks need >= 500 + regen ~35/min).
MIN_PHOTOS = 3
HIGH_RESERVE = 0; LOW_RESERVE = 0; RESET_WINDOW_H = 6.0   # Dec 11 11:56 AM (Graham): reserve 500 -> 0, spend all points before the 7 PM reset. Was: Dec 10 5 PM (Graham): spend points fully, keep only ~500 (cj-recheck minimum) so runs/rechecks don't fail
def dynamic_reserve(n=None):
    n = n or datetime.datetime.now(datetime.timezone.utc)
    return LOW_RESERVE if (24 - (n.hour + n.minute / 60)) <= RESET_WINDOW_H else HIGH_RESERVE
now = lambda: datetime.datetime.now().astimezone().isoformat(timespec='seconds')

# ---------- rule filters ----------
LINGERIE = re.compile(r'satin|silk|cami\b|camisole|\bslip\b|sheer|lingerie|\bbra\b|bralette|underwear|sleepwear|pajama|pyjama|nightgown|nightdress|night dress|babydoll|baby doll|'
                      r'see[- ]?through|transparent|\bmesh\b|bodysuit|teddy|corset|bustier|thong|garter|erotic|sexy|bikini|swimsuit|swimwear|costume|cosplay|\bmaid\b|latex|\bpvc\b|'
                      r'lace[- ]?up bandage|fishnet|negligee|robe\b', re.I)
BRANDS = re.compile(r'nike|adidas|puma|zara|h&m|\bshein\b|gucci|prada|chanel|dior|louis vuitton|\blv\b|balenciaga|fendi|versace|burberry|supreme|champion|\bfila\b|lululemon|uniqlo|'
                    r'levi|calvin klein|tommy|ralph lauren|\bgap\b|skims|fashion nova|pretty little|aritzia|victoria|\bvs\b|hollister|abercrombie|brandy|reformation|diesel|moschino|'
                    r'off[- ]white|\bysl\b|\bmiu\b|inspired|same style as|replica|designer|\bbrand\b|disney|hello kitty|sanrio|barbie|marvel|pokemon', re.I)
USED = re.compile(r'\bused\b|second[- ]?hand|vintage|pre[- ]?loved|refurbish', re.I)
JUNK = re.compile(r"\b(20\d\d|new|hot|sale|sexy|fashion(able)?|style|women'?s?|ladies|lady|female|girls?|cheap|wholesale|spring|summer|autumn|fall|winter|korean|european|american|ins|explosive|popular|amazon|ebay|temu|tiktok|cross[- ]?border)\b", re.I)

def garment_type(name):
    n = name.lower()
    if re.search(r'skirt|skort', n): return 'skirt'
    if re.search(r'dress', n): return 'dress'
    if re.search(r'cardigan|shrug', n): return 'cardigan'
    if re.search(r'\bjeans?\b|denim (pants|trousers)', n): return 'jeans'
    if re.search(r'\bcoats?\b|jacket|puffer|blazer|parka|trench|overcoat|windbreaker|bomber|outerwear', n): return 'jacket'
    if re.search(r'\bpants\b|trousers?|wide[- ]leg|flare pants|palazzo|cargo pants|joggers?|slacks|leggings', n): return 'pants'
    if re.search(r'sweater|pullover|jumper|knitwear|knitted top|knit top', n): return 'sweater'
    if re.search(r'\btops?\b|\btee\b|t-shirt|blouse|\bshirts?\b|crop', n): return 'top'      # Dec 10 5 PM: qualifier requirement dropped (blouses/shirts/tops widened)
    return None

# uppercase tokens that are NOT brand codes (sizes, generic acronyms)
CAPS_OK = {'US','UK','EU','XS','S','M','L','XL','XXL','XXXL','2XL','3XL','4XL','5XL','OL','INS','Y2K','DIY','PU','PVC','V','U','A','T','O','X','Y','H','IN','ON','OF','THE','AND','NEW','HOT','LED','3D','2D','NWT'}
def caps_brand_prefix(name):
    """'FSLE Women Maxi Dress' -> 'FSLE': a leading ALL-CAPS 2-8 letter code is treated as a brand prefix"""
    m = re.match(r'\s*([A-Z][A-Z0-9&]{1,7})\b', name or '')
    if not m: return None
    tok = m.group(1)
    if tok in CAPS_OK or not re.search(r'[A-Z]{2}', tok) or tok.isdigit(): return None
    rest = (name or '')[m.end():]
    if rest.strip() and rest.strip().upper() == rest.strip(): return None   # whole title in caps = shouting, not a brand code
    return tok
STORE_BRANDY = re.compile(r'official|flagship|brand|authori[sz]ed|licen[sc]ed', re.I)
def store_branded(prod, name):
    """brand-store check from the supplier fields product/query (supplierName) / productDetail (supplierNameEn) return"""
    for k in ('supplierName', 'supplierNameEn', 'supplier_name', 'shopName'):
        sn = str(prod.get(k) or '').strip()
        if not sn: continue
        if STORE_BRANDY.search(sn): return 'brand store (%s)' % sn[:40]
        first = re.split(r'[\s_\-]+', sn)[0]
        if len(first) >= 4 and re.search(r'\b%s\b' % re.escape(first), name, re.I) and first.lower() not in ('women', 'fashion', 'clothing', 'store', 'shop', 'apparel', 'lady', 'ladies'):
            return 'store name in title (%s)' % first
    return None

def name_ok(name, category=''):
    if re.search(r'\b(two|2|three|3)[- ]?pieces?\b|\bsets?\b|co-?ords?\b|matching|\bsuits?\b', name, re.I): return 'set/two-piece (poster has no category flow yet)'
    if re.search(r'jumpsuit|romper|playsuit|overalls?|dungarees?|unitard|catsuit', name, re.I) or re.search(r'jumpsuit|romper|playsuit', category or '', re.I): return 'jumpsuit/romper (never under Dresses)'
    if LINGERIE.search(name) or LINGERIE.search(category or ''): return 'lingerie-looking'
    if BRANDS.search(name): return 'branded'
    if caps_brand_prefix(name): return 'branded'
    if USED.search(name): return 'not NWT'
    return None

def rating_of(det):
    """(score, reviews) from productDetail/query; score None when no rating is available"""
    if not det: return None, 0
    n = det.get('commentCount') or 0
    try: n = int(n)
    except Exception: n = 0
    for k in ('score', 'comprehensiveScore'):
        v = det.get(k)
        try: v = float(v)
        except (TypeError, ValueError): continue
        if v > 0 and n > 0: return v, n
    return None, n

# ---------- FX ----------
_fx = None
def usd_cad():
    global _fx
    if _fx: return _fx
    try:
        with urllib.request.urlopen('https://www.bankofcanada.ca/valet/observations/FXUSDCAD/json?recent=1', timeout=15) as r:
            o = json.load(r)['observations'][-1]; _fx = (float(o['FXUSDCAD']['v']), 'bankofcanada ' + o['d'])
    except Exception as e:
        _fx = (p4.USD_CAD, 'price4.USD_CAD fallback (%s)' % type(e).__name__)
    return _fx

# ---------- CJ client ----------
class CJ:
    def __init__(self, key, gap=1.15, reserve=3000):
        self.key = key; self.gap = gap; self.reserve = reserve; self.last = 0; self.remaining = None; self.calls = 0
        self.used = None; self.first_pi = None; self.last_pi = None; self.pts = {}; self.n = {}   # per-endpoint points (usedToday deltas) for the run summary
        self.tok = self._load_token()
        self.points_blocked = None   # latch a quota stop for the rest of this process
    def _load_token(self):
        p = f'{CJD}/.token.json'
        try:
            t = json.load(open(p))
            if t.get('exp', 0) > time.time() + 3600 and t.get('key_tail') == self.key[-6:]: return t['accessToken']
        except Exception: pass
        return None
    def _raw(self, method, path, params=None, body=None, auth=True):
        wait = self.gap - (time.time() - self.last)
        if wait > 0: time.sleep(wait)
        url = BASE + path + ('?' + urllib.parse.urlencode(params, doseq=True) if params else '')
        hdr = {'Content-Type': 'application/json', 'User-Agent': 'Mozilla/5.0'}
        if auth: hdr['CJ-Access-Token'] = self.tok
        req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None, headers=hdr, method=method)
        try:
            with urllib.request.urlopen(req, timeout=40) as r: o = json.load(r)
        except urllib.error.HTTPError as e:
            try: o = json.load(e)
            except Exception: o = {'code': e.code, 'message': 'HTTP %s' % e.code}
        self.last = time.time(); self.calls += 1
        pi = o.get('pointsInfo')
        if pi:
            self.remaining = pi.get('remaining')
            if self.first_pi is None: self.first_pi = dict(pi); self.used = None; self.last_pi = dict(pi); return o
            self.last_pi = dict(pi)
            u = pi.get('usedToday')
            if auth and self.used is not None and u is not None and u >= self.used:
                ep = path.split('?')[0].rsplit('/', 1)[-1]; self.pts[ep] = self.pts.get(ep, 0) + (u - self.used)
            if auth: self.n[path.rsplit('/', 1)[-1]] = self.n.get(path.rsplit('/', 1)[-1], 0) + 1
            if u is not None: self.used = u
        return o
    def login(self):
        for attempt in range(4):   # 1 try + up to 3 retries on CJ QPS / rate-limit login failures
            o = self._raw('POST', '/authentication/getAccessToken', body={'apiKey': self.key}, auth=False)
            if o.get('code') == 200: break
            if attempt < 3 and (o.get('code') in (429, 1600200) or 'too many' in str(o.get('message', '')).lower() or 'qps' in str(o.get('message', '')).lower()):
                time.sleep(3 + 3 * attempt); continue
            break
        if o.get('code') != 200: raise SystemExit('CJ login failed: code=%s message=%s' % (o.get('code'), o.get('message')))
        self.tok = o['data']['accessToken']
        fd = os.open(f'{CJD}/.token.json', os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w') as f: json.dump({'accessToken': self.tok, 'exp': time.time() + 170 * 86400, 'key_tail': self.key[-6:]}, f)
    def call(self, method, path, params=None, body=None):
        if self.points_blocked is not None: raise PointsLow(self.points_blocked)
        if self.tok is None: self.login()
        if self.remaining is not None and self.remaining < self.reserve: raise PointsLow('CJ points remaining %s < reserve %s' % (self.remaining, self.reserve))
        for attempt in range(4):
            o = self._raw(method, path, params, body)
            c = o.get('code')
            if c == 200: return o.get('data')
            if c in (16900500, '16900500') or (c == 429 and 'points' in str(o.get('message', '')).lower()):
                self.points_blocked = 'code %s: %s' % (c, o.get('message', 'Insufficient API points'))
                raise PointsLow(self.points_blocked)   # no retries or further endpoint calls this run
            if c in (429, 1600200) or 'too many' in str(o.get('message', '')).lower(): time.sleep(2 + 3 * attempt); continue
            if c in (401, 1600001, 1600003) and attempt == 0: self.login(); continue   # token expired/invalid
            raise CJError('%s %s -> code %s: %s' % (method, path, c, o.get('message')))
        raise CJError('%s %s: still rate limited' % (method, path))
    # endpoints
    def search(self, kw, page, size=100, max_usd=None):
        p = {'keyWord': kw, 'page': page, 'size': size, 'features': ['enable_category']}
        if max_usd: p['endSellPrice'] = max_usd
        return self.call('GET', '/product/listV2', p)
    def product(self, pid): return self.call('GET', '/product/query', {'pid': pid})
    def variant(self, vid): return self.call('GET', '/product/variant/queryByVid', {'vid': vid, 'features': 'enable_inventory'})
    def detail(self, pid): return self.call('POST', '/product/productDetail/query', body={'id': pid})   # rating (score/commentCount) + supplier shop name
    def freight(self, vid, country='CA'):
        return self.call('POST', '/logistic/freightCalculate', body={'startCountryCode': 'CN', 'endCountryCode': country, 'products': [{'quantity': 1, 'vid': vid}]})
class CJError(Exception): pass
class PointsLow(Exception): pass

# ---------- variant handling ----------
SIZE_RE = re.compile(r'^(xxs|xs|s|m|l|xl|xxl|xxxl|[2-6]xl|one ?size|os|free ?size|free|f|\d{1,2})$', re.I)
SIZE_PREF = ['M', 'S', 'L', 'OS', 'XS', 'XL']
def norm_size(s):
    t = re.sub(r'\(.*?\)', '', s).strip().upper().replace(' ', '')
    if t in ('ONESIZE', 'OS', 'FREESIZE', 'FREE', 'F'): return 'OS'
    return {'XXXL': '3XL', 'XXL': '2XL'}.get(t, t)
def split_variant(vk):
    """'Black-XXL' -> ('Black','XXL');  'Apricot' -> ('Apricot','OS');  returns (None, None) when no colour can be read"""
    if not vk: return None, None
    parts = [x.strip() for x in re.split(r'[-/]', vk) if x.strip()]
    size = None
    for i in range(len(parts) - 1, -1, -1):
        if SIZE_RE.match(re.sub(r'\(.*?\)', '', parts[i]).strip()): size = parts.pop(i); break
    colour = ' '.join(parts).strip()
    if not colour or SIZE_RE.match(colour): return None, None
    return colour, norm_size(size) if size else 'OS'
def slug(s): return re.sub(r'[^a-z0-9]+', '', s.lower())[:20]
def stock_state(v):
    inv = v.get('inventories') or []
    if not inv: return None           # unknown
    return sum(int(x.get('totalInventory') or 0) for x in inv) > 0
def clean_title(name, colour):
    t = re.sub(r'[^\w\s\-\'&/]', ' ', name); t = JUNK.sub(' ', t)
    for w in re.split(r'\W+', colour): 
        if w: t = re.sub(r'\b%s\b' % re.escape(w), ' ', t, flags=re.I)
    t = re.sub(r'\s+', ' ', t).strip()
    t = (colour.title() + ' ' + t[:1].lower() + t[1:]).strip()
    if len(t) > 60: t = t[:60].rsplit(' ', 1)[0]
    return t
def product_url(pid, name):
    s = re.sub(r'[^A-Za-z0-9]+', '-', name).strip('-')[:80] or 'item'
    return f'https://cjdropshipping.com/product/{s}-p-{pid}.html'

UNMAPPED = {}   # colour names ready_build.colour() could not map, with counts (reported in the search summary)
def process_product(cj, prod, rate, rate_src, stats, rejected):
    """prod = /product/query data. returns list of item dicts (one per passing colour)"""
    pid = prod['pid']; name = prod.get('productNameEn') or ''
    bad = name_ok(name, prod.get('categoryName', ''))
    if bad: stats[bad] = stats.get(bad, 0) + 1; return []
    gt = garment_type(name)
    if not gt: stats['garment not target'] = stats.get('garment not target', 0) + 1; return []
    sb = store_branded(prod, name)
    if sb: stats['brand store'] = stats.get('brand store', 0) + 1; return []
    rating = None; reviews = 0
    variants = prod.get('variants') or []
    # colour -> {size -> variant}
    by_col = {}
    other_imgs = {}
    for v in variants:
        col, size = split_variant(v.get('variantKey') or '')
        if not col: continue
        by_col.setdefault(col.lower(), {'name': col, 'sizes': {}})['sizes'][size] = v
        if v.get('variantImage'): other_imgs.setdefault(col.lower(), set()).add(v['variantImage'])
    gallery = prod.get('productImageSet') or []
    if isinstance(gallery, str):
        try: gallery = json.loads(gallery)
        except Exception: gallery = [gallery]
    fcache = {}; out = []
    for ck, cd in by_col.items():
        col = cd['name']
        if rb and not rb.colour(col):
            stats['colour not mapped'] = stats.get('colour not mapped', 0) + 1; UNMAPPED[col] = UNMAPPED.get(col, 0) + 1; continue   # UNMAPPED -> summary, so new names can be added to ready_build.DCOL2
        size = next((s for s in SIZE_PREF if s in cd['sizes']), None) or sorted(cd['sizes'])[0]
        v = cd['sizes'][size]
        if stock_state(v) is False: stats['out of stock'] = stats.get('out of stock', 0) + 1; continue
        price = float(v.get('variantSellPrice') or 0)
        if price <= 0: continue
        if price * rate > C_CAP: stats['over cap before freight'] = stats.get('over cap before freight', 0) + 1; continue
        # images of THIS colour: its own variantImage, then gallery images that are not another colour's variantImage
        mine = [v['variantImage']] if v.get('variantImage') else list(other_imgs.get(ck, []))[:1]
        others = set().union(*[s for k, s in other_imgs.items() if k != ck]) if len(other_imgs) > 1 else set()
        extra = [u for u in gallery if u not in others and u not in mine]
        photos = (mine + extra)[:8]
        if len(photos) < MIN_PHOTOS: stats['<%d images' % MIN_PHOTOS] = stats.get('<%d images' % MIN_PHOTOS, 0) + 1; continue   # Dec 10 14:55: MIN_PHOTOS 2 -> 3 (colour image + >= 2 shared shots; one-photo colours always failed the visual check)
        fk = (v.get('variantWeight'), v.get('variantVolume'), v.get('variantLength'), v.get('variantWidth'), v.get('variantHeight'))
        if fk not in fcache:
            try: fr = cj.freight(v['vid'])
            except CJError as e: fr = []; stats['freight error'] = stats.get('freight error', 0) + 1
            fr = [f for f in (fr or []) if f.get('logisticPrice') is not None]
            fcache[fk] = min(fr, key=lambda f: float(f['logisticPrice'])) if fr else None
        f = fcache[fk]
        if not f: stats['no CA freight'] = stats.get('no CA freight', 0) + 1; continue
        ship = float(f['logisticPrice'])
        C = round((price + ship) * rate, 2)
        if C > C_CAP: stats['C over cap'] = stats.get('C over cap', 0) + 1; rejected.append((pid, col, C)); continue
        pd, pp, pg = p4.depop_p(C), p4.posh_pp(C), p4.grailed_p(C)
        if pd is None or pp is None: stats['no profit / over price max'] = stats.get('no profit / over price max', 0) + 1; continue
        title = clean_title(name, col)
        uid = f'cj_{pid}_{slug(col)}'
        desc = f'Brand new {col.lower()} {re.sub(chr(10), " ", title[len(col):].strip())}. Never worn, size {size}.'
        out.append(dict(
            ae_id=uid, supplier='cj', cj_pid=pid, cj_vid=v['vid'], base_ae_id=f'cj_{pid}', url=product_url(pid, name), title=title, garment_type=gt,
            colour=col, size=size, C=C,
            C_basis=f'cj_api {now()}: variant ${price:.2f} + freight ${ship:.2f} ({f.get("logisticName")}, {f.get("logisticAging")}d) CN->CA, USD x {rate} CAD ({rate_src}); qty 1',
            variant_price_usd=price, shipping=round(ship * rate, 2), freight_usd=ship, freight_method=f.get('logisticName'), freight_days=f.get('logisticAging'), usd_cad=rate,
            P_depop=pd, P_posh=pp, P_grailed_usd=pg, description=desc, photo_urls=photos, checked_at=now(),
            needs_live_recheck=True, stock_verified=stock_state(v) is True,
            rating=rating, reviews=reviews, supplier_name=prod.get('supplierName') or None,
            photos_colour_unverified=True,    # CJ gives ONE image per colour variant; the rest of the gallery is shared. A vision check must confirm >= 2 photos show this colour.
            supplier_colour=col))
    # Dec 10 14:45: the productDetail call (10 points, rating + supplier shop name) is made only for products that still have a passing colour
    # (it used to be made for every product before the colour/price/freight checks).
    if out and getattr(cj, 'use_detail', True):
        try:
            det = cj.detail(pid) or {}
        except CJError: det = {}; stats['detail error (rating unknown)'] = stats.get('detail error (rating unknown)', 0) + 1
        sb = store_branded(det, name)
        if sb: stats['brand store'] = stats.get('brand store', 0) + 1; return []
        rating, reviews = rating_of(det)      # recorded for information only: no rating filter
        for it in out: it['rating'] = rating; it['reviews'] = reviews
    return out

def download_photos(item, d):
    os.makedirs(d, exist_ok=True); good = []
    for u in item['photo_urls']:
        try:
            req = urllib.request.Request(u, headers={'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(req, timeout=30) as r: data = r.read()
            if len(data) < 4000: continue
            n = len(good) + 1; p = f'{d}/{n}.jpg'
            if data[:4] == b'RIFF' or data[:3] != b'\xff\xd8\xff':   # webp/png -> jpg
                from PIL import Image; import io
                Image.open(io.BytesIO(data)).convert('RGB').save(p, 'JPEG', quality=92)
            else: open(p, 'wb').write(data)
            good.append(p)
        except Exception: continue
    return good

NO_PHOTOS = False   # --no-photos: write item.json (with photo_urls) only; the box downloads the images (keeps GitHub artifacts tiny)
def write_item(item, out, enqueue):
    d = f'{out}/{item["ae_id"]}'
    if NO_PHOTOS:
        os.makedirs(d, exist_ok=True); item = dict(item); item['photos'] = []
        json.dump(item, open(f'{d}/item.json', 'w'), indent=1); return True
    photos = download_photos(item, d)
    if len(photos) < 2: return False
    item = dict(item); item['photos'] = photos
    json.dump(item, open(f'{d}/item.json', 'w'), indent=1)
    if enqueue:
        os.makedirs(out, exist_ok=True); open(f'{out}/ready.jsonl', 'a').write(json.dumps(item) + '\n')
    return True

# ---------- commands ----------
def cmd_search(cj, a):
    rate, rate_src = usd_cad(); max_usd = round(C_CAP / rate, 2)
    seen_p = f'{CJD}/seen.json'; seen = json.load(open(seen_p)) if os.path.exists(seen_p) else {}
    kwpage = seen.setdefault('__kwpage__', {})   # Dec 10 14:45: keyword -> next listV2 page to fetch (pages already walked are never paid for again; 50 points each)
    existing = set(os.listdir(a.out)) if os.path.isdir(a.out) else set()
    stats = {}; rejected = []; written = []; checked = 0; pages_fetched = 0; cur_pid = None
    status = 'completed'; blocked_reason = None
    try:
        kws = [k.strip() for k in a.keywords.split(',') if k.strip()]
        for ki, kw in enumerate(kws):
            kw_start = checked
            start = int(kwpage.get(kw) or (5 if kw in LEGACY_KW else 1))
            if start > 1000: start = 1
            for pg in range(start, start + a.pages):
                if pg > 1000: break
                try: data = cj.search(kw, pg, 100, max_usd); pages_fetched += 1
                except CJError as e:      # Dec 10: a failed search for one keyword must not end the run; go on to the next keyword (PointsLow still stops it, below)
                    stats['search error'] = stats.get('search error', 0) + 1; print('search error (%s p%s): %s' % (kw, pg, str(e)[:120]), file=sys.stderr); break
                # Dec 10: CJ sometimes returns {'content': None} / {'productList': None} (run 48540912447 crashed here with 'NoneType' object is not iterable)
                prods = [p for blk in ((data or {}).get('content') or []) if blk for p in (blk.get('productList') or [])]
                if not prods: kwpage[kw] = pg; break
                partial = False
                for p in prods:
                    pid = p['id']
                    if pid in seen: continue
                    cat1 = (p.get('oneCategoryName') or '')
                    if cat1 and not re.search(r'women', cat1, re.I): continue
                    if name_ok(p.get('nameEn', ''), p.get('threeCategoryName', '') + ' ' + p.get('twoCategoryName', '')): continue
                    if not garment_type(p.get('nameEn', '')): continue
                    if PRINTED.search(p.get('nameEn', '')): stats['printed title (skipped before any call)'] = stats.get('printed title (skipped before any call)', 0) + 1; seen[pid] = now(); continue
                    if checked >= a.max_products or (a.per_keyword and checked - kw_start >= a.per_keyword): partial = True; break
                    checked += 1; seen[pid] = now(); cur_pid = pid
                    try: prod = cj.product(pid)
                    except CJError: stats['product error'] = stats.get('product error', 0) + 1; continue
                    if not prod or not prod.get('pid'): stats['product empty'] = stats.get('product empty', 0) + 1; continue
                    for it in process_product(cj, prod, rate, rate_src, stats, rejected):
                        if it['ae_id'] in existing: stats['already queued'] = stats.get('already queued', 0) + 1; continue
                        if write_item(it, a.out, a.enqueue): written.append(it['ae_id'])
                        else: stats['photo download <2'] = stats.get('photo download <2', 0) + 1
                    cur_pid = None
                if not partial: kwpage[kw] = pg + 1      # whole page consumed (every unseen product handled): next run starts after it
                else: kwpage[kw] = pg
                json.dump(seen, open(seen_p, 'w'))
                if partial or checked >= a.max_products or (a.per_keyword and checked - kw_start >= a.per_keyword): break
            if checked >= a.max_products: break
    except PointsLow as e:
        status = 'blocked_api_points'; blocked_reason = str(e)
        print('STOPPED (points):', e, file=sys.stderr)
        if cur_pid: seen.pop(cur_pid, None)      # the product being processed was cut off: look at it again next run
    json.dump(seen, open(seen_p, 'w'))
    print(json.dumps(dict(status=status, blocked_reason=blocked_reason, products_checked=checked, items_written=len(written), ids=written, rejections=stats, cj_calls=cj.calls, points_remaining=cj.remaining,
                          reserve=cj.reserve, list_pages_fetched=pages_fetched, points_by_endpoint=cj.pts, calls_by_endpoint=cj.n, points_first=cj.first_pi, points_last=cj.last_pi,
                          kw_cursors={k: v for k, v in kwpage.items()}, unmapped_colours=UNMAPPED, usd_cad=rate, fx=rate_src, out=a.out, enqueued=a.enqueue), indent=1))
    return 2 if status == 'blocked_api_points' else 0

def live_c(cj, pid, vid):
    """Exact-variant CN stock and qty-1 product+freight subtotal; not complete landed cost."""
    rate, src = usd_cad()
    v = cj.variant(vid) or {}
    evidence = dict(pid=pid, vid=vid, quantity=1, origin_country='CN', destination_country='CA', stock_checked_at=now())
    if str(v.get('pid')) != str(pid) or str(v.get('vid')) != str(vid):
        return dict(evidence, ok=False, stock_ok=False, stock_verified=False, reason='variant identity mismatch or gone')
    rows = [r for r in (v.get('inventories') or []) if r.get('countryCode') == 'CN']
    # CJ distinguishes warehouse-managed inventory from factory/sourcing inventory.
    # Require one verified CN warehouse row with >=1 CJ-managed unit; never infer
    # on-hand stock from totalInventory, factoryInventory, or a different country.
    def on_hand(row):
        try: return str(row.get('verifiedWarehouse')) == '1' and int(row.get('cjInventory', 0)) >= 1
        except (TypeError, ValueError): return False
    evidence.update(stock_inventory=rows, stock_basis='verified_cj_managed_inventory_CN', stock_ok=any(on_hand(r) for r in rows))
    evidence['stock_verified'] = evidence['stock_ok']
    if not evidence['stock_ok']:
        return dict(evidence, ok=False, reason='verified CJ-managed CN inventory unavailable; factory or unknown stock is held')
    fr = [f for f in (cj.freight(vid) or []) if f.get('logisticPrice') is not None]
    if not fr: return dict(evidence, ok=False, reason='no freight to CA')
    f = min(fr, key=lambda x: float(x['logisticPrice'])); price = float(v['variantSellPrice']); ship = float(f['logisticPrice'])
    expires = datetime.datetime.fromisoformat(evidence['stock_checked_at']) + datetime.timedelta(minutes=10)
    return dict(evidence, ok=True, C=round((price + ship) * rate, 2), variant_price_usd=price, freight_usd=ship,
                freight_method=f.get('logisticName'), freight_days=f.get('logisticAging'), usd_cad=rate, fx=src,
                checked_at=now(), expires_at=expires.isoformat(timespec='seconds'), cost_complete=False,
                cost_scope='product_plus_freight_only', variant_sku=v.get('variantSku'), variant_key=v.get('variantKey'))

def cmd_recheck(cj, a):
    try: result = live_c(cj, a.pid, a.vid)
    except PointsLow as e:
        print(json.dumps(dict(ok=False, status='blocked_api_points', pid=a.pid, vid=a.vid, reason=str(e))))
        return 2
    except CJError as e:
        print(json.dumps(dict(ok=False, status='supplier_error', pid=a.pid, vid=a.vid, reason=str(e))))
        return 1
    print(json.dumps(result))
    return 0

# ---------- selftest ----------
class FakeCJ:
    remaining = 49000; calls = 0; det = {}
    def detail(self, pid): return self.det.get(pid, {})
    def freight(self, vid): self.calls += 1; return [{'logisticName': 'CJPacket Ordinary', 'logisticPrice': 3.5, 'logisticAging': '10-15'}, {'logisticName': 'YunExpress', 'logisticPrice': 5.9, 'logisticAging': '7-12'}]
def cmd_selftest():
    rate, src = 1.4378, 'fixed selftest fixture (no network)'
    img = lambda n: f'https://example.invalid/{n}.jpg'
    base = dict(categoryName="Women's Clothing / Bottoms / Skirts", productImageSet=[img(i) for i in range(1, 6)],
                variants=[dict(vid='V-black-M', variantKey='Black-M', variantSellPrice=9.5, variantImage=img('b'), variantWeight=300, inventories=[dict(totalInventory=40)]),
                          dict(vid='V-black-S', variantKey='Black-S', variantSellPrice=9.5, variantImage=img('b'), variantWeight=300),
                          dict(vid='V-pink-M', variantKey='Pink-M', variantSellPrice=9.5, variantImage=img('p'), variantWeight=300),
                          dict(vid='V-navy-M', variantKey='Navy Blue-M', variantSellPrice=(C_CAP / rate) + 1, variantImage=img('n'), variantWeight=300),
                          dict(vid='V-oos', variantKey='Red-M', variantSellPrice=9.5, variantImage=img('r'), inventories=[dict(totalInventory=0)]),
                          dict(vid='V-x', variantKey='Satin', variantSellPrice=9.5)])
    stats = {}; rej = []; fake = FakeCJ()
    items = process_product(fake, dict(base, pid='P-1', productNameEn='2026 New Women Knitted Mini Skirt High Waist Fashion'), rate, src, stats, rej)
    print(json.dumps(items[0], indent=1)); print('stats', stats)
    assert [i['colour'] for i in items] == ['Black', 'Pink'], [i['colour'] for i in items]
    assert stats.get('over cap before freight') == 1, stats
    assert p4.FLOOR == 22.50, p4.FLOOR
    for item in items:
        assert 0.84 * item['P_depop'] - item['C'] >= 22.50, item
        assert 0.80 * item['P_posh'] - item['C'] >= 22.50, item
    assert fake.calls == 1, fake.calls            # freight cached per weight/volume
    it = items[0]; assert it['C'] == round((9.5 + 3.5) * rate, 2) and it['P_depop'] and it['P_posh'] and it['ae_id'] == 'cj_P-1_black' and it['needs_live_recheck'] and it['checked_at']
    assert it['size'] == 'M' and len(it['photo_urls']) >= 2 and len(it['title']) <= 60, it['title']
    for bad in ('Satin Slip Mini Skirt', 'Nike Mini Skirt', 'Sheer Mesh Mini Dress', 'Used Mini Skirt', 'Women Camisole Dress'):
        assert name_ok(bad), bad
    assert not name_ok('Knitted High Waist Mini Skirt')
    assert split_variant('Black-XXL') == ('Black', '2XL') and split_variant('Light Blue') == ('Light Blue', 'OS') and split_variant('S') == (None, None) and split_variant('Apricot-One Size') == ('Apricot', 'OS')
    # 1820: wider garments, brand prefixes / brand stores, rating floor
    for n, g in (('High Waist Wide Leg Pants', 'pants'), ('Straight Leg Trousers', 'pants'), ('Women Baggy Jeans', 'jeans'), ('Wool Blend Long Coat', 'jacket'),
                 ('Cropped Puffer Jacket', 'jacket'), ('Oversized Blazer', 'jacket'), ('Knit Cardigan', 'cardigan')):
        assert garment_type(n) == g, (n, garment_type(n))
    assert name_ok('FSLE Women Polka Dot Maxi Dress') == 'branded' and name_ok('XL Loose Wide Leg Pants') is None and name_ok('Y2K Mini Skirt') is None
    assert name_ok('Lace Bralette Top') == 'lingerie-looking' and name_ok('Satin Wide Leg Pants') == 'lingerie-looking'
    assert store_branded({'supplierName': 'FANSILANEN Official Store'}, 'Polka Dot Maxi Dress') and store_branded({'supplierNameEn': 'Zarola'}, 'Zarola Knit Cardigan')
    assert store_branded({'supplierName': ''}, 'Knit Cardigan') is None and store_branded({'supplierName': 'Guangzhou Clothing Co'}, 'Knit Cardigan') is None
    assert rating_of({'score': 3.6, 'commentCount': 12}) == (3.6, 12) and rating_of({'score': 0, 'commentCount': 0})[0] is None and rating_of({})[0] is None
    st2 = {}; f2 = FakeCJ(); f2.det = {'P-low': {'score': 2.0, 'commentCount': 30}, 'P-ok': {'score': 4.6, 'commentCount': 8}, 'P-store': {'supplierNameEn': 'Acme Official Store'}}
    low = process_product(f2, dict(base, pid='P-low', productNameEn='Knitted Mini Skirt'), rate, src, st2, [])
    assert low and low[0]['rating'] == 2.0 and 'rating < 4.0' not in st2      # low rating is NOT a skip reason (no rating filter)
    assert process_product(f2, dict(base, pid='P-store', productNameEn='Knitted Mini Skirt'), rate, src, st2, []) == [] and st2.get('brand store') == 1
    ok = process_product(f2, dict(base, pid='P-ok', productNameEn='High Waist Wide Leg Pants'), rate, src, st2, [])
    assert ok and ok[0]['garment_type'] == 'pants' and ok[0]['rating'] == 4.6
    nr = process_product(FakeCJ(), dict(base, pid='P-nr', productNameEn='Oversized Wool Blazer'), rate, src, {}, [])
    assert nr and nr[0]['rating'] is None and nr[0]['garment_type'] == 'jacket'      # no rating available -> allowed
    assert garment_type('Ribbed Slim Fit Top') == 'top' and garment_type('Lantern Sleeve Cardigan Sweater') == 'cardigan' and garment_type('Phone Case') is None
    if rb:   # Dec 10 colour-mapping fix + None-search-result guard
        for n, c in (('Camel', 'Tan'), ('Bluegreen', 'Green'), ('Milk Tea Color', 'Tan'), ('Champagne', 'Cream'), ('Oatmeal Color', 'Cream'), ('Matcha', 'Green'), ('Caramel', 'Brown'),
                     ('Navyblue', 'Navy'), ('Navy Blue', 'Navy'), ('Ivory Gray', 'Grey'), ('Rose Hem Split', 'Pink')):
            assert rb.colour(n) == c, (n, rb.colour(n), c)
        assert rb.colour('Satin') is None and rb.colour('Suit') is None
    for d in ({'content': None}, {'content': [None, {'productList': None}]}, None):
        assert [p for blk in ((d or {}).get('content') or []) if blk for p in (blk.get('productList') or [])] == []
    print('SELFTEST OK (rate %s via %s)' % (rate, src))

if __name__ == '__main__':
    ap = argparse.ArgumentParser(); sub = ap.add_subparsers(dest='cmd', required=True)
    s = sub.add_parser('search'); s.add_argument('--keywords', default=','.join(KEYWORDS)); s.add_argument('--pages', type=int, default=2); s.add_argument('--max-products', type=int, default=60)
    s.add_argument('--out', default=f'{CJD}/out'); s.add_argument('--enqueue', action='store_true'); s.add_argument('--reserve', type=int, default=None, help='stop when points remaining < this (default: dynamic_reserve(): 3000, or 1200 in the last 6 h before the 00:00 UTC reset)')
    s.add_argument('--per-keyword', type=int, default=0, help='max products checked per keyword (spreads a run over all keywords)'); s.add_argument('--no-photos', action='store_true')
    s.add_argument('--no-detail', action='store_true', help='skip productDetail/query (no rating / shop-name check, saves points)')
    r = sub.add_parser('recheck'); r.add_argument('--pid', required=True); r.add_argument('--vid', required=True); r.add_argument('--reserve', type=int, default=0)
    sub.add_parser('selftest')
    a = ap.parse_args()
    if a.cmd == 'selftest': cmd_selftest(); sys.exit(0)
    key = os.environ.get('CJ_API_KEY', '').strip()
    if not key and os.path.exists(f'{CJD}/.key'): key = open(f'{CJD}/.key').read().strip()   # optional chmod 600 file so rc/posting runs need no env
    if not key: sys.exit('CJ_API_KEY is not set (CJ account > API page > API Key). Nothing was called.')
    NO_PHOTOS = bool(getattr(a, 'no_photos', False))
    cj = CJ(key, reserve=(a.reserve if getattr(a, 'reserve', None) is not None else dynamic_reserve())); cj.use_detail = not getattr(a, 'no_detail', False)
    sys.exit((cmd_search if a.cmd == 'search' else cmd_recheck)(cj, a))
