import json, glob, os, sys, collections
"""match_input.py FEED_DIR OUT LIMIT [EXTRA.jsonl] -> records to score under matcher rules v2 (Dec 12 11:55 PM loosening).
EXTRA = AliExpress/Mac review items exported by the Mac to the public pages repo (mac/match_in.jsonl): scored first.
Order: extra -> previously non-auto (v1 drop/review: re-score) -> curated -> rest."""
feed, out, lim = sys.argv[1], sys.argv[2], int(sys.argv[3]); extra = sys.argv[4] if len(sys.argv) > 4 else None
recs = {}
for f in [os.path.join(feed, "seed.jsonl")] + sorted(glob.glob(os.path.join(feed, "runs", "*.jsonl"))):
    if not os.path.exists(f): continue
    for l in open(f):
        try: r = json.loads(l)
        except Exception: continue
        if r.get("key"): recs[r["key"]] = r
done = set(); old = set()
for f in glob.glob(os.path.join(feed, "match", "*.jsonl")):
    for l in open(f):
        try: x = json.loads(l)
        except Exception: continue
        if x.get("v") == 2: done.add(x["key"])
        elif x.get("verdict") != "auto": old.add(x["key"])
sib = collections.defaultdict(set)
for r in recs.values(): sib[r.get("pid")].add(r.get("supplier_colour") or r.get("colour") or "")
rows = []
if extra and os.path.exists(extra):
    for l in open(extra):
        try: x = json.loads(l)
        except Exception: continue
        if x.get("key") and x["key"] not in done: rows.append(x)
todo = [r for r in recs.values() if r["key"] not in done and float(r.get("C") or 99) <= 42.87 and len(r.get("photo_urls") or []) >= 2]
todo.sort(key=lambda r: (r["key"] not in old, r.get("kind") != "curated", r.get("src", "") < "gh:49", r["C"]))
nx = len(rows)
for r in todo:
    if len(rows) >= lim: break
    rows.append(dict(key=r["key"], colour=r.get("colour"), raw_colour=r.get("supplier_colour"), siblings=sorted(sib[r.get("pid")]), garment=r.get("garment_type"), photo_urls=r.get("photo_urls")))
with open(out, "w") as o:
    for r in rows: o.write(json.dumps(r) + "\n")
print(json.dumps(dict(todo=len(todo), written=len(rows), extra=nx, rescoring=len(old), done_v2=len(done))))
