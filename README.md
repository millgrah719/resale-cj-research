# resale-cj-research (private)

CJdropshipping supplier research for the resale business, run on GitHub Actions so it uses
GitHub's runner IP instead of the box's shared egress IP.

- `cj/cj_research.py` - CJ API research (same rules as AliExpress research: C <= 100 CAD, $22.50 listing profit floor (since Dec 10 4:06 PM),
  Depop/Poshmark/Grailed price rules from `price4.py`, >= 2 colour photos, NWT, no lingerie-looking,
  no branded / brand-store items, rating recorded only, no rating filter).
- Secret `CJ_API_KEY` (repo secret). The key is never committed; the access token is re-issued each run and deleted.
- Each run uploads `cj-results-<run_id>` (summary.json + items/<id>/item.json + photos). The box pulls it with
  `/workspace/box_research/cj/pull_gh.py`, reviews it and enqueues passing items.
- Seen product ids persist between runs via actions/cache.
