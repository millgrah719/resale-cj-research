#!/usr/bin/env python3
"""Turn research-bot items in /workspace/queue_depop/ready/<ae_id>/item.json into ready-to-paste fill code, in the same folder.
usage: ready_build.py [ae_id ...]      (default: every ready.jsonl item that has no packet.json yet; --all rebuilds everything)
Reads  : ready/<ae>/item.json  {ae_id,url,title,garment_type,colour,size,C,C_basis,shipping,P_depop,P_posh,P_grailed_usd,description,photos,checked_at}
Writes : ready/<ae>/packet.json      normalised data for all 3 sites (+ sku, category/size/colour mapping, verify notes)
         ready/<ae>/fill_depop.js    paste into browser_run_code (template box_research/dep.js, unchanged)
         ready/<ae>/fill_poshmark.js paste into browser_run_code (template box_research/posh.js, unchanged)
         ready/<ae>/grailed.json     Grailed form data (price, category, designer, condition, size) - fill by hand from this
Prices are recomputed from C with price4.py (the owner formulas); a mismatch with the research bot's numbers is noted, never silently used.
Never opens a browser. Never edits item.json.
"""
import json, os, re, sys, math, importlib.util
R = '/workspace/queue_depop/ready'; B = '/workspace/box_research'
spec = importlib.util.spec_from_file_location('price4', f'{B}/price4.py'); p4 = importlib.util.module_from_spec(spec); spec.loader.exec_module(p4)

# garment keyword -> (kind, depop query, depop option, poshmark category, poshmark sub, grailed hint, depop/posh verified?)
G = [  # first match wins; matched against garment_type then title
 (r'jean|denim pant',            'bottom', 'jeans',   'Jeans',    'Jeans', 'Straight Leg', 'Bottoms > Denim', False),
 (r'pant|trouser|legging|cargo|jogger|slack', 'bottom', 'pants',   'Pants', 'Pants & Jumpsuits', 'Leggings', 'Bottoms > Pants', True),  # Poshmark has NO 'Pants' sub (11:37 PM Dec 7)
 (r'\bshorts?\b(?!\s*sleeve)',  'bottom', 'shorts',  'Shorts',   'Shorts', 'Mini', 'Bottoms > Shorts', False),
 (r'skirt|skort',                'bottom', 'skirt',   'Skirts',   'Skirts', None, 'Bottoms > Mini Skirts', True),  # Grailed has no 'Skirts' sub: Mini/Midi/Maxi Skirts (length picked in build)
 (r'tank|cami|halter|tube|bandeau|sleeveless', 'top', 'tank', 'Tops', 'Tops', 'Tank Tops', 'Tops > Tank Tops', True),  # Depop Women > Tank tops and camis; Grailed Tops > Tank Tops (Dec 7)
 (r'crop top|\btop\b', 'top', 'top', 'Tops', 'Tops', 'Tank Tops', 'Tops > Sleeveless', True),
 (r'cardigan|shrug',             'top',    'cardigan','Cardigans','Sweaters', 'Cardigans', 'Tops > Sweaters', False),
 (r'sweater|jumper|knit|vest|turtleneck|pullover', 'top', 'sweater', 'Sweaters', 'Sweaters', 'Crew & Scoop Necks', 'Tops > Sweaters', True),
 (r'hood|sweatshirt',            'top',    'hoodie',  'Hoodies',  'Tops', 'Sweatshirts & Hoodies', 'Tops > Sweatshirts & Hoodies', False),
 (r'jacket|coat|blazer|parka|puffer', 'outer', 'jacket', 'Jackets', 'Jackets & Coats', 'Puffers', 'Outerwear', False),
 (r'dress|romper|jumpsuit',      'dress',  'dress',   'Dresses',  'Dresses', None, 'Dresses > Mini Dresses', True),  # Grailed has no 'Dresses' sub: Mini/Midi/Maxi Dresses (length picked in build)
 (r'tee|t-shirt|tshirt|crop top tee|baby tee', 'top', 't-shirt', 'T-shirts', 'Tops', 'Tees - Short Sleeve', 'Tops > Short Sleeve T-Shirts', True),
 (r'blouse|shirt',               'top',    'top',     'Tops',     'Tops', 'Blouses', 'Tops > Long Sleeve / Button Ups', True),
]
DCOL = {'black':'Black','white':'White','gray':'Grey','grey':'Grey','blue':'Blue','sky blue':'Blue','royal blue':'Blue','light blue':'Blue','navy blue':'Navy','navy':'Navy',
        'pink':'Pink','red':'Red','rose red':'Red','wine red':'Burgundy','burgundy':'Burgundy','green':'Green','dark green':'Green','yellow':'Yellow','brown':'Brown',
        'coffee':'Brown','beige':'Cream','cream':'Cream','khaki':'Khaki','apricot':'Orange','orange':'Orange','purple':'Purple','lavender':'Purple','silver':'Silver','gold':'Gold','tan':'Tan',
        'multi':'Multi','multicolor':'Multi','multicolour':'Multi','multi-color':'Multi','multi-colour':'Multi'}
