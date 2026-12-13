import json, glob, os, sys, collections
"""match_input.py FEED_DIR OUT LIMIT -> multi-colour cj-feed records not yet matched (curated / newest first)"""
feed, out, lim = sys.argv[1], sys.argv[2], int(sys.argv[3])
recs = {}
for f in [os.path.join(feed, "seed.jsonl")] + sorted(glob.glob(os.path.join(feed, "runs", "*.jsonl"))):
    if not os.path.exists(f): continue
    for l in open(f):
        try: r = json.loads(l)
        except Exception: continue
        if r.get("key"): recs[r["key"]] = r
done = set()
for f in glob.glob(os.path.join(feed, "match", "*.jsonl")):
    for l in open(f):
        try: done.add(json.loads(l)["key"])
        except Exception: pass
sib = collections.defaultdict(set)
for r in recs.values(): sib[r.get("pid")].add(r.get("supplier_colour") or r.get("colour") or "")
todo = [r for r in recs.values() if (r.get("ncol") or 1) > 1 and r["key"] not in done and float(r.get("C") or 99) <= 42.87 and len(r.get("photo_urls") or []) >= 2]
todo.sort(key=lambda r: (r.get("kind") != "curated", r.get("src", "") < "gh:49", r["C"]))
with open(out, "w") as o:
    for r in todo[:lim]:
        o.write(json.dumps(dict(key=r["key"], colour=r.get("colour"), raw_colour=r.get("supplier_colour"), siblings=sorted(sib[r.get("pid")]),
                                garment=r.get("garment_type"), photo_urls=r.get("photo_urls"))) + "\n")
print(json.dumps(dict(todo=len(todo), written=min(lim, len(todo)), matched_before=len(done))))
