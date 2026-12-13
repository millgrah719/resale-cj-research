import json, glob, os, sys, ast, collections
def lst(v):
    if isinstance(v, list): return v
    try: return ast.literal_eval(v) if v else []
    except Exception: return []
its = []
for f in glob.glob('results/items/*/item.json'):
    try: its.append(json.load(open(f)))
    except Exception: pass
nc = collections.Counter(i.get('base_ae_id') for i in its)
with open(sys.argv[1], 'w') as o:
    for it in its:
        C = float(it.get('C') or 999)
        if C > 42.87: continue
        o.write(json.dumps(dict(key=it.get('ae_id'), pid=it.get('cj_pid'), vid=it.get('cj_vid'), base=it.get('base_ae_id'), title=it.get('title'),
            colour=it.get('colour'), supplier_colour=it.get('supplier_colour'), size=it.get('size'), C=C, C_basis=it.get('C_basis'),
            checked_at=it.get('checked_at'), url=it.get('url'), photo_urls=lst(it.get('photo_urls')), garment_type=it.get('garment_type'),
            ncol=nc[it.get('base_ae_id')], src='gh:' + os.environ.get('GITHUB_RUN_ID', ''), supplier_name=it.get('supplier_name'), kind='raw')) + '\n')
print('feed records written')