PCOL = {'Grey':'Gray','Navy':'Blue','Khaki':'Tan','Burgundy':'Red'}     # Poshmark: no Beige/Navy/Khaki/Burgundy -> Cream/Blue/Tan/Red
US = {'XS':'2','S':'4','M':'8','L':'10','XL':'12','XXL':'14','2XL':'14','3XL':'16'}   # Grailed womenswear sizes are bare numbers ('10'); XXL/3XL unverified
SLEEVELESS = r'tank|cami|halter|tube top|bandeau|sleeveless|strappy|spaghetti'
POSH_COLOURS = {'Black', 'White', 'Gray', 'Brown', 'Tan', 'Cream', 'Yellow', 'Red', 'Pink', 'Orange', 'Purple', 'Blue', 'Green', 'Gold', 'Silver'}   # Poshmark colour picker; no 'Multi'
def glength(text):   # Grailed womenswear length for skirts/dresses: midi/maxi if the garment or title says so, else mini
    return 'Maxi' if re.search(r'maxi', text, re.I) else 'Midi' if re.search(r'midi', text, re.I) else 'Mini'
# Dec 10 colour-mapping fix (run 48543927806 lost 34 of 77 variants to 'colour not mapped'): second-pass names, only consulted when DCOL finds nothing,
# so every name that already mapped keeps its old result. Values are existing DCOL outputs, so Depop/Poshmark colour pickers are unaffected.
DCOL2 = {'camel':'Tan','caramel':'Brown','champagne':'Cream','oatmeal':'Cream','oat':'Cream','milk tea':'Tan','milk':'Cream','matcha':'Green','avocado':'Green',
         'olive':'Green','mint':'Green','sage':'Green','emerald':'Green','lime':'Green','teal':'Green','bluegreen':'Green','blue green':'Green',
         'turquoise':'Blue','aqua':'Blue','cyan':'Blue','sapphire':'Blue','denim':'Blue','indigo':'Blue','sky':'Blue','lake':'Blue',
         'ivory':'Cream','nude':'Tan','taupe':'Tan','sand':'Tan','mocha':'Brown','chocolate':'Brown','chestnut':'Brown','maroon':'Burgundy','wine':'Burgundy',
         'claret':'Burgundy','fuchsia':'Pink','magenta':'Pink','rose':'Pink','blush':'Pink','peach':'Orange','coral':'Orange','salmon':'Orange','rust':'Orange',
         'tangerine':'Orange','mustard':'Yellow','lemon':'Yellow','lilac':'Purple','violet':'Purple','mauve':'Purple','charcoal':'Grey','pearl':'White',
         'army':'Green','military':'Green','rose gold':'Gold','off white':'White'}
COL_MODS = ('light', 'dark', 'deep', 'pale', 'bright', 'hot', 'dusty', 'baby', 'royal', 'navy', 'sky', 'milk', 'off')
def colour(raw):
    t = (raw or '').lower()
    for k in sorted(DCOL, key=len, reverse=True):
        if re.search(r'\b%s\b' % re.escape(k), t): return DCOL[k]
    if re.search(r'\bprint(s|ed)?\b', t): return 'Multi'   # e.g. 'Multi (chain stripe print)'; only when no named colour matched
    for k in sorted(DCOL2, key=len, reverse=True):         # Dec 10: second pass, names with no DCOL word (Camel, Champagne, Oatmeal Color, Matcha, Milk Tea Color ...)
        if re.search(r'\b%s\b' % re.escape(k), t): return DCOL2[k]
    for tok in re.findall(r'[a-z]+', t):                    # Dec 10: run-together names ('bluegreen', 'navyblue', 'lightgrey'): the whole token must split into known colour words
        keys = sorted(set(DCOL) | set(DCOL2) | set(COL_MODS), key=len, reverse=True)
        if re.fullmatch('(?:%s)+' % '|'.join(re.escape(k) for k in keys), tok):
            segs = re.findall('|'.join(re.escape(k) for k in keys), tok)
            if any(x in DCOL or x in DCOL2 for x in segs): return colour(' '.join(segs))    # re-run on the split words ('navyblue' -> 'navy blue' -> Navy)
def garment(gt, title):
    for src in (gt or '', title or ''):
        s = src.lower()
        for row in G:
            if re.search(row[0], s): return row
def sku_for(it):
    ctr = f'{R}/.sku_counter'
    n = int(open(ctr).read()) if os.path.exists(ctr) else 3000
    open(ctr, 'w').write(str(n + 1))
    word = re.sub(r'[^A-Z]', '', (it.get('garment_type') or 'ITEM').upper())[:10] or 'ITEM'
    col = re.sub(r'[^A-Z]', '', (it.get('colour') or 'X').upper())[:10] or 'X'
    sz = 'OS' if str(it.get('size', '')).lower().startswith('one') else re.sub(r'\W', '', str(it.get('size', 'M')).upper())
    return f'{word}-{col}-{sz}-{n + 1}'
def prices(C):
    return dict(P_depop=p4.depop_p(C), P_posh=p4.posh_pp(C), P_grailed_usd=p4.grailed_p(C))

def build(ae, force=False):
    d = f'{R}/{ae}'; it = json.load(open(f'{d}/item.json')); notes = []; verify = []
    old = json.load(open(f'{d}/packet.json')) if os.path.exists(f'{d}/packet.json') else None
    C = float(it['C']); pr = prices(C)
    for k_in, k in (('P_depop', 'P_depop'), ('P_posh', 'P_posh'), ('P_grailed_usd', 'P_grailed_usd')):
        if it.get(k_in) is not None and pr[k] is not None and abs(float(it[k_in]) - pr[k]) > 0.005: notes.append(f'{k_in} in item.json {it[k_in]} != recomputed {pr[k]} (recomputed used)')
    problems = []
    if pr['P_depop'] is None or pr['P_posh'] is None: problems.append('no Depop/Poshmark price at the $22.50 listing floor within caps (Depop max 145.99 / Poshmark max 154; C <= 100)')
    row = garment(it.get('garment_type'), it.get('title'))
    if not row: problems.append('garment_type %r not mapped' % it.get('garment_type'))
    col = colour(it.get('colour'))
    if not col: problems.append('colour %r not mapped' % it.get('colour'))
    names = it.get('photos') or []
    def _res(p):
        if p.startswith('/'): return p
        for c in (f'{d}/{p}', f'{d}/photos/{p}', f'{d}/photos/{os.path.basename(p)}'):
            if os.path.exists(c): return c
        return f'{d}/{p}'
    photos = [_res(p) for p in names]
    photos = [p for p in photos if os.path.exists(p)][:8]
    if len(photos) < 1: problems.append('no photos on disk')
    if problems:
        pk = dict(ae_id=ae, ready=False, problems=problems); json.dump(pk, open(f'{d}/packet.json', 'w'), indent=1); return pk
    kind, dq, dopt, pcat, psub, pextra, ghint, ok = row[1], row[2], row[2], row[3], row[4], row[5], row[6], row[7]
    # Depop option (Women group): query -> exact option text
    DEP_OPT = {'t-shirt':'T-shirts','top':'Tops','skirt':'Skirts','dress':'Dresses','hoodie':'Hoodies','sweater':'Sweaters','cardigan':'Cardigans',
               'pants':'Pants','jeans':'Jeans','shorts':'Shorts','jacket':'Jackets','tank':'Tank tops and camis'}
    if kind == 'top' and dq in ('top', 't-shirt') and re.search(SLEEVELESS, (it.get('garment_type') or '') + ' ' + it['title'], re.I): dq = 'tank'   # Depop: Women > Tank tops and camis
    dopt = DEP_OPT[dq]
    size_raw = 'OS' if str(it.get('size', '')).lower().startswith('one') else str(it['size']).upper().replace(' ', '')
    title = it['title']; text = (it.get('garment_type') or '') + ' ' + title
    # Poshmark category / subcategory
    if kind == 'bottom' and dq == 'skirt':
        pc, ps = 'Skirts', 'Maxi' if re.search(r'maxi|long', text, re.I) else 'Midi' if re.search(r'midi', text, re.I) else 'Mini'
    elif kind == 'dress':
        pc, ps = 'Dresses', 'Maxi' if re.search(r'maxi|long', text, re.I) else 'Midi' if re.search(r'midi', text, re.I) else 'Mini'
    elif dq == 'pants':   # Poshmark has no 'Pants' subcategory
        pc = 'Pants & Jumpsuits'
        if re.search(r'legging', text, re.I): ps = 'Leggings'
        else:
            ps = ('Track Pants & Joggers' if re.search(r'jogger|track|sweatpant', text, re.I) else 'Wide Leg' if re.search(r'wide', text, re.I) else
                  'Boot Cut & Flare' if re.search(r'flare|bootcut|boot cut', text, re.I) else 'Skinny' if re.search(r'skinny|pencil', text, re.I) else
                  'Straight Leg' if re.search(r'straight', text, re.I) else 'Trousers')
            verify.append('Poshmark pants sub %r unverified (only Leggings confirmed)' % ps)
    elif dq == 'jeans': pc, ps = 'Jeans', 'Straight Leg'; verify.append('Poshmark Jeans subcategory unverified')
    elif dq == 'shorts': pc, ps = 'Shorts', 'Mini'; verify.append('Poshmark Shorts subcategory unverified')
    elif dq == 'jacket': pc, ps = 'Jackets & Coats', 'Puffers'; verify.append('Poshmark jacket subcategory unverified')
    elif dq == 'cardigan': pc, ps = 'Sweaters', 'Cardigans'
    elif dq == 'sweater': pc, ps = 'Sweaters', 'Crew & Scoop Necks'
    elif dq == 'hoodie': pc, ps = 'Tops', 'Sweatshirts & Hoodies'
    elif dq == 't-shirt': pc, ps = 'Tops', 'Tees - Short Sleeve'
    elif dq == 'tank': pc, ps = 'Tops', 'Tank Tops'
    else: pc, ps = 'Tops', 'Blouses' if re.search(r'blouse|shirt', text, re.I) and 'tee' not in text.lower() else 'Tank Tops'
    if not ok: verify.append('Depop option %r not confirmed (dep.js aborts safely if absent; if the list lacks it pick the closest WOMEN option)' % dopt)
    # sizes
    bottoms = kind == 'bottom' or dq in ('pants', 'jeans', 'shorts', 'skirt')   # pants, jeans, shorts, leggings, skirts
    posh_size = US.get(size_raw, size_raw) if dq in ('pants', 'jeans', 'shorts') else size_raw
    if size_raw in ('3XL', '4XL', 'XXL', '2XL'): verify.append('size %s: check Poshmark/Depop size list' % size_raw)
    if size_raw == 'OS': g_size = 'One Size (skip Grailed if not offered)'
    elif bottoms:   # Grailed bottoms (pants, skirts, leggings...) need the bare US numeric size ('8')
        _n = re.sub(r'^(US|W)', '', size_raw)
        g_size = US[_n] if _n in US else (_n if _n.isdigit() else size_raw + ' (no number mapping; skip Grailed if not offered)')
    else: g_size = US[size_raw] if size_raw in US else (size_raw if size_raw.isdigit() else size_raw + ' (no number mapping; skip Grailed if not offered)')   # Grailed: bare numbers like '10'
    if kind == 'top' and re.search(SLEEVELESS, text, re.I): ghint = 'Tops > Tank Tops'   # Grailed sleeveless/cami tops
    if dq == 'skirt': ghint = 'Bottoms > %s Skirts' % glength(text)      # Grailed: Bottoms > Mini/Midi/Maxi Skirts
    elif kind == 'dress': ghint = 'Dresses > %s Dresses' % glength(text)  # Grailed: Dresses > Mini/Midi/Maxi Dresses
    desc = it['description']
    ddesc = desc if 'Free Canadian shipping' in desc else desc.rstrip() + '\n\nSupplier photos. Fulfilled directly by our supplier. Free Canadian shipping.'
    pdesc = re.sub(r'\s*Free Canadian shipping\.?', '', desc).rstrip()
    sku = (old or {}).get('sku') or sku_for(it)
    pmt = title[:80]
    slug = re.sub(r'[^A-Za-z0-9]+', '-', pmt).strip('-')[:30]
    url = it.get('url') or f'https://www.aliexpress.com/item/{ae}.html'
    DD = dict(photos=photos, desc=ddesc, q=dq, opt=dopt, col=col, size=('One size' if size_raw == 'OS' else size_raw), sku=sku, P=pr['P_depop'])
    if os.path.exists('/workspace/mac_outbox/DEPOP_LANE'): DD['mac_slot'] = True   # Mac Depop lane on: dep.js clicks Post only in the box's slot (see dep.js)
    # Poshmark size buttons read 'US L' (tops) / 'US 10' (bottoms); posh.js adds the 'US ' prefix, packet poshmark.size_label shows it
    pcol = PCOL.get(col, col)
    if pcol not in POSH_COLOURS:
        verify.append('Poshmark colour %r is not a Poshmark colour option; colour left unset - pick the closest colour by hand (or leave blank)' % col); pcol = None
    verify.append('Poshmark: confirm the subcategory %r > %r on the live page (it often does not save on first post); if wrong/missing, fix it through edit listing (/edit-listing/<id> > subcategory > Update > "List This Item")' % (pc, ps))
    PD = dict(sku=sku, title=pmt, desc=pdesc, cat=pc, sub=ps, size=size_raw if size_raw == 'OS' else posh_size, cols=([pcol] if pcol else []), price=pr['P_posh'],
              cost=str(C), url=url, photos=photos, slug=slug)
    gr = dict(sku=sku, price_usd=pr['P_grailed_usd'], skip=(pr['P_grailed_usd'] is None), department='Womenswear', category_hint=ghint,
              designer='Other', condition='New/Never Worn', size=g_size, smart_pricing='OFF', accept_offers=True, style='None (optional, publish without it)',
              title=title, description=pdesc, colour=col, photos=photos, url_new='https://www.grailed.com/sell/new',
              log_to='/workspace/grailed/grailed_listings.jsonl via ready_ctl.py log grailed')
    if pr['P_grailed_usd'] is None: gr['skip_reason'] = 'Grailed price over cap 64 USD or no profit'
    open(f'{d}/fill_depop.js', 'w').write(open(f'{B}/dep.js').read().replace('__DATA__', json.dumps(DD)))
    open(f'{d}/fill_poshmark.js', 'w').write(open(f'{B}/posh.js').read().replace('__DATA__', json.dumps(PD)))
    json.dump(gr, open(f'{d}/grailed.json', 'w'), indent=1)
    json.dump(PD, open(f'{d}/posh_data.json', 'w'), indent=1)   # plain data for the Mac lane (photos mapped there)
    _h = [x.strip() for x in ghint.split('>')]
    if pr['P_grailed_usd'] is not None:
        GD = dict(title=title, desc=pdesc, cat=_h[0], sub=(_h[1] if len(_h) > 1 else _h[0]), gsize=g_size.split(' (')[0], col=PCOL.get(col, col), usd=pr['P_grailed_usd'], photos=photos)
        json.dump(GD, open(f'{d}/grailed_data.json', 'w'), indent=1)
        open(f'{d}/fill_grailed.js', 'w').write(open(f'{B}/grail.js').read().replace('__DATA__', json.dumps(GD)))
        verify.append('Grailed cat/sub %s > %s and size %r are guesses; grail.js returns {err:"size",opts} if size absent - pick the closest and continue' % (GD['cat'], GD['sub'], GD['gsize']))
    pk = dict(ae_id=ae, ready=True, sku=sku, supplier_url=url, C=C, C_basis=it.get('C_basis'), shipping=it.get('shipping'), colour=col, size=size_raw,
              prices=dict(depop=pr['P_depop'], poshmark=pr['P_posh'], grailed_usd=pr['P_grailed_usd']),
              depop=dict(query=dq, option=dopt, colour=col, size=DD['size']), poshmark=dict(category=pc, sub=ps, size=PD['size'], size_label=(PD['size'] if PD['size'] == 'OS' else 'US ' + str(PD['size'])), colour=(PD['cols'][0] if PD['cols'] else None)),
              grailed=gr, title=title, description=desc, photos=photos, checked_at=it.get('checked_at'), notes=notes, verify=verify)
    json.dump(pk, open(f'{d}/packet.json', 'w'), indent=1)
    return pk

if __name__ == '__main__':
    args = [a for a in sys.argv[1:] if not a.startswith('--')]; allf = '--all' in sys.argv
    if not args:
        idx = f'{R}/ready.jsonl'
        args = [json.loads(l)['ae_id'] for l in open(idx) if l.strip()] if os.path.exists(idx) else []
    ok = bad = 0
    for ae in args:
        if not os.path.exists(f'{R}/{ae}/item.json'): print('missing', ae); continue
        if os.path.exists(f'{R}/{ae}/packet.json') and not allf and args is not None and len(sys.argv) == 1: continue
        pk = build(ae)
        if pk['ready']: ok += 1
        else: bad += 1; print('NOT READY', ae, pk['problems'])
    print('built', ok, 'not ready', bad)
